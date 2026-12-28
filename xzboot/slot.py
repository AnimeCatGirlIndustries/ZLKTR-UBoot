"""Declared-bytes packages for a kernel slot (kernel_a mtd3, kernel_b mtd4): install a FIT, or restore a capture.

xzboot owns the NAND format: BCH parity, page layout and the ECC view. xs owns the
writer: it checks the package against itself and the live slot, then writes the
actions with its bounded raw block writer. Nothing here touches a controller.

Files: kernel_<slot>-before.raw and kernel_<slot>-after.raw (whole slot, mainline
GPMI raw layout: data then OOB per page, as `busybox nanddump -n -o` returns),
slot-ecc.bin (what a read through ECC must return for the whole slot afterwards),
manifest.json.
"""
import json
import shutil
import struct
import tempfile
from pathlib import Path

from .contract import PAGE
from .nand import ERASE, RAW_PAGE, physical

from .contract import require, sha256, whole_directory
from .published import binding
from .nand import MARKER_PAGES, RAW_BLOCK, SLOTS, driver_view

SIZE = SLOTS["b"][1]
assert SLOTS["a"][1] == SIZE
RAW_SLOT = SIZE // PAGE * RAW_PAGE
MTD = {"a": 3, "b": 4}


def files(slot):
    return {"before": f"kernel_{slot}-before.raw", "after": f"kernel_{slot}-after.raw", "ecc": "slot-ecc.bin"}


# Such a package reads as installed before the write it was meant to undo, and is refused after it.
NOTHING_TO_RESTORE = ("the snapshot already holds what this restore puts back: name the install package it undoes "
                      "with --after, or there is nothing to restore")
# One erase block of reserve at least: the reader skips bad blocks only inside the slot.
FIT_LIMIT = SIZE - ERASE


def digest(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


def after_state(capture, directory, name, after):
    """A capture directory as it will read once a forward package is written: the same capture
    with one partition's raw image replaced by the package's declared result."""
    with whole_directory(directory) as making:
        for path in Path(capture).iterdir():
            shutil.copyfile(path, making / path.name)
        data = after.read_bytes()
        (making / f"{name}.raw").write_bytes(data)
        record = json.loads((making / "capture.json").read_text())
        record[f"{name}_sha256"] = digest(data)
        (making / "capture.json").write_text(json.dumps(record, indent=2) + "\n")
    return directory


def forward_state(capture, forward, name, directory):
    """The capture as the forward package `forward` will leave it, for a restore package made
    before that write. The forward package must have been made from this same capture."""
    record = json.loads((capture / "capture.json").read_text())
    manifest = json.loads((forward / "manifest.json").read_text())
    require(manifest.get("operation") == "install", f"{forward} is not an install package")
    require(manifest.get("snapshot") == {k: record[k] for k in manifest["snapshot"]},
            f"{forward} was made from another capture than {capture}")
    after = forward / manifest["files"]["after"]["file"]
    require(after.is_file() and sha256(after) == manifest["files"]["after"]["sha256"], f"{forward}: its after-state is missing or changed")
    require(not directory.exists(), f"{directory} already exists")
    return after_state(capture, directory, name, after)


def markers_clear(physical_pages):
    """No programmed page may carry a bad-block marker in a block's marker pages."""
    for page in range(len(physical_pages) // RAW_PAGE):
        if page % (ERASE // PAGE) in MARKER_PAGES:
            require(physical_pages[page * RAW_PAGE + PAGE] == 0xff, f"slot page {page} would carry a bad-block marker")


def actions(before, after, start):
    """Every erase block whose raw bytes change, lowest offset first. Offsets are within the slot's MTD."""
    result = []
    for offset in range(0, SIZE, ERASE):
        at = offset // PAGE * RAW_PAGE
        old, new = before[at:at + RAW_BLOCK], after[at:at + RAW_BLOCK]
        if old != new:
            result.append(dict(offset=offset, nand_offset=start + offset, bytes=ERASE,
                               before_sha256=digest(old), after_sha256=digest(new)))
    return result


def decode(codec, after):
    """The slot's ECC view through the machine's BCH code; requires no correction beyond `allowed` bits."""
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "slot.img"
        image.write_bytes(physical(after))
        return codec.unpack(str(image), 0, SIZE)


def encode_fit(codec, fit):
    """The whole slot, physical layout: the FIT BCH-encoded from the slot's start, every later page erased."""
    padded = fit + b"\xff" * (-len(fit) % PAGE)
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "slot.img"
        image.write_bytes(b"\xff" * RAW_SLOT)
        codec.pack(str(image), 0, padded)
        return image.read_bytes()


def load_before(snapshot, slot):
    snapshot = Path(snapshot)
    record = json.loads((snapshot / "capture.json").read_text())
    require(record["layout"] == "mainline GPMI raw data then OOB per page" and record["repeated_reads_equal"], "invalid NAND capture")
    before = (snapshot / f"kernel_{slot}.raw").read_bytes()
    require(len(before) == RAW_SLOT and digest(before) == record[f"kernel_{slot}_sha256"], f"kernel_{slot} capture length or hash differs")
    return before, record


def write(out, build, slot, kind, target, before, after, ecc, record, extra):
    out = Path(out)
    require(not out.exists(), "slot package directory already exists")
    require(len(before) == len(after) == RAW_SLOT and len(ecc) == SIZE, "slot package lengths differ")
    blobs, names, start = dict(before=before, after=after, ecc=ecc), files(slot), SLOTS[slot][0]
    changes = actions(before, after, start)
    require(changes or kind != "restore", NOTHING_TO_RESTORE)
    manifest = dict(schema=3, kind="nand-slot", operation=kind, target=target, platform="pioneerdj,xdj-xz",
                    partition=dict(name=f"kernel_{slot}", mtd=MTD[slot], nand_offset=start, size=SIZE, erasesize=ERASE,
                                   writesize=PAGE, oobsize=RAW_PAGE - PAGE, bad_blocks=0),
                    snapshot={k: record[k] for k in ("boot_sha256", "env_sha256", "kernel_a_sha256", "kernel_b_sha256") if k in record},
                    files={name: dict(file=names[name], bytes=len(data), sha256=digest(data)) for name, data in blobs.items()},
                    actions=changes, producer_sha256={p.name: sha256(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
                    contract=binding(Path(build)), **extra)
    with whole_directory(out) as making:
        for name, data in blobs.items():
            (making / names[name]).write_bytes(data)
        (making / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def install(framework, build, slot, fit_package, snapshot, out):
    """A kernel slot holding exactly one FIT, then erased pages to the end of the slot."""
    fit_package = Path(fit_package)
    fit_manifest = json.loads((fit_package / "manifest.json").read_text())
    fit = (fit_package / fit_manifest["image"]["file"]).read_bytes()
    require(digest(fit) == fit_manifest["image"]["sha256"] and len(fit) == fit_manifest["image"]["bytes"], "FIT differs from its manifest")
    require(fit[:4] == b"\xd0\x0d\xfe\xed" and struct.unpack_from(">I", fit, 4)[0] == len(fit), "not a whole FIT")
    require(len(fit) <= FIT_LIMIT, f"FIT of {len(fit)} bytes leaves no erase-block reserve in kernel_{slot}")
    before, record = load_before(snapshot, slot)
    codec = framework["nandpack"]
    encoded = encode_fit(codec, fit)
    markers_clear(encoded)
    after = driver_view(encoded)
    ecc, counts = decode(codec, after)
    expected = fit.ljust(SIZE, b"\xff")
    require(ecc == expected and counts["uncorrectable-blocks"] == counts["corrected-bits"] == 0, "slot BCH round trip failed")
    used = -(-len(fit) // ERASE)
    return write(out, build, slot, "install", fit_manifest["target"], before, after, ecc, record,
                 dict(fit=dict(sha256=digest(fit), bytes=len(fit), image_id=fit_manifest.get("image_id"),
                               profile=fit_manifest.get("profile"), package_manifest_sha256=sha256(fit_package / "manifest.json")),
                      erase_blocks=dict(fit=used, slot=SIZE // ERASE, reserve=SIZE // ERASE - used)))


def restore(framework, build, slot, capture, snapshot, out, target):
    """A kernel slot back to a captured copy, raw bytes exactly, including its correctable cells.
    The capture must read cleanly and hold what a slot holds: the stock uImage (CRCs checked)
    or a whole FIT."""
    import zlib
    capture = Path(capture)
    after = capture.read_bytes()
    require(len(after) == RAW_SLOT, "capture is not a whole kernel slot")
    before, record = load_before(snapshot, slot)
    ecc, counts = decode(framework["nandpack"], after)
    require(counts["uncorrectable-blocks"] == 0, "slot capture has uncorrectable pages")
    header = ecc[:64]
    held = dict(capture=str(capture.resolve()), capture_sha256=digest(after), corrected_bits=counts["corrected-bits"])
    if header[:4] == b"\x27\x05\x19\x56":
        length = struct.unpack_from(">I", header, 12)[0]
        plain = header[:4] + b"\0\0\0\0" + header[8:]
        require(zlib.crc32(plain) == struct.unpack_from(">I", header, 4)[0] and
                zlib.crc32(ecc[64:64 + length]) == struct.unpack_from(">I", header, 24)[0], "stock uImage CRCs fail")
        held.update(uimage_bytes=length, uimage_name=header[32:64].rstrip(b"\0").decode(errors="replace"))
    else:
        require(header[:4] == b"\xd0\x0d\xfe\xed", "slot capture holds neither a stock uImage nor a FIT")
        length = struct.unpack_from(">I", header, 4)[0]
        require(0x1000 <= length <= FIT_LIMIT, "captured FIT's declared size does not fit the slot")
        held.update(fit_bytes=length, fit_sha256=digest(ecc[:length]))
    return write(out, build, slot, "restore", target, before, after, ecc, record, dict(stock=held))
