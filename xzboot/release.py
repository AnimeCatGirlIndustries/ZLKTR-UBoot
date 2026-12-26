"""Release suite: a FIT with a kernel and tree and no ramdisk, whose kernel mounts its root from flash.

The release kernel's line (`ubi.mtd=ubi root=ubi0:system ... init=/sbin/supervisor`) has no
rdinit and needs no initramfs; `xs package --loader` makes the kernel+fdt FIT, as for any spec.
The chip is the run file's release_chip (a laid-out emulator chip) with the run file's system volume put into it by
`xs flashroot update` from recovery, as on the unit; the suite packs this
build's loader into both copies and an identity record into env, then lets the loader boot by
its own DHCP/TFTP of xdj/boot.itb, no typed commands. Passing proves `boot.ramdisk = optional`.
"""
import json
from pathlib import Path
import re
import shutil
import struct
import traceback
import zlib

from .contract import PAGE, ROOT, require, sha256, verify_build
from .emulator import B_BOOT_FILE, emu, RunDir, guest, load_framework, machine_seconds, machine_wait, recorded, tftp_put, framework_snapshot
from .nand import BOOT_SIZE, RAW_PAGE, SLOTS, make_fixture, put_payload
from .fit import load_spec, package, verify_package
from .fit import package_dir as fit_package_dir
from .published import BOOTM, ENV

MOUNTED = b"VFS: Mounted root (ubifs filesystem) readonly"
INIT = b"Run /sbin/supervisor as init process"
# Seconds a release must stay up with no reset: past the kernel's watchdog open time-out (30 s,
# CONFIG_WATCHDOG_OPEN_TIMEOUT) and the loader's WDOG1 period (60 s) after it, twice over. A
# release whose init does not take the watchdog over resets inside it.
RELEASE_HOLD = 180
LOADER_BANNER = "U-Boot 2026.10-xdj-xz"


def ubi_writes_only(build):
    """The write guard for a running release: program and erase refused everywhere but the ubi
    partition, where the supervisor mounts config and data read-write."""
    from .tree import compiled_leaves, compiled_partitions
    ubi = next(p for p in compiled_partitions(compiled_leaves(build)[2]) if p["name"] == "ubi")
    first, last = ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1
    return "clear;" + ";".join(f"fail {op} {a}-{b} times=always" for a, b in ((0, first - 1), (last + 1, 131071))
                               for op in ("program", "erase"))


IDENTITY = b"bootdelay=-1\0bootcmd=echo STOCK_PRIMARY\0baudrate=115200\0ethaddr=02:00:00:00:00:01\0\0"


def chip(framework, args, info, fit, nand, base=None, build=None):
    """A copy of a laid-out chip (`base`, else the run file's release_chip) with this build (or `build`, with its `info`) in both
    loader copies and an identity record in env (the unit's own address, as the unit has one)."""
    scratch = RunDir()
    try:
        fixture = scratch.path / "boot.img"
        # 'tftp-cycle': both copies modern, FCBs for this build, kernel slots untouched.
        made = make_fixture(framework, fixture, args.boot_raw, build or args.build, info, (fit, {}), "tftp-cycle")
        boot = fixture.read_bytes()[:BOOT_SIZE // PAGE * RAW_PAGE]
    finally:
        scratch.close(True)
    shutil.copyfile(base or args.run.captures["release_chip"], nand)
    nand.chmod(0o644)
    with nand.open("r+b") as stream:
        stream.write(boot)
    env = IDENTITY.ljust(0x20000 - 4, b"\0")
    put_payload(framework["nandpack"], nand, ENV["offset"], ENV["size"], struct.pack("<I", zlib.crc32(env)) + env)
    return dict(boot_template_sha256=made["boot_template_sha256"], firmware_sha256=made["firmware_sha256"],
                fcb_page_counts=made["fcb_page_counts"], chip_sha256=args.run.record["release_chip"])


def release_boot(framework, args, info, package, out, case, base=None):
    """Power-on into modern A as primary, which boots a kernel+fdt FIT with no ramdisk that mounts
    the UBI system volume read-only. release-tftp: by its own DHCP/TFTP. release-slot-a: the FIT is
    in kernel_a and the server has no file, so it comes from NAND in the plain start's slot
    order, A first."""
    from .installation import slot_order
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / "nand.img"
    result = dict(case=case, status="failed")
    try:
        result["fixture"] = chip(framework, args, info, package[0], nand, base)
        tftp = run.path / "tftp"
        (tftp / "xdj").mkdir(parents=True)  # DHCP answers either way
        size = package[0].stat().st_size
        if case == "release-tftp":
            tftp_put(tftp, B_BOOT_FILE, package[0])
            source, tried = "tftp", []
        else:
            result["slot_a_plan"] = put_payload(framework["nandpack"], nand, *SLOTS["a"], package[0].read_bytes())
            order = slot_order(info, 'plain')
            source, tried = "nand-a", order[:order.index("a") + 1]
            result["slot_order"] = order
        from .emulator import free_port
        port = free_port()
        with guest(framework, args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            from .installation import LOCKED
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)   # no write up to init
            start = machine_seconds()
            console.until(MOUNTED, args.seconds)
            result["seconds_to_root"] = round(machine_seconds() - start, 1)
            console.until(INIT, 20)
            result["init_started"] = True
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
                require(all(f"Slot {slot.upper()}:" not in text for slot in slot_order(info, 'plain')[len(tried):]),
                        "a slot after A was read")
            require(text.count("sha256+ OK") == 2, "bootm did not verify exactly the kernel and the tree")
            require("Loading Ramdisk" not in text and "Starting kernel" in text, "bootm loaded a ramdisk or did not start Linux")
            line = re.search(r"Kernel command line: (.*)", text)
            require(line and f"zlktr.source={source}" in line[1] and "root=ubi0:system" in line[1] and "rdinit=" not in line[1],
                    f"Linux command line is not the release line from {source}")
            result["command_line"] = line[1].strip()
            require("Kernel panic" not in text[:text.find(MOUNTED.decode())], "kernel panicked before mounting its root")
            result["bootm"] = BOOTM
            require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the boot attempted a NAND write before init")
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=ubi_writes_only(args.build))
            def up():
                later = console.data.decode(errors="replace")
                require(later.count(LOADER_BANNER) == 1 and "Kernel panic" not in later,
                        f"the release did not stay up: reset or panic {round(machine_seconds() - start)} s of the machine's clock after power-on")

            machine_wait(RELEASE_HOLD, check=up, poll=1)   # on the machine's clock: with no reset in it, the guest's uptime
            require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the running release wrote outside the ubi partition")
            result["held_seconds"] = RELEASE_HOLD
            # A deck under development runs the supervisor's dev plan from flash: SSH by key, its
            # host key made once on config (the root is read-only), so a unit on the release can be
            # read and restarted over the network. Log in and read the line it booted with.
            from .installation import wait_ssh
            machine = wait_ssh(framework, void.parent, port, 60)
            rc, out = machine.ssh("cat /proc/cmdline; ls /var/lib/config/dropbear")
            require(rc == 0 and " dev " in f" {out.splitlines()[0]} " and "dropbear_ed25519_host_key" in out,
                    f"no SSH login on the release with its host key on config: {out[:200]!r}")
            result["ssh"] = dict(command_line=out.splitlines()[0].strip(), host_key="on config")
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result


def system_chip(framework, args, info, fit, out):
    """The suite's chip: the run file's laid-out chip with the run file's system volume put into it
    by zlktr-services' `xs flashroot update`, run from recovery fetched through this build, as on
    the unit. The release cases then boot the volume that goes on the unit, not the one the
    captured chip happened to hold."""
    from .emulator import free_port
    from .fit import ensure
    from .installation import to_recovery
    from .rollout import flashroot
    require(args.run.system_volume is not None, "the run file names no [rollout] system_volume for the release to boot")
    recovery = ensure(args.run.image("recovery"), args.build)
    keep = RunDir()
    nand = keep.path / "system.img"
    chip(framework, args, info, fit, nand)
    tftp = keep.path / "tftp"
    (tftp / "xdj").mkdir(parents=True)
    port = free_port()
    store = out / "fixture-xs-store"
    store.mkdir(parents=True, exist_ok=True)               # made here: xs is to refuse a store that does not exist
    with guest(framework, args, nand, out / "fixture-boot", tftp, port) as (console, qmp, void):
        qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=ubi_writes_only(args.build))
        to_recovery(framework, args, console, void.parent, port, tftp, recovery)
        review = flashroot(port, "plan", args.run.system_volume, out / "fixture-plan-flashroot.json", store)
        require(review.get("operation") == "update", f"the release chip is not laid out for an update: {review.get('operation')}")
        done = flashroot(port, "update", args.run.system_volume, out / "fixture-update-flashroot.json", store, timeout=3000)
        require(done.get("passed") and done.get("image_sha256") == args.run.system_volume.name,
                "the run file's system volume was not put into the release chip")
        require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the update wrote outside the ubi partition")
        qmp.cmd("stop")
    return keep, nand, dict(system_volume=args.run.system_volume.name, kept=done.get("kept"))


def run(args):
    """The release suite; writes its validation.json entry on a full pass."""
    from .rehearse import RELEASE_CASES, source_record, suite_finish, suite_setup
    out, report, ok = suite_setup(args, "release")
    if not ok:
        return suite_finish(args, out, report)
    try:
        info = verify_build(ROOT, args.build)
        package_dir = fit_package_dir(args.build, args.spec)
        package(args.spec, args.build, package_dir)
        artifacts, inputs = load_spec(args.spec, args.build)
        words = inputs["bootargs"].split()
        require(inputs["profile"] == "release" and "initrd" not in inputs["artifacts"] and "root=ubi0:system" in words
                and not any(w.startswith("rdinit=") for w in words), "release spec must mount its root from flash, with no initrd")
        fit, manifest = verify_package(package_dir, args.build, inputs)
        args.framework_dir = framework_snapshot(args.framework_dir)
        framework = load_framework(args.framework_dir)
        report.update(inputs=inputs, package_manifest_sha256=sha256(package_dir / "manifest.json"))
        report.update(source_record(args, framework))
        for name, path in (("build-manifest.json", args.build / "manifest.json"), ("package-manifest.json", package_dir / "manifest.json"),
                           ("qemu-build.json", emu() / "build/qemu/build.json")):
            shutil.copyfile(path, out / name)
        keep, base, report["system_volume"] = system_chip(framework, args, info, fit, out)
        for case in args.only or RELEASE_CASES:
            result = recorded(out, case, lambda: release_boot(framework, args, info, (fit, manifest), out, case, base))
            report["cases"].append(result)
            if result["status"] != "passed":
                break
        keep.close(True)
        report["status"] = ("blocked" if any(c["status"] == "blocked" for c in report["cases"]) else
                            "passed" if all(c["status"] == "passed" for c in report["cases"]) else "failed")
        report["normal_init_tested"] = report["status"] == "passed" and all(c.get("init_started") for c in report["cases"])
    except BlockingIOError as exc:
        report.update(status="blocked", error=str(exc))
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(report["error"], flush=True)
    return suite_finish(args, out, report)
