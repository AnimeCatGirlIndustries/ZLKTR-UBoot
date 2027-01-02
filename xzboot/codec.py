"""The machine's BCH page codec as a host tool: data into and out of an emulator NAND image.

The C wrapper (xzboot/codec/nandpack.c) moved here from the archived deck project; the BCH code itself is
xz-emu's machine/bch.c, compiled by path, so encoder and emulated controller cannot drift.
`pack` writes whole pages at a data offset and leaves all-ones pages unprogrammed; `unpack`
reads them back through the code and reports what it corrected.
"""
import hashlib
import json
import os
import subprocess
from pathlib import Path

from . import emulator
from .contract import ROOT, require

SOURCE = Path(__file__).parent / "codec/nandpack.c"
TOOL = ROOT / "build/host/nandpack"


def build():
    """Compile the codec from this checkout's wrapper and xz-emu's BCH sources."""
    machine = emulator.PROJECT / "machine"
    if not (machine / "bch.c").is_file():
        # A tagged store entry carries the built machine, not its sources: take them from the
        # checkout, only where each is the source the entry was built from.
        sources = json.loads((emulator.PROJECT / "build/qemu/build.json").read_text())["sources"]
        machine = ROOT.parent / "xz-emu/machine"
        for name in ("bch.c", "bch.h"):
            path = machine / name
            require(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sources[f"machine/{name}"],
                    f"{path} is not the source of the emulator build at {emulator.PROJECT}")
    require((machine / "bch.c").is_file(), f"xz-emu BCH source missing: {machine / 'bch.c'}")
    TOOL.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([os.environ.get("HOSTCC", "clang"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                    "-DXZ_HOST_TEST", "-I", str(machine), str(machine / "bch.c"), str(SOURCE), "-o", str(TOOL)], check=True)
    return TOOL


def _counts(text):
    words = text.split()
    return dict(zip(words[0::2], map(int, words[1::2])))


def pack(image, offset, data):
    """Write `data` (whole pages) error-corrected at data offset `offset`; returns the counts."""
    result = subprocess.run([str(TOOL), "pack", str(image), str(offset)], input=data, capture_output=True)
    require(result.returncode == 0, result.stderr.decode().strip())
    return _counts(result.stderr.decode())


def unpack(image, offset, length):
    """Read `length` data bytes at `offset` through the code; returns (data, counts)."""
    result = subprocess.run([str(TOOL), "unpack", str(image), str(offset), str(length)], capture_output=True)
    require(result.returncode in (0, 3), result.stderr.decode().strip())
    return result.stdout, _counts(result.stderr.decode())
