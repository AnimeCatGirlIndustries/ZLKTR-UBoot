"""Release suite: a FIT with a kernel and tree and no ramdisk, whose kernel mounts its root from flash.

The release kernel's line (`ubi.mtd=ubi root=ubi0:system ... init=/sbin/supervisor`) has no
rdinit and needs no initramfs. xs package does not make such a FIT yet, so this suite builds
the kernel+fdt FIT with the build's own mkimage, at the contract's addresses and configuration.
The chip is a laid-out emulator chip from the spec (UBI with a system root); the suite packs this
build's loader into both copies and an identity record into env, then lets the loader boot by
its own DHCP/TFTP of xdj/boot.itb, no typed commands. Passing proves `boot.ramdisk = optional`.
"""
import json
import os
import re
import shutil
import struct
import subprocess
import time
import tomllib
import traceback
import zlib
from pathlib import Path

from .contract import FDT, FIT, KERNEL, PAGE, ROOT, check_ranges, require, sha256, verify_build
from .emulator import B_BOOT_FILE, EMU, RunDir, guest, load_framework, tftp_put, xzii_snapshot
from .nand import BOOT_SIZE, RAW_PAGE, SLOTS, make_fixture, put_payload
from .published import BOOTM, ENV, FIT_CONFIG

MOUNTED = b"VFS: Mounted root (ubifs filesystem) readonly"
INIT = b"Run /sbin/supervisor as init process"
UNPACK_LIMIT_VIRTUAL = 0xc0000000 + (KERNEL - 0x10000000)  # the zImage unpacks at 0x10008000, below KERNEL
IDENTITY = b"bootdelay=-1\0bootcmd=echo STOCK_PRIMARY\0baudrate=115200\0ethaddr=02:00:00:00:00:01\0\0"


def load_spec(path):
    spec = tomllib.loads(Path(path).read_text())
    require(spec.get("profile") == "release" and spec.get("target") == "emulator", "not a release emulator spec")
    inputs = {}
    for name in ("kernel", "dtb", "system_map", "chip"):
        entry = spec["inputs"][name]
        p = Path(entry["path"])
        require(p.is_file() and sha256(p) == entry["sha256"], f"release input {name} missing or changed: {p}")
        inputs[name] = dict(path=str(p), sha256=entry["sha256"], bytes=p.stat().st_size)
    return spec, inputs


def bootargs(build, dtb):
    text = subprocess.check_output([str(build / "scripts/dtc/dtc"), "-q", "-I", "dtb", "-O", "dts", str(dtb)], text=True)
    found = re.search(r'chosen\s*\{[^{}]*?bootargs\s*=\s*"([^"]*)"', text)
    require(found, "release tree has no /chosen/bootargs")
    return found[1]


def package(spec_path, build, out):
    """The kernel+fdt FIT in `out`, reproducibly, with a manifest binding inputs and build."""
    spec_path, build, out = Path(spec_path).resolve(), Path(build).resolve(), Path(out).resolve()
    info = verify_build(ROOT, build)
    spec, inputs = load_spec(spec_path)
    words = bootargs(build, inputs["dtb"]["path"]).split()
    require(not any(w.startswith("rdinit=") for w in words) and "root=ubi0:system" in words,
            "release tree must mount its root from flash, with no rdinit")
    end = max(int(line.split()[0], 16) for line in Path(inputs["system_map"]["path"]).read_text().splitlines()
              if line.split()[2:] == ["_end"])
    require(end <= UNPACK_LIMIT_VIRTUAL, "kernel including BSS reaches the zImage load address")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    its = out / "boot.its"
    its.write_text(f"""/dts-v1/;
/ {{
	description = "xz-uboot release suite: kernel and tree, no ramdisk";
	#address-cells = <1>;
	images {{
		kernel {{
			data = /incbin/("{inputs['kernel']['path']}");
			type = "kernel"; arch = "arm"; os = "linux"; compression = "none";
			load = <0x{KERNEL:x}>; entry = <0x{KERNEL:x}>;
			hash {{ algo = "sha256"; }};
		}};
		fdt {{
			data = /incbin/("{inputs['dtb']['path']}");
			type = "flat_dt"; arch = "arm"; compression = "none"; load = <0x{FDT:x}>;
			hash {{ algo = "sha256"; }};
		}};
	}};
	configurations {{
		default = "{FIT_CONFIG}";
		{FIT_CONFIG} {{ kernel = "kernel"; fdt = "fdt"; }};
	}};
}};
""")
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(info["manifest"]["source_date_epoch"]),
               PATH=str(build / "scripts/dtc") + os.pathsep + os.environ["PATH"])
    fit = out / "boot.itb"
    for attempt in (fit, out / "again.itb"):
        subprocess.run([str(build / "tools/mkimage"), "-f", str(its), str(attempt)], env=env, check=True,
                       stdout=subprocess.DEVNULL)
    require((out / "again.itb").read_bytes() == fit.read_bytes(), "release FIT is not reproducible")
    (out / "again.itb").unlink()
    check_ranges([("kernel", KERNEL, inputs["kernel"]["bytes"]), ("DTB", FDT, 0x100000),
                  ("FIT", FIT, fit.stat().st_size), ("U-Boot", info["entry"], info["binary_bytes"])])
    manifest = dict(kind="release-fit", profile="release", target="emulator", inputs=inputs, bootargs=" ".join(words),
                    image=dict(file=fit.name, bytes=fit.stat().st_size, sha256=sha256(fit), load=FIT, configuration=FIT_CONFIG,
                               components=["kernel", "fdt"]),
                    uboot=dict(build_manifest_sha256=sha256(build / "manifest.json"),
                               sources_sha256={str(Path(__file__).relative_to(ROOT)): sha256(__file__)}))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"PACKAGED: {fit} ({manifest['image']['bytes']} bytes; release, no ramdisk; reproducible)", flush=True)
    return fit, manifest


def chip(framework, args, info, fit, nand):
    """A copy of the spec's laid-out chip with this build in both loader copies and an identity
    record in env (the loader sets its boot command only after reading a factory identity)."""
    scratch = RunDir()
    try:
        fixture = scratch.path / "boot.img"
        # 'tftp-cycle': both copies modern, FCBs for this build, kernel slots untouched.
        made = make_fixture(framework, fixture, args.boot_raw, args.build, info, (fit, {}), "tftp-cycle")
        boot = fixture.read_bytes()[:BOOT_SIZE // PAGE * RAW_PAGE]
    finally:
        scratch.close(True)
    shutil.copyfile(args.release_inputs["chip"]["path"], nand)
    nand.chmod(0o644)
    with nand.open("r+b") as stream:
        stream.write(boot)
    env = IDENTITY.ljust(0x20000 - 4, b"\0")
    put_payload(framework["nandpack"], nand, ENV["offset"], ENV["size"], struct.pack("<I", zlib.crc32(env)) + env)
    return dict(boot_template_sha256=made["boot_template_sha256"], firmware_sha256=made["firmware_sha256"],
                fcb_page_counts=made["fcb_page_counts"], chip_sha256=args.release_inputs["chip"]["sha256"])


def release_boot(framework, args, info, package, out, case):
    """Power-on into modern A as primary, which boots a kernel+fdt FIT with no ramdisk that mounts
    the UBI system volume read-only. release-tftp: by its own DHCP/TFTP. release-slot-a: the FIT is
    in kernel_a and the server has no file, so it comes from NAND in the build's slot order
    (an A-first build reads A at once; a B-first one finds B empty first)."""
    from .installation import slot_order
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / "nand.img"
    result = dict(case=case, status="failed")
    try:
        result["fixture"] = chip(framework, args, info, package[0], nand)
        tftp = run.path / "tftp"
        (tftp / "xdj").mkdir(parents=True)  # DHCP answers either way
        size = package[0].stat().st_size
        if case == "release-tftp":
            tftp_put(tftp, B_BOOT_FILE, package[0])
            source, tried = "tftp", []
        else:
            result["slot_a_plan"] = put_payload(framework["nandpack"], nand, *SLOTS["a"], package[0].read_bytes())
            order = slot_order(info)
            source, tried = "nand-a", order[:order.index("a") + 1]
            result["slot_order"] = order
        with guest(framework, args, nand, directory / "boot-1", tftp) as (console, qmp, void):
            start = time.monotonic()
            console.until(MOUNTED, args.seconds)
            result["seconds_to_root"] = round(time.monotonic() - start, 1)
            try:
                console.until(INIT, 20)
                result["init_started"] = True
            except TimeoutError:
                result["init_started"] = False
            text = console.data.decode(errors="replace")
            if source == "tftp":
                require(f"Bytes transferred = {size}" in text, "the loader did not fetch the whole FIT by TFTP")
                require("XZ_NETWORK_BOOT_FAILED" not in text and "Slot " not in text, "the loader fell past TFTP")
            else:
                require("XZ_NETWORK_BOOT_FAILED" in text, "the network step did not fail without a file")
                for slot in tried:
                    line = (f"Slot A: FIT of {size} bytes read from kernel_a" if slot == "a" else
                            f"Slot {slot.upper()}: no bootable FIT")
                    require(line in text, f"slot {slot.upper()} was not read as expected: {line}")
                require(all(f"Slot {slot.upper()}:" not in text for slot in slot_order(info)[len(tried):]),
                        "a slot after A was read")
            require(text.count("sha256+ OK") == 2, "bootm did not verify exactly the kernel and the tree")
            require("Loading Ramdisk" not in text and "Starting kernel" in text, "bootm loaded a ramdisk or did not start Linux")
            line = re.search(r"Kernel command line: (.*)", text)
            require(line and f"xzii.source={source}" in line[1] and "root=ubi0:system" in line[1] and "rdinit=" not in line[1],
                    f"Linux command line is not the release line from {source}")
            result["command_line"] = line[1].strip()
            require("Kernel panic" not in text[:text.find(MOUNTED.decode())], "kernel panicked before mounting its root")
            result["bootm"] = BOOTM
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result


def run(args):
    """The release suite ("release", or "release-ab" for an A-first build); writes its validation.json entry on a full pass."""
    from .rehearse import RELEASE_CASES, source_record, suite_finish, suite_setup
    order = json.loads((args.build / "manifest.json").read_text()).get("slot_order", "ba")
    out, report, ok = suite_setup(args, "release" if order == "ba" else f"release-{order}")
    if not ok:
        return suite_finish(args, out, report)
    try:
        info = verify_build(ROOT, args.build)
        spec, args.release_inputs = load_spec(args.spec)
        package_dir = ROOT / "build/packages" / Path(args.spec).stem
        fit, manifest = package(args.spec, args.build, package_dir)
        args.xzii = xzii_snapshot(args.xzii)
        framework = load_framework(args.xzii)
        report.update(inputs=args.release_inputs, package_manifest_sha256=sha256(package_dir / "manifest.json"))
        report.update(source_record(args, framework))
        for name, path in (("build-manifest.json", args.build / "manifest.json"), ("package-manifest.json", package_dir / "manifest.json"),
                           ("qemu-build.json", EMU / "build/qemu/build.json")):
            shutil.copyfile(path, out / name)
        for case in args.only or RELEASE_CASES:
            result = release_boot(framework, args, info, (fit, manifest), out, case)
            report["cases"].append(result)
            if result["status"] != "passed":
                break
        report["status"] = "passed" if all(c["status"] == "passed" for c in report["cases"]) else "failed"
        report["normal_init_tested"] = report["status"] == "passed" and all(c.get("init_started") for c in report["cases"])
    except BlockingIOError as exc:
        report.update(status="blocked", error=str(exc))
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(report["error"], flush=True)
    return suite_finish(args, out, report)
