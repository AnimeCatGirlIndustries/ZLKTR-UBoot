"""Loader copy 1 written from a running release: the one write a unit needs when its installed
loader cannot reach recovery (docs/release-write.md).

The start is a chip holding what the unit holds, by the run file: the present loader
(`[rollout] present`) in both copies, the release and the recovery of the installed kernel in
kernel_a and kernel_b (the images `installed-release` and `installed-recovery`), and the installed
system volume (`[rollout] installed_system_volume`) in a laid-out UBI partition. Nothing is
served, so the present loader boots the release from kernel_a, as the unit does at every start.

  release-write        The supervisor is told to hold the deck (/run/deck.hold) and the machine
                       is kept so for longer than the watchdog's period. The services writer,
                       started from this host, writes the build under test into copy 1 with the
                       recovery root's block writer staged in RAM: that writer on the installed
                       kernel and its MTD driver. An ordinary restart; the new loader says its
                       build and fetches recovery from the boot host by itself. From recovery:
                       copy 2, a restart naming the second copy, then both copies restored. The
                       chip is then byte for byte the start outside the UBI partition and boots
                       as it did.
  release-write-cut-firmware, release-write-cut-fcb
                       The same write, with the power lost inside a block of copy 1, or inside
                       an FCB block. The machine must start the release again from flash, and
                       the same package, from the release, must finish the write.
  release-write-admitted  The release admits the write and makes its first step: the deck held,
                       the capture, the package, the recovery writer staged and run on the
                       installed kernel, one block erased, programmed and read back. The
                       host's writer is ended there; the chip is the start with that one
                       block changed and the plan finds the write at step 1. The targeted
                       check of a change to the writer (docs/release-write.md).
  release-write-refused  Each condition the release admission refuses, on the running machine:
                       the deck not held, a package for copy 2, another writer, no writer, a
                       named restart. The other refusals (another image, storage plugged in,
                       two reads that differ) are the services project's host tests.

With the boot server answering, the present loader fetches recovery by itself, and from the same
start:

  loader-install-lost  Copy 1 written from recovery. The host's writer killed with its
                       connection inside copy 1's second step, the machine's block writer held
                       there waiting for its staged block. The next plan waits for that
                       writer, which then writes its block, the same package finishes the
                       write, and a restart runs the new loader.

What this cannot show is in docs/release-write.md: the emulator's chip has no worn cells and takes no
time to erase or program.
"""
import gzip
import json
import os
import shutil
import signal
import subprocess
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

from . import kept
from .contract import PAGE, ROOT, build_store, published_image, require, sha256, verify_build
from .emulator import (HUNG_HOST_SECONDS, B_BOOT_FILE, Guard, RunDir, emulator_build, free_port, guarded, guest, machine_seconds, machine_wait,
                       tftp_put)
from .fit import XS, ensure
from .installation import (LOCKED, apply_steps, delivery, delivery_argv, guard_rows, names_source, package_sources, runner_env,
                           to_recovery, wait_ssh)
from .nand import RAW_PAGE, SLOTS, put_payload
from .release import INIT, LOADER_BANNER, MOUNTED, chip
from .rollout import flashroot, partition, sha256_bytes
from .slot import forward_state

# The same start with recovery served: the write of copy 1 from recovery, its connection lost.
LOST = "loader-install-lost"
HOLD_FILE = "/run/deck.hold"
# Seconds of the guest's uptime the machine is kept with the deck held before the restart: past the watchdog's period
# (60 s) with the loader's and the kernel's own margins behind it. A supervisor that stopped
# kicking with its program held would reset inside it.
HELD_SECONDS = 150


def cpio_member(archive, name):
    """The bytes of a regular file in a newc cpio archive (an initramfs, uncompressed)."""
    at = 0
    while at + 110 <= len(archive):
        if archive[at:at + 6] != b"070701":
            at += 4 if archive[at:at + 4] == b"\0\0\0\0" else len(archive)      # padding between archives
            continue
        fields = [int(archive[at + 6 + i * 8:at + 14 + i * 8], 16) for i in range(13)]
        size, name_size = fields[6], fields[11]
        start = (at + 110 + name_size + 3) & ~3
        found = archive[at + 110:at + 110 + name_size - 1].decode()
        if found == name:
            return archive[start:start + size]
        at = (start + size + 3) & ~3
    raise ValueError(f"no {name} in the archive")


def recovery_writer(target, directory):
    """The block writer of the recovery root the loader packages bind, as a file on this host:
    taken out of that root's image and checked against the hash the packages carry."""
    import tomllib
    from . import bootcopy
    spec = tomllib.loads(Path(bootcopy.RECOVERY[target]).read_text())
    data = cpio_member(gzip.decompress(Path(spec["inputs"]["initrd"]["path"]).read_bytes()), "sbin/mtd-block-write")
    path = directory / "mtd-block-write"
    path.write_bytes(data)
    require(sha256(path) == bootcopy.tools(target)["writer"], "the recovery root's block writer differs from its manifest")
    return path


# The start chip's kind in the build store's kept chips (xzboot/kept.py), and the number raised by
# hand when this module, release.chip or the NAND codec changes the bytes they lay down.
START_CHIP, START_CHIP_SCHEME = "release-write-start", 1


def start_inputs(args, slots):
    """What the start chip is made of, each by SHA-256: the kept chip's key. Data only; the
    programs that write it (the recovery image, the services' flash-root writer, the emulator)
    are checked by the full suite making it again."""
    return dict(scheme=START_CHIP_SCHEME, laid_out_chip=args.run.record["release_chip"], boot_template=args.run.record["boot_template"],
                present_loader_manifest=sha256(args.run.present_build / "manifest.json"),
                system_volume=args.run.installed_system_volume.name,
                kernel_a_fit=sha256(slots["a"][0]), kernel_b_fit=sha256(slots["b"][0]))


def start_chip(framework, args, out):
    """The chip the cases start from: what the unit holds. Returns (its keeper, its path, a
    record). A selection of cases takes it from the build store when one is kept for the same
    inputs, and makes and keeps it on a miss. A full suite always makes it, and fails if the
    kept one differs: the tools then write other bytes than when it was kept, and the key must
    move (START_CHIP_SCHEME)."""
    for name, value in (("[rollout] present", args.run.present_build), ("[rollout] installed_system_volume", args.run.installed_system_volume)):
        require(value is not None, f"the run file names no {name}")
    # Packaged with the build under test's tools, as the rollout packages what the present loader boots:
    # a published build keeps its ROM image and tools, not the files packaging reads.
    slots = {"a": ensure(args.run.image("installed-release"), args.build), "b": ensure(args.run.image("installed-recovery"), args.build)}
    inputs = start_inputs(args, slots)
    keep = RunDir()
    nand = keep.path / "start.img"
    try:
        record, made = kept.obtain(build_store(), START_CHIP, inputs, nand, fresh=not args.only,
                                   make=lambda into: make_start_chip(framework, args, out, slots, into) | dict(written_by=written_by()))
        require(sha256(nand) == record["chip_sha256"], "the start chip is not the one its record names")
    except kept.Differs as exc:
        keep.close(True)
        raise ValueError(f"{exc}: the programs that write the start chip changed its bytes, or its making is not repeatable. "
                         "Raise START_CHIP_SCHEME so a new entry is kept, and run the targeted checks again") from exc
    except BaseException:
        keep.close(True)
        raise
    return keep, nand, record | dict(kept=kept.key(START_CHIP, inputs), made=made)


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


def make_start_chip(framework, args, out, slots, nand):
    """The start chip made by a machine: the present loader in both copies, the installed system
    volume written from recovery by the services' flash-root writer, the installed images in
    the kernel slots. Returns its record."""
    present = args.run.present_build
    recovery = ensure(args.run.image("recovery"), args.build)
    chip(framework, args, {"image": published_image(present)}, recovery[0], nand, build=present)
    tftp = nand.parent / "tftp"
    (tftp / "xdj").mkdir(parents=True)
    port = free_port()
    store = out / "start-xs-store"
    store.mkdir(parents=True, exist_ok=True)               # made here: xs is to refuse a store that does not exist
    volume = args.run.installed_system_volume
    ubi = partition("ubi", args.build)
    first, last = ubi["offset"] // PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE - 1
    with guest(framework, args, nand, out / "start-boot", tftp, port) as (console, qmp, void):
        qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value="clear;" + ";".join(
            f"fail {op} {a}-{b} times=always" for a, b in ((0, first - 1), (last + 1, 131071)) for op in ("program", "erase")))
        to_recovery(framework, args, console, void.parent, port, tftp, recovery)
        review = flashroot(port, "plan", volume, out / "start-plan-flashroot.json", store)
        require(review.get("operation") == "update", f"the release chip is not laid out for an update: {review.get('operation')}")
        done = flashroot(port, "update", volume, out / "start-update-flashroot.json", store, timeout=3000)
        require(done.get("passed") and done.get("image_sha256") == volume.name, "the installed system volume was not put into the chip")
        require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the update wrote outside the ubi partition")
        qmp.cmd("stop")
    for name, fit in slots.items():
        put_payload(framework["nandpack"], nand, *SLOTS[name], fit[0].read_bytes())
    return dict(present=json.loads((present / "manifest.json").read_text())["build_id"], system_volume=volume.name,
                kernel_a_fit_sha256=sha256(slots["a"][0]), kernel_b_fit_sha256=sha256(slots["b"][0]),
                kernel_a_image=slots["a"][1]["image_id"], chip_sha256=sha256(nand))


def outside_ubi(path, build):
    """A chip's raw cells (a file, or the bytes) without the ubi partition."""
    ubi = partition("ubi", build)
    u0, u1 = ubi["offset"] // PAGE * RAW_PAGE, (ubi["offset"] + ubi["bytes"]) // PAGE * RAW_PAGE
    cells = bytes(path) if isinstance(path, (bytes, bytearray)) else Path(path).read_bytes()
    return cells[:u0] + cells[u1:]


def release_guard(steps, build):
    """The write guard while a release writes a loader: its package's blocks, and the ubi
    partition, where the release has config and data mounted read-write."""
    ubi = partition("ubi", build)
    return guard_rows(list(steps) + [dict(offset=ubi["offset"], bytes=ubi["bytes"])], 0)


def from_flash(framework, args, console, void, port, start, image, loader=None):
    """Nothing served: the loader reads kernel_a and the installed release runs. Returns the
    machine and what the console said. `loader`: text the loader must say (its build)."""
    console.until(MOUNTED, args.seconds + 90, start)
    console.until(INIT, 30, start)
    text = console.data[start:].decode(errors="replace")
    require("XZ_NETWORK_BOOT_FAILED" in text and "read from kernel_a" in text, "the loader did not go on to kernel_a with nothing served")
    require(loader is None or loader in text, f"the loader that started is not the one expected: no {loader!r}")
    machine = wait_ssh(framework, void.parent, port, args.seconds)
    rc, line = machine.ssh("cat /proc/cmdline")
    words = line.split()
    require(rc == 0 and "zlktr.image=" + image in words and names_source(words, "nand-a") and "dev" in words and "root=ubi0:system" in words,
            f"the machine is not running the installed release from kernel_a: {line.strip()}")
    return machine, text


def held_uptime(machine):
    """The guest's uptime in seconds, read with no deck program running."""
    rc, out = machine.ssh("pidof deck || echo none; cat /proc/uptime")
    lines = out.strip().splitlines()
    require(rc == 0 and len(lines) == 2 and lines[0] == "none", f"the deck did not stay held: {out.strip()[-200:]}")
    return float(lines[1].split()[0])


def hold_deck(machine):
    """The supervisor told to hold its program, and the program stopped: as the sitting does.
    Returns the guest's uptime then."""
    rc, out = machine.ssh(f"touch {HOLD_FILE} && (kill $(pidof deck) 2>/dev/null; true) && "
                          "i=0; while pidof deck >/dev/null && [ $i -lt 30 ]; do i=$((i + 1)); sleep 1; done; pidof deck || echo none")
    require(rc == 0 and out.strip().splitlines()[-1] == "none", f"the deck did not stay stopped under the hold: {out.strip()[-200:]}")
    return held_uptime(machine)


# The guard on a wait for the machine's writer or the plan's wait to show: seconds of the
# machine's clock.
SHOWN_SECONDS = 600


@contextmanager
def runner_lines(argv, log, seconds=HUNG_HOST_SECONDS, **popen):
    """A services runner started in a group of its own, its output given line by line as it
    says it. On leaving, however that happens, the group is ended at once (the host's writer
    and its connection), the runner reaped and what it said written to `log`. A runner that
    says nothing for `seconds` of the host's clock while a line is waited for is ended, which
    ends the lines: the bound for a machine that has stopped."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True, **popen)
    seen = []

    def end():
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass                                    # the group is already gone: the runner ended by itself

    def lines():
        while True:
            silent = threading.Timer(seconds, end)
            silent.start()
            try:
                line = process.stdout.readline()
            finally:
                silent.cancel()
            if not line:
                return
            seen.append(line)
            yield line

    try:
        yield lines()
    finally:
        end()
        process.wait(10)
        process.stdout.close()
        Path(log).write_text("".join(seen))


def lost_connection(machine, port, loader, directory, steps, writer=None):
    """The host's writer killed with its connection inside copy 1's second step, the machine's
    block writer held there; the next plan must wait for that writer, which then writes its
    block. `writer`: the staged writer's file, from a release. Returns what was found."""
    first = next(i for i, s in enumerate(steps) if s["kind"] == "firmware")
    # A named fault: the staged block of copy 1's second step is slow to read. Once every
    # block is staged and checked (the first step is done), that file becomes a pipe with
    # no writer, so the step's block writer waits on it, before its erase, until the
    # bytes are let through. The connection is lost with that step under way.
    staged = f"/tmp/xs-loader/step-{first + 1}"
    argv = delivery_argv(port, "install", loader, directory / "install-lost.json", writer=writer)
    with runner_lines(argv, directory / "install-lost.log", cwd=XS.parents[2], env=runner_env(directory / "install-lost.json")) as lines:
        last = ""
        for last in lines:
            if last.startswith("Verified step 0:"):
                rc, said = machine.ssh(f"(mv {staged}.raw {staged}.real && busybox mkfifo {staged}.raw && echo held) 2>&1")
                require(said.strip() == "held", f"the staged block could not be held: {said}")
            if last.startswith(f"Verified step {first}:"):
                break
        require(last.startswith(f"Verified step {first}:"), f"the write did not reach copy 1's first block: {last.strip()[-300:]}")
        guard = Guard(SHOWN_SECONDS)
        while machine.ssh(f"p=$(pidof mtd-block-write) && busybox grep -c step-{first + 1}.raw /proc/$p/cmdline")[1].strip() != "1":
            require(not guard.passed(), f"no block writer started for copy 1's second block in {guard.said()}")
            time.sleep(1)
    require(machine.ssh("pidof mtd-block-write || echo none")[1].strip() != "none", "the writer on the machine ended with the connection before it was let go")
    plan = subprocess.Popen(delivery_argv(port, "plan", loader, directory / "plan-after-lost.json", writer=writer), cwd=XS.parents[2],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                            env=runner_env(directory / "plan-after-lost.json"))
    try:
        # The plan's wait is a loop on the machine that ends when no writer runs: seen
        # there, with the writer still held, it is the plan waiting and nothing else.
        guard = Guard(SHOWN_SECONDS)
        while machine.ssh("busybox ps | busybox grep -c '[w]hile pidof'")[1].strip() == "0":
            require(plan.poll() is None and not guard.passed(), "the plan did not wait for the writer still on the machine")
            time.sleep(1)
        machine_wait(10)                                    # the plan is watched still waiting, for 10 s of the machine's clock
        require(plan.poll() is None and machine.ssh("busybox ps | busybox grep -c '[w]hile pidof'")[1].strip() != "0", "the plan stopped waiting with the writer still on the machine")
        machine.ssh(f"nohup sh -c 'cat {staged}.real >{staged}.raw' >/dev/null 2>&1 &")
        guarded(plan, 600, "the plan after the lost connection")
        log = plan.communicate(timeout=10)[0]
    finally:
        if plan.poll() is None:
            os.killpg(plan.pid, signal.SIGKILL)
    (directory / "plan-after-lost.log").write_text(log)
    require(plan.returncode == 0, f"the plan after the lost connection failed: {log[-300:]}")
    review = json.loads((directory / "plan-after-lost.json").read_text())
    require(machine.ssh("pidof mtd-block-write || echo none")[1].strip() == "none", "a block writer is still running on the machine after the plan waited for it")
    require(not review["installed"] and review["resumed"], f"the lost write is not where it can be resumed: {review}")
    # Held in step first + 1 and let go, the writer wrote that block: first + 2 steps done.
    require((review["done"], review["partial"]) == (first + 2, False), f"the held writer did not finish step {first + 1}: {review}")
    lost = dict(killed_inside_step=first + 1, done=review["done"], partial=review["partial"], remaining=len(review["steps"]))
    return lost


def release_write(framework, args, info, base, out, case):
    from . import bootcopy
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / "nand.img"
    result = dict(case=case, status="failed", steps=[])
    cut = {"release-write-cut-firmware": "firmware", "release-write-cut-fcb": "fcb"}.get(case)
    try:
        nxt = args.build
        recovery = ensure(args.run.image("recovery"), nxt)
        installed = ensure(args.run.image("installed-release"), nxt)[1]["image_id"]
        banner = f"Build: {info['manifest']['build_id']}\r"
        shutil.copyfile(base, nand)
        nand.chmod(0o644)
        begin = run.path / "start.img"
        shutil.copyfile(nand, begin)
        writer = recovery_writer("emulator", run.path)
        result.update(next=info["manifest"]["build_id"], writer_sha256=sha256(writer))
        port = free_port()
        tftp = run.path / "tftp"
        (tftp / "xdj").mkdir(parents=True)
        loader, back = directory / "copy1", directory / "restore-copy1"

        def note(text):
            result["steps"].append(text)
            print(f"  {case}: {text}", flush=True)

        def prepare(machine, console):
            """From the running release: the deck held, the capture, the packages (once)."""
            held = hold_deck(machine)
            if not loader.exists():
                snapshot = directory / "capture-copy1"
                delivery(port, "capture", snapshot, directory / "capture-copy1.json")
                manifest = bootcopy.install(framework, nxt, 1, snapshot, loader, "emulator")
                require(manifest["steps"], "copy 1 already holds the build under test")
                bootcopy.restore(framework, nxt, 1, snapshot / "boot.raw", forward_state(snapshot, loader, "boot", directory / "after-copy1"),
                                 back, "emulator")
            return held, json.loads((loader / "manifest.json").read_text())

        boots = 1
        with guest(framework, args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            def refused():
                return qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail")

            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=release_guard([], nxt))
            machine, text = from_flash(framework, args, console, void, port, 0, installed)
            require(banner not in text, "the starting loader is already the build under test")
            note("power-on with nothing served: the present loader started the installed release from kernel_a")
            held, manifest = prepare(machine, console)
            steps = manifest["steps"]
            guard = release_guard(steps, nxt)

            if case == "release-write-refused":
                refusals = result["refusals"] = {}

                def refusal(name, why, path=loader, operation="install", tool=writer, before=None, after=None):
                    if before:
                        machine.ssh(before)
                    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard)
                    done = delivery(port, operation, path, directory / f"refused-{name}.json", check=False, writer=tool, timeout=600)
                    log = (directory / f"refused-{name}.log").read_text()
                    if after:
                        machine.ssh(after)
                    require(done["returncode"] != 0 and why in log, f"{name}: not refused with {why!r}: {log[-300:]}")
                    refusals[name] = why

                snapshot = directory / "capture-copy1"
                second = directory / "copy2"
                bootcopy.install(framework, nxt, 2, snapshot, second, "emulator")
                other = run.path / "other-writer"
                other.write_bytes(writer.read_bytes() + b"\0")
                refusal("deck-not-held", "the supervisor is not holding the deck", before=f"rm {HOLD_FILE}; sleep 3", after=f"touch {HOLD_FILE}; kill $(pidof deck); sleep 2")
                refusal("copy-2", "only copy 1 is written from it", path=second)
                refusal("other-writer", "the writer named differs from qualified input", tool=other)
                refusal("no-writer", "name the recovery build's with --writer", tool=None)
                refusal("named-restart", "a named restart is recovery's", operation="restart")
                qmp.cmd("stop")
                require(refused() == 0, "a refused write reached the chip")
                require(outside_ubi(nand, nxt) == outside_ubi(begin, nxt), "a refused write changed the chip outside the ubi partition")
                note(f"refused, with nothing written: {', '.join(refusals)}")
                result["status"] = "passed"
                return result

            if case == "release-write-admitted":
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard)
                # The host's writer is ended at its first verified step. Before each step it reads the
                # whole boot partition from the machine, so the second step's block writer has not
                # started when the line is read here; the chip, compared below, says so.
                log = directory / "install-first.log"
                with runner_lines(delivery_argv(port, "install", loader, directory / "install-first.json", writer=writer), log, cwd=XS.parents[2],
                                  env=runner_env(directory / "install-first.json")) as lines:
                    verified = any(line.startswith("Verified step 0:") for line in lines)
                require(verified, f"the release's write did not verify its first step: {log.read_text()[-300:]}")
                review = delivery(port, "plan", loader, directory / "plan-after-first.json", writer=writer, timeout=600)
                require(review["admission"] == "release" and not review["installed"] and review["resumed"] and (review["done"], review["partial"]) == (1, False),
                        f"after its first step the write is not at step 1, to be resumed: {review}")
                rc, said = machine.ssh("pidof mtd-block-write || echo none; pidof deck || echo none")
                require(rc == 0 and said.split() == ["none", "none"], f"a block writer or the deck is running after the first step: {said.strip()[-200:]}")
                text = console.data.decode(errors="replace")
                require(text.count(LOADER_BANNER) == 1 and "Kernel panic" not in text, "the release reset or panicked during the write")
                qmp.cmd("stop")
                require(refused() == 0, "the write touched a block its package did not declare")
                expected = apply_steps(begin.read_bytes(), steps, package_sources(loader), 1)
                require(outside_ubi(nand, nxt) == outside_ubi(expected, nxt), "after the first step the chip is not the start with that one block written")
                result["admitted"] = dict(kind=steps[0]["kind"], offset=steps[0]["offset"], remaining=len(review["steps"]))
                note(f"admitted from the release, the recovery writer staged: the first step ({steps[0]['kind']} at {steps[0]['offset']:#x}) written and read back; "
                     f"the chip is the start with that one block changed, and the plan finds the write at step 1 with {len(review['steps'])} left")
                result["status"] = "passed"
                return result

            if cut:
                # The power lost inside one block: copy 1's second block, or the write's first
                # step, the redirect of an FCB block to copy 2 (the other three still name copy 1).
                step = [s for s in steps if s["kind"] == "firmware"][1] if cut == "firmware" else steps[0]
                require(cut == "firmware" or step["kind"] == "fcb-redirect", f"the write's first step is not an FCB redirect: {step['kind']}")
                rule = f"cut program {step['offset'] // PAGE + (1 if cut == 'firmware' else 0)} keep=64"
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard + ";" + rule)
                delivery(port, "install", loader, directory / "install-cut.json", check=False, writer=writer, timeout=600, cut_console=console)
                require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-cut") == 1, "the power cut did not fire exactly once")
                require(refused() == 0, "the cut write touched a block its package did not declare")
                result["cut"] = dict(kind=step["kind"], offset=step["offset"], rule=rule)
                note(f"power lost inside the {step['kind']} block at {step['offset']:#x}, the write under way from the release")
            else:
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard)
                began = machine_seconds()
                delivery(port, "plan", loader, directory / "plan-copy1.json", writer=writer, timeout=600)
                done = delivery(port, "install", loader, directory / "install-copy1.json", writer=writer, timeout=600)
                require(done.get("complete") and done.get("protected_unchanged") and refused() == 0, "the copy 1 write from the release failed or touched an undeclared block")
                result["write_seconds"] = round(machine_seconds() - began, 1)
                note(f"copy 1 written from the release by the staged recovery writer ({len(steps)} blocks, {result['write_seconds']} s of the machine's clock)")

            if not cut:
                restarted(framework, args, console, qmp, void, port, tftp, recovery, banner, machine, held, result, note)
                # Copy 2 from recovery, as rehearsed in the rollout, then both copies back.
                snapshot = directory / "capture-copy2"
                delivery(port, "capture", snapshot, directory / "capture-copy2.json")
                second, back2 = directory / "copy2", directory / "restore-copy2"
                manifest = bootcopy.install(framework, nxt, 2, snapshot, second, "emulator")
                bootcopy.restore(framework, nxt, 2, snapshot / "boot.raw", forward_state(snapshot, second, "boot", directory / "after-copy2"), back2, "emulator")
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard_rows(manifest["steps"], 0))
                delivery(port, "plan", second, directory / "plan-copy2.json", timeout=600)
                delivery(port, "install", second, directory / "install-copy2.json", timeout=600)
                require(refused() == 0, "the copy 2 write touched a block its package did not declare")
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
                start = len(console.data)
                delivery(port, "restart", second, directory / "restart-copy2.json", mode="secondary")
                console.until(b"Not backgrounding", args.seconds + 60, start)
                text = console.data[start:].decode(errors="replace")
                require(banner in text and "zlktr.source=tftp" in text and "failure stops at the console" not in text,
                        "the restart naming the second copy did not run the new loader from copy 2")
                wait_ssh(framework, void.parent, port, args.seconds)
                note(f"copy 2 written from recovery ({len(manifest['steps'])} blocks); a restart naming it ran the new loader, which fetched recovery")
                for copy, package in ((2, back2), (1, back)):
                    steps = json.loads((package / "manifest.json").read_text())["steps"]
                    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard_rows(steps, 0))
                    delivery(port, "plan", package, directory / f"plan-restore-copy{copy}.json", timeout=600)
                    delivery(port, "restore", package, directory / f"restore-copy{copy}.json", timeout=600)
                    require(refused() == 0, f"the restore of copy {copy} touched a block its package did not declare")
                qmp.cmd("stop")
                require(outside_ubi(nand, nxt) == outside_ubi(begin, nxt), "after both restores the chip differs from the start outside the ubi partition")
                result["restored_outside_ubi_sha256"] = sha256_bytes(outside_ubi(nand, nxt))
                note("both copies restored from recovery: outside the ubi partition the chip is byte for byte the start")

        if cut:
            # The power comes back with nothing served: a loader must start the release again.
            boots += 1
            with guest(framework, args, nand, directory / f"boot-{boots}", tftp, port) as (console, qmp, void):
                def refused():
                    return qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail")

                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=release_guard([], nxt))
                machine, text = from_flash(framework, args, console, void, port, 0, installed)
                result["cut"]["started"] = "the build under test" if banner in text else "the present loader"
                note(f"power back, nothing served: {result['cut']['started']} started the installed release from kernel_a")
                held, manifest = prepare(machine, console)
                qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=release_guard(manifest["steps"], nxt))
                review = delivery(port, "plan", loader, directory / "plan-after-cut.json", writer=writer, timeout=600)
                require(not review["installed"] and review["resumed"], f"the cut write is not where it can be resumed: {review}")
                done = delivery(port, "install", loader, directory / "install-resumed.json", writer=writer, timeout=600)
                require(done.get("complete") and refused() == 0, "the same package did not finish the cut write")
                result["cut"].update(done=review["done"], partial=review["partial"])
                note(f"the same package, from the release, finished the write from step {review['done']}")
                restarted(framework, args, console, qmp, void, port, tftp, recovery, banner, machine, held, result, note)
            result["status"] = "passed"
            return result

        boots += 1
        (tftp / B_BOOT_FILE).unlink()
        with guest(framework, args, nand, directory / f"boot-{boots}", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=release_guard([], nxt))
            machine, text = from_flash(framework, args, console, void, port, 0, installed)
            require(banner not in text, "the restored chip still starts the build under test")
            note("power-on with nothing served: the present loader starts the installed release again")
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result


def restarted(framework, args, console, qmp, void, port, tftp, recovery, banner, machine, held, result, note):
    """The release, its deck held for longer than the watchdog's period, restarted the ordinary
    way with the boot server answering: the new loader says its build, is entered as the first
    copy and fetches recovery by itself."""
    # The hold is read on the guest's own uptime; the wait for it is on the machine's clock.
    now = held_uptime(machine)
    while now - held < HELD_SECONDS:
        require(now >= held, "the guest's uptime went back: the release restarted with its deck held")
        machine_wait(HELD_SECONDS - (now - held))
        now = held_uptime(machine)
    text = console.data.decode(errors="replace")
    require(text.count(LOADER_BANNER) == 1 and "Kernel panic" not in text, "the release reset or panicked with its deck held")
    result["held_seconds"] = round(now - held)
    note(f"the deck held for {result['held_seconds']} s of the guest's uptime: no reset, the watchdog kicked by the supervisor")
    new_loader(framework, args, console, qmp, void, port, tftp, recovery, banner, machine)
    note("an ordinary restart of the release: the new loader, entered as the first copy, said its build and fetched recovery from the boot host")


def new_loader(framework, args, console, qmp, void, port, tftp, recovery, banner, machine, locked=None):
    """An ordinary restart of the machine with the boot server answering: the build under test
    starts as the first copy, says its build and fetches recovery by itself; nothing is written
    on the way to what `locked` names: by default the loader and the kernel slots, which is what
    a release with its volumes mounted leaves alone. Returns the machine, in recovery."""
    tftp_put(tftp, B_BOOT_FILE, recovery[0])
    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=locked or "clear;" + ";".join(
        f"fail {op} {a}-{b} times=always" for a, b in ((0, SLOTS['b'][0] // PAGE + SLOTS['b'][1] // PAGE - 1),) for op in ("program", "erase")))
    start = len(console.data)
    machine.ssh("nohup sh -c 'sleep 1; reboot' >/dev/null 2>&1 &")
    console.until(b"Not backgrounding", args.seconds + 90, start)
    text = console.data[start:].decode(errors="replace")
    require(banner in text and text.count(LOADER_BANNER) == 1, "the restart did not run the build under test")
    require("failure stops at the console" in text, "the new loader was not entered as the first copy")
    require("zlktr.source=tftp" in text and text.count("sha256+ OK") == 3, "the new loader did not fetch and verify recovery by itself")
    require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the restart wrote to what it must leave alone")
    recovered = wait_ssh(framework, void.parent, port, args.seconds)
    rc, line = recovered.ssh("cat /proc/cmdline")
    require(rc == 0 and "recovery" in line.split() and "zlktr.image=" + recovery[1]["image_id"] in line.split(), "the new loader started another image than recovery")
    return recovered


def install_lost(framework, args, info, base, out, case):
    """loader-install-lost: see the module's text."""
    from . import bootcopy
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / "nand.img"
    result = dict(case=case, status="failed", steps=[])
    try:
        nxt = args.build
        recovery = ensure(args.run.image("recovery"), nxt)
        banner = f"Build: {info['manifest']['build_id']}\r"
        shutil.copyfile(base, nand)
        nand.chmod(0o644)
        begin = run.path / "start.img"
        shutil.copyfile(nand, begin)
        port = free_port()
        tftp = run.path / "tftp"
        (tftp / "xdj").mkdir(parents=True)
        loader = directory / "copy1"

        def note(text):
            result["steps"].append(text)
            print(f"  {case}: {text}", flush=True)

        with guest(framework, args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            machine = to_recovery(framework, args, console, void.parent, port, tftp, recovery)
            require(banner not in console.data.decode(errors="replace"), "the starting loader is already the build under test")
            note("power-on with the boot server answering: the present loader fetched recovery")
            snapshot = directory / "capture-copy1"
            delivery(port, "capture", snapshot, directory / "capture-copy1.json")
            steps = bootcopy.install(framework, nxt, 1, snapshot, loader, "emulator")["steps"]
            require(steps, "copy 1 already holds the build under test")
            after = package_sources(loader)["after"]
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=guard_rows(steps, 0))
            lost = result["lost"] = lost_connection(machine, port, loader, directory, steps)
            note(f"the host's writer killed inside step {lost['killed_inside_step']}, the machine's block writer held: the plan waited for it, and the machine is at step "
                 f"{lost['done']}, {lost['remaining']} steps left")
            done = delivery(port, "install", loader, directory / "install-resumed.json", timeout=600)
            require(done.get("complete") and done.get("protected_unchanged"), "the same package did not finish the lost write")
            require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the write touched a block its package did not declare")
            note("the same package, from recovery, finished the write")
            new_loader(framework, args, console, qmp, void, port, tftp, recovery, banner, machine, locked=LOCKED)
            note("a restart: the new loader, entered as the first copy, said its build and fetched recovery from the boot host")
            qmp.cmd("stop")
            require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "recovery, started by the new loader, tried to write the chip")
            # Recovery mounts nothing from the chip, so the whole chip is compared, the ubi partition with it.
            expected = bytearray(begin.read_bytes())
            expected[:len(after)] = after
            require(nand.read_bytes() == bytes(expected), "the chip is not the start with the package's boot partition")
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result
