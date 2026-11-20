"""Disposable NAND fixtures for captured-ROM boot tests; never a flash installer.

Reuse the captured ROM control area and xzii's BCH codec, replacing the firmware
counts and two firmware copies in a host file. All offsets are data offsets;
the file stores physical interleaved data/ECC/OOB pages. No controller access.
"""
import hashlib
import struct
import zlib
from pathlib import Path

from .contract import PAGE, ROM_OFFSET, require, sha256

from xzii_services.image.nand import (
    RAW_PAGE, ERASE, COPY_STARTS, COPY_SIZE, FCB_PAGES,
    parity_13_8, check_fcb, update_fcb,
)

SLOTS = {"a": (0x500000, 0xa00000), "b": (0xf00000, 0xa00000)}


def firmware_payload(build, info):
    data = b"\xff" * ROM_OFFSET + (build / "u-boot-dtb.imx").read_bytes()
    size = info["image"]["second"]["size"]
    require(len(data) <= size <= COPY_SIZE and size % PAGE == 0, "invalid ROM firmware size")
    # The ROM reads the declared extent, including padding. An entirely erased
    # trailing page has no programmed BCH parity and makes the captured ROM's
    # media-copy API report failure even when executable bytes were all loaded.
    # Program zero padding so every requested page has an ordinary BCH encoding.
    return data.ljust(size, b"\0")


def block_plan(start, span, size, bad_blocks=()):
    """Map a payload into good blocks without ever crossing its partition."""
    require(start % ERASE == 0 and span % ERASE == 0 and 0 < size <= span,
            "unaligned or oversized partition payload")
    bad = set(bad_blocks)
    require(all(start <= b < start + span and b % ERASE == 0 for b in bad),
            "bad block is outside the selected partition")
    plan, used = [], 0
    for at in range(start, start + span, ERASE):
        if at in bad:
            continue
        count = min(ERASE, size - used)
        if count:
            plan.append((at, used, count))
            used += count
        if used == size:
            return plan
    raise ValueError("not enough good blocks inside the partition")


def put_payload(codec, path, start, span, data, bad_blocks=()):
    padded = data + b"\xff" * (-len(data) % PAGE)
    plan = block_plan(start, span, len(padded), bad_blocks)
    for at, offset, size in plan:
        chunk = padded[offset:offset + size]
        codec.pack(str(path), at, chunk)
        decoded, counts = codec.unpack(str(path), at, size)
        require(decoded == chunk and counts["uncorrectable-blocks"] == counts["corrected-bits"] == 0,
                "NAND fixture round trip failed")
    for at in bad_blocks:
        with path.open("r+b") as stream:
            for page in (0, 1):
                stream.seek((at // PAGE + page) * RAW_PAGE + PAGE)
                stream.write(b"\0")
    return [{"offset": at, "payload_offset": off, "bytes": size} for at, off, size in plan]


def damage_page(path, page, count=64):
    """Change cells after ECC encoding, like xzii's stock ROM fault fixture."""
    with path.open("r+b") as stream:
        stream.seek(page * RAW_PAGE + 10 + 16)
        data = stream.read(count)
        stream.seek(-count, 1)
        stream.write(bytes(b ^ (1 if count == 1 else 255) for b in data))


def erase_page(path, page):
    with path.open("r+b") as stream:
        stream.seek(page * RAW_PAGE)
        stream.write(b"\xff" * RAW_PAGE)


def make_fixture(framework, path, boot_raw, build, info, package, case):
    codec = framework["nandpack"]
    source = boot_raw.read_bytes()
    require(len(source) == 3 * 1024 * 1024 // PAGE * RAW_PAGE,
            "boot template must be the complete 3 MiB physical-page capture")
    metadata = bytearray(source[:COPY_STARTS[0] // PAGE * RAW_PAGE])
    mixed = case in ("secondary-cycle", "hub-no-link")
    original_counts = []
    for p in FCB_PAGES:
        at = p * RAW_PAGE
        original_counts.append(check_fcb(metadata[at:at + RAW_PAGE]))
        primary_pages = original_counts[-1][0] if mixed else info["image"]["nand_pages"]
        metadata[at:at + RAW_PAGE] = update_fcb(metadata[at:at + RAW_PAGE], primary_pages, info["image"]["nand_pages"])
    # Validate DBBT headers through the same decoder; no hidden nonempty bad-block
    # list is accepted by this fixture. Preserve the captured control area only.
    for p in (256, 320, 384, 448):
        data, counts = codec.unpack(str(boot_raw), p * PAGE, PAGE)
        require(counts["uncorrectable-blocks"] == 0 and data[4:8] == b"DBBT" and
                struct.unpack_from("<I", data, 16)[0] == 0, "unsupported DBBT template")
    with path.open("wb") as stream:
        stream.write(metadata)
        blank = b"\xff" * (512 * RAW_PAGE)
        for _ in range(255):
            stream.write(blank)
    firmware = firmware_payload(build, info)
    for start in COPY_STARTS:
        if mixed and start == COPY_STARTS[0]:
            first, end = start // PAGE * RAW_PAGE, (start + COPY_SIZE) // PAGE * RAW_PAGE
            with path.open("r+b") as stream:
                stream.seek(first); stream.write(source[first:end])
            with path.open("rb") as stream:
                stream.seek(first)
                require(stream.read(end - first) == source[first:end], "stock primary raw bytes changed")
        else:
            put_payload(codec, path, start, COPY_SIZE, firmware)
    selected = "b" if case == "slot-b" else "a"
    fit = package[0].read_bytes()
    corrupt = case in ("slot-hash-invalid", "slot-fallback")
    if corrupt:
        component = package[1]["image"]["components"]["kernel"]
        index = component["offset"] + component["bytes"] // 2
        damaged = bytearray(fit); damaged[index] ^= 1
    else:
        damaged = fit
    start, span = SLOTS[selected]
    bad = [start + 3 * ERASE] if case == "slot-bad-block" else []
    # Network cases contain no kernel in NAND; successful boot must use TFTP.
    plan = [] if case.startswith(("tftp-", "utility-")) or mixed or case == "recovery-tftp" else put_payload(codec, path, start, span, damaged, bad)
    if case == "environment" or mixed:
        # Stock U-Boot writes defaults when no valid environment exists. Give
        # the mixed-image fixture a valid synthetic manual-console environment.
        values = (b"bootdelay=-1\0bootcmd=echo STOCK_PRIMARY\0baudrate=115200\0ethaddr=02:00:00:00:00:01\0\0" if mixed else
                  b"bootdelay=0\0bootcmd=echo PERSISTENT_ENV_USED\0\0")
        env = values.ljust(0x20000 - 4, b"\0")
        put_payload(codec, path, 0x400000, 0x100000, struct.pack("<I", zlib.crc32(env)) + env)
    if case == "slot-fallback":
        put_payload(codec, path, *SLOTS["b"], fit)
    if case in ("slot-ecc-correctable", "slot-ecc-uncorrectable"):
        damage_page(path, start // PAGE + 100, 1 if case == "slot-ecc-correctable" else 64)
    if case in ("loader-header-fallback", "loader-headers-missing"):
        damage_page(path, COPY_STARTS[0] // PAGE)
    if case == "loader-headers-missing":
        damage_page(path, COPY_STARTS[1] // PAGE)
    if case == "loader-body-fault":
        damage_page(path, COPY_STARTS[0] // PAGE + 50)
    if case == "fcb-fallback":
        erase_page(path, FCB_PAGES[0])
    if case == "fcb-missing":
        for p in FCB_PAGES:
            erase_page(path, p)
    return dict(boot_template_sha256=sha256(boot_raw), original_fcb_page_counts=original_counts,
                firmware_pages=info["image"]["nand_pages"], firmware_sha256=hashlib.sha256(firmware).hexdigest(),
                primary_loader="captured stock bytes" if mixed else "modern", secondary_loader="modern",
                fcb_page_counts=[primary_pages, info["image"]["nand_pages"]],
                firmware_copy_offsets=list(COPY_STARTS), selected_slot=selected, slot_offset=start,
                slot_bytes=span, fit_bytes=len(fit), fit_original_sha256=sha256(package[0]),
                stored_fit_crc32=zlib.crc32(damaged), bad_block_offsets=bad,
                block_plan=plan, host_preloaded_payloads=False, installer_qualified=False)
