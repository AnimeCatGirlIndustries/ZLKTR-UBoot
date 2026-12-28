"""The rollout, as one path: from a unit running the present loader to a release booting from flash.

One machine, started at ROM reset, with the write guard allowing only what each package declares:

  1. The present loader (the run file's `[rollout] present`, a published build: the one the
     unit holds) is in both copies; both
     kernel slots hold the stock images; the UBI partition is laid out with a system volume.
     Power-on fetches recovery by TFTP.
  2. From recovery, the services writer puts the next loader (the run file's build, the one
     under test) into copy 2. A restart selects copy 2, which fetches recovery itself.
  3. The writer puts the next loader into copy 1 (FCBs on copy 2 meanwhile). A restart enters
     it as primary; it fetches recovery: network boot through the new loader.
  4. The slot writer puts recovery into kernel_b. From that recovery, the services flash-root
     tool puts the run file's system volume into the UBI partition: `update` (the system volume
     alone, saved first, config and data unchanged) on a laid-out chip, or `install` (the whole
     partition saved, then laid out) on one that is not. The slot writer puts the release FIT
     into kernel_a.
  5. The server offers nothing. A restart reads kernel_a and the release kernel mounts its root
     from flash and runs the supervisor, without one write to NAND. A power-on does the same.
  6. The way back. Before each write above, its restore package was made from the capture taken
     then, against the state the forward package declares. Now, from recovery fetched through
     the next loader, they run in reverse: kernel_a, the UBI partition (from the flash-root tool's save), kernel_b,
     loader copy 1, loader copy 2. Every byte outside the UBI partition must be what it was at the
     start. Inside it, UBI writes through wear levelling, so after an update and its restore the
     cells differ though the volumes do not: the tool checks the volumes read back, and the case
     bounds how many blocks changed. The chip must then boot as it did.

With a private run file that names `unit_chip` (a whole-chip snapshot of the unit), the start is
the unit's own flash, used whole: its installed loader copies, FCBs, environment, kernel slots and
UBI range. On a laid-out snapshot the flash-root step is an update; on a stock one, an install
and, on the way back, the whole-partition restore. Without it, the start is built from the run file's
present build and the stock slot captures.
"""
import json
import os
import re
import shutil
import traceback
from hashlib import sha256 as _sha256

from .contract import PAGE, ROOT, published_image, require, sha256, verify_build
from .emulator import B_BOOT_FILE, RunDir, answered, free_port, guarded, guest, machine_seconds, machine_wait, runner, tftp_put
from .fit import XS, ensure
from .installation import LOCKED, delivery, guard_rows, names_source, slot_delivery, to_recovery, wait_ssh
from .nand import MARKER_PAGES, RAW_PAGE, SLOTS, physical
from .slot import forward_state
from .release import INIT, LOADER_BANNER, MOUNTED, RELEASE_HOLD, chip, ubi_writes_only


def starts_laid_out(run):
    """Whether the case's start has UBI volumes in its UBI partition: the chip built here always
    has, and a unit's snapshot when its run file says so (a stock one holds stock data there)."""
    return "unit_chip" not in run.captures or run.laid_out


def attach_step(run, attach):
    """The last step's record: `attach`'s, or that it was not run and why."""
    if not starts_laid_out(run):
        return dict(run=False, said="the attach of the restored UBI partition was not run: the start holds stock data in the UBI range")
    return dict(run=True, **attach())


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
            # Used whole: a laid-out snapshot gets the flash-root update, a stock one its install.
            result["start"] = "the unit's whole-chip snapshot" + (", laid out" if args.run.laid_out else ", stock data in the UBI range")
        else:
            present = args.run.present_build
            require(present is not None, "the run file names neither a whole-chip snapshot nor a [rollout] present build")
            result["present"] = json.loads((present / "manifest.json").read_text())["build_id"]
            require(result["present"] != result["next"], "the present build is the one under test: nothing to roll out")
            chip(framework, args, {"image": published_image(present)}, recovery[0], nand, build=present)
            with nand.open("r+b") as stream:                   # both slots as the unit shipped
                for name in ("a", "b"):
                    start, size = SLOTS[name]
                    data = physical(args.run.captures[f"stock_kernel_{name}"].read_bytes())
                    require(len(data) == size // PAGE * RAW_PAGE, f"stock kernel_{name} is not a whole slot")
                    stream.seek(start // PAGE * RAW_PAGE)
                    stream.write(data)
            result["start"] = "the present published build in both copies, stock kernel slots, UBI partition laid out"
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
            note("power-on: the present loader fetched recovery by TFTP")

            for copy, mode in ((2, "secondary"), (1, "normal")):
                snapshot = directory / f"capture-copy{copy}"
                delivery(port, "capture", snapshot, directory / f"capture-copy{copy}.json")
                loader = directory / f"copy{copy}"
                manifest = bootcopy.install(framework, nxt, copy, snapshot, loader, "emulator")
                require(manifest["steps"], f"copy {copy} already holds the next build")
                # The way back, made now: this capture's copy, onto the state the write will leave.
                back = directory / f"restore-copy{copy}"
                bootcopy.restore(framework, nxt, copy, snapshot / "boot.raw", forward_state(snapshot, loader, "boot", directory / f"after-copy{copy}"),
                                 back, "emulator")
                restores.append(("copy", copy, back))
                guard(guard_rows(manifest["steps"], 0))
                delivery(port, "plan", loader, directory / f"plan-copy{copy}.json", timeout=600)
                delivery(port, "install", loader, directory / f"install-copy{copy}.json", timeout=600)
                require(refused() == 0, f"the copy {copy} write touched a block its package did not declare")
                text = restart(loader, mode, f"copy{copy}")
                require(banner in text and text.count("U-Boot 2026.10-xdj-xz") == 1, f"the restart did not run the next loader from copy {copy}")
                require("zlktr.source=tftp" in text and text.count("sha256+ OK") == 3, f"copy {copy} did not fetch and verify recovery")
                if copy == 1:
                    require("failure stops at the console" in text, "copy 1 was not entered as primary")
                note(f"next loader written to copy {copy} ({len(manifest['steps'])} blocks); restart ran it and it fetched recovery by TFTP")

            # The window before kernel_b holds the new recovery: a restart with no network. The next
            # loader rejects kernel_a (a stock uImage: no FIT) and starts what kernel_b holds: on the
            # unit's snapshot its old recovery FIT; on stock slots nothing, and it stops at its console.
            (tftp / B_BOOT_FILE).unlink()
            guard(LOCKED)
            start = len(console.data)
            qmp.cmd("system_reset")
            unit_b = "unit_chip" in args.run.captures
            console.until(b"Starting kernel" if unit_b else b"XZ_PRIMARY_STOPPED", args.seconds + 90, start)
            text = console.data[start:].decode(errors="replace")
            require("XZ_NETWORK_BOOT_FAILED" in text and "Slot A: no bootable FIT" in text, "with no network the next loader did not reject kernel_a's uImage")
            if unit_b:
                found = re.search(r"Slot B: FIT of (\d+) bytes read from kernel_b", text)
                require(found and text.count("sha256+ OK") == 3, "with no network the next loader did not verify kernel_b's FIT")
                line = re.search(r"Kernel command line: (.*)", console.data[start:].decode(errors="replace"))
                result["no_network_window"] = dict(kernel_b_fit_bytes=int(found[1]), command_line=line[1].strip() if line else None)
                note(f"restart with no network before kernel_b is written: kernel_a's uImage rejected, kernel_b's FIT ({found[1]} bytes) verified and started")
            else:
                result["no_network_window"] = dict(stopped=True)
                note("restart with no network before kernel_b is written: both stock slots rejected, the loader stops at its console")
            # Back to recovery for the kernel_b write: the file served again; the started kernel is
            # left to the watchdog, else reset.
            tftp_put(tftp, B_BOOT_FILE, recovery[0])
            start = len(console.data)
            try:
                console.until(LOADER_BANNER.encode(), 120, start)
            except TimeoutError:
                qmp.cmd("system_reset")
            console.until(b"Not backgrounding", args.seconds + 60, start)
            wait_ssh(framework, void.parent, port, args.seconds)
            require(refused() == 0, "the no-network window wrote to NAND")

            def flash_root():
                """The system volume, by the services flash-root install from the running recovery."""
                require(args.run.system_volume is not None, "the run file names no [rollout] system_volume")
                ubi = partition("ubi", args.build)
                first, last = ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1
                guard("clear;" + ";".join(f"fail {op} {a}-{b} times=always" for a, b in ((0, first - 1), (last + 1, 131071))
                                          for op in ("program", "erase")))
                review = flashroot(port, "plan", args.run.system_volume, directory / "plan-flashroot.json", store)
                operation = review.get("operation") or ("update" if starts_laid_out(args.run) else "install")
                done = flashroot(port, operation, args.run.system_volume, directory / f"{operation}-flashroot.json", store, timeout=3000)
                require(done.get("passed") and refused() == 0, f"the flash-root {operation} failed or wrote outside the UBI partition")
                saved = sorted((store / "flashroot").iterdir())[-1]
                restores.append(("ubi", operation, saved))
                result["flashroot"] = dict(operation=operation, kept=done.get("kept"), steps=done.get("steps"), image_sha256=done.get("image_sha256"))
                kept = f"config and data kept ({', '.join(done['kept'])})" if done.get("kept") else f"{len(done.get('steps') or [])} steps"
                note(f"system volume {args.run.system_volume.name[:12]} put in the UBI partition by flash-root {operation}: {kept}; its before-state saved")

            for which, fit, what in (("b", recovery, "recovery"), ("a", release, "release")):
                if which == "a":
                    flash_root()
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

            (tftp / B_BOOT_FILE).unlink()                      # the server offers nothing
            guard(LOCKED)
            start = len(console.data)
            delivery(port, "restart", directory / "copy1", directory / "restart-release.json", mode="normal")
            result["warm"] = booted_release(console, qmp, release, args.seconds, start, ubi_writes_only(args.build))
            note(f"restart with no TFTP file: kernel_a's release FIT booted, root mounted from flash in {result['warm']['seconds_to_root']} s, "
                 f"no NAND write up to init, up {RELEASE_HOLD} s with no reset and no write outside ubi")
            qmp.cmd("stop")
            ubi = partition("ubi", args.build)
            u0, u1 = ubi["offset"] // PAGE * RAW_PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE * RAW_PAGE
            cells = nand.read_bytes()
            outside = sha256_bytes(cells[:u0] + cells[u1:])

        with guest(framework, args, nand, directory / "boot-2", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            result["cold"] = booted_release(console, qmp, release, args.seconds, 0, ubi_writes_only(args.build))
            qmp.cmd("stop")
            cells = nand.read_bytes()
            require(sha256_bytes(cells[:u0] + cells[u1:]) == outside, "the power-on boot changed NAND outside the ubi partition")
            note(f"power-on with no TFTP file: the same, up {RELEASE_HOLD} s")

        # The way back, in reverse, from recovery fetched through the next loader.
        tftp_put(tftp, B_BOOT_FILE, recovery[0])
        with guest(framework, args, nand, directory / "boot-3", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            to_recovery(framework, args, console, void.parent, port, tftp, recovery)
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
            u0, u1 = ubi["offset"] // PAGE * RAW_PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE * RAW_PAGE
            if result.get("flashroot", {}).get("operation") == "update":
                # Outside UBI: byte for byte. Inside: bounded, since UBI moves what it writes.
                require(now[:u0] == then[:u0] and now[u1:] == then[u1:], "after every restore, bytes outside the UBI partition differ from the start")
                block = 64 * RAW_PAGE
                changed = sum(now[b:b + block] != then[b:b + block] for b in range(u0, u1, block))
                image = args.run.system_volume / json.loads((args.run.system_volume / "manifest.json").read_text())["image"]
                bound = 4 * (image.stat().st_size // 126976 + 1) + 32
                result["ubi_blocks_changed"], result["ubi_blocks_bound"] = changed, bound
                require(changed <= bound, f"the update and its restore changed {changed} UBI blocks, more than the {bound} the volume accounts for")
                note(f"outside the UBI partition the chip is byte for byte the start; inside it {changed} blocks moved (bound {bound})")
                now = then
            if result.get("flashroot", {}).get("operation") == "install":
                require(now[:u0] == then[:u0] and now[u1:] == then[u1:], "after every restore, bytes outside the UBI partition differ from the start")
                erased = b"\xff" * RAW_PAGE
                pages = [(then[i:i + RAW_PAGE] == erased, now[i:i + RAW_PAGE] == erased) for i in range(u0, u1, RAW_PAGE)]
                lost = sum(1 for was, is_ in pages if was and not is_)
                result["ubi_erased_pages"] = dict(start=sum(was for was, _ in pages), end=sum(is_ for _, is_ in pages), programmed_since=lost)
                require(lost == 0, f"the restore programmed {lost} pages that were erased at the start")
                same = [framework["nandpack"].unpack(str(path), ubi["offset"], ubi["bytes"])[0] for path in (begin, nand)]
                require(same[0] == same[1], "the UBI partition does not read back through ECC as it did at the start")
                note(f"outside the UBI partition byte for byte the start; inside it every page reads back as at the start and all {result['ubi_erased_pages']['start']} erased pages are still erased")
                now = then
            if now != then:
                from .tree import compiled_leaves, compiled_partitions
                parts = compiled_partitions(compiled_leaves(args.build)[2])
                block = 64 * RAW_PAGE
                diff = {}
                for b in range(len(now) // block):
                    a, z = now[b * block:(b + 1) * block], then[b * block:(b + 1) * block]
                    if a != z:
                        name = next((p["name"] for p in parts if p["offset"] <= b * 0x20000 < p["offset"] + p["bytes"]), "?")
                        pages = [i for i in range(64) if a[i * RAW_PAGE:(i + 1) * RAW_PAGE] != z[i * RAW_PAGE:(i + 1) * RAW_PAGE]]
                        oob_only = all(a[i * RAW_PAGE:i * RAW_PAGE + PAGE] == z[i * RAW_PAGE:i * RAW_PAGE + PAGE] for i in pages)
                        diff.setdefault(name, []).append(dict(block=b, pages=len(pages), spare_bytes_only=oob_only,
                                                              erased_now=a == b"\xff" * block, erased_then=z == b"\xff" * block))
                result["restore_differences"] = {k: dict(blocks=len(v), first=v[:6]) for k, v in diff.items()}
                shutil.copyfile(nand, directory / "end.img")
                shutil.copyfile(begin, directory / "start.img")
            require(now == then, "after every restore the chip is not byte-for-byte what it was at the start")
            if result.get("flashroot", {}).get("operation") not in ("update", "install"):
                note("the whole chip is byte-for-byte what it was at the start")
        with guest(framework, args, nand, directory / "boot-4", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            console.until(b"Not backgrounding", args.seconds + 60)
            text = console.data.decode(errors="replace")
            require(banner not in text and names_source(text, "tftp"), "the restored chip did not boot recovery through the starting loader")
            note("power-on: the starting loader runs again and fetches recovery by TFTP")
            result["attach"] = attach_step(args.run, lambda: attach_restored(wait_ssh(framework, void.parent, port, args.seconds), qmp, args.build, begin, directory))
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


def booted_release(console, qmp, release, seconds, start, running):
    """The next loader, finding no TFTP file, reads kernel_a and the release kernel runs its init."""
    began = machine_seconds()
    console.until(MOUNTED, seconds + 90, start)
    took = round(machine_seconds() - began, 1)
    console.until(INIT, 30, start)
    text = console.data[start:].decode(errors="replace")
    size = release[0].stat().st_size
    require("XZ_NETWORK_BOOT_FAILED" in text, "the network step did not fail with no file served")
    require(f"Slot A: FIT of {size} bytes read from kernel_a" in text and "Slot B:" not in text,
            "the loader did not read the release FIT from kernel_a first")
    require(text.count("sha256+ OK") == 2 and "zlktr.source=nand-a" in text and "root=ubi0:system" in text,
            "the release FIT was not verified and started from kernel_a")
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

    machine_wait(RELEASE_HOLD, check=up, poll=1)
    require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the running release wrote outside the ubi partition")
    return dict(seconds_to_root=took, source="nand-a", held_seconds=RELEASE_HOLD)
