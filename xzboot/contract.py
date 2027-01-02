"""The XZ ROM image and memory contract shared by build, packaging and tests."""
import errno
import fcntl
import hashlib
import json
import os
import shutil
import struct
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAM_START = 0x10000000
RAM_END = 0x50000000
KERNEL = 0x12000000
FDT = 0x13000000
INITRD = 0x14000000
SCRATCH = 0x16000000
FIT = 0x18000000
PLUGIN = 0x00907000
OCRAM_FREE_END = 0x00938000
ROM_OFFSET = 0x400
PAGE = 2048
COPY_SPAN = 0x100000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build_store():
    """The machine's build directory the projects publish to (loader/, kernel/, root/, emulator/).

    ZLKTR_BUILD_DIR names it and nothing else does: a build directory of one checkout's own
    holds outputs no other checkout sees. The umbrella's tools/env sets it from the machine's
    setting (git config zlktr.build)."""
    named = os.environ.get("ZLKTR_BUILD_DIR")
    require(named, "ZLKTR_BUILD_DIR names no build directory: run through the umbrella's tools/env, "
                   "or set it to the machine's build directory (git config zlktr.build in the umbrella)")
    path = Path(named)
    require(path.is_absolute(), f"ZLKTR_BUILD_DIR names {named}, which is not an absolute path")
    require(path.is_dir(), f"ZLKTR_BUILD_DIR names {named}, which is not a directory "
                           "(the umbrella's tools/prepare-machine makes it on a new host)")
    return path


def synced(path):
    """A file's or a directory's contents on the disk itself, past the drive's own cache where the
    host and the volume can do that (macOS: fsync alone does not)."""
    handle = os.open(path, os.O_RDONLY)
    try:
        try:
            fcntl.fcntl(handle, fcntl.F_FULLFSYNC) if hasattr(fcntl, "F_FULLFSYNC") else os.fsync(handle)
        except OSError as error:
            if error.errno not in (errno.ENOTSUP, errno.EINVAL, errno.ENOTTY):
                raise
            os.fsync(handle)
    finally:
        os.close(handle)


@contextmanager
def whole_directory(out):
    """A directory to fill that becomes `out` only when the block ends well, all of it on the disk:
    what a restore needs is there whole before the write it undoes begins, or not there at all."""
    out = Path(out)
    require(not out.exists(), f"{out} already exists")
    made = [p for p in (out.parent, *out.parent.parents) if not p.exists()]
    out.parent.mkdir(parents=True, exist_ok=True)
    for path in reversed(made):
        synced(path.parent)
    making = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    named = False
    try:
        making.chmod(0o755)
        yield making
        for path in sorted(making.rglob("*"), reverse=True):
            synced(path)
        synced(making)
        require(not out.exists(), f"{out} already exists")
        making.rename(out)
        named = True
        synced(out.parent)
    except BaseException:
        if named:
            out.rename(making)
        shutil.rmtree(making, ignore_errors=True)
        raise


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def elf_entry(data):
    require(len(data) >= 52 and data[:7] == b"\x7fELF\x01\x01\x01", "expected ELF32 little-endian")
    require(struct.unpack_from("<H", data, 18)[0] == 40, "expected ARM ELF")
    return struct.unpack_from("<I", data, 24)[0]


def parse_imx(data, plugin, binary, entry):
    """Validate both IVTs and the ROM load/copy contract, including final padding.

    mkimage's .imx begins at the first IVT. NAND firmware starts 0x400 bytes
    earlier. dumpimage -l does not recover the second IVT's location from a
    plugin image, so validate the bytes and pointers directly.
    """
    require(len(plugin) >= 48, "plugin too short")
    require(len(data) >= len(plugin) + 44, "truncated IMX header")

    def ivt(offset):
        tag, jump, reserved, dcd, boot, own, csf, reserved2 = struct.unpack_from("<8I", data, offset)
        require(tag == 0x402000D1, "invalid IVT tag/version/length")
        require(reserved == dcd == csf == reserved2 == 0, "unexpected IVT fields")
        require(boot == own + 32, "boot data pointer does not follow IVT")
        start, size, flag = struct.unpack_from("<3I", data, offset + 32)
        return dict(entry=jump, self=own, start=start, size=size, plugin=flag)

    first, second = ivt(0), ivt(len(plugin))
    require(first["plugin"] == 1 and second["plugin"] == 0, "invalid plugin flags")
    require(first["start"] == PLUGIN and first["self"] == PLUGIN + ROM_OFFSET, "unexpected OCRAM load")
    require(first["entry"] == first["self"] + 44, "plugin entry is not its first instruction")
    require(first["size"] >= ROM_OFFSET + 44 + len(plugin), "plugin load truncates its code")
    require(first["start"] + first["size"] <= OCRAM_FREE_END,
            "plugin load reaches ROM page tables/stack")
    require(second["entry"] == entry, "main IVT entry differs from ELF")
    require(second["self"] == second["start"] + ROM_OFFSET + len(plugin), "main IVT self pointer inconsistent")
    returned_ivt = struct.unpack_from("<I", plugin, len(plugin) - 48)[0]
    require(returned_ivt == ROM_OFFSET + len(plugin), "plugin returns wrong second-IVT offset")
    # mkimage replaces the placeholder IVT at the end of plugin.bin.
    require(data[44:len(plugin)] == plugin[:-44], "IMX plugin code differs from plugin.bin")
    offset = entry - second["start"] - ROM_OFFSET
    require(offset >= len(plugin) + 44, "main binary overlaps headers")
    require(data[offset:offset + len(binary)] == binary, "IMX main payload differs from u-boot.bin")
    require(RAM_START <= second["start"] < entry < RAM_END, "main load outside DDR")
    require(ROM_OFFSET + len(data) <= second["size"] <= COPY_SPAN, "ROM size exceeds one firmware copy or truncates file")
    require(second["start"] + second["size"] <= RAM_END, "main ROM copy exceeds DDR")
    require(second["size"] % PAGE == 0, "ROM read size is not NAND-page aligned")
    return {"first": first, "second": second, "binary_offset": offset,
            "nand_pages": second["size"] // PAGE}


def check_ranges(regions):
    ordered = sorted(regions, key=lambda region: region[1])
    for name, start, size in ordered:
        require(size > 0 and RAM_START <= start < start + size <= RAM_END,
                f"{name} is outside DDR or empty")
    for left, right in zip(ordered, ordered[1:]):
        require(left[1] + left[2] <= right[1], f"{left[0]} overlaps {right[0]}")


# The end of a loader's image: the SHA-256 of all before it, that part's length, and this name. So whether a copy on
# a chip is good is read from the copy itself; the ROM loads these bytes with the rest and uses them for nothing.
SEAL = struct.Struct("<32sI4x8s")
SEAL_NAME = b"XZLOADER"


def sealed(data):
    """The image with its length and hash at its end, and the ROM told to read a page more when they need one. One
    that has them already is checked and given back."""
    if data.endswith(SEAL_NAME):
        unsealed(data)
        return data
    offset, second = main_ivt(data)
    data = bytearray(data)
    if ROM_OFFSET + len(data) + SEAL.size > second["size"]:
        struct.pack_into("<I", data, offset + 36, second["size"] + PAGE)
    return bytes(data) + SEAL.pack(hashlib.sha256(data).digest(), len(data), SEAL_NAME)


def unsealed(data):
    """The image before its length and hash, which are right."""
    require(len(data) > SEAL.size, "no loader image")
    digest, length, name = SEAL.unpack_from(data, len(data) - SEAL.size)
    image = data[:-SEAL.size]
    require(name == SEAL_NAME and length == len(image) and digest == hashlib.sha256(image).digest(), "the image's own length and hash are not its")
    return image


def main_ivt(data):
    """Where the image's main IVT is, and what it says."""
    for offset in range(44, len(data) - 44, 4):
        tag, jump, reserved, dcd, boot, own, csf, reserved2 = struct.unpack_from("<8I", data, offset)
        if tag != 0x402000D1 or reserved or dcd or csf or reserved2 or boot != own + 32:
            continue
        start, size, flag = struct.unpack_from("<3I", data, offset + 32)
        if flag == 0 and own == start + ROM_OFFSET + offset:
            return offset, dict(entry=jump, self=own, start=start, size=size, plugin=flag)
    raise ValueError("no main IVT in the image")


def published_image(build):
    """What a chip fixture needs of a published build (the loader store keeps the ROM image, not the
    build tree): the main IVT's load extent, read from the image itself. The scan is the single
    way: the ROM reads the extent from these bytes, and a store entry is write-once, so a record
    beside it would only be a second copy that entries published before it lack."""
    data = (Path(build) / "u-boot-dtb.imx").read_bytes()
    _, second = main_ivt(data)
    require(ROM_OFFSET + len(data) <= second["size"] <= COPY_SPAN and second["size"] % PAGE == 0, "published image's ROM extent is not one firmware copy")
    return {"second": second, "nand_pages": second["size"] // PAGE}


def verify_build(root, build):
    root, build = Path(root), Path(build)
    manifest = json.loads((build / "manifest.json").read_text())
    require(manifest["upstream"] == json.loads((root / "reference/upstream.json").read_text()),
            "upstream pin differs from build; rebuild first")
    for name, expected in manifest["artifacts"].items():
        path = build / name
        require(path.stat().st_size == expected["bytes"] and sha256(path) == expected["sha256"],
                f"changed build artifact: {name}; rebuild first")
    for name, expected in manifest["port_sources"].items():
        require(sha256(root / name) == expected, f"source newer than build: {name}; rebuild first")
    entry = elf_entry((build / "u-boot").read_bytes())
    binary = (build / "u-boot.bin").read_bytes()
    plugin = (build / "board/pioneerdj/xdj_xz/plugin.bin").read_bytes()
    image = (build / "u-boot-dtb.imx").read_bytes()
    unsealed(image)
    image = parse_imx(image, plugin, binary, entry)
    config = (build / ".config").read_text().splitlines()
    for setting in ("CONFIG_ENV_IS_NOWHERE=y", "CONFIG_BOOTDELAY=-1", "CONFIG_NAND_MXS=y",
                    "CONFIG_SUPPORT_RAW_INITRD=y",
                    "CONFIG_OF_CONTROL=y", "CONFIG_FIT=y", "CONFIG_CMD_BOOTM=y",
                    "CONFIG_BOOTM_LINUX=y", "CONFIG_SHA256=y", "CONFIG_CMD_DHCP=y",
                    "CONFIG_SYSRESET=y", "CONFIG_SYSRESET_WATCHDOG=y", "CONFIG_IMX_WATCHDOG=y",
                    "CONFIG_BOARD_LATE_INIT=y", "CONFIG_SYS_CONSOLE_IS_IN_ENV=y",
                    "CONFIG_VIDEO=y", "CONFIG_VIDEO_IPUV3=y", "CONFIG_PWM_IMX=y"):
        require(setting in config, f"required setting missing: {setting}")
    for option in ("ENV_IS_IN_NAND", "SYS_NAND_USE_FLASH_BBT", "NAND_MXS_USE_MINIMUM_ECC",
                   "CMD_SAVEENV", "BOOTCOUNT_LIMIT", "LEGACY_IMAGE_FORMAT", "WATCHDOG_AUTOSTART",
                   "CMD_ELF", "BOOTM_ELF", "BOOTM_PLAN9", "BOOTM_RTEMS", "BOOTM_VXWORKS"):
        require(f"CONFIG_{option}=y" not in config, f"unexpected setting: {option}")
    from .published import read
    return {"entry": entry, "binary_bytes": len(binary), "plugin_bytes": len(plugin),
            "image": image, "manifest": manifest, "contract": read(build)}
