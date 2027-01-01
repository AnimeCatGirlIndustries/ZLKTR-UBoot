"""The chip that rollout and loader-install-lost start from: what the unit holds, by the run file.

The present loader (`[rollout] present`) in both copies, the images `installed-release` and
`installed-recovery` in kernel_a and kernel_b, and the installed system volume
(`[rollout] installed_system_volume`) in a laid-out UBI partition.
"""
import json
import subprocess

from . import kept
from .contract import PAGE, ROOT, build_store, published_image, require, sha256
from .emulator import emulator_build, free_port, guest
from .fit import XS, ensure
from .installation import flashroot, to_recovery
from .nand import SLOTS, put_payload
from .release import chip
from .tree import partition

# The chip's kind in the build store's kept chips (xzboot/kept.py), and the number raised by
# hand when this module, release.chip or the NAND codec changes the bytes they lay down.
KIND, SCHEME = "start-chip", 1


def start_inputs(args, slots):
    """What the start chip is made of, each by SHA-256: the kept chip's key. Data only; the
    programs that write it (the recovery image, the services' flash-root writer, the emulator)
    are checked by the full suite making it again."""
    return dict(scheme=SCHEME, laid_out_chip=args.run.record["release_chip"], boot_template=args.run.record["boot_template"],
                present_loader_manifest=sha256(args.run.present_build / "manifest.json"),
                system_volume=args.run.installed_system_volume.name,
                kernel_a_fit=sha256(slots["a"][0]), kernel_b_fit=sha256(slots["b"][0]))


def start_chip(args, directory, nand):
    """The chip a case starts from written to `nand`; its record returned. `directory`: where its
    making keeps its logs. A selection of cases takes it from the build store when one is kept for the same
    inputs, and makes and keeps it on a miss. A full suite always makes it, and fails if the
    kept one differs: the tools then write other bytes than when it was kept, and the key must
    move (SCHEME)."""
    for name, value in (("[rollout] present", args.run.present_build), ("[rollout] installed_system_volume", args.run.installed_system_volume)):
        require(value is not None, f"the run file names no {name}")
    # Packaged with the build under test's tools, as the rollout packages what the present loader boots:
    # a published build keeps its ROM image and tools, not the files packaging reads.
    slots = {"a": ensure(args.run.image("installed-release"), args.build), "b": ensure(args.run.image("installed-recovery"), args.build)}
    inputs = start_inputs(args, slots)
    try:
        record, made = kept.obtain(build_store(), KIND, inputs, nand, fresh=not args.only,
                                   make=lambda into: make_start_chip(args, directory, slots, into) | dict(written_by=written_by()))
        require(sha256(nand) == record["chip_sha256"], "the start chip is not the one its record names")
    except kept.Differs as exc:
        raise ValueError(f"{exc}: the programs that write the start chip changed its bytes, or its making is not repeatable. "
                         "Raise SCHEME so a new entry is kept, and run the targeted checks again") from exc
    return record | dict(kept=kept.key(KIND, inputs), made=made)


def written_by():
    """What wrote a kept chip, for its manifest: this tree's commit and whether it was modified,
    the emulator build's commit and the services checkout's."""
    def commit(directory):
        done = subprocess.run(["git", "-C", str(directory), "rev-parse", "HEAD"], capture_output=True, text=True)
        return done.stdout.strip() or None
    modified = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                                   capture_output=True, text=True).stdout.strip())
    return dict(loader_commit=commit(ROOT), loader_modified=modified, emulator_commit=emulator_build()["commit"],
                services_commit=commit(XS.parents[2]))


def make_start_chip(args, directory, slots, nand):
    """The start chip made by a machine: the present loader in both copies, the installed system
    volume written from recovery by the services' flash-root writer, the installed images in
    the kernel slots. Returns its record."""
    present = args.run.present_build
    recovery = ensure(args.run.image("recovery"), args.build)
    chip(args, {"image": published_image(present)}, recovery[0], nand, build=present)
    tftp = nand.parent / "start-tftp"
    (tftp / "xdj").mkdir(parents=True)
    port = free_port()
    store = directory / "start-xs-store"
    store.mkdir(parents=True, exist_ok=True)               # made here: xs is to refuse a store that does not exist
    volume = args.run.installed_system_volume
    ubi = partition("ubi", args.build)
    first, last = ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1
    with guest(args, nand, directory / "start-boot", tftp, port) as (console, qmp, void):
        qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value="clear;" + ";".join(
            f"fail {op} {a}-{b} times=always" for a, b in ((0, first - 1), (last + 1, 131071)) for op in ("program", "erase")))
        to_recovery(args, console, port, tftp, recovery)
        review = flashroot(port, "plan", volume, directory / "start-plan-flashroot.json", store)
        require(review.get("operation") == "update", f"the release chip is not laid out for an update: {review.get('operation')}")
        done = flashroot(port, "update", volume, directory / "start-update-flashroot.json", store, timeout=3000)
        require(done.get("passed") and done.get("image_sha256") == volume.name, "the installed system volume was not put into the chip")
        require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the update wrote outside the ubi partition")
        qmp.cmd("stop")
    for name, fit in slots.items():
        put_payload(nand, *SLOTS[name], fit[0].read_bytes())
    return dict(present=json.loads((present / "manifest.json").read_text())["build_id"], system_volume=volume.name,
                kernel_a_fit_sha256=sha256(slots["a"][0]), kernel_b_fit_sha256=sha256(slots["b"][0]),
                kernel_a_image=slots["a"][1]["image_id"], chip_sha256=sha256(nand))
