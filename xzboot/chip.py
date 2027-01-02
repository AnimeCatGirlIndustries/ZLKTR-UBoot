"""The chip a case starts from: always this loader port's, never the factory's.

Every chip is the run file's laid-out chip (`release_chip`: a UBI partition with its volumes)
with the loaders a case names in the two copies, a made identity record in the environment, and
the kernel slots erased but for what the case puts there. The record also carries a boot command:
a loader that ran the saved environment would say so, and every case would fail on it.

`start_chip` adds a system volume, written by a machine, and is kept in the build store.
"""
import json
import shutil
import struct
import subprocess
import zlib

from . import kept, services
from .boot import SAVED_RAN, to_recovery
from .contract import PAGE, ROOT, build_store, published_image, require, sha256
from .emulator import allow, emulator_build, except_pages, free_port, guest, refused
from .fit import ensure
from .nand import SLOTS, boot_partition, firmware_payload, longer, put_payload, raw
from .published import ENV
from .tree import partition

IDENTITY = f"bootdelay=0\0bootcmd=echo {SAVED_RAN}\0ethaddr=02:00:00:00:00:01\0serial_num=EMULATOR0001\0\0".encode()
# The kept chips' kind in the build store (xzboot/kept.py), and the number raised by hand when
# this module or the NAND codec changes the bytes they lay down.
KIND, SCHEME = "start-chip", 2
# The kept chips this process has made again and compared: once for each is the check.
REMADE = set()


def erase(nand, offset, size):
    with nand.open("r+b") as stream:
        stream.seek(raw(offset))
        stream.write(b"\xff" * raw(size))


def chip(args, nand, copy1, copy2, slots=None, bad=None, redirect=False, two_lengths=False):
    """Write a chip to `nand`: the builds `copy1` and `copy2` in the loader copies, `slots`
    ({"a" or "b": bytes}) in the kernel slots, `bad` the offsets of blocks marked bad there. `two_lengths`: copy 2 is a page longer,
    so the FCBs name two lengths and a write of either copy changes them, as between builds of two sizes."""
    shutil.copyfile(args.run.captures["release_chip"], nand)
    nand.chmod(0o644)
    firmwares = [firmware_payload(build, {"image": published_image(build)}) for build in (copy1, copy2)]
    if two_lengths:
        firmwares[1] = longer(firmwares[1])
    boot_partition(nand, args.run.captures["boot_template"], firmwares, redirect)
    erase(nand, ENV["offset"], ENV["size"])
    env = IDENTITY.ljust(0x20000 - 4, b"\0")
    put_payload(nand, ENV["offset"], ENV["size"], struct.pack("<I", zlib.crc32(env)) + env)
    for slot, (start, size) in SLOTS.items():
        erase(nand, start, size)
        if slot in (slots or {}):
            put_payload(nand, start, size, slots[slot], [b for b in bad or () if start <= b < start + size])


def ubi_only(build):
    """The write guard for a running release: only the ubi partition, where the supervisor mounts
    config and data read-write."""
    ubi = partition("ubi", build)
    return except_pages([(ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1)])


def start_chip(args, directory, nand, build, volume, slots=None):
    """A chip with `build` in both copies and the system volume `volume` in its UBI partition, put
    there by the services' flash-root writer from recovery, as on the unit; `slots` are FITs for the
    kernel slots, laid down after that. Its record is returned. `directory`: where its making keeps its logs.

    A selection of cases takes it from the build store when one is kept for the same inputs, and
    makes and keeps it on a miss. A full suite makes it once, and fails if the kept one differs:
    the tools then write other bytes than when it was kept, and the key must move (SCHEME)."""
    # Each by its bytes' SHA-256. Data only: the programs that write the chip (the recovery image,
    # the flash-root writer, the emulator) are checked by the full suite making it again.
    inputs = dict(scheme=SCHEME, laid_out_chip=args.run.record["release_chip"], boot_template=args.run.record["boot_template"],
                  loader=sha256(build / "u-boot-dtb.imx"), system_volume=volume.name)

    key = kept.key(KIND, inputs)

    def make(into):
        record = made_chip(args, directory, into, build, volume)
        return record | dict(written_by=written_by())
    try:
        record, made = kept.obtain(build_store(), KIND, inputs, nand, fresh=not args.only and key not in REMADE, make=make)
    except kept.Differs as exc:
        raise ValueError(f"{exc}: the programs that write the start chip changed its bytes, or its making is not repeatable. "
                         "Raise SCHEME so a new entry is kept, and run the targeted checks again") from exc
    require(sha256(nand) == record["chip_sha256"], "the start chip is not the one its record names")
    REMADE.add(key)
    for slot, fit in (slots or {}).items():
        put_payload(nand, *SLOTS[slot], fit.read_bytes())
    return record | dict(kept=key, made=made)


def made_chip(args, directory, nand, build, volume):
    directory.mkdir(parents=True, exist_ok=True)
    recovery = ensure(args.run.image("recovery"), args.build)
    chip(args, nand, build, build)
    tftp = nand.parent / "start-tftp"
    tftp.mkdir()
    port = free_port()
    with guest(args, nand, directory / "boot", tftp, port) as (console, qmp, _):
        allow(qmp, ubi_only(args.build))
        to_recovery(args, console, port, tftp, recovery)
        put_volume(port, volume, directory)
        require(refused(qmp) == 0, "the update wrote outside the ubi partition")
        qmp.cmd("stop")
    return dict(loader=json.loads((build / "manifest.json").read_text())["build_id"], system_volume=volume.name, chip_sha256=sha256(nand))


def put_volume(port, volume, directory):
    """The system volume put into the running recovery's UBI partition as an update, which keeps
    config and data; an install would lay the partition out anew. Returns the writer's result."""
    review = services.run(port, "flashroot", "plan", volume, directory / "plan-flashroot.json")
    require(review.get("operation") == "update", f"the UBI partition is not laid out for an update: {review.get('operation')}")
    done = services.run(port, "flashroot", "update", volume, directory / "update-flashroot.json", timeout=services.VOLUME_SECONDS)
    require(done.get("passed") and done.get("image_sha256") == volume.name, "the system volume was not put into the chip")
    require(done.get("kept"), "the flash-root update does not say that config and data were kept")
    return done


def written_by():
    """What wrote a kept chip, for its manifest: this tree's commit and whether it was modified,
    the emulator build's commit and the services checkout's."""
    def git(directory, *words):
        return subprocess.run(["git", "-C", str(directory), *words], capture_output=True, text=True).stdout.strip()
    return dict(loader_commit=git(ROOT, "rev-parse", "HEAD"), loader_modified=bool(git(ROOT, "status", "--porcelain", "--untracked-files=no")),
                emulator_commit=emulator_build()["commit"], services_commit=git(services.PROJECT, "rev-parse", "HEAD"))
