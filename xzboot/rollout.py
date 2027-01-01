"""The rollout, as one path: from a unit running the present loader to a release booting from flash.

One machine, started at ROM reset, with the write guard allowing only what each package declares:

  1. The chip holds what the unit holds, by the run file: the present loader in both copies, the
     installed release and recovery in the kernel slots, the installed system volume
     (release_write.start_chip). Power-on fetches recovery by TFTP.
  2. From recovery, the services writer puts the next loader (the run file's build, the one under
     test) into copy 1 (FCBs on copy 2 meanwhile). Copy 2 keeps the present loader: on the unit it
     is written only once copy 1 has started it cold. A restart enters copy 1 as primary, and it
     fetches recovery.
  3. A restart with nothing served: the next loader starts the installed release from kernel_a.
  4. The slot writer puts recovery into kernel_b. A restart into copy 2 with nothing served starts
     it from there, through the present loader. From that recovery, the services flash-root tool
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

With a private run file that names `unit_chip` (a whole-chip snapshot of the unit, laid out), the
start is the unit's own flash, used whole.
"""
import json
import os
import re
import shutil
import traceback
from hashlib import sha256 as _sha256

from .contract import PAGE, ROOT, require, sha256, verify_build
from .emulator import B_BOOT_FILE, RunDir, answered, free_port, guarded, guest, machine_seconds, machine_wait, runner, tftp_put
from .fit import XS, ensure
from .installation import LOCKED, delivery, guard_rows, names_source, slot_delivery, to_recovery, wait_ssh
from .nand import MARKER_PAGES, RAW_PAGE, SLOTS
from .slot import forward_state
from .release import INIT, LOADER_BANNER, MOUNTED, RELEASE_HOLD, ubi_writes_only


def attach_restored(machine, qmp, build, begin, directory):
    """The restored UBI partition attached in recovery, every NAND write refused: the counts the
    start chip implies, no UBI warning and no write."""
    _, table = answered(machine, "cat /proc/mtd")
    number = next(int(line.split(":")[0][3:]) for line in table.splitlines() if line.rstrip().endswith('"ubi"'))
    rc, log = answered(machine, f"ubidetach -d 0 >/dev/null 2>&1; dmesg -c >/dev/null; "
                                f"ubiattach -m {number} -d 0 2>&1 && dmesg; ubidetach -d 0 2>&1")
    (directory / "attach.log").write_text(log)
    require(rc == 0, "the restored UBI partition did not attach")
    counts = re.search(r"good PEBs: (\d+), bad PEBs: (\d+), corrupted PEBs: (\d+)", log)
    warnings = [l for l in log.splitlines() if re.search(r"ubi\d* (warning|error)|UBIFS.*(warning|error)", l, re.I)]
    # The counts the chip itself implies: its UBI blocks, those marked bad at the start.
    ubi = partition("ubi", build)
    blocks = range(ubi["offset"] // 0x20000, (ubi["offset"] + ubi["bytes"]) // 0x20000)
    start_cells = begin.read_bytes()
    bad = sum(start_cells[b * 64 * RAW_PAGE + PAGE] != 0xff for b in blocks)
    expected = (str(len(blocks) - bad), str(bad), "0")
    require(counts and counts.groups() == expected,
            f"the restored partition attaches with good/bad/corrupted {counts.groups() if counts else None}, not {expected}")
    require(not warnings, f"UBI warnings attaching the restored partition: {warnings[:3]}")
    require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "attaching the restored partition attempted a NAND write")
    return dict(counts=counts.groups(), said=f"the restored UBI partition attaches: {counts.group(1)} good, {counts.group(2)} bad, "
                                             f"{counts.group(3)} corrupted blocks; no UBI warning; no write")


def next_loader(text, banner):
    """One start, and it is the next loader's from copy 1: copy 2 holds another, which says the same version."""
    require(text.count(LOADER_BANNER) == 1 and banner in text, "the loader that started is not the next one")
    require("failure stops at the console" in text, "the next loader was not entered as primary, from copy 1")


def recovery_from_slot(text, banner, size):
    """A start of copy 2 with nothing served: the present loader reads recovery from kernel_b."""
    require(text.count(LOADER_BANNER) == 1 and banner not in text, "the restart into copy 2 did not run the present loader")
    require("XZ_NETWORK_BOOT_FAILED" in text, "the network step did not fail with no file served")
    require(f"Slot B: FIT of {size} bytes read from kernel_b" in text and "Slot A:" not in text, "copy 2 did not read the recovery FIT from kernel_b first")
    require(text.count("sha256+ OK") == 3 and names_source(text, "nand-b"), "the recovery FIT was not verified and started from kernel_b")


def update_only(review):
    """The flash-root plan's word: an install would lay the partition out anew and lose config and data."""
    require(review.get("operation") == "update", f"the unit's UBI partition is not laid out for an update: {review.get('operation')}")


def put_back(now, then, ubi, bound):
    """The chip after every restore against the start: outside UBI byte for byte; inside it the
    changed blocks, bounded, since UBI moves what it writes. Returns how many changed."""
    u0, u1 = (at // PAGE * RAW_PAGE for at in (ubi["offset"], ubi["offset"] + ubi["bytes"]))
    require(len(now) == len(then) and now[:u0] == then[:u0] and now[u1:] == then[u1:],
            "after every restore, bytes outside the UBI partition differ from the start")
    block = 64 * RAW_PAGE
    changed = sum(now[b:b + block] != then[b:b + block] for b in range(u0, u1, block))
    require(changed <= bound, f"the update and its restore changed {changed} UBI blocks, more than the {bound} the volume accounts for")
    return changed


def rollout(framework, args, info, package, out, case="rollout"):
    from . import bootcopy, slot
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / "nand.img"
    result = dict(case=case, status="failed", steps=[])
    try:
        nxt = args.build                                       # the build under test is the one rolled out
        order = [s["source"] for s in verify_build(ROOT, nxt)["contract"]["boot"]["order"]]
        require(order == ["tftp", "nand-a", "nand-b"], f"the next build's order is {order}, not TFTP, A, B")
        recovery = ensure(args.run.image("recovery"), nxt)   # packaged for the loader that will boot them
        release = ensure(args.run.image("release"), nxt)
        result.update(next=info["manifest"]["build_id"],
                      recovery_fit_sha256=sha256(recovery[0]), release_fit_sha256=sha256(release[0]))
        banner = f"Build: {info['manifest']['build_id']}\r"         # the next loader names itself on the console

        if "unit_chip" in args.run.captures:
            # The unit's own flash.
            shutil.copyfile(args.run.captures["unit_chip"], nand)
            nand.chmod(0o644)
            with nand.open("r+b") as stream:                   # the unit's bad blocks, marked as on the unit
                for block in args.run.bad_blocks:
                    for page in MARKER_PAGES:
                        stream.seek((block * 64 + page) * RAW_PAGE + PAGE)
                        stream.write(b"\0")
            result["bad_blocks_marked"] = args.run.bad_blocks
            result["start"] = "the unit's whole-chip snapshot"
        else:
            from .release_write import start_chip
            keep, start, record = start_chip(framework, args, out)
            shutil.copyfile(start, nand)
            keep.close(True)
            require(record["present"] != result["next"], "the present build is the one under test: nothing to roll out")
            result["start"] = dict(record, what="what the unit holds, by the run file")
        begin = run.path / "start.img"
        shutil.copyfile(nand, begin)
        restores = []                                          # (kind, package), in the order made
        port = free_port()
        store = directory / "xs-store"                         # the services tools' own records, kept with the case
        store.mkdir(parents=True, exist_ok=True)               # made here: xs is to refuse a store that does not exist
        tftp = run.path / "tftp"
        (tftp / "xdj").mkdir(parents=True)

        def note(text):
            result["steps"].append(text)
            print(f"  rollout: {text}", flush=True)

        with guest(framework, args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            def guard(rows):
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=rows)

            def refused():
                return qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail")

            def restart(loader_package, mode, name):
                """A named restart through the writer's tool; recovery comes back by TFTP."""
                guard(LOCKED)
                start = len(console.data)
                delivery(port, "restart", loader_package, directory / f"restart-{name}.json", mode=mode)
                console.until(b"Not backgrounding", args.seconds + 60, start)
                text = console.data[start:].decode(errors="replace")
                wait_ssh(framework, void.parent, port, args.seconds)
                return text

            guard(LOCKED)
            to_recovery(framework, args, console, void.parent, port, tftp, recovery)
            require(banner not in console.data.decode(errors="replace"), "the starting loader is already the next one")
            note("power-on: the present loader fetched recovery by TFTP")

            snapshot = directory / "capture-copy1"
            delivery(port, "capture", snapshot, directory / "capture-copy1.json")
            loader = directory / "copy1"
            manifest = bootcopy.install(framework, nxt, 1, snapshot, loader, "emulator")
            require(manifest["steps"], "copy 1 already holds the next build")
            # The way back, made now: this capture's copy, onto the state the write will leave.
            back = directory / "restore-copy1"
            bootcopy.restore(framework, nxt, 1, snapshot / "boot.raw", forward_state(snapshot, loader, "boot", directory / "after-copy1"),
                             back, "emulator")
            restores.append(("copy", 1, back))
            guard(guard_rows(manifest["steps"], 0))
            delivery(port, "plan", loader, directory / "plan-copy1.json", timeout=600)
            delivery(port, "install", loader, directory / "install-copy1.json", timeout=600)
            require(refused() == 0, "the copy 1 write touched a block its package did not declare")
            text = restart(loader, "normal", "copy1")
            next_loader(text, banner)
            require("zlktr.source=tftp" in text and text.count("sha256+ OK") == 3, "copy 1 did not fetch and verify recovery")
            note(f"next loader written to copy 1 ({len(manifest['steps'])} blocks); restart ran it and it fetched recovery by TFTP")

            def recovery_again():
                """Recovery served, and a reset: on the unit a power cycle, or the release's own restart."""
                tftp_put(tftp, B_BOOT_FILE, recovery[0])
                guard(LOCKED)
                start = len(console.data)
                qmp.cmd("system_reset")
                console.until(b"Not backgrounding", args.seconds + 60, start)
                text = console.data[start:].decode(errors="replace")
                next_loader(text, banner)
                require(names_source(text, "tftp"), "recovery did not come back by TFTP")
                wait_ssh(framework, void.parent, port, args.seconds)

            # A restart with nothing served before the slots are written: the next loader starts the
            # release kernel_a holds.
            (tftp / B_BOOT_FILE).unlink()
            guard(LOCKED)
            start = len(console.data)
            qmp.cmd("system_reset")
            console.until(MOUNTED, args.seconds + 90, start)
            guard(ubi_writes_only(args.build))                 # config and data mount read-write
            console.until(INIT, 30, start)
            text = console.data[start:].decode(errors="replace")
            next_loader(text, banner)
            require("XZ_NETWORK_BOOT_FAILED" in text and "zlktr.source=nand-a" in text and text.count("sha256+ OK") == 2,
                    "with nothing served the next loader did not verify and start kernel_a's release")
            note("restart with nothing served, before the slots are written: the next loader starts the installed release from kernel_a")
            console.until(DATA_MOUNTED, 60, start)
            require(refused() == 0, "the installed release wrote outside the ubi partition up to its data volume's mount")
            recovery_again()

            def flash_root():
                """The system volume, by the services flash-root install from the running recovery."""
                require(args.run.system_volume is not None, "the run file names no [rollout] system_volume")
                ubi = partition("ubi", args.build)
                first, last = ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1
                guard("clear;" + ";".join(f"fail {op} {a}-{b} times=always" for a, b in ((0, first - 1), (last + 1, 131071))
                                          for op in ("program", "erase")))
                review = flashroot(port, "plan", args.run.system_volume, directory / "plan-flashroot.json", store)
                update_only(review)
                done = flashroot(port, "update", args.run.system_volume, directory / "update-flashroot.json", store, timeout=3000)
                require(done.get("passed") and refused() == 0, "the flash-root update failed or wrote outside the UBI partition")
                require(done.get("kept"), "the flash-root update does not say that config and data were kept")
                saved = sorted((store / "flashroot").iterdir())[-1]
                restores.append(("ubi", "update", saved))
                result["flashroot"] = dict(operation="update", kept=done["kept"], steps=done.get("steps"), image_sha256=done.get("image_sha256"))
                note(f"system volume {args.run.system_volume.name[:12]} put in the UBI partition by the flash-root update: config and data kept ({', '.join(done['kept'])}); its before-state saved")

            for which, fit, what in (("b", recovery, "recovery"), ("a", release, "release")):
                if which == "a":
                    flash_root()
                    # the release once over the network, before it is in a slot
                    tftp_put(tftp, B_BOOT_FILE, release[0])
                    guard(LOCKED)
                    start = len(console.data)
                    qmp.cmd("system_reset")
                    result["network"] = booted_release(console, qmp, release, banner, args.seconds, start, ubi_writes_only(args.build), source="tftp", hold=NETWORK_HOLD)
                    note(f"the release by TFTP, in no slot yet: root mounted from flash in {result['network']['seconds_to_root']} s, up {NETWORK_HOLD} s")
                    recovery_again()
                snapshot = directory / f"capture-slot-{which}"
                delivery(port, "capture", snapshot, directory / f"capture-slot-{which}.json")
                slot_package = directory / f"slot-{which}"
                manifest = slot.install(framework, nxt, which, fit[0].parent, snapshot, slot_package)
                back = directory / f"restore-slot-{which}"
                slot.restore(framework, nxt, which, snapshot / f"kernel_{which}.raw",
                             forward_state(snapshot, slot_package, f"kernel_{which}", directory / f"after-slot-{which}"),
                             back, "emulator")
                restores.append(("slot", which, back))
                guard(guard_rows(manifest["actions"], SLOTS[which][0]))
                slot_delivery(port, "plan", slot_package, directory / f"plan-slot-{which}.json")
                slot_delivery(port, "install", slot_package, directory / f"install-slot-{which}.json")
                require(refused() == 0, f"the kernel_{which} write touched a block its package did not declare")
                note(f"{what} FIT ({fit[0].stat().st_size} bytes) written to kernel_{which} ({len(manifest['actions'])} blocks)")
                if which == "b":
                    (tftp / B_BOOT_FILE).unlink()
                    recovery_from_slot(restart(loader, "secondary", "copy2"), banner, fit[0].stat().st_size)
                    note("restart into copy 2 with nothing served: the present loader starts the new recovery from kernel_b")

            (tftp / B_BOOT_FILE).unlink()                      # the server offers nothing
            guard(LOCKED)
            start = len(console.data)
            delivery(port, "restart", directory / "copy1", directory / "restart-release.json", mode="normal")
            result["warm"] = booted_release(console, qmp, release, banner, args.seconds, start, ubi_writes_only(args.build))
            note(f"restart with no TFTP file: kernel_a's release FIT booted, root mounted from flash in {result['warm']['seconds_to_root']} s, "
                 f"no NAND write up to init, up {RELEASE_HOLD} s with no reset and no write outside ubi")
            qmp.cmd("stop")
            ubi = partition("ubi", args.build)
            u0, u1 = ubi["offset"] // PAGE * RAW_PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE * RAW_PAGE
            cells = nand.read_bytes()
            outside = sha256_bytes(cells[:u0] + cells[u1:])

        with guest(framework, args, nand, directory / "boot-2", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            result["cold"] = booted_release(console, qmp, release, banner, args.seconds, 0, ubi_writes_only(args.build))
            qmp.cmd("stop")
            cells = nand.read_bytes()
            require(sha256_bytes(cells[:u0] + cells[u1:]) == outside, "the power-on boot changed NAND outside the ubi partition")
            note(f"power-on with no TFTP file: the same, up {RELEASE_HOLD} s")

        # The way back, in reverse, from recovery fetched through the next loader.
        tftp_put(tftp, B_BOOT_FILE, recovery[0])
        with guest(framework, args, nand, directory / "boot-3", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            to_recovery(framework, args, console, void.parent, port, tftp, recovery)
            next_loader(console.data.decode(errors="replace"), banner)
            for kind, which, back in reversed(restores):
                if kind == "ubi":
                    ubi = partition("ubi", args.build)
                    first, last = ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1
                    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value="clear;" + ";".join(
                        f"fail {op} {a}-{b} times=always" for a, b in ((0, first - 1), (last + 1, 131071)) for op in ("program", "erase")))
                    flashroot(port, "restore", back, directory / "restore-flashroot.json", store, timeout=3000)
                    note(f"the UBI partition restored from the flash-root {which}'s save")
                    continue
                manifest = json.loads((back / "manifest.json").read_text())
                if kind == "slot":
                    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard_rows(manifest["actions"], SLOTS[which][0]))
                    slot_delivery(port, "plan", back, directory / f"plan-restore-slot-{which}.json")
                    slot_delivery(port, "restore", back, directory / f"restore-slot-{which}.json")
                    note(f"kernel_{which} restored to its captured contents ({len(manifest['actions'])} blocks)")
                else:
                    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard_rows(manifest["steps"], 0))
                    delivery(port, "plan", back, directory / f"plan-restore-copy{which}.json", timeout=600)
                    delivery(port, "restore", back, directory / f"restore-copy{which}.json", timeout=600)
                    note(f"loader copy {which} restored to its captured bytes ({len(manifest['steps'])} blocks)")
                require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "a restore touched a block its package did not declare")
            qmp.cmd("stop")
            now, then = nand.read_bytes(), begin.read_bytes()
            ubi = partition("ubi", args.build)
            image = args.run.system_volume / json.loads((args.run.system_volume / "manifest.json").read_text())["image"]
            bound = 4 * (image.stat().st_size // 126976 + 1) + 32
            try:
                changed = put_back(now, then, ubi, bound)
            except ValueError:
                shutil.copyfile(nand, directory / "end.img")
                shutil.copyfile(begin, directory / "start.img")
                raise
            result["ubi_blocks_changed"], result["ubi_blocks_bound"] = changed, bound
            note(f"outside the UBI partition the chip is byte for byte the start; inside it {changed} blocks moved (bound {bound})")
        with guest(framework, args, nand, directory / "boot-4", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            console.until(b"Not backgrounding", args.seconds + 60)
            text = console.data.decode(errors="replace")
            require(banner not in text and names_source(text, "tftp"), "the restored chip did not boot recovery through the starting loader")
            note("power-on: the starting loader runs again and fetches recovery by TFTP")
            result["attach"] = attach_restored(wait_ssh(framework, void.parent, port, args.seconds), qmp, args.build, begin, directory)
            note(result["attach"]["said"])
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result


def sha256_bytes(data):
    return _sha256(data).hexdigest()


def partition(name, build):
    from .tree import compiled_leaves, compiled_partitions
    return next(p for p in compiled_partitions(compiled_leaves(build)[2]) if p["name"] == name)


def flashroot(port, operation, path, out, store, timeout=600):
    """The services project's flash-root verbs against the running recovery, through its emulator runner."""
    services = XS.parents[2]
    log = out.with_suffix(".log")
    with runner([str(XS.parent / "python"), "-u", str(services / "tests/emulator/flashroot.py"), "--port", str(port), "--out", str(out), operation, str(path)],
                log, cwd=services, env=dict(os.environ, XS_STORE=str(store))) as verb:
        guarded(verb.process, timeout, f"flash-root {operation}")
    require(verb.process.returncode == 0, f"flash-root {operation} failed: see {log}")
    return json.loads(out.read_text())


# The release's last mount, after which it writes only inside the UBI partition.
DATA_MOUNTED = b'volume 2, name "data"'
# The hold of the release fetched by TFTP: past both watchdogs once (RELEASE_HOLD is twice over).
NETWORK_HOLD = 100


def booted_release(console, qmp, release, banner, seconds, start, running, source="nand-a", hold=RELEASE_HOLD):
    """The release kernel runs its init: read from kernel_a by a loader that finds no TFTP file, or
    fetched by TFTP."""
    began = machine_seconds()
    console.until(MOUNTED, seconds + 90, start)
    took = round(machine_seconds() - began, 1)
    console.until(INIT, 30, start)
    text = console.data[start:].decode(errors="replace")
    next_loader(text, banner)
    if source == "nand-a":
        size = release[0].stat().st_size
        require("XZ_NETWORK_BOOT_FAILED" in text, "the network step did not fail with no file served")
        require(f"Slot A: FIT of {size} bytes read from kernel_a" in text and "Slot B:" not in text,
                "the loader did not read the release FIT from kernel_a first")
    require(text.count("sha256+ OK") == 2 and f"zlktr.source={source}" in text and "root=ubi0:system" in text,
            f"the release FIT was not verified and started from {source}")
    require("Kernel panic" not in text, "the release kernel panicked")
    require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the boot attempted a NAND write")
    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=running)   # config and data mount read-write
    # The loader starts WDOG1 (60 s) for Linux; the kernel keeps it alive only until its open
    # time-out (30 s, CONFIG_WATCHDOG_OPEN_TIMEOUT), then the supervisor must. Hold well past
    # both: a release that does not take the watchdog over resets here, and on the unit would
    # loop through every boot. The hold is on the machine's clock: with no reset in it, the
    # guest's uptime.
    def up():
        later = console.data[start:].decode(errors="replace")
        require(later.count(LOADER_BANNER) == 1 and "Kernel panic" not in later,
                f"the release did not stay up: reset or panic {round(machine_seconds() - began)} s of the machine's clock after the restart")

    machine_wait(hold, check=up, poll=1)
    require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the running release wrote outside the ubi partition")
    return dict(seconds_to_root=took, source=source, held_seconds=hold)
