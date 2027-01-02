"""The writers end to end: a loader copy or a kernel slot written from recovery and put back, a write cut by a power
failure and one refused, and every state a cut can leave. Everything starts from the loader the unit holds."""
import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from . import bootcopy, services, slot, states
from .boot import BANNER, build_line, ran, restart, stop_loader, to_recovery, unwritten, verified
from .chip import chip
from .contract import PAGE, published_image, require
from .emulator import Case, Machine, allow, answered, except_pages, free_port, guest, refused
from .fit import ensure
from .nand import BOOT_SIZE, COPY_PAGES, COPY_SIZE, COPY_STARTS, ERASE, FCB_PAGES, RAW_BLOCK, RAW_PAGE, SLOTS, driver_view, firmware_payload, physical, raw, update_fcb
from .published import ENV
from .slot import digest, forward_state
from .unattended import slot_order, slot_said, whole


@dataclass
class Package:
    """A package the services' writer takes: for a loader copy (1, 2) or a kernel slot ("a", "b")."""
    target: object
    path: Path
    manifest: dict

    @property
    def tool(self):
        return "slot" if self.target in SLOTS else "bootloader"

    def blocks(self):
        """(raw offset in the chip, the block's bytes there) of each step, in the order written."""
        if self.target in SLOTS:
            after = physical((self.path / f"kernel_{self.target}-after.raw").read_bytes())
            return [(raw(a["nand_offset"]), after[raw(a["offset"]):][:RAW_BLOCK]) for a in self.manifest["actions"]]
        images = {name: physical((self.path / file["file"]).read_bytes()) for name, file in self.manifest["files"].items() if name in ("after", "redirect")}
        return [(raw(s["offset"]), images[s["source"]][raw(s["offset"]):][:RAW_BLOCK]) for s in self.manifest["steps"]]

    def guard(self):
        """The write guard that lets through only the blocks the package declares."""
        first = {at // RAW_PAGE for at, _ in self.blocks()}
        return except_pages([(page, page + 63) for page in first])

    def written(self, chip, steps=None):
        """A chip's bytes after the package's first `steps` steps, or all."""
        state = bytearray(chip)
        for at, block in self.blocks()[:steps]:
            state[at:at + RAW_BLOCK] = block
        return bytes(state)

    def run(self, port, operation, directory, cut=None):
        """The services' writer on this package: plan, install or restore."""
        return services.run(port, self.tool, operation, self.path, directory / f"{operation}-{self.path.name}.json", cut=cut)


def prepare(args, port, target, directory, fit=None):
    """A fresh capture, the package that writes `target` (the build under test, or `fit`, a FIT package's directory), and the package that puts
    back what the capture holds, made now, against the state the write will leave. Returns (forward, back)."""
    name = f"kernel_{target}" if target in SLOTS else f"copy{target}"
    snapshot, forward, back = (directory / f"{what}-{name}" for what in ("capture", "install", "restore"))
    services.run(port, "bootloader", "capture", snapshot, directory / f"capture-{name}.json")
    if target in SLOTS:
        made = slot.install(args.build, target, fit, snapshot, forward)
        slot.restore(args.build, target, snapshot / f"{name}.raw", forward_state(snapshot, forward, name, directory / f"after-{name}"), back, "emulator")
    else:
        made = bootcopy.install(args.build, target, snapshot, forward, "emulator")
        if made["steps"]:
            bootcopy.restore(args.build, target, snapshot / "boot.raw", forward_state(snapshot, forward, "boot", directory / f"after-{name}"), back, "emulator")
    return Package(target, forward, made), Package(target, back, json.loads((back / "manifest.json").read_text())) if back.exists() else None


# What each case writes, and the one fault in it: power cut in the middle of a block, which the same package
# then finishes, or an erase the flash refuses. The writer's full fault matrix is the services project's own test.
WRITE_CASES = {
    "loader-a-install": (1, None), "loader-a-cut": (1, "cut"), "loader-a-refused": (1, "refused"),
    "loader-install": (2, None), "loader-cut": (2, "cut"), "loader-refused": (2, "refused"),
    "kernel-install": ("b", None), "kernel-cut": ("b", "cut"), "kernel-refused": ("b", "refused"),
}


def fault_at(package, fault):
    """(the step the fault strikes, the emulator's rule for it). The cut falls in the first page programmed of the
    first block that is not an FCB; the refusal on the first block's erase."""
    steps = package.manifest.get("steps") or package.manifest["actions"]
    step = 0 if fault == "refused" else next(i for i, s in enumerate(steps) if s.get("kind") != "fcb-redirect")
    row = package.blocks()[step][0] // RAW_PAGE
    return step, f"cut program {row} keep=64" if fault == "cut" else f"fail erase {row} keep=64"


def present_chip(args, nand):
    """The chip a loader write starts from: what the unit's two copies hold, by the run file. Where that is one loader,
    copy 2 has it a page longer, so that the FCBs name two lengths and the write changes them."""
    one, other = args.run.present_build, args.run.present_second
    chip(args, nand, one, other, two_lengths=one == other)


def write_case(args, out, name):
    """From recovery, which the present loader fetched: both packages made, then the write.

    A whole write: power-on into what was written, its own proof (`proved`), then the restore.
    A cut write: power-on reaches recovery with the chip as the cut left it; the same package finishes, then the restore.
    A refused write stops at that block; power-on reaches recovery with the chip as it was left.
    Every restore puts the whole chip back, byte for byte."""
    target, fault = WRITE_CASES[name]
    present, build = args.run.present_build, args.build
    with Case(out, name) as case:
        kernel = target in SLOTS
        # A slot is written over another image, and read by the build under test in copy 2.
        held = {target: whole(ensure(args.run.image("installed-release"), build))} if kernel else None
        if kernel:
            chip(args, case.nand, present, build, held)
        else:
            present_chip(args, case.nand)
        before = case.keep("before.img")
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port) as (console, qmp, _):
            to_recovery(args, console, port, case.tftp, args.package)
            ran(console.data.decode(errors="replace"), build_line(present))
            forward, back = prepare(args, port, target, case.directory, args.package[0].parent)
            steps = len(forward.blocks())
            require(steps, "the chip already holds what is to be written")
            # The check before the write: the restore's files are its manifest's, and the chip still holds what it puts back.
            review = back.run(port, "plan", case.directory)
            # A loader copy's plan counts its steps too: every one done already, as the cutover asks (docs/cutover.md).
            require(review["written"] if kernel else review["installed"] and review["done"] == len(back.blocks()),
                    "the restore package does not put back what the chip holds before the write")
            struck, rule = fault_at(forward, fault) if fault else (None, None)
            allow(qmp, forward.guard() + (f";{rule}" if fault else ""))
            forward.run(port, "plan", case.directory)
            at = len(console.data)
            # After a cut the machine starts again by itself: the tool's connection is dead, and waiting for it would show
            # nothing. A refused erase the tool must see and end on by itself.
            done = forward.run(port, "install", case.directory, cut=(lambda: fault == "cut" and BANNER.encode() in console.data[at:]) if fault else None)
            qmp.cmd("stop")
            whole_chip, now = before.read_bytes(), case.nand.read_bytes()
            if fault:
                require(done != 0, "the write did not notice its fault")
                fired = {kind: qmp.cmd("qom-get", path="/machine/gpmi", property=f"fault-fired-{kind}") for kind in ("cut", "fail")}
                require(fired == (dict(cut=1, fail=0) if fault == "cut" else dict(cut=0, fail=1)), f"not the one fault meant: {fired}")
                # Every step before the struck one is done; that block may hold anything; nothing else changed.
                expected = bytearray(forward.written(whole_chip, struck))
                block = slice(forward.blocks()[struck][0], forward.blocks()[struck][0] + RAW_BLOCK)
                expected[block] = now[block]
                require(now == bytes(expected), "the writer changed another block, or went on past the fault")
                case.note(f"step {struck + 1} of {steps}: {rule}; the writer stopped there")
            else:
                require(refused(qmp) == 0, "the write touched a block its package did not declare")
                require(now == forward.written(whole_chip), "the chip is not the start with the package's blocks")
                case.note(f"written, {steps} blocks")
            left = case.keep("left.img")
        with guest(args, case.nand, case.directory / "boot-2", case.tftp, port) as (console, qmp, _):
            to_recovery(args, console, port, case.tftp, args.package)
            # Cut in copy 1, the FCBs name copy 2, which still holds its own loader.
            started = build if target == 1 and not fault else args.run.present_second if target == 1 and fault == "cut" else present
            ran(console.data.decode(errors="replace"), build_line(started))
            unwritten(qmp, case, left, "the power-on")
            case.note("power-on: a loader started and fetched recovery; the chip is as the write left it")
            qmp.cmd("cont")
            if fault == "cut":
                allow(qmp, forward.guard())
                forward.run(port, "install", case.directory)
                qmp.cmd("stop")
                require(refused(qmp) == 0 and case.nand.read_bytes() == forward.written(whole_chip), "the same package did not finish the cut write")
                qmp.cmd("cont")
                case.note("the same package finished the cut write")
            if not fault:
                proved(args, case, console, qmp, port, target, forward)
            if fault != "refused":
                allow(qmp, back.guard())
                back.run(port, "restore", case.directory)
                unwritten(qmp, case, before, "the write and its restore")
                case.note("the restore made before the write put back the whole chip, byte for byte")
    return case.result


def proved(args, case, console, qmp, port, target, forward):
    """What a power-on does not show of a write: copy 2 and kernel_b run only after a restart that names copy 2."""
    build = build_line(args.build)
    if target == 2:
        text = restart(args, console, qmp, port, forward.path, "secondary", case.directory / "restart-secondary.json")
        ran(text, build, "secondary")
        verified(text, "tftp")
        ran(restart(args, console, qmp, port, forward.path, "normal", case.directory / "restart-normal.json"), build_line(args.run.present_build))
        case.note("a restart into copy 2 ran the new loader; the next, the present one from copy 1")
    if target in SLOTS:
        # A package for the copy that holds this build already, with nothing to write: it names the restart.
        loader, _ = prepare(args, port, 2, case.directory)
        require(not loader.blocks(), "copy 2 does not hold the build under test")
        case.withdraw()
        text = restart(args, console, qmp, port, loader.path, "secondary", case.directory / "restart-secondary.json")
        ran(text, build, "secondary")
        verified(text, f"nand-{target}")
        require(slot_order(args.info, "secondary")[0] == target and slot_said(target, whole, args.package[0].stat().st_size) in text,
                f"the loader did not read kernel_{target} first")
        case.note(f"a restart into copy 2 with nothing served started recovery from kernel_{target}")


def host_snapshot(nand, directory):
    """What `xs bootloader capture` reads from a chip, taken from the chip file itself."""
    data = nand.read_bytes()
    boot, env = (driver_view(data[raw(at):raw(at + size)]) for at, size in ((0, BOOT_SIZE), (ENV["offset"], ENV["size"])))
    directory.mkdir()
    (directory / "boot.raw").write_bytes(boot)
    (directory / "env.raw").write_bytes(env)
    (directory / "capture.json").write_text(json.dumps(dict(
        layout="mainline GPMI raw data then OOB per page", repeated_reads_equal=True, boot_sha256=digest(boot), env_sha256=digest(env))) + "\n")
    return directory


STATE_CASES = {"loader-states": 2, "loader-a-states": 1}


def copy_states(args, out, name):
    """Every state a cut can leave while the build under test is written over the present loader in one copy starts a
    complete loader, by states.py's model of the ROM; and the captured ROM starts what the model says from one state of each kind."""
    copy, present = STATE_CASES[name], args.run.present_build
    with Case(out, name) as case:
        present_chip(args, case.nand)
        size, original = raw(BOOT_SIZE), case.nand.read_bytes()
        before = original[:size]
        manifest = bootcopy.install(args.build, copy, host_snapshot(case.nand, case.directory / "snapshot"), case.directory / "install", "emulator")
        package = Package(copy, case.directory / "install", manifest)
        require(package.blocks(), "the chip already holds this build: nothing to write")
        # The loaders a state may start, each by its whole image: the present ones and the one written.
        with states.Model({}) as model:
            known = {model.firmware(image, COPY_PAGES[at - 1], bootcopy.fcb_counts(image)[at - 1])[1]: which
                     for which, image, at in (("present", before, 1), ("second", before, 2), ("new", package.written(original)[:size], copy))}
        require(len(known) == 3 and None not in known, "the loaders of the two copies and the new one are not three readable loaders")
        kinds = [step["kind"] for step in manifest["steps"]]
        # A write of copy 1 always rewrites the FCBs; one of copy 2 only where it changes the copy's length.
        same_length = published_image(args.run.present_second)["nand_pages"] == published_image(args.build)["nand_pages"]
        require("fcb" in kinds or copy == 2 and args.run.present_second != present and same_length, "the write changes no FCB: its states say nothing of them")
        classes, failures, total = states.check(before, package.blocks(), kinds, known)
        case.result.update(states=total, failures=failures[:20], classes=[{k: v for k, v in c.items() if k != "image"} for c in classes])
        require(not failures, f"{len(failures)} of {total} interrupted states start no loader: first {failures[:1]}")
        lines = {"present": build_line(present), "second": build_line(args.run.present_second), "new": build_line(args.build)}
        for number, entry in enumerate(classes, 1):
            case.nand.write_bytes(entry["image"] + original[size:])
            with guest(args, case.nand, case.directory / f"boot-{number}") as (console, _, void):
                stop_loader(console, void, args.seconds)
                text = console.data.decode(errors="replace")
            case.note(f"state {entry['example']} ({entry['kind']}): the {entry['starts']} loader is to start")
            ran(text, lines[entry["starts"]])
        case.note(f"{total} states, {len(classes)} kinds booted")
    return case.result


# A page's last two bytes lie past the four ECC blocks (10 + 4 x 525 = 2,110 bytes), and nothing corrects or checks
# them. The loader package has them 0, as the encoder pads a page (they are 0 in the unit's captured stock loader too); the kernel
# programs 2,110 bytes (gpmi-nand.c, `page_size`) and leaves them erased.
ECC_END = 10 + 4 * 525


def kernel_ecc(args, out, name):
    """A loader copy given to the kernel as plain data, which makes the error correction itself, leaves on the chip the
    bits the loader package holds, but for the two bytes of a page that no ECC block covers; and the captured ROM starts
    each copy so written. So a writer needs the plain loader only, and raw pages only for the control blocks.
    Both copies, each erased and written by recovery's own flash tools."""
    present = args.run.present_build
    firmware = firmware_payload(args.build, args.info)
    pages = len(firmware) // PAGE
    with Case(out, name) as case:
        chip(args, case.nand, present, present, two_lengths=True)
        snapshot = host_snapshot(case.nand, case.directory / "snapshot")
        before = case.nand.read_bytes()
        expected = bytearray(before)
        for copy, start in enumerate(COPY_STARTS, 1):
            bootcopy.install(args.build, copy, snapshot, case.directory / f"install-{copy}", "emulator")
            after = physical((case.directory / f"install-{copy}/boot-after.raw").read_bytes())
            expected[raw(start):raw(start + COPY_SIZE)] = after[raw(start):raw(start + COPY_SIZE)]
            for at in range(raw(start), raw(start) + pages * RAW_PAGE, RAW_PAGE):
                require(expected[at + ECC_END:at + RAW_PAGE] == bytes(2), "the package's pages do not end in two zero bytes")
                expected[at + ECC_END:at + RAW_PAGE] = b"\xff\xff"
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port) as (console, qmp, _):
            to_recovery(args, console, port, case.tftp, args.package)
            allow(qmp, except_pages([(start // PAGE, (start + COPY_SIZE) // PAGE - 1) for start in COPY_STARTS]))
            machine = Machine(port)
            rc, said = answered(SimpleNamespace(ssh=lambda command: machine.ssh(command, firmware)), "cat >/tmp/loader && sha256sum /tmp/loader")
            require(rc == 0 and said.split()[0] == digest(firmware), f"the loader did not arrive whole: {said}")
            for start in COPY_STARTS:
                # once: a command sent again could run beside itself
                rc, said = machine.ssh(f"{{ flash_erase /dev/mtd0 {start} {COPY_SIZE // ERASE} && nandwrite -s {start} /dev/mtd0 /tmp/loader; }} 2>&1")
                require(rc == 0, f"the kernel did not write the copy at {start:#x}: {said}")
            qmp.cmd("stop")
            require(refused(qmp) == 0, "a page outside the two copies was written")
            now = case.nand.read_bytes()
        differ = [at for at in range(0, len(now), RAW_PAGE) if now[at:at + RAW_PAGE] != expected[at:at + RAW_PAGE]]
        # what a difference looks like: the first page's bytes, (place, on the chip, expected)
        case.result["first_difference"] = [(i, now[at + i], expected[at + i]) for at in differ[:1] for i in range(RAW_PAGE) if now[at + i] != expected[at + i]][:40]
        require(not differ, f"{len(differ)} pages differ from the package's, first {differ[0] // RAW_PAGE if differ else None}")
        case.note(f"both copies, {pages} pages each: the package's bits, and two erased bytes at each page's end")
        # The control blocks made to name both, as the package makes them; then a power-on from each copy, copy 2 with copy 1's header gone.
        for at in (page * RAW_PAGE for page in FCB_PAGES):
            now = now[:at] + update_fcb(now[at:at + RAW_PAGE], pages) + now[at + RAW_PAGE:]
        header = raw(COPY_STARTS[0])
        for copy, held in ((1, now), (2, now[:header] + b"\xff" * RAW_PAGE + now[header + RAW_PAGE:])):
            case.nand.write_bytes(held)
            with guest(args, case.nand, case.directory / f"boot-copy-{copy}") as (console, _, void):
                stop_loader(console, void, args.seconds)
                text = console.data.decode(errors="replace")
                ran(text, build_line(args.build))
                require(("primary header unusable" in text) == (copy == 2), f"the ROM did not start copy {copy}")
            case.note(f"the captured ROM starts copy {copy} as the kernel wrote it")
    return case.result
