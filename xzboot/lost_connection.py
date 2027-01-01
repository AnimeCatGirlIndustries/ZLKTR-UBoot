"""loader-install-lost: loader copy 1 written from recovery, the connection lost inside a step.

The present loader, in both copies, fetches recovery. The services writer,
started from this host, is killed with its connection while the machine's block writer is held
inside a step. The next plan must wait for that writer, which then writes its block; the same
package finishes the write, and a restart runs the new loader. The whole chip is then the start
with the package's blocks.
"""
import json
import time

from . import services
from .boot import build_line, ran, to_recovery
from .chip import chip
from .contract import require
from .emulator import Case, Guard, allow, answered, free_port, guarded, guest, machine_wait, refused
from .writes import prepare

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


def lost_connection(machine, port, package, directory):
    """The host's writer killed with its connection inside copy 1's second step, the machine's
    block writer held there; the next plan must wait for that writer, which then writes its
    block. Returns what was found."""
    loader = package.path
    first = next(i for i, s in enumerate(package.manifest["steps"]) if s["kind"] == "firmware")
    # A named fault: the staged block of copy 1's second step is slow to read. Once every
    # block is staged and checked (the first step is done), that file becomes a pipe with
    # no writer, so the step's block writer waits on it, before its erase, until the
    # bytes are let through. The connection is lost with that step under way.
    staged = f"/tmp/xs-loader/step-{first + 1}"
    out = directory / "install-lost.json"
    with services.started(services.argv(port, "bootloader", "install", loader, out), out) as install:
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
    out, log = directory / "plan-after-lost.json", directory / "plan-after-lost.log"
    with services.started(services.argv(port, "bootloader", "plan", loader, out), out) as plan:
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
    review = json.loads(out.read_text())
    require(not running(machine, "mtd-block-write"), "a block writer is still running on the machine after the plan waited for it")
    require(not review["installed"] and review["resumed"], f"the lost write is not where it can be resumed: {review}")
    # Held in step first + 1 and let go, the writer wrote that block: first + 2 steps done.
    require((review["done"], review["partial"]) == (first + 2, False), f"the held writer did not finish step {first + 1}: {review}")
    return dict(killed_inside_step=first + 1, done=review["done"], partial=review["partial"], remaining=len(review["steps"]))


def reboots(machine):
    """An ordinary restart asked of the machine."""
    rc, boot = answered(machine, "cat /proc/sys/kernel/random/boot_id")
    require(rc == 0 and boot, "the machine's boot could not be read")
    # Asked of this boot only: asked again after a lost answer, the system the restart started leaves it.
    answered(machine, f"[ $(cat /proc/sys/kernel/random/boot_id) = {boot} ] && {{ nohup sh -c 'sleep 1; reboot' >/dev/null 2>&1 & }}")


def install_lost(args, out, name):
    """Copy 1 written from recovery with the connection lost inside a step: the plan waits for the
    machine's own writer, the same package finishes, and a restart runs the new loader."""
    with Case(out, name) as case:
        chip(args, case.nand, args.run.present_build, args.run.present_build)
        begin = case.nand.read_bytes()
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port) as (console, qmp, _):
            machine = to_recovery(args, console, port, case.tftp, args.package)
            ran(console.data.decode(errors="replace"), build_line(args.run.present_build))
            package, _ = prepare(args, port, 1, case.directory)
            allow(qmp, package.guard())
            lost = case.result["lost"] = lost_connection(machine, port, package, case.directory)
            case.note(f"the host's writer killed inside step {lost['killed_inside_step']}, the machine's block writer held: the plan waited for it, and the machine is at step "
                      f"{lost['done']}, {lost['remaining']} steps left")
            done = package.run(port, "install", case.directory)
            require(done.get("complete") and done.get("protected_unchanged"), "the same package did not finish the lost write")
            require(refused(qmp) == 0, "the write touched a block its package did not declare")
            case.note("the same package, from recovery, finished the write")
            allow(qmp)
            start = len(console.data)
            reboots(machine)
            to_recovery(args, console, port, case.tftp, args.package, start)
            ran(console.data[start:].decode(errors="replace"), build_line(args.build))
            case.note("a restart: the new loader, entered as the first copy, said its build and fetched recovery from the boot host")
            qmp.cmd("stop")
            # Recovery mounts nothing from the chip, so the whole chip is compared, the ubi partition with it.
            require(refused(qmp) == 0 and case.nand.read_bytes() == package.written(begin), "the chip is not the start with the package's blocks")
    return case.result
