"""Every flash state an interrupted loader-copy write can leave, checked on the host.

A write plan is a list of erase blocks in order. The writer erases a block, then programs
its non-blank pages in page order. A power cut can therefore leave: every earlier step done
and this block erased, half erased, or programmed up to any page, with that page whole or
torn. This module builds each of those boot partitions and decides, by the boot ROM's rules,
what the ROM would start. The rules are the ones the diagnostic suite proves against the
captured ROM (fcb-fallback, fcb-redirect, loader-header-fallback, loader-body-fault):

  1. The ROM uses the first FCB that validates, in page order.
  2. It reads firmware 1 where that FCB says (copy 1, or copy 2 when redirected).
  3. If firmware 1's first page has no readable image header, it starts firmware 2 (copy 2).
  4. If the header is readable but the body is not, it does NOT fall back: it enters its
     USB downloader. That state must never occur.

Every state must start a complete, known loader. Each distinct kind of state is then booted
once in the emulator from ROM reset, so the model itself is checked against the real ROM.
"""
import hashlib
import shutil
import struct
import tempfile
from pathlib import Path

from . import codec
from .contract import PAGE, ROOT, require
from .nand import COPY_PAGES, FCB_PAGES, RAW_BLOCK, RAW_PAGE, fcb_fields

IVT = 0x402000d1
ERASED = b"\xff" * RAW_PAGE


def interrupted(before, blocks, kinds):
    """Yield (label, boot partition) for every state the write can be cut in, physical layout: `blocks`
    are the write's (raw offset, new bytes) in order, `kinds` what each is."""
    state = bytearray(before)
    yield "before", bytes(state)
    for index, ((at, new), kind) in enumerate(zip(blocks, kinds, strict=True)):
        name = f"{index:02d}-{kind}-{at // RAW_PAGE * PAGE:06x}"
        half = bytearray(state)
        half[at:at + RAW_BLOCK // 2] = b"\xff" * (RAW_BLOCK // 2)
        yield f"{name}:erase-torn", bytes(half)
        state[at:at + RAW_BLOCK] = b"\xff" * RAW_BLOCK
        yield f"{name}:erased", bytes(state)
        for page in range(64):
            data = new[page * RAW_PAGE:(page + 1) * RAW_PAGE]
            if data == ERASED:
                continue
            torn = bytearray(state)
            torn[at + page * RAW_PAGE:at + page * RAW_PAGE + RAW_PAGE // 2] = data[:RAW_PAGE // 2]
            yield f"{name}:page{page:02d}-torn", bytes(torn)
            state[at + page * RAW_PAGE:at + (page + 1) * RAW_PAGE] = data
            yield f"{name}:page{page:02d}", bytes(state)
    yield "after", bytes(state)


class Model:
    """The ROM's choice for a boot partition, with decoding cached by content."""

    def __init__(self, known):
        self.known, self.cache = known, {}
        self.scratch = Path(tempfile.mkdtemp(prefix="states.", dir=ROOT / ".tmp")) / "copy.img"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.scratch.parent)

    def firmware(self, image, start_page, pages):
        """(header readable, body sha256 or None) of the firmware at a page, over `pages` pages."""
        raw = image[start_page * RAW_PAGE:(start_page + pages) * RAW_PAGE]
        key = hashlib.sha256(raw).digest()
        if key not in self.cache:
            self.scratch.write_bytes(raw)
            first, counts = codec.unpack(str(self.scratch), 0, PAGE)
            header = counts["uncorrectable-blocks"] == 0 and len(first) >= 0x404 and struct.unpack_from("<I", first, 0x400)[0] == IVT
            body = None
            if header:
                data, counts = codec.unpack(str(self.scratch), 0, pages * PAGE)
                if counts["uncorrectable-blocks"] == 0:
                    body = hashlib.sha256(data).hexdigest()
            self.cache[key] = (header, body)
        return self.cache[key]

    def classify(self, image):
        """What the ROM starts: dict(fcb, redirected, starts, kind). kind is the state's class;
        starts is the name of the known loader it runs, or None when the ROM would not start one."""
        fcb = None
        for index, page in enumerate(FCB_PAGES):
            try:
                fcb = (index, *fcb_fields(image[page * RAW_PAGE:(page + 1) * RAW_PAGE]))
                break
            except ValueError:
                continue
        if fcb is None:
            return dict(fcb=None, redirected=None, starts=None, kind="no valid FCB")
        index, start, first_pages, second_pages = fcb
        redirected = start == COPY_PAGES[1]
        header, body = self.firmware(image, start, first_pages)
        where = "copy 2 (redirected)" if redirected else "copy 1"
        if header:
            starts = self.known.get(body)
            kind = f"firmware 1 = {where}" if starts else f"firmware 1 = {where}: header readable, body damaged"
            return dict(fcb=index, redirected=redirected, starts=starts, kind=kind)
        header, body = self.firmware(image, COPY_PAGES[1], second_pages)
        starts = self.known.get(body) if header else None
        kind = (f"firmware 1 = {where} has no header; falls back to copy 2" if starts else
                f"firmware 1 = {where} has no header; copy 2 unusable")
        return dict(fcb=index, redirected=redirected, starts=starts, kind=kind)


def check(before, blocks, kinds, known):
    """Classify every interrupted state. Returns (classes, failures, how many): classes are
    dict(kind, count, starts, example label, example image); failures are the states that start nothing."""
    classes, failures, total = {}, [], 0
    with Model(known) as model:
        for label, image in interrupted(before, blocks, kinds):
            total += 1
            verdict = model.classify(image)
            key = (verdict["kind"], verdict["starts"], verdict["fcb"])
            entry = classes.setdefault(key, dict(kind=verdict["kind"], starts=verdict["starts"], first_valid_fcb=verdict["fcb"],
                                                 count=0, example=label, image=image))
            entry["count"] += 1
            if verdict["starts"] is None:
                failures.append(dict(state=label, **verdict))
    require(total > len(blocks), "no interrupted states were generated")
    return list(classes.values()), failures, total
