"""Chip images kept in the machine's build store by their inputs' hashes.

A chip a case starts from is made by a machine (a recovery boot and a system-volume write) and
is the same bytes whenever its inputs are: measured for the release-write start chip on
2026-12-25 and -26, four makings on two emulator builds, one SHA-256. So it is made once and
kept, as the kernel's builds are (`kernel/<key>/`): `chip/<key>/` holds `image.gz` and
`manifest.json`, and the key is the SHA-256 of the kind and the inputs as sorted JSON, the
kernel store's scheme. The inputs are data only (each a SHA-256 of bytes that end up in the
chip, and a scheme number raised by hand when the layout code changes what it writes); the
programs that write it are not in the key, so that a change to them still finds the chip. A
full suite therefore makes the chip again and compares (release_write.start_chip), and fails
if they differ: the kept bytes are checked against the tools at every run that goes before a
flash. The rule, shared with the kernel's store: data in the key; a tool either in the key or
left out with a named remake-and-compare. A sound entry is never replaced under its key.
"""
import gzip
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

DIRECTORY = "chip"


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def key(kind, inputs):
    """The entry's name: the SHA-256 of the kind and the inputs, as sorted JSON."""
    return hashlib.sha256(json.dumps({"kind": kind, "inputs": inputs}, sort_keys=True).encode()).hexdigest()


def fetch(store, kind, inputs, into):
    """The kept image for these inputs written to `into`, and the record kept with it; None on a
    miss, which is also an entry whose bytes are not the ones its manifest names."""
    entry = Path(store) / DIRECTORY / key(kind, inputs)
    try:
        manifest = json.loads((entry / "manifest.json").read_text())
        if manifest.get("kind") != kind or manifest.get("inputs") != inputs:
            return None
        into = Path(into)
        partial = into.with_name(into.name + ".partial")
        with gzip.open(entry / "image.gz", "rb") as source, partial.open("wb") as target:
            shutil.copyfileobj(source, target, 1 << 20)
        if sha256(partial) != manifest.get("image_sha256"):
            partial.unlink()
            return None
        partial.replace(into)
        return manifest["record"]
    except (OSError, ValueError, KeyError, EOFError):
        return None


def kept_sha256(store, kind, inputs):
    """The SHA-256 a sound entry for these inputs holds (its bytes checked against its
    manifest), and its record; (None, None) when there is no sound entry."""
    parent = Path(store) / DIRECTORY
    if not parent.is_dir():
        return None, None
    with tempfile.TemporaryDirectory(prefix=".reading-", dir=parent) as scratch:
        image = Path(scratch) / "image"
        record = fetch(store, kind, inputs, image)
        return (sha256(image), record) if record is not None else (None, None)


class Differs(ValueError):
    """A sound entry for the same inputs holds other bytes."""


def keep(store, kind, inputs, image, record):
    """Keep `image` for these inputs, with `record`: written beside the entry and moved into
    place whole, so a reader finds an entry or none, never a part of one. A sound entry is
    never replaced: the same bytes are left as they are, other bytes raise Differs (the key
    must move, by the inputs' scheme number). Only an entry that fails its own manifest is
    replaced."""
    parent = Path(store) / DIRECTORY
    parent.mkdir(parents=True, exist_ok=True)
    entry = parent / key(kind, inputs)
    held, _ = kept_sha256(store, kind, inputs)
    if held is not None:
        if held != sha256(image):
            raise Differs(f"{entry} holds {held[:12]}, not {sha256(image)[:12]}")
        return entry
    making = Path(tempfile.mkdtemp(prefix=".making-", dir=parent))
    try:
        with Path(image).open("rb") as source, gzip.open(making / "image.gz", "wb", compresslevel=1) as target:
            shutil.copyfileobj(source, target, 1 << 20)
        (making / "manifest.json").write_text(json.dumps(
            dict(kind=kind, inputs=inputs, image_sha256=sha256(image), image_bytes=Path(image).stat().st_size, record=record),
            indent=2, sort_keys=True) + "\n")
        making.chmod(0o755)
        if entry.exists():                                  # one that failed its own manifest
            old = Path(tempfile.mkdtemp(prefix=".unsound-", dir=parent))
            os.rename(entry, old / "entry")
            shutil.rmtree(old, ignore_errors=True)
        try:
            os.rename(making, entry)
        except OSError:
            pass  # another run kept the same inputs first: its entry stands
    finally:
        shutil.rmtree(making, ignore_errors=True)
    return entry
