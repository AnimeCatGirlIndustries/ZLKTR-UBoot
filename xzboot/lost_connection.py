"""loader-install-lost: loader copy 1 written from recovery, the connection lost inside a step.

From the start chip (start_chip.py) the present loader fetches recovery. The services writer,
started from this host, is killed with its connection while the machine's block writer is held
inside a step. The next plan must wait for that writer, which then writes its block; the same
package finishes the write, and a restart runs the new loader. The whole chip is then the start
with the package's boot partition.
"""
import json
import shutil
import time
import traceback

from . import bootcopy
from .contract import require
from .emulator import B_BOOT_FILE, Guard, RunDir, answered, free_port, guarded, guest, machine_wait, runner, tftp_put
from .fit import XS, ensure
from .installation import LOCKED, delivery, delivery_argv, guard_rows, package_sources, runner_env, to_recovery, wait_ssh
from .release import LOADER_BANNER
from .start_chip import start_chip

CASE = "loader-install-lost"
# The guards, in seconds of the machine's clock: a wait for the machine's writer or the plan's
# wait to show, and a runner that says nothing between two lines.
SHOWN_SECONDS = 600
SILENT_SECONDS = 600


def running(machine, program):
    """Whether `program` runs on the machine."""
    rc, said = answered(machine, f"pidof {program} || echo none")
    require(rc == 0 and said, f"the machine did not say whether {program} runs: {rc} {said!r}")
    return said != "none"


def plans_waiting(machine):
    """How many plans wait on the machine for a block writer to end: their loop, seen there."""
    rc, said = answered(machine, "busybox ps | busybox grep -c '[w]hile pidof'")
    require(rc in (0, 1) and said.isdigit(), f"the machine's processes could not be read: {rc} {said!r}")
    return int(said)


def hold_block(staged):
    """The command that keeps a staged block's bytes as `.real` and puts a pipe in its place,
    which its writer then waits on. Run again after any part of itself, it ends the same: the
    bytes get their second name once and the pipe takes the first in one step."""
    return (f"[ -p {staged}.raw ] || {{ busybox mkfifo {staged}.pipe; busybox ln {staged}.raw {staged}.real; mv -f {staged}.pipe {staged}.raw; }} 2>&1; "
            f"[ -p {staged}.raw ] && [ -f {staged}.real ] && echo held")


def lost_connection(machine, port, loader, directory, steps):
    """The host's writer killed with its connection inside copy 1's second step, the machine's
    block writer held there; the next plan must wait for that writer, which then writes its
    block. Returns what was found."""
    first = next(i for i, s in enumerate(steps) if s["kind"] == "firmware")
    # A named fault: the staged block of copy 1's second step is slow to read. Once every
    # block is staged and checked (the first step is done), that file becomes a pipe with
    # no writer, so the step's block writer waits on it, before its erase, until the
    # bytes are let through. The connection is lost with that step under way.
    staged = f"/tmp/xs-loader/step-{first + 1}"
    argv = delivery_argv(port, "install", loader, directory / "install-lost.json")
    with runner(argv, directory / "install-lost.log", cwd=XS.parents[2], env=runner_env(directory / "install-lost.json")) as install:
        last = ""
        for last in install.lines(SILENT_SECONDS, "the write"):
            if last.startswith("Verified step 0:"):
                rc, said = answered(machine, hold_block(staged))
                require(said.endswith("held"), f"the staged block could not be held: {said}")
            if last.startswith(f"Verified step {first}:"):
                break
        require(last.startswith(f"Verified step {first}:"), f"the write did not reach copy 1's first block: {last.strip()[-300:]}")
        guard = Guard(SHOWN_SECONDS)
        while answered(machine, f"p=$(pidof mtd-block-write) && busybox grep -c step-{first + 1}.raw /proc/$p/cmdline")[1] != "1":
            require(not guard.passed(), f"no block writer started for copy 1's second block in {guard.said()}")
            time.sleep(1)
    require(running(machine, "mtd-block-write"), "the writer on the machine ended with the connection before it was let go")
    log = directory / "plan-after-lost.log"
    with runner(delivery_argv(port, "plan", loader, directory / "plan-after-lost.json"), log, cwd=XS.parents[2],
                env=runner_env(directory / "plan-after-lost.json")) as plan:
        # The plan's wait is a loop on the machine that ends when no writer runs: seen
        # there, with the writer still held, it is the plan waiting and nothing else.
        guard = Guard(SHOWN_SECONDS)
        while not plans_waiting(machine):
            require(plan.process.poll() is None and not guard.passed(), "the plan did not wait for the writer still on the machine")
            time.sleep(1)
        machine_wait(10)                                    # the plan is watched still waiting, for 10 s of the machine's clock
        require(plan.process.poll() is None and plans_waiting(machine), "the plan stopped waiting with the writer still on the machine")
        answered(machine, f"[ -e {staged}.let ] || {{ touch {staged}.let; nohup sh -c 'cat {staged}.real >{staged}.raw' >/dev/null 2>&1 & }}")
        guarded(plan.process, 600, "the plan after the lost connection")
    require(plan.process.returncode == 0, f"the plan after the lost connection failed: {log.read_text()[-300:]}")
    review = json.loads((directory / "plan-after-lost.json").read_text())
    require(not running(machine, "mtd-block-write"), "a block writer is still running on the machine after the plan waited for it")
    require(not review["installed"] and review["resumed"], f"the lost write is not where it can be resumed: {review}")
    # Held in step first + 1 and let go, the writer wrote that block: first + 2 steps done.
    require((review["done"], review["partial"]) == (first + 2, False), f"the held writer did not finish step {first + 1}: {review}")
    lost = dict(killed_inside_step=first + 1, done=review["done"], partial=review["partial"], remaining=len(review["steps"]))
    return lost


def new_loader(args, console, qmp, port, tftp, recovery, banner, machine):
    """An ordinary restart of the machine with the boot server answering: the build under test
    starts as the first copy, says its build and fetches recovery by itself, writing nothing to
    the chip on the way."""
    tftp_put(tftp, B_BOOT_FILE, recovery[0])
    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
    rc, boot = answered(machine, "cat /proc/sys/kernel/random/boot_id")
    require(rc == 0 and boot, "the machine's boot could not be read")
    start = len(console.data)
    # Asked of this boot only: asked again after a lost answer, the system the restart started leaves it.
    answered(machine, f"[ $(cat /proc/sys/kernel/random/boot_id) = {boot} ] && {{ nohup sh -c 'sleep 1; reboot' >/dev/null 2>&1 & }}")
    console.until(b"Not backgrounding", args.seconds + 90, start)
    text = console.data[start:].decode(errors="replace")
    require(banner in text and text.count(LOADER_BANNER) == 1, "the restart did not run the build under test")
    require("failure stops at the console" in text, "the new loader was not entered as the first copy")
    require("zlktr.source=tftp" in text and text.count("sha256+ OK") == 3, "the new loader did not fetch and verify recovery by itself")
    require(qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail") == 0, "the restart wrote to the chip")
    recovered = wait_ssh(port, args.seconds)
    rc, line = answered(recovered, "cat /proc/cmdline")
    require(rc == 0 and "recovery" in line.split() and "zlktr.image=" + recovery[1]["image_id"] in line.split(), "the new loader started another image than recovery")


def install_lost(args, info, out):
    directory = out / CASE
    directory.mkdir()
    run = RunDir()
    nand = run.path / "nand.img"
    result = dict(case=CASE, status="failed", steps=[])
    try:
        nxt = args.build
        recovery = ensure(args.run.image("recovery"), nxt)
        banner = f"Build: {info['manifest']['build_id']}\r"
        result["start"] = start_chip(args, directory, nand)
        begin = run.path / "start.img"
        shutil.copyfile(nand, begin)
        port = free_port()
        tftp = run.path / "tftp"
        (tftp / "xdj").mkdir(parents=True)
        loader = directory / "copy1"

        def note(text):
            result["steps"].append(text)
            print(f"  {CASE}: {text}", flush=True)

        with guest(args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=LOCKED)
            machine = to_recovery(args, console, port, tftp, recovery)
            require(banner not in console.data.decode(errors="replace"), "the starting loader is already the build under test")
            note("power-on with the boot server answering: the present loader fetched recovery")
            snapshot = directory / "capture-copy1"
            delivery(port, "capture", snapshot, directory / "capture-copy1.json")
            steps = bootcopy.install(nxt, 1, snapshot, loader, "emulator")["steps"]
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
            new_loader(args, console, qmp, port, tftp, recovery, banner, machine)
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
        print(f"{result['status'].upper()}: {CASE}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result
