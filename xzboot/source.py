#!/usr/bin/env python3
"""Check the modern source against its pinned archive; inventory the board delta."""
import hashlib
import json
import os
import tarfile
from pathlib import Path

from .contract import require, sha256

ROOT = Path(__file__).resolve().parents[1]


def check():
    pin = json.loads((ROOT / "reference/upstream.json").read_text())
    archive = ROOT / f".tmp/downloads/u-boot-{pin['tag']}.tar.gz"
    if not archive.exists():  # a fresh checkout: the pinned archive, refused below unless its hash matches
        import urllib.request
        archive.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(pin["url"], timeout=120) as response:
            archive.with_suffix(".partial").write_bytes(response.read())
        archive.with_suffix(".partial").rename(archive)
    require(sha256(archive) == pin["archive_sha256"], "upstream archive hash mismatch")
    source = ROOT / "u-boot"
    changed, known = [], set()
    with tarfile.open(archive) as tar:
        require(tar.pax_headers.get("comment") == pin["commit"], "upstream commit marker mismatch")
        for member in tar:
            relative = "/".join(member.name.split("/")[1:])
            if not relative or member.isdir():
                continue
            known.add(relative)
            path = source / relative
            if member.issym():
                require(path.is_symlink() and os.readlink(path) == member.linkname,
                        f"upstream symlink changed: {relative}")
            elif member.isfile():
                expected = hashlib.file_digest(tar.extractfile(member), "sha256").hexdigest()
                require(path.is_file(), f"upstream file missing: {relative}")
                actual = sha256(path)
                if actual != expected:
                    changed.append({"path": relative, "upstream_sha256": expected, "port_sha256": actual})
            else:
                raise ValueError(f"unexpected archive entry type: {relative}")
    allowed = {"arch/arm/mach-imx/mx6/Kconfig", "arch/arm/dts/Makefile",
               "arch/arm/include/asm/arch-mx6/mx6_plugin.S",
               "arch/arm/mach-imx/cpu.c", "drivers/video/imx/Kconfig",
               "drivers/pwm/pwm-imx.c", "drivers/video/imx/ipu_common.c",
               "drivers/video/imx/mxc_ipuv3_fb.c", "drivers/video/imx/ipu_disp.c",
               # num-interpolated-steps, the largest-level scale and post-pwm-on-delay-ms, as Linux's pwm-backlight
               "drivers/video/pwm_backlight.c"}
    require({entry["path"] for entry in changed} == allowed, "unexpected upstream modifications")
    added = []
    expected_files = {"configs/xdj_xz_defconfig", "include/configs/xdj_xz.h",
                      "arch/arm/dts/imx6q-xdj-xz.dts", "arch/arm/dts/imx6q-xdj-xz-u-boot.dtsi"}
    for path in sorted(source.rglob("*")):
        if path.is_dir():
            continue
        name = str(path.relative_to(source))
        if name in known:
            continue
        require(name in expected_files or name.startswith("board/pioneerdj/xdj_xz/"),
                f"unexpected source addition: {name}")
        added.append({"path": name, "sha256": sha256(path)})
    report = {"upstream": pin, "archive_entries_checked": len(known), "changed": changed, "added": added}
    (ROOT / "reference/upstream-delta.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"PASS: {len(known)} upstream entries; {len(changed)} upstream edits; {len(added)} board files")


