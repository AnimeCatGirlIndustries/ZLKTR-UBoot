"""The rollout, as one path: from a unit running the present loader to a release booting from flash.

One machine, started at ROM reset, with the write guard allowing only what each package declares:

  1. The chip holds what the unit holds, by the run file: the loaders in the two copies, the
     installed release and recovery in the kernel slots, the installed system volume
     (chip.py). Power-on fetches recovery by TFTP.
  2. From recovery, the services writer puts the next loader (the run file's build, the one under
     test) into copy 1 (FCBs on copy 2 meanwhile). Copy 2 keeps the loader it has: on the unit it
     is written only once copy 1 has started it cold. A restart enters copy 1 as primary, and it
     fetches recovery.
  3. A restart with nothing served: the next loader starts the installed release from kernel_a.
  4. The slot writer puts recovery into kernel_b. A restart into copy 2 with nothing served starts
     it from there, through the loader copy 2 keeps. From that recovery, the services flash-root tool
     puts the run file's system volume into the UBI partition: the system volume alone, saved
     first, config and data unchanged.
  5. The release is served by TFTP once: it mounts the new system volume and stays up, before it is
     in any slot. Then recovery again, and the slot writer puts the release into kernel_a.
  6. The server offers nothing. A restart reads kernel_a and the release kernel mounts its root from
     flash and runs the supervisor, without one write to NAND before it. A power-on does the same.
  7. The way back. Before each write above, its restore package was made from the capture taken
     then, against the state the forward package declares. Now, from recovery fetched through the
     next loader, they run in reverse: kernel_a, the UBI partition (from the flash-root tool's
     save), kernel_b, loader copy 1. Every byte outside the UBI partition must be what it was at
     the start. Inside it, UBI writes through wear levelling, so the cells differ though the
     volumes do not: the tool checks the volumes read back, and the case bounds how many blocks
     changed. The chip must then boot as it did.

`rollout-loader` is that path for an update of the loader alone: steps 1 to 3, a restart into copy 2 with
nothing served, which starts the installed recovery from kernel_b through the loader that copy 2 keeps, a power-on
into the installed release, and the way back of copy 1.

With a private run file that names `unit_chip` (a whole-chip snapshot of the unit, laid out), the
start is the unit's own flash, used whole.
"""
import json
import re
import shutil

from . import services
from .boot import build_line, ran, restart, to_recovery, verified
from .chip import put_volume, start_chip, ubi_only
from .contract import PAGE, published_image, require, sha256
from .emulator import Case, allow, answered, free_port, guest, refused
from .fit import ensure
from .nand import MARKER_PAGES, RAW_BLOCK, RAW_PAGE, boot_partition, firmware_payload, raw
from .release import HOLD, INIT, MOUNTED, released
from .tree import partition
from .unattended import slot_order, slot_said, whole
from .writes import prepare

# The release's last mount, after which it writes only inside the UBI partition.
DATA_MOUNTED = b'volume 2, name "data"'
# The hold of the release fetched by TFTP: past both watchdogs once (release.HOLD is twice over).
NETWORK_HOLD = 100


def attach_restored(machine, qmp, build, begin, directory):
    """The restored UBI partition attached in recovery, every NAND write refused: the counts the
    start chip implies, no UBI warning and no write."""
    _, table = answered(machine, "cat /proc/mtd")
    number = next(int(line.split(":")[0][3:]) for line in table.splitlines() if line.rstrip().endswith('"ubi"'))
    rc, log = answered(machine, f"ubidetach -d 0 >/dev/null 2>&1; dmesg -c >/dev/null; "
                                f"ubiattach -m {number} -d 0 2>&1 && dmesg; ubidetach -d 0 2>&1 || exit 1")
    (directory / "attach.log").write_text(log)
    require(rc == 0, "the restored UBI partition did not attach")
    counts = re.search(r"good PEBs: (\d+), bad PEBs: (\d+), corrupted PEBs: (\d+)", log)
    warnings = [l for l in log.splitlines() if re.search(r"ubi\d* (warning|error)|UBIFS.*(warning|error)", l, re.I)]
    # The counts the chip itself implies: its UBI blocks, those marked bad at the start.
    ubi = partition("ubi", build)
    blocks = range(ubi["offset"] // 0x20000, (ubi["offset"] + ubi["bytes"]) // 0x20000)
    start_cells = begin.read_bytes()
    bad = sum(start_cells[b * RAW_BLOCK + PAGE] != 0xff for b in blocks)
    expected = (str(len(blocks) - bad), str(bad), "0")
    require(counts and counts.groups() == expected,
            f"the restored partition attaches with good/bad/corrupted {counts.groups() if counts else None}, not {expected}")
    require(not warnings, f"UBI warnings attaching the restored partition: {warnings[:3]}")
    require(refused(qmp) == 0, "attaching the restored partition attempted a NAND write")
    return dict(counts=counts.groups(), said=f"the restored UBI partition attaches: {counts.group(1)} good, {counts.group(2)} bad, "
                                             f"{counts.group(3)} corrupted blocks; no UBI warning; no write")


def put_back(now, then, ubi, bound):
    """The chip after every restore against the start: outside UBI byte for byte; inside it the
    changed blocks, bounded, since UBI moves what it writes. Returns how many changed."""
    u0, u1 = (raw(at) for at in (ubi["offset"], ubi["offset"] + ubi["bytes"]))
    require(len(now) == len(then) and now[:u0] == then[:u0] and now[u1:] == then[u1:],
            "after every restore, bytes outside the UBI partition differ from the start")
    changed = sum(now[b:b + RAW_BLOCK] != then[b:b + RAW_BLOCK] for b in range(u0, u1, RAW_BLOCK))
    require(changed <= bound, f"the update and its restore changed {changed} UBI blocks, more than the {bound} the volume accounts for")
    return changed


def begin_chip(args, case):
    """The chip the rollout starts from: the unit's own flash where a private run file names its snapshot, else
    what the unit holds, by the run file."""
    if "unit_chip" not in args.run.captures:
        slots = {slot: ensure(args.run.image(name), args.build)[0] for slot, name in (("a", "installed-release"), ("b", "installed-recovery"))}
        loaders = [args.run.present_build, args.run.present_second]
        record = start_chip(args, case.directory / "start", case.nand, loaders[0], args.run.installed_system_volume, slots)
        if loaders[1] != loaders[0]:
            boot_partition(case.nand, args.run.captures["boot_template"], [firmware_payload(each, {"image": published_image(each)}) for each in loaders])
        return record | dict(loaders=[each.name for each in loaders])
    shutil.copyfile(args.run.captures["unit_chip"], case.nand)
    case.nand.chmod(0o644)
    with case.nand.open("r+b") as stream:                  # the unit's bad blocks, marked as on the unit
        for block in args.run.bad_blocks:
            for page in MARKER_PAGES:
                stream.seek(block * RAW_BLOCK + page * RAW_PAGE + PAGE)
                stream.write(b"\0")
    return dict(what="the unit's whole-chip snapshot", bad_blocks_marked=args.run.bad_blocks)


def rollout(args, out, name):
    """The whole write of the unit in one machine, as docs/cutover.md has it, and the way back; or the loader's alone."""
    build, present, second = args.build, args.run.present_build, args.run.present_second
    loader_alone = name == "rollout-loader"
    with Case(out, name) as case:
        directory, tftp, seconds = case.directory, case.tftp, args.seconds
        require((slot_order(args.info, "primary"), slot_order(args.info, "secondary")) == (["a", "b"], ["b", "a"]), "the build's slot orders are not A, B and B, A")
        recovery, release = (ensure(args.run.image(image), build) for image in ("recovery", "installed-release" if loader_alone else "release"))
        # what a restart into copy 2 finds in kernel_b
        slot_b = ensure(args.run.image("installed-recovery"), build) if loader_alone else recovery
        case.result.update(recovery_fit_sha256=sha256(recovery[0]), release_fit_sha256=sha256(release[0]), start=begin_chip(args, case))
        begin = case.keep("start.img")
        restores = []                                          # in the order made
        port = free_port()
        ubi = partition("ubi", build)
        u0, u1 = raw(ubi["offset"]), raw(ubi["offset"] + ubi["bytes"])

        def outside():
            """The chip but for its UBI partition."""
            cells = case.nand.read_bytes()
            return cells[:u0], cells[u1:]

        with guest(args, case.nand, directory / "boot-1", tftp, port) as (console, qmp, _):
            def reset():
                """A reset of the machine, the chip locked: on the unit a power cycle, or the release's own restart."""
                allow(qmp)
                start = len(console.data)
                qmp.cmd("system_reset")
                return start

            def recovery_again():
                start = reset()
                to_recovery(args, console, port, tftp, recovery, start)
                ran(console.data[start:].decode(errors="replace"), build_line(build))

            def write(target, fit=None):
                """One writer's step, as in a sitting: the capture, both packages, the plan, the write."""
                forward, back = prepare(args, port, target, directory, fit)
                require(forward.blocks(), "the chip already holds what is to be written")
                restores.append(back)
                allow(qmp, forward.guard())
                forward.run(port, "plan", directory)
                forward.run(port, "install", directory)
                require(refused(qmp) == 0, "the write touched a block its package did not declare")
                return forward

            def rest_of_the_unit():
                """The system volume and the release, from the recovery that runs."""
                allow(qmp, ubi_only(build))
                done = put_volume(port, args.run.system_volume, directory)
                require(refused(qmp) == 0, "the flash-root update wrote outside the UBI partition")
                restores.append(sorted((directory / "xs-store/flashroot").iterdir())[-1])
                case.note(f"system volume {args.run.system_volume.name[:12]} put in the UBI partition: config and data kept ({', '.join(done['kept'])}); its before-state saved")

                # The release once over the network, before it is in a slot.
                case.serve(release[0])
                case.result["network"] = released(console, qmp, release, build, seconds, reset(), source="tftp", hold=NETWORK_HOLD)
                case.note(f"the release by TFTP, in no slot yet: root mounted from flash, up {NETWORK_HOLD} s")
                recovery_again()
                slot = write("a", release[0].parent)
                case.note(f"release written to kernel_a ({len(slot.blocks())} blocks)")

                case.withdraw()                                    # the server offers nothing
                allow(qmp)
                start = len(console.data)
                services.run(port, "bootloader", "restart", loader.path, directory / "restart-release.json", "--mode", "normal")
                case.result["warm"] = released(console, qmp, release, build, seconds, start)
                case.note(f"restart with no TFTP file: kernel_a's release booted, no NAND write up to init, up {HOLD} s with no reset and no write outside ubi")

            to_recovery(args, console, port, tftp, recovery)
            ran(console.data.decode(errors="replace"), build_line(present))
            case.note("power-on: the present loader fetched recovery by TFTP")

            loader = write(1)
            text = restart(args, console, qmp, port, loader.path, "normal", directory / "restart-copy1.json")
            ran(text, build_line(build))
            verified(text, "tftp")
            case.note(f"next loader written to copy 1 ({len(loader.blocks())} blocks); restart ran it and it fetched recovery by TFTP")

            # A restart with nothing served before the slots are written: the next loader starts the
            # release kernel_a holds.
            case.withdraw()
            start = reset()
            console.until(MOUNTED, seconds + 90, start)
            allow(qmp, ubi_only(build))                        # config and data mount read-write
            console.until(INIT, 30, start)
            text = console.data[start:].decode(errors="replace")
            ran(text, build_line(build))
            require("XZ_NETWORK_BOOT_FAILED" in text, "the network step did not fail with no file served")
            verified(text, "nand-a", parts=2)
            console.until(DATA_MOUNTED, 60, start)
            require(refused(qmp) == 0, "the installed release wrote outside the ubi partition up to its data volume's mount")
            case.note("restart with nothing served, before the slots are written: the next loader starts the installed release from kernel_a")
            recovery_again()

            if not loader_alone:
                slot = write("b", recovery[0].parent)
                case.note(f"recovery written to kernel_b ({len(slot.blocks())} blocks)")
            case.withdraw()
            text = restart(args, console, qmp, port, loader.path, "secondary", directory / "restart-copy2.json")
            ran(text, build_line(second), "secondary")
            require("XZ_NETWORK_BOOT_FAILED" in text and "Slot A:" not in text and slot_said("b", whole, slot_b[0].stat().st_size) in text,
                    "copy 2 did not read the recovery FIT from kernel_b first")
            verified(text, "nand-b")
            case.note(f"restart into copy 2 with nothing served: the loader it keeps starts the {'installed' if loader_alone else 'new'} recovery from kernel_b")
            if not loader_alone:
                rest_of_the_unit()
            qmp.cmd("stop")
            settled = outside()

        with guest(args, case.nand, directory / "boot-2", tftp, port) as (console, qmp, _):
            case.result["cold"] = released(console, qmp, release, build, seconds)
            qmp.cmd("stop")
            require(outside() == settled, "the power-on boot changed NAND outside the ubi partition")
            case.note(f"power-on with no TFTP file: the same, up {HOLD} s")

        # The way back, in reverse, from recovery fetched through the next loader.
        with guest(args, case.nand, directory / "boot-3", tftp, port) as (console, qmp, _):
            to_recovery(args, console, port, tftp, recovery)
            ran(console.data.decode(errors="replace"), build_line(build))
            for back in reversed(restores):
                if hasattr(back, "guard"):
                    allow(qmp, back.guard())
                    back.run(port, "plan", directory)
                    back.run(port, "restore", directory)
                    case.note(f"{back.path.name}: {len(back.blocks())} blocks")
                else:
                    allow(qmp, ubi_only(build))
                    services.run(port, "flashroot", "restore", back, directory / "restore-flashroot.json", timeout=services.VOLUME_SECONDS)
                    case.note("the UBI partition restored from the flash-root update's save")
                require(refused(qmp) == 0, "a restore touched a block it did not declare")
            qmp.cmd("stop")
            image = args.run.system_volume / json.loads((args.run.system_volume / "manifest.json").read_text())["image"]
            bound = 4 * (image.stat().st_size // 126976 + 1) + 32
            try:
                changed = put_back(case.nand.read_bytes(), begin.read_bytes(), ubi, bound)
            except ValueError:
                shutil.copyfile(case.nand, directory / "end.img")
                shutil.copyfile(begin, directory / "start.img")
                raise
            case.result.update(ubi_blocks_changed=changed, ubi_blocks_bound=bound)
            case.note(f"outside the UBI partition the chip is byte for byte the start; inside it {changed} blocks moved (bound {bound})")
        with guest(args, case.nand, directory / "boot-4", tftp, port) as (console, qmp, _):
            machine = to_recovery(args, console, port, tftp, recovery)
            ran(console.data.decode(errors="replace"), build_line(present))
            case.note("power-on: the starting loader runs again and fetches recovery by TFTP")
            case.result["attach"] = attach_restored(machine, qmp, build, begin, directory)
            case.note(case.result["attach"]["said"])
    return case.result
