#!/usr/bin/env python3
"""Build the XDJ-XZ development profile and record the exact inputs and outputs."""
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from . import published
from .contract import ROOT, require, sha256


def output(argv, env=None):
    return subprocess.check_output(argv, text=True, env=env).strip()


def content_tree(env=None):
    """8 hex of the git tree object u-boot/'s working content would commit as."""
    with tempfile.TemporaryDirectory() as tmp:
        index = dict(env or os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        subprocess.run(["git", "-C", str(ROOT), "read-tree", "HEAD"], env=index, check=True)
        subprocess.run(["git", "-C", str(ROOT), "add", "-A", "--", "u-boot"], env=index, check=True)
        return output(["git", "-C", str(ROOT), "write-tree", "--prefix=u-boot/"], index)[:8]


def build(args):
    require(args.jobs >= 1, "--jobs must be positive")
    env = os.environ.copy()
    # macOS system make and bash are too old. Linux normally has suitable tools.
    make = args.make or shutil.which("gmake")
    if not make:
        local = ROOT / ".tmp/tools/make-4.4.1/make"
        make = str(local) if local.exists() else shutil.which("make")
    if not make or "GNU Make 3." in output([make, "--version"]):
        raise ValueError("GNU make >= 4 required; run xzboot bootstrap or pass --make")
    make = shutil.which(make) or str(Path(make).resolve())

    def supported_bash(path):
        if not path or not Path(path).exists():
            return False
        version = output([path, "-c", "echo ${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}"])
        return tuple(map(int, version.split("."))) >= (4, 2)

    bash = os.environ.get("BUILD_BASH") or shutil.which("bash")
    if not os.environ.get("BUILD_BASH") and not supported_bash(bash):
        bash = "/opt/homebrew/opt/bash/bin/bash"
    if not supported_bash(bash):
        raise SystemExit("Bash >= 4.2 required; set BUILD_BASH to its executable")
    env["PATH"] = str(Path(bash).parent) + os.pathsep + env["PATH"]
    # Keep the OpenSSL headers and libraries from the same pkg-config installation.
    prefix = os.environ.get("OPENSSL_PREFIX")
    if not prefix and Path("/opt/homebrew/opt/openssl@3").exists():
        prefix = "/opt/homebrew/opt/openssl@3"
    if prefix:
        env["PKG_CONFIG_PATH"] = str(Path(prefix) / "lib/pkgconfig") + os.pathsep + env.get("PKG_CONFIG_PATH", "")
    hostflags = output(["pkg-config", "--cflags", "openssl"], env)
    hostldflags = output(["pkg-config", "--libs-only-L", "openssl"], env)
    # Stable artifact timestamps; caller can deliberately select another epoch.
    env.setdefault("SOURCE_DATE_EPOCH", "1791158400")  # upstream release date, 2026-10-05 UTC
    out = args.build.resolve()
    out.mkdir(parents=True, exist_ok=True)
    # The loader's own build name for /chosen/zlktr,u-boot-build: the git tree hash of u-boot/'s
    # current content (through a temporary index, so it is the same before and after that
    # content is committed). `xzboot publish` accepts only an id equal to HEAD:u-boot.
    tree = content_tree(env)
    # The slot order is a build input (see the board Makefile); a non-default order names itself.
    require(args.slot_order in ("ba", "ab"), "--slot-order is ba or ab")
    env["XZ_SLOT_ORDER"] = args.slot_order
    env["XZ_BUILD_ID"] = tree + ("" if args.slot_order == "ba" else "-" + args.slot_order)
    command = [str(Path(make).resolve()), "-C", str(ROOT / "u-boot"), f"O={out}",
               f"CROSS_COMPILE={args.cross_compile}", f"HOSTCC={args.hostcc}",
               f"HOSTCFLAGS={hostflags}", f"HOSTLDFLAGS={hostldflags}"]
    for name, targets in (("configure", ["xdj_xz_defconfig"]), ("build", [f"-j{args.jobs}"])):
        with (out / f"{name}.log").open("w") as log:
            print(f"{name}: {out / (name + '.log')}", flush=True)
            result = subprocess.run(command + targets, env=env, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            print((out / f"{name}.log").read_text()[-8000:])
            raise SystemExit(result.returncode)
    paths = ["u-boot", "u-boot.bin", "u-boot-dtb.imx", "u-boot.dtb", ".config",
             "board/pioneerdj/xdj_xz/plugin.bin", "board/pioneerdj/xdj_xz/plugin.o",
             "tools/mkimage", "tools/dumpimage", "scripts/dtc/dtc"]
    source_paths = sorted((ROOT / "u-boot/board/pioneerdj/xdj_xz").glob("*"))
    source_paths += [ROOT / "u-boot" / p for p in (
        "configs/xdj_xz_defconfig", "include/configs/xdj_xz.h",
        "arch/arm/dts/imx6q-xdj-xz.dts", "arch/arm/dts/imx6q-xdj-xz-u-boot.dtsi",
        "arch/arm/dts/Makefile", "arch/arm/mach-imx/mx6/Kconfig",
        "arch/arm/include/asm/arch-mx6/mx6_plugin.S",
        "drivers/pwm/pwm-imx.c", "drivers/video/imx/ipu_common.c",
        "drivers/video/imx/mxc_ipuv3_fb.c", "drivers/video/imx/ipu_disp.c")]
    manifest = {
        "upstream": json.loads((ROOT / "reference/upstream.json").read_text()),
        "command": command, "slot_order": args.slot_order, "source_date_epoch": env["SOURCE_DATE_EPOCH"], "build_id": env["XZ_BUILD_ID"],
        "tools": {"make": output([make, "--version"]).splitlines()[0],
                  "bash": output([bash, "--version"]).splitlines()[0],
                  "compiler": output([args.cross_compile + "gcc", "--version"]).splitlines()[0],
                  "linker": output([args.cross_compile + "ld", "--version"]).splitlines()[0],
                  "hostcc": output([args.hostcc, "--version"]).splitlines()[0],
                  "openssl": output(["pkg-config", "--modversion", "openssl"], env)},
        "port_sources": {str(p.relative_to(ROOT)): sha256(p) for p in source_paths if p.is_file()},
        "artifacts": {p: {"bytes": (out / p).stat().st_size, "sha256": sha256(out / p)} for p in paths},
    }
    manifest["contract"] = published.write(out, env["XZ_BUILD_ID"])
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"built: {out / 'u-boot-dtb.imx'} (build {env['XZ_BUILD_ID']}; {out / published.FILE})")


def bootstrap():
    """Install pinned GNU make in this checkout, without system changes."""
    archive = ROOT / ".tmp/downloads/make-4.4.1.tar.gz"
    destination = ROOT / ".tmp/tools"
    archive.parent.mkdir(parents=True, exist_ok=True)
    destination.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        with urllib.request.urlopen("https://ftp.gnu.org/gnu/make/make-4.4.1.tar.gz", timeout=30) as response:
            archive.write_bytes(response.read())
    require(sha256(archive) == "dd16fb1d67bfab79a72f5e8390735c49e3e8e70b4945a15ab1f81ddb78658fb3", "GNU make archive hash differs")
    source = destination / "make-4.4.1"
    if not (source / "make").exists():
        with tarfile.open(archive) as tar:
            tar.extractall(destination, filter="data")
        for name, argv in (("configure", ["./configure", "--disable-nls"]), ("build", ["make", "-j4"])):
            with (source / f"{name}.log").open("w") as log:
                subprocess.run(argv, cwd=source, stdout=log, stderr=subprocess.STDOUT, check=True)
    print(f"GNU make: {source / 'make'}")
