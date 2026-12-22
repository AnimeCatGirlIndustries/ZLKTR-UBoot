"""Disposable NAND fixtures for captured-ROM boot tests; never a flash installer.

Reuse the captured ROM control area and the archived deck project's BCH codec, replacing the firmware
counts and two firmware copies in a host file. All offsets are data offsets;
the file stores physical interleaved data/ECC/OOB pages. No controller access.
"""
import hashlib
import struct
import zlib
from pathlib import Path

from .contract import PAGE, ROM_OFFSET, require, sha256

# The ROM's and this loader port's NAND facts; contract.json publishes them.
RAW_PAGE = 2112                # 2048 data + 64 OOB
OOB = RAW_PAGE - PAGE
ERASE = 0x20000                # 64 pages
BCH = dict(chunks=4, data=512, ecc=13, metadata=10)   # BCH8 per 512 bytes
BOOT_SIZE = 0x300000           # the boot partition: control area and both copies
COPY_STARTS = (0x100000, 0x200000)
COPY_SIZE = 0x100000
FCB_PAGES = (0, 64, 128, 192)
DBBT_PAGES = (256, 320, 384, 448)


def physical(driver):
    """Reverse mainline GPMI's raw data/OOB separation and bad-marker swap."""
    require(len(driver) % RAW_PAGE == 0, "raw input is not complete pages")
    out = bytearray(len(driver))
    for off in range(0, len(driver), RAW_PAGE):
        page = driver[off:off + RAW_PAGE]
        p = bytearray(RAW_PAGE)
        p[:10] = page[PAGE:PAGE + 10]
        for i in range(4):
            at = 10 + i * 525
            p[at:at + 512] = page[i * 512:(i + 1) * 512]
            p[at + 512:at + 525] = page[PAGE + 10 + i * 13:PAGE + 23 + i * 13]
        p[-2:] = page[-2:]
        p[0], p[PAGE] = p[PAGE], p[0]
        out[off:off + RAW_PAGE] = p
    return bytes(out)


def parity_13_8(byte):
    """FCB's per-byte Hamming parity, as upstream cmd_nandbcb.c specifies."""
    rows = ((6, 5, 3, 2), (7, 5, 4, 2, 1), (7, 6, 5, 1, 0),
            (7, 4, 3, 0), (6, 4, 3, 2, 1, 0))
    return sum((sum((byte >> bit) & 1 for bit in row) % 2) << i
               for i, row in enumerate(rows))

SLOTS = {"a": (0x500000, 0xa00000), "b": (0xf00000, 0xa00000)}
RAW_BLOCK = ERASE // PAGE * RAW_PAGE
# Pages of each erase block that carry the factory bad-block marker: Linux and U-Boot
# read the marker byte (physical byte PAGE of the page); not 0xFF means a bad block.
MARKER_PAGES = (0, 1)


# NAND format writing lives here (xs keeps only the readers it checks with):
# the mainline GPMI raw view, FCB page counts and ROM firmware admission.

def driver_view(physical_pages):
    """Physical interleaved pages as mainline GPMI raw I/O carries them: data then OOB, marker swapped."""
    require(len(physical_pages) % RAW_PAGE == 0, "physical input is not complete pages")
    out = bytearray()
    for off in range(0, len(physical_pages), RAW_PAGE):
        p = bytearray(physical_pages[off:off + RAW_PAGE])
        p[0], p[PAGE] = p[PAGE], p[0]
        data, parity = bytearray(), bytearray()
        for i in range(4):
            at = 10 + i * 525
            data.extend(p[at:at + 512])
            parity.extend(p[at + 512:at + 525])
        out.extend(data + p[:10] + parity + p[-2:])
    result = bytes(out)
    require(physical(result) == physical_pages, "raw layout round trip failed")
    return result


COPY_PAGES = tuple(start // PAGE for start in COPY_STARTS)  # 512, 1024
# Fixed FCB words (byte offsets into the FCB) the ROM and this port rely on. Word 104
# (firmware-1 start page) is COPY_PAGES[0], or COPY_PAGES[1] while copy 1 is rewritten;
# words 112/116 are the two firmware page counts.
FCB_FIELDS = {8: 0x01000000, 20: PAGE, 24: RAW_PAGE, 28: 64,
              44: 4, 48: 512, 52: 512, 56: 4, 60: 10, 64: 3,
              108: COPY_PAGES[1], 120: 256, 124: 1999, 128: 0, 132: PAGE}
FCB_START_WORD, FCB_COUNT_WORDS = 104, (112, 116)


def fcb_fields(page):
    """Validate an FCB control page as the captured ROM reads it; return
    (firmware-1 start page, firmware-1 pages, firmware-2 pages). Firmware 1 starts
    at copy 1 (page 512) normally, or at copy 2 (page 1024) while copy 1 is being
    rewritten: the redirect state, in which both entries name copy 2."""
    require(len(page) == RAW_PAGE, "FCB input is not one physical NAND page")
    fcb = page[12:524]
    require(fcb[4:8] == b"FCB ", "missing FCB: mainline raw dumps must be converted to physical order")
    def word(offset):
        return struct.unpack_from("<I", fcb, offset)[0]
    require(word(0) == (~sum(fcb[4:]) & 0xffffffff), "FCB checksum mismatch")
    require(page[524:1036] == bytes(map(parity_13_8, fcb)), "FCB Hamming mismatch")
    for offset, expected in FCB_FIELDS.items():
        require(word(offset) == expected, f"unsupported FCB field at {offset:#x}")
    require(word(104) in COPY_PAGES, "firmware 1 starts at neither copy")
    require(word(104) == COPY_PAGES[0] or word(112) == word(116), "a redirected FCB must name copy 2 twice")
    return word(104), word(112), word(116)


def check_fcb(page):
    """(firmware-1 pages, firmware-2 pages) of a normal FCB: firmware 1 at copy 1."""
    start, primary, secondary = fcb_fields(page)
    require(start == COPY_PAGES[0], "FCB is redirected to copy 2")
    return primary, secondary


def update_fcb(page, firmware_pages, secondary_pages=None, redirect=False):
    """An FCB control page with new firmware page counts, checksum and Hamming parity regenerated.
    redirect points firmware 1 at copy 2 (start page 1024, copy 2's count)."""
    fcb_fields(page)
    counts = (firmware_pages, firmware_pages if secondary_pages is None else secondary_pages)
    require(all(0 < count * PAGE <= COPY_SIZE for count in counts), "firmware exceeds copy span")
    require(not redirect or counts[0] == counts[1], "a redirected FCB names copy 2 twice")
    page = bytearray(page)
    fcb = bytearray(page[12:524])
    struct.pack_into("<I", fcb, 104, COPY_PAGES[1] if redirect else COPY_PAGES[0])
    struct.pack_into("<2I", fcb, 112, *counts)
    struct.pack_into("<I", fcb, 0, ~sum(fcb[4:]) & 0xffffffff)
    page[12:524] = fcb
    page[524:1036] = bytes(map(parity_13_8, fcb))
    require(fcb_fields(page) == ((COPY_PAGES[1] if redirect else COPY_PAGES[0]),) + counts, "FCB regeneration failed")
    return bytes(page)


def firmware_pages(raw):
    """ROM page count of BCH-encoded firmware (physical pages): plugin IVT, second IVT, declared extent."""
    require(0 < len(raw) <= COPY_SIZE // PAGE * RAW_PAGE and len(raw) % RAW_PAGE == 0, "firmware exceeds a copy or has a partial page")
    for page in range(len(raw) // RAW_PAGE):
        if page % (ERASE // PAGE) in MARKER_PAGES:
            require(raw[page * RAW_PAGE + PAGE] == 0xff, f"firmware page {page} has a bad-block marker: its block would be taken as bad")
    view = driver_view(raw)
    data = b"".join(view[off:off + PAGE] for off in range(0, len(view), RAW_PAGE))
    require(len(data) >= 0x42c, "firmware has no complete plugin IVT")
    require(data[:0x400] == b"\xff" * 0x400, "firmware lacks NAND prefix")
    require(struct.unpack_from("<I", data, 0x400)[0] == 0x402000d1 and struct.unpack_from("<I", data, 0x428)[0] == 1, "firmware lacks plugin IVT")
    second = []
    for off in range(0x42c, min(len(data) - 44, 0x4000), 4):
        tag, entry, _, dcd, boot, own, csf, _ = struct.unpack_from("<8I", data, off)
        if tag != 0x402000d1:
            continue
        start, size, plugin = struct.unpack_from("<3I", data, off + 32)
        if plugin == 0 and own == start + off and boot == own + 32 and entry == 0x17800000 and not dcd and not csf:
            second.append(size)
    require(second == [len(data)], "firmware second IVT/declared extent differs from raw pages")
    return len(data) // PAGE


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
    """Change cells after ECC encoding, like the archived deck project's stock ROM fault fixture."""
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
    redirect = case == "fcb-redirect"
    for p in FCB_PAGES:
        at = p * RAW_PAGE
        original_counts.append(check_fcb(metadata[at:at + RAW_PAGE]))
        primary_pages = original_counts[-1][0] if mixed else info["image"]["nand_pages"]
        metadata[at:at + RAW_PAGE] = update_fcb(metadata[at:at + RAW_PAGE], primary_pages, info["image"]["nand_pages"], redirect)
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
    if case in ("loader-body-fault", "fcb-redirect"):
        # fcb-redirect: the same broken copy 1 body, but every FCB starts firmware 1 at
        # copy 2, so the ROM must never read copy 1 (the loader-A rewrite's safe state).
        damage_page(path, COPY_STARTS[0] // PAGE + 50)
    if case == "fcb-fallback":
        erase_page(path, FCB_PAGES[0])
    if case == "fcb-missing":
        for p in FCB_PAGES:
            erase_page(path, p)
    return dict(boot_template_sha256=sha256(boot_raw), original_fcb_page_counts=original_counts,
                firmware_pages=info["image"]["nand_pages"], firmware_sha256=hashlib.sha256(firmware).hexdigest(),
                primary_loader="captured stock bytes" if mixed else "modern", secondary_loader="modern",
                fcb_firmware1_start_page=COPY_PAGES[1] if redirect else COPY_PAGES[0],
                fcb_page_counts=[primary_pages, info["image"]["nand_pages"]],
                firmware_copy_offsets=list(COPY_STARTS), selected_slot=selected, slot_offset=start,
                slot_bytes=span, fit_bytes=len(fit), fit_original_sha256=sha256(package[0]),
                stored_fit_crc32=zlib.crc32(damaged), bad_block_offsets=bad,
                block_plan=plan, host_preloaded_payloads=False, installer_qualified=False)


CHIP_PAGES = 2048 * 64  # the emulated chip: 2048 blocks of 64 pages, each 2048 data + 64 spare bytes
ENV_SECTOR = 0x20000


def make_image(build, out, pairs):
    """A whole erased emulator NAND image (xz-emu's raw page layout) with only an environment
    sector programmed, error-corrected, at the start of the `env` partition. The partition is
    read from the compiled board tree, which is the kernel project's table imported whole and
    checked against the captured hardware by `xzboot check`; if that tree has no single `env`
    partition of whole 0x20000-byte sectors, nothing is written. Values are the caller's: this
    holds nothing of a unit's."""
    from . import codec
    from .tree import compiled_leaves, compiled_partitions
    _, _, leaves = compiled_leaves(build)
    env = [p for p in compiled_partitions(leaves) if p["name"] == "env"]
    require(len(env) == 1, "the compiled board tree has no single env partition")
    offset, size = env[0]["offset"], env[0]["bytes"]
    require(offset % ERASE == 0 and size % ENV_SECTOR == 0 and size >= ENV_SECTOR, "env partition is not whole 0x20000-byte sectors")
    text = b""
    for pair in pairs:
        name, sep, value = pair.partition("=")
        require(sep and name and "=" not in name and all(32 < ord(c) < 127 for c in name) and
                all(31 < ord(c) < 127 for c in value), f"not a printable name=value pair: {pair!r}")
        text += pair.encode() + b"\0"
    body = (text + b"\0").ljust(ENV_SECTOR - 4, b"\0")
    require(len(body) == ENV_SECTOR - 4, "environment exceeds one 0x20000-byte sector")
    sector = struct.pack("<I", zlib.crc32(body)) + body
    out = Path(out)
    require(not out.exists(), f"{out} exists")
    codec.build()
    blank = b"\xff" * (64 * RAW_PAGE)
    with out.open("wb") as stream:
        for _ in range(CHIP_PAGES // 64):
            stream.write(blank)
    codec.pack(str(out), offset, sector)
    data, counts = codec.unpack(str(out), offset, ENV_SECTOR)
    require(data == sector and counts["uncorrectable-blocks"] == counts["corrected-bits"] == 0, "environment round trip failed")
    return dict(image=str(out), bytes=out.stat().st_size, env_offset=offset, env_bytes=size,
                env_sector_crc32=f"{zlib.crc32(body):08x}", variables=[p.split("=", 1)[0] for p in pairs])
