"""Declared-bytes packages for one loader copy in the boot partition (mtd0): modern
U-Boot into copy 1 (loader A, 0x100000) or copy 2 (loader B, 0x200000), or one
copy put back from a capture. xs's writer checks and writes; nothing here touches
a controller.

One package changes at most one firmware copy plus the FCB page counts, so the
ROM always has one complete copy to start. Steps run in an order that keeps it so:

- copy 2 (the fallback while copy 1 is good): its blocks, then FCB copies 3, 2,
  1, 0. This matches the qualified B installer.
- copy 1 (the ROM's first choice): first redirect FCB copies 3, 2, 1, 0 so that
  firmware 1 starts at copy 2 (start page 1024, copy 2's count). Then copy 1's
  changed blocks, then the final FCB copies 3, 2, 1, 0 (start page 512, the new
  count). Every valid FCB always names a complete copy, and a torn FCB fails its
  checksum so the ROM takes the next one. A header-first order cannot do this:
  the writer programs a block's pages in order, so copy 1's IVT page lands before
  the rest of its block, and a cut between them leaves a valid header over an
  incomplete body, which sends the ROM to its USB downloader (loader-a-faults).
  Copy 2 must be complete before the package starts; the producer requires its
  declared extent to read back cleanly.

Files: boot-before.raw, boot-after.raw, env-before.raw, and for copy 1
boot-redirect.raw (the partition in its redirected state), all in mainline GPMI
raw layout; copy-ecc.bin (the changed copy's 1 MiB as a read through ECC must
return it) and manifest.json. A step's "source" names the file its block comes from.
"""
import json
import tempfile
from pathlib import Path

from .contract import PAGE
from .nand import BOOT_SIZE, COPY_SIZE, COPY_STARTS, ERASE, FCB_PAGES, RAW_PAGE, physical
from .published import ENV, binding

from .contract import ROOT, require, sha256, verify_build, whole_directory
from .nand import RAW_BLOCK, check_fcb, driver_view, firmware_pages, firmware_payload, update_fcb

RAW_BOOT = BOOT_SIZE // PAGE * RAW_PAGE
from .slot import NOTHING_TO_RESTORE, digest

FILES = {"before": "boot-before.raw", "after": "boot-after.raw", "env": "env-before.raw", "ecc": "copy-ecc.bin",
         "redirect": "boot-redirect.raw"}


def copy_range(copy):
    start = COPY_STARTS[copy - 1]
    return start // PAGE * RAW_PAGE, COPY_SIZE // PAGE * RAW_PAGE


def fcb_counts(physical_boot):
    counts = [check_fcb(physical_boot[p * RAW_PAGE:(p + 1) * RAW_PAGE]) for p in FCB_PAGES]
    require(len(set(counts)) == 1, "snapshot FCB copies disagree")
    return counts[0]


def with_copy(before_physical, copy, copy_physical, pages):
    """The boot partition with one copy replaced and the FCBs' count for that copy set to `pages`."""
    after = bytearray(before_physical)
    primary, secondary = fcb_counts(before_physical)
    counts = (pages, secondary) if copy == 1 else (primary, pages)
    for p in FCB_PAGES:
        off = p * RAW_PAGE
        after[off:off + RAW_PAGE] = update_fcb(before_physical[off:off + RAW_PAGE], *counts)
    at, size = copy_range(copy)
    require(len(copy_physical) <= size, "firmware exceeds its copy")
    after[at:at + size] = copy_physical.ljust(size, b"\xff")
    return bytes(after)


def redirected(before_physical):
    """The boot partition with every FCB naming copy 2 for firmware 1 and 2 (copy 1 untouched)."""
    out = bytearray(before_physical)
    secondary = fcb_counts(before_physical)[1]
    for p in FCB_PAGES:
        off = p * RAW_PAGE
        out[off:off + RAW_PAGE] = update_fcb(before_physical[off:off + RAW_PAGE], secondary, secondary, redirect=True)
    return bytes(out)


def decode(codec, physical_boot, copy, length):
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "boot.img"
        image.write_bytes(physical_boot)
        return codec.unpack(str(image), COPY_STARTS[copy - 1], length)


def steps(before, after, copy, redirect=None):
    """The write order (see the module note). Offsets are within mtd0."""
    def block(data, offset):
        at = offset // PAGE * RAW_PAGE
        return data[at:at + RAW_BLOCK]

    files = dict(after=after, redirect=redirect)

    def step(offset, kind, source, old):
        return dict(offset=offset, bytes=ERASE, kind=kind, source=source,
                    before_sha256=digest(old), after_sha256=digest(block(files[source], offset)))

    start = COPY_STARTS[copy - 1]
    body = [o for o in range(start, start + COPY_SIZE, ERASE) if block(before, o) != block(after, o)]
    fcbs = [p * PAGE for p in reversed(FCB_PAGES)]
    changed = set(body) | {o for o in fcbs if block(before, o) != block(after, o)}
    for offset in range(0, BOOT_SIZE, ERASE):
        require(offset in changed or block(before, offset) == block(after, offset), f"package changes boot bytes at {offset:#x} outside its copy and FCBs")
    if not changed:
        return []
    if copy == 2:
        return ([step(o, "firmware", "after", block(before, o)) for o in body] +
                [step(o, "fcb", "after", block(before, o)) for o in fcbs if block(before, o) != block(after, o)])
    require(redirect is not None, "a copy-1 package needs its redirected state")
    for offset in range(0, BOOT_SIZE, ERASE):
        require(offset in fcbs or block(redirect, offset) == block(before, offset), "redirect changes more than the FCBs")
    # Every FCB is redirected and then made final, even one whose final bytes equal its old ones:
    # while copy 1 is in flux no valid FCB may name it.
    return ([step(o, "fcb-redirect", "redirect", block(before, o)) for o in fcbs] +
            [step(o, "firmware", "after", block(before, o)) for o in body] +
            [step(o, "fcb", "after", block(redirect, o)) for o in fcbs])


def load_snapshot(snapshot):
    snapshot = Path(snapshot)
    record = json.loads((snapshot / "capture.json").read_text())
    require(record["layout"] == "mainline GPMI raw data then OOB per page" and record["repeated_reads_equal"], "invalid NAND capture")
    boot, env = (snapshot / "boot.raw").read_bytes(), (snapshot / "env.raw").read_bytes()
    require(len(boot) == RAW_BOOT and digest(boot) == record["boot_sha256"], "boot capture length or hash differs")
    require(len(env) == ENV["size"] // PAGE * RAW_PAGE and digest(env) == record["env_sha256"], "environment capture length or hash differs")
    return boot, env, record


def require_other_copy(codec, before_physical, copy):
    """The copy that is not being written must read back cleanly over its declared extent:
    while copy 1 is headerless, the ROM starts copy 2."""
    other = 2 if copy == 1 else 1
    primary, secondary = fcb_counts(before_physical)
    pages = secondary if other == 2 else primary
    data, counts = decode(codec, before_physical, other, pages * PAGE)
    require(counts["uncorrectable-blocks"] == 0, f"copy {other} has uncorrectable pages in its declared extent")
    return dict(copy=other, pages=pages, corrected_bits=counts["corrected-bits"], banner=b"U-Boot 2026" in data)


# The recovery image's spec per target, set from the run file (cli): the writers run from it.
RECOVERY = {}


def tools(target):
    """The writer and named-restart tools a loader package binds: their sha256 by command from the
    manifest of the recovery root that target's recovery spec boots (they run from it)."""
    import tomllib
    spec = tomllib.loads(Path(RECOVERY[target]).read_text())
    initrd = Path(spec["inputs"]["initrd"]["path"])
    manifest = json.loads((initrd.parent / "manifest.json").read_text())
    require(manifest.get("kind") == "recovery" and manifest["sha256"] == spec["inputs"]["initrd"]["sha256"] == sha256(initrd),
            f"recovery root for {target} differs from its manifest")
    by_command = {tool["command"]: tool for tool in manifest["tools"]}
    return {name: by_command[command]["sha256"] for name, command in (("writer", "mtd-block-write"), ("reboot", "recovery-reboot"))}


def write(out, build, operation, copy, target, before, after, env, ecc, record, extra):
    out = Path(out)
    require(not out.exists(), "boot package directory already exists")
    redirect = driver_view(redirected(physical(before))) if copy == 1 else None
    plan = steps(before, after, copy, redirect)
    require(plan or operation != "restore", NOTHING_TO_RESTORE)
    blobs = dict(before=before, after=after, env=env, ecc=ecc)
    if copy == 1 and plan:
        blobs["redirect"] = redirect
    manifest = dict(schema=3, kind="nand-boot", operation=operation, copy=copy, target=target, platform="pioneerdj,xdj-xz",
                    partition=dict(name="boot", mtd=0, nand_offset=0, size=BOOT_SIZE, erasesize=ERASE,
                                   writesize=PAGE, oobsize=RAW_PAGE - PAGE, bad_blocks=0),
                    snapshot={k: record[k] for k in ("boot_sha256", "env_sha256", "kernel_a_sha256", "kernel_b_sha256") if k in record},
                    files={name: dict(file=FILES[name], bytes=len(data), sha256=digest(data)) for name, data in blobs.items()},
                    ecc=dict(offset=COPY_STARTS[copy - 1], bytes=len(ecc), file=FILES["ecc"]),
                    steps=plan,
                    producer_sha256={p.name: sha256(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
                    contract=binding(Path(build)), **extra)
    with whole_directory(out) as making:
        for name, data in blobs.items():
            (making / FILES[name]).write_bytes(data)
        (making / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def install(framework, build, copy, snapshot, out, target):
    """Modern U-Boot (this build) into one copy."""
    require(copy in (1, 2), "copy is 1 (loader A) or 2 (loader B)")
    info = verify_build(ROOT, build)
    codec = framework["nandpack"]
    firmware = firmware_payload(build, info)
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "firmware.raw"
        image.write_bytes(b"\xff" * (len(firmware) // PAGE * RAW_PAGE))
        codec.pack(str(image), 0, firmware)
        encoded = image.read_bytes()
    pages = firmware_pages(encoded)
    require(pages == info["image"]["nand_pages"], "firmware page count differs from the build's ROM extent")
    before, env, record = load_snapshot(snapshot)
    original = physical(before)
    other = require_other_copy(codec, original, copy)
    after_physical = with_copy(original, copy, encoded, pages)
    ecc, counts = decode(codec, after_physical, copy, COPY_SIZE)
    require(ecc == firmware.ljust(COPY_SIZE, b"\xff") and counts["uncorrectable-blocks"] == counts["corrected-bits"] == 0,
            "copy BCH round trip failed")
    return write(out, build, "install", copy, target, before, driver_view(after_physical), env, ecc, record,
                 dict(firmware=dict(pages=pages, sha256=digest(firmware), build_manifest_sha256=sha256(build / "manifest.json")),
                      firmware_pages=pages, tools_sha256=tools(target), other_copy=other))


def restore(framework, build, copy, capture, snapshot, out, target):
    """One copy, and its FCB count, back to a captured boot partition's. Other blocks stay as the snapshot has them."""
    require(copy in (1, 2), "copy is 1 (loader A) or 2 (loader B)")
    codec = framework["nandpack"]
    stock = Path(capture).read_bytes()
    require(len(stock) == RAW_BOOT, "capture is not the whole boot partition")
    before, env, record = load_snapshot(snapshot)
    original, source = physical(before), physical(stock)
    at, size = copy_range(copy)
    pages = fcb_counts(source)[copy - 1]
    other = require_other_copy(codec, original, copy)
    after_physical = with_copy(original, copy, source[at:at + size], pages)
    ecc, counts = decode(codec, after_physical, copy, COPY_SIZE)
    require(counts["uncorrectable-blocks"] == 0 and ecc[:pages * PAGE] == decode(codec, source, copy, pages * PAGE)[0],
            "restored copy does not read back as the capture's")
    return write(out, build, "restore", copy, target, before, driver_view(after_physical), env, ecc, record,
                 dict(capture=dict(path=str(Path(capture).resolve()), sha256=digest(stock), pages=pages,
                                   corrected_bits=counts["corrected-bits"]),
                      firmware_pages=pages, tools_sha256=tools(target), other_copy=other))
