"""The chip's layout: pages with their ECC, the ROM's control blocks, the firmware copies and the
kernel slots, in chip files. All offsets are data offsets; a chip file stores physical interleaved
data/ECC/spare pages. Nothing here reaches a controller.
"""
import struct

from . import codec
from .contract import PAGE, ROM_OFFSET, require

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


def longer(firmware):
    """The same loader declared one page longer, as another build's could be: its second IVT's size
    and the zero padding the ROM reads. It starts the same."""
    found = [off for off in range(0x42c, min(len(firmware) - 44, 0x4000), 4) if struct.unpack_from("<I", firmware, off)[0] == 0x402000d1
             and struct.unpack_from("<2I", firmware, off + 36) == (len(firmware), 0)]
    require(len(found) == 1 and len(firmware) + PAGE <= COPY_SIZE, "the firmware has no second IVT to lengthen")
    out = bytearray(firmware + bytes(PAGE))
    struct.pack_into("<I", out, found[0] + 36, len(out))
    return bytes(out)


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


def mark_bad(path, offset):
    """Mark the erase block at a data offset bad, as a maker does: in its first two pages' spare bytes."""
    with path.open("r+b") as stream:
        for page in (0, 1):
            stream.seek((offset // PAGE + page) * RAW_PAGE + PAGE)
            stream.write(b"\0")


def put_payload(path, start, span, data, bad_blocks=()):
    padded = data + b"\xff" * (-len(data) % PAGE)
    plan = block_plan(start, span, len(padded), bad_blocks)
    for at, offset, size in plan:
        chunk = padded[offset:offset + size]
        codec.pack(str(path), at, chunk)
        decoded, counts = codec.unpack(str(path), at, size)
        require(decoded == chunk and counts["uncorrectable-blocks"] == counts["corrected-bits"] == 0,
                "NAND fixture round trip failed")
    for at in bad_blocks:
        mark_bad(path, at)
    return [{"offset": at, "payload_offset": off, "bytes": size} for at, off, size in plan]


def damage_page(path, page, count=64):
    """Change cells of a page after its ECC was made: one bit, or `count` whole bytes."""
    with path.open("r+b") as stream:
        stream.seek(page * RAW_PAGE + 10 + 16)
        data = stream.read(count)
        stream.seek(-count, 1)
        stream.write(bytes(b ^ (1 if count == 1 else 255) for b in data))


def turn_bits(path, page):
    """One bit turned in every byte of a control block and none in its parity, but for its name and version, which
    the ROM compares as it reads them and puts nothing right in."""
    with path.open("r+b") as stream:
        stream.seek(page * RAW_PAGE + 12)
        block = bytearray(stream.read(512))
        for at in (*range(4), *range(12, 512)):
            block[at] ^= 1 << at % 8
        stream.seek(-512, 1)
        stream.write(block)


def erase_page(path, page):
    with path.open("r+b") as stream:
        stream.seek(page * RAW_PAGE)
        stream.write(b"\xff" * RAW_PAGE)


def raw(offset):
    """Where a data offset lies in a raw image, whose pages hold their spare bytes too."""
    return offset // PAGE * RAW_PAGE


def boot_partition(path, template, firmwares, redirect=False):
    """Lay the boot partition into a chip file: the captured control area (`template`) with its FCBs
    made to name these firmwares, and firmware 1 and 2 (as `firmware_payload` gives them) in the two
    copies. `redirect`: every FCB starts firmware 1 at copy 2, as while copy 1 is rewritten."""
    source = template.read_bytes()
    require(len(source) == raw(BOOT_SIZE), "boot template must be the complete 3 MiB physical-page capture")
    # The bad-block tables are decoded: one that lists a bad block is not accepted unseen.
    for p in DBBT_PAGES:
        data, counts = codec.unpack(str(template), p * PAGE, PAGE)
        require(counts["uncorrectable-blocks"] == 0 and data[4:8] == b"DBBT" and
                struct.unpack_from("<I", data, 16)[0] == 0, "unsupported DBBT template")
    control = bytearray(source[:raw(COPY_STARTS[0])])
    for p in FCB_PAGES:
        at = p * RAW_PAGE
        control[at:at + RAW_PAGE] = update_fcb(control[at:at + RAW_PAGE], *(len(data) // PAGE for data in firmwares), redirect)
    with path.open("r+b") as stream:
        stream.write(control + b"\xff" * (2 * raw(COPY_SIZE)))
    for start, firmware in zip(COPY_STARTS, firmwares):
        put_payload(path, start, COPY_SIZE, firmware)
