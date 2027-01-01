"""Chip images kept in the machine's build store by their inputs' hashes.

A chip a case starts from is made by a machine (a recovery boot and a system-volume write) and
is the same bytes whenever its inputs are: measured for the start chip (start_chip.py) on
2026-12-25 and -26, four makings on two emulator builds, one SHA-256. So it is made once and
kept, as the kernel's builds are (`kernel/<key>/`): `chip/<key>/` holds `image.gz` and
`manifest.json`, and the key is the SHA-256 of the kind and the inputs as sorted JSON, the
kernel store's scheme. The inputs are data only (each a SHA-256 of bytes that end up in the
chip, and a scheme number raised by hand when the layout code changes what it writes); the
programs that write it are not in the key, so that a change to them still finds the chip. A
full suite therefore makes the chip again and compares (`obtain` with `fresh`), and fails if
they differ: the kept bytes are checked against the tools at every run that goes before a
flash. The rule, shared with the kernel's store: data in the key; a tool either in the key or
left out with a named remake-and-compare.

An entry is sound when its manifest names this kind and these inputs, carries a record, and
its image, unpacked, has the SHA-256 the manifest names. A sound entry is never replaced under its key. Only a
failed check makes an entry unsound: an error reading it (a full disk, an I/O error) is
raised, never taken for a miss. Entries are written beside their place and renamed in whole,
and the look at the entry and the rename are one step under the directory's lock.
"""
import fcntl
import gzip
import hashlib
import json
import os
import shutil
import tempfile
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

DIRECTORY = "chip"
# Leftovers of a keep that was killed (`.making-*`, `.unsound-*`) are removed when this old.
LEFTOVER_SECONDS = 24 * 3600
BLOCK = 1 << 20


class Differs(ValueError):
    """A sound entry for the same inputs holds other bytes."""


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def key(kind, inputs):
    """The entry's name: the SHA-256 of the kind and the inputs, as sorted JSON."""
    return hashlib.sha256(json.dumps({"kind": kind, "inputs": inputs}, sort_keys=True).encode()).hexdigest()


def unpack(entry, kind, inputs, into=None):
    """Check the entry at `entry`, writing its image to `into` if given. Returns (state, image
    SHA-256, record): state is "none" (nothing there), "sound", or "unsound" (its manifest is
    not for this kind and these inputs, or its image is not the bytes the manifest names).
    Any other error reading it is raised."""
    try:
        manifest = json.loads((entry / "manifest.json").read_text())
    except FileNotFoundError:
        return ("unsound" if entry.exists() else "none"), None, None
    except ValueError:
        return "unsound", None, None
    if not isinstance(manifest, dict) or manifest.get("kind") != kind or manifest.get("inputs") != inputs or not isinstance(manifest.get("record"), dict):
        return "unsound", None, None
    digest = hashlib.sha256()
    target = Path(into).open("wb") if into is not None else None
    try:
        with gzip.open(entry / "image.gz", "rb") as source:
            for block in iter(lambda: source.read(BLOCK), b""):
                digest.update(block)
                if target:
                    target.write(block)
    except (FileNotFoundError, gzip.BadGzipFile, EOFError, zlib.error):
        return "unsound", None, None
    finally:
        if target:
            target.close()
    if digest.hexdigest() != manifest.get("image_sha256"):
        return "unsound", None, None
    return "sound", digest.hexdigest(), manifest["record"]


def fetch(store, kind, inputs, into):
    """The kept image for these inputs written to `into`, and the record kept with it; None on a
    miss, which is also an unsound entry. Nothing is left at `into` on a miss or an error."""
    into = Path(into)
    partial = into.with_name(into.name + ".partial")
    try:
        state, _, record = unpack(Path(store) / DIRECTORY / key(kind, inputs), kind, inputs, partial)
        if state != "sound":
            return None
        partial.replace(into)
        return record
    finally:
        partial.unlink(missing_ok=True)


def held(store, kind, inputs):
    """(the SHA-256 of the sound entry for these inputs, its record), or (None, None)."""
    state, digest, record = unpack(Path(store) / DIRECTORY / key(kind, inputs), kind, inputs)
    return (digest, record) if state == "sound" else (None, None)


@contextmanager
def locked(parent):
    with (parent / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def keep(store, kind, inputs, image, record):
    """Keep `image` for these inputs, with `record`. A sound entry is never replaced: the same
    bytes are left as they are, other bytes raise Differs (the key must move, by the inputs'
    scheme number). Only an entry that fails its own check is replaced. The entry is packed
    beside its place first; the look at what stands there and the rename are one step under
    the directory's lock, so two runs keeping at once end with one entry and the second is
    held to the same rule."""
    parent = Path(store) / DIRECTORY
    parent.mkdir(parents=True, exist_ok=True)
    entry = parent / key(kind, inputs)
    mine = sha256(image)
    making = Path(tempfile.mkdtemp(prefix=".making-", dir=parent))
    try:
        with Path(image).open("rb") as source, gzip.open(making / "image.gz", "wb", compresslevel=1) as target:
            shutil.copyfileobj(source, target, BLOCK)
        (making / "manifest.json").write_text(json.dumps(
            dict(kind=kind, inputs=inputs, image_sha256=mine, image_bytes=Path(image).stat().st_size, record=record),
            indent=2, sort_keys=True) + "\n")
        making.chmod(0o755)
        with locked(parent):
            state, theirs, _ = unpack(entry, kind, inputs)
            if state == "sound":
                if theirs != mine:
                    raise Differs(f"{entry} holds {theirs}, not {mine}")
                return entry
            if state == "unsound":
                aside = Path(tempfile.mkdtemp(prefix=".unsound-", dir=parent))
                os.rename(entry, aside / "entry")
                shutil.rmtree(aside, ignore_errors=True)
            os.rename(making, entry)
            sweep(parent)
    finally:
        shutil.rmtree(making, ignore_errors=True)
    return entry


def sweep(parent):
    """Remove what a killed keep left beside the entries, once it is old."""
    try:
        for left in parent.iterdir():
            if left.name.startswith((".making-", ".unsound-")) and time.time() - left.stat().st_mtime > LEFTOVER_SECONDS:
                shutil.rmtree(left, ignore_errors=True)
    except OSError:
        pass  # tidying only: a name another keep removed meanwhile is no failure of this one


def obtain(store, kind, inputs, into, make, fresh):
    """The chip for these inputs at `into`: (its record, whether it was made now).

    Not `fresh` (a selection of cases): the kept chip when a sound entry stands, else made by
    `make(into)`, which returns its record with `chip_sha256`, and kept. `fresh` (a full
    suite): always made, and compared with the sound entry if one stands; other bytes raise
    Differs with what the kept entry's record says wrote it."""
    if not fresh:
        record = fetch(store, kind, inputs, into)
        if record is not None:
            return record, False
    record = make(into)
    theirs, before = held(store, kind, inputs)
    if theirs is not None and theirs != record["chip_sha256"]:
        raise Differs(f"the chip made now ({record['chip_sha256']}) is not the kept one ({theirs}, key {key(kind, inputs)}, "
                      f"written by {(before or {}).get('written_by')})")
    if theirs is None:
        keep(store, kind, inputs, into, record)
    return record, True
