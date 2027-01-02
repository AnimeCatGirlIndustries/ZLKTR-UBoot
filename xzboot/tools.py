"""The unit's own tools (zlktr-tools) in the recovery image: what they say of a chip is what it was prepared with."""
import hashlib
import itertools
import json
import re
import struct
import time
import zlib
from contextlib import contextmanager

from . import codec
from .boot import BANNER, RECOVERY_UP, to_recovery, wait_ssh
from .chip import IDENTITY, start_chip, ubi_only
from .contract import PAGE, published_image, require
from .emulator import Case, Guard, allow, answered, free_port, guest, refused, resets
from .fit import ensure
from .nand import COPY_SIZE, COPY_STARTS, ERASE, FCB_PAGES, RAW_PAGE, SLOTS, boot_partition, damage_page, erase_page, firmware_payload, mark_bad, put_payload, turn_bits, update_fcb
from .published import ENV
from .release import INIT
from .tree import partition

# A read of the whole UBI partition, twice, on the emulator: seconds of the machine's clock.
READ_SECONDS = 1200
# Each run of a tool has a directory of its own on the machine.
RUNS = itertools.count()


def content(data):
    """(SHA-256, length) of a region's content by the tools' rule: its bytes up to the last that is not erased."""
    kept = data.rstrip(b"\xff")
    return hashlib.sha256(kept).hexdigest(), len(kept)


def tool(machine, command, status=0):
    """A tool run on the machine to its end: (its standard output, its lines on standard error). It outlives the
    connection, so that a slow one is asked for again; its directory, which only one start can make, keeps a start
    that is asked for again from running it twice. A pipe ends with the status of the last of it that failed."""
    run = f"/tmp/tool.{next(RUNS)}"
    rc, _ = answered(machine, f"mkdir {run} 2>/dev/null || {{ test -d {run}; exit; }}; nohup sh -c 'set -o pipefail; {command}; echo $? >{run}/end; mv {run}/end {run}/rc' >{run}/out 2>{run}/err </dev/null &")
    require(rc == 0, f"{command} was not started")
    guard = Guard(READ_SECONDS)
    while answered(machine, f"test -e {run}/rc")[0]:
        require(not guard.passed(), f"{command} did not end in {guard.said()}")
        time.sleep(1)
    out, lines, ended = (answered(machine, f"cat {run}/{name}")[1] for name in ("out", "err", "rc"))
    require(int(ended) == status, f"{command} ended with {ended}: {lines[-500:]}")
    lines = [json.loads(line) for line in lines.splitlines()]
    require(all(line["step"] <= line["steps"] for line in lines), f"{command}: a step past the last: {lines[-1:]}")
    return out, lines


def state(machine, *regions):
    """What `zlktr-state` says, its regions by name."""
    out, lines = tool(machine, " ".join(("zlktr-state", *regions)))
    require(lines[-1]["does"] == "done" and all(line["tool"] == "zlktr-state" for line in lines), f"its last line is {lines[-1]}")
    said = json.loads(out)
    return said | dict(regions={entry.pop("region"): entry for entry in said["regions"]})


def holder(image, ubi, volume, part):
    """The chip's first page of the erase block that says it holds a part of a volume."""
    for at in range(ubi["offset"], ubi["offset"] + ubi["bytes"], ERASE):
        header = codec.unpack(str(image), at + PAGE, PAGE)[0]
        if header[:4] == b"UBI!" and struct.unpack_from(">2I", header, 8) == (volume, part):
            return at // PAGE
    raise ValueError(f"no block holds part {part} of volume {volume}")


@contextmanager
def changed(path, page):
    """The chip's page as the caller makes it, for as long as the caller wants it: the machine reads the file."""
    with path.open("r+b") as stream:
        stream.seek(page * RAW_PAGE)
        was = stream.read(RAW_PAGE)
    try:
        yield
    finally:
        with path.open("r+b") as stream:
            stream.seek(page * RAW_PAGE)
            stream.write(was)


def flash_state(args, out, name):
    """`zlktr-state` and `zlktr-backup` against a chip whose every region is known here: two loaders, both slots, the
    system volume and the identity; one page that is mended, one past mending; bad blocks in a slot, in the identity's
    partition and among the volumes'; a control block with bits turned, one that is none and one that names the other
    copy; a block of the system volume's whose count of erases is lost, and one whose header shares its page with a
    loss. Then blocks the kernel would not attach, or that do not say whose they are; the same volumes read through the
    kernel once it has them attached; and one whose update was cut. Nothing is written but what the kernel writes to
    attach and the cut update, which is held by the chip's comparison up to the attach and by the guard of every other
    partition after it."""
    present, build = args.run.present_build, args.build
    with Case(out, name) as case:
        start_chip(args, case.directory / "start", case.nand, build, args.run.system_volume, {"b": args.package[0]})
        firmwares = [firmware_payload(each, {"image": published_image(each)}) for each in (build, present)]
        boot_partition(case.nand, args.run.captures["boot_template"], firmwares)
        slot, ubi = SLOTS["a"], partition("ubi", args.build)
        installed = ensure(args.run.image("installed-release"), build)[0].read_bytes()
        put_payload(case.nand, *slot, installed, [slot[0] + 2 * ERASE])
        for at in (ENV["offset"] + 3 * ERASE, ubi["offset"] + ubi["bytes"] - ERASE):
            mark_bad(case.nand, at)
        damage_page(case.nand, SLOTS["a"][0] // PAGE + 100, 1)
        damage_page(case.nand, SLOTS["b"][0] // PAGE + 100, 64)
        damage_page(case.nand, FCB_PAGES[1], 64)
        turn_bits(case.nand, FCB_PAGES[0])
        with case.nand.open("r+b") as stream:
            stream.seek(FCB_PAGES[2] * RAW_PAGE)
            pages = len(firmwares[1]) // PAGE
            redirected = update_fcb(stream.read(RAW_PAGE), pages, pages, redirect=True)
            stream.seek(-RAW_PAGE, 1)
            stream.write(redirected)
        lost = holder(case.nand, ubi, 0, 1), holder(case.nand, ubi, 0, 2) + 1
        damage_page(case.nand, lost[0], 64)
        with case.nand.open("r+b") as stream:
            # the second of the page's four parts, which its header is not in
            stream.seek(lost[1] * RAW_PAGE + 10 + 525)
            stream.write(bytes(64))
        before = case.keep("before.img")
        places = {"loader-1": (COPY_STARTS[0], COPY_SIZE), "loader-2": (COPY_STARTS[1], COPY_SIZE),
                  "kernel_a": SLOTS["a"], "env": (ENV["offset"], ENV["size"])}
        known = {region: content(codec.unpack(str(before), *place)[0]) for region, place in places.items()}
        # its good blocks, one after the other, as the loader reads them
        known["kernel_a"] = content(installed)
        ubifs, = args.run.system_volume.glob("*.ubifs")
        known["system"] = content(ubifs.read_bytes())
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port) as (console, qmp, _):
            machine = to_recovery(args, console, port, case.tftp, args.package)
            found = state(machine)
            case.result["found"] = found
            regions = found["regions"]
            require(list(regions) == ["loader-1", "loader-2", "kernel_a", "kernel_b", "system", "config", "data", "env"], f"it names {list(regions)}")
            for region, (digest, length) in known.items():
                require((regions[region]["sha256"], regions[region]["bytes"], regions[region]["whole"]) == (digest, length, True), f"{region}: {regions[region]}, not {digest}")
            require([regions[f"loader-{n}"]["name"] for n in (1, 2)] == [json.loads((each / "manifest.json").read_text())["build_id"] for each in (build, present)], "the loaders' builds")
            require(regions["loader-1"]["verified"] is True and regions["loader-2"]["verified"] is True, "a good loader, by its own length and hash or by being known, was not verified")
            # the two the start chip lays out empty
            require(all(regions[region][key] == value for region in ("config", "data") for key, value in dict(sha256=hashlib.sha256().hexdigest(), bytes=0, whole=True).items()), f"the empty volumes: {regions['config']}, {regions['data']}")
            require(all(regions[region]["bad_blocks"] == count for region, count in {"loader-1": 0, "loader-2": 0, "kernel_a": 1, "kernel_b": 0, "env": 1, "system": None}.items()), "the bad blocks")
            require(regions["kernel_a"]["verified"] and regions["kernel_a"]["corrected_pages"] == 1 and regions["kernel_a"]["worst_bits"] == 1, "the page that is mended was not counted")
            require(not regions["kernel_b"]["whole"] and regions["kernel_b"]["lost_pages"] == 1 and regions["kernel_b"]["verified"] is False, "the page past mending was not said")
            require(regions["kernel_b"]["name"] == args.package[1]["image_id"], "the FIT's name")
            require(regions["env"]["verified"] and regions["env"]["name"] is None, "the identity")
            require(found["control"] == ["loader-1", None, "loader-2", "loader-1"], f"the control blocks: {found['control']}")
            require(found["volumes"] == dict(laid_out=True, attachable=True, attached=False, bad_blocks=1, unclear_blocks=0, cut=[]), f"the volumes: {found['volumes']}")
            case.note("each region by its content, the page mended, the page lost, the bad blocks, the blocks whose headers are damaged, and the control blocks")
            # a copy out is the content, and its last line has its hash; `ubi` is its good blocks, erased bytes in place
            # of a lost page, and has each block's hash
            data = bytearray(codec.unpack(str(before), ubi["offset"], ubi["bytes"] - ERASE)[0])
            blocks = [content(data[at:at + ERASE])[0] for at in range(0, len(data), ERASE)]
            for page in lost:
                at = page * PAGE - ubi["offset"]
                data[at:at + PAGE] = b"\xff" * PAGE
            for region, (digest, length) in {"kernel_a": known["kernel_a"], "system": known["system"], "ubi": content(data)}.items():
                given, lines = tool(machine, f"zlktr-backup {region} | sha256sum")
                last = lines[-1]
                require(last["does"] == "done" and last["whole"] == (region != "ubi") and last["bytes"] == length, f"{region}'s copy: its last line says {last}")
                require(given.split()[0] == digest, f"{region}'s copy is not its content")
                require((last["sha256"] == digest) == last["whole"], f"{region}'s hash is its copy's only when it is whole")
            require(last["bad"] == [len(blocks)] and len(last["block_sha256"]) == len(blocks) and last["lost_pages"] == 2, "ubi's blocks")
            require({n for n, (said, want) in enumerate(zip(last["block_sha256"], blocks)) if said != want} == {(page * PAGE - ubi["offset"]) // ERASE for page in lost}, "a block of ubi's with a lost page")
            _, lines = tool(machine, "zlktr-backup kernel_b >/dev/null")
            require(not lines[-1]["whole"] and lines[-1]["lost_pages"] == 1 and lines[-1]["sha256"] == regions["kernel_b"]["sha256"], "a copy of a region that is not whole")
            case.note("the copies out: a slot, a volume, and the partition by its blocks")
            said, _ = tool(machine, "(zlktr-backup system 2>/tmp/last; echo $? >/tmp/ended) | head -c 1000 >/dev/null; cat /tmp/ended; tail -n 1 /tmp/last")
            ended, last = said.splitlines()
            require(ended == "1" and json.loads(last)["does"] == "refused", f"a reader that went away: {said}")
            for refusal in ("zlktr-state bb1", "zlktr-state env env", "zlktr-backup", "zlktr-backup bbt"):
                _, lines = tool(machine, refusal, 1)
                require(lines[-1]["does"] == "refused" and 0 < len(lines[-1]["reason"]) <= 56, f"{refusal}: {lines[-1]}")
            qmp.cmd("stop")
            require(refused(qmp) == 0, "a tool that only reads tried to write")
            case.unchanged(before, "the reads")
            qmp.cmd("cont")
            # a block with something in it that does not say whose: no volume is vouched for
            part = holder(before, ubi, 0, 3)
            with changed(case.nand, part + 1):
                damage_page(case.nand, part + 1, 64)
                said = state(machine, "system")
                require(said["volumes"]["unclear_blocks"] == 1 and said["volumes"]["attachable"] and not said["regions"]["system"]["whole"], f"a block that does not say whose it is: {said}")
                _, lines = tool(machine, "zlktr-backup system >/dev/null")
                require(lines[-1]["unclear_blocks"] == 1 and not lines[-1]["whole"], f"a copy beside such a block: {lines[-1]}")
            # one block of another making, as a format that was cut leaves them: the kernel refuses it, and so does the tool
            with changed(case.nand, part):
                header = bytearray(codec.unpack(str(before), part * PAGE, PAGE)[0])
                struct.pack_into(">I", header, 24, struct.unpack_from(">I", header, 24)[0] ^ 0x5a5a)
                struct.pack_into(">I", header, 60, zlib.crc32(header[:60]) ^ 0xffffffff)
                erase_page(case.nand, part)
                codec.pack(str(case.nand), part * PAGE, bytes(header))
                said = state(machine, "system")
                require(not said["volumes"]["attachable"] and not said["volumes"]["laid_out"] and said["regions"]["system"]["sha256"] is None, f"a partition of two makings: {said}")
                at = len(console.data)
                rc, said = answered(machine, "ubiattach -m 5 2>&1 || exit 1")
                require(rc != 0, f"the kernel attached a partition of two makings: {said}")
                console.until(b"bad image sequence number", 30, at)
            case.note("a block that does not say whose it is, and a partition the kernel refuses")
            # attached, the kernel reads the volumes: the same hashes as from the blocks
            allow(qmp, ubi_only(args.build))
            rc, said = answered(machine, "ls /dev/ubi0 2>/dev/null || ubiattach -m 5 2>&1 || exit 1")
            require(rc == 0, f"the volumes were not attached: {said}")
            attached = state(machine, "system", "config", "data", "ubi")
            require(attached["volumes"] == dict(laid_out=True, attachable=True, attached=True, bad_blocks=1, unclear_blocks=0, cut=[]), f"the volumes attached: {attached['volumes']}")
            for region in ("system", "config", "data"):
                require(attached["regions"][region]["sha256"] == regions[region]["sha256"], f"{region} reads otherwise through the kernel")
            require(all(attached["regions"][region]["whole"] for region in ("system", "config", "data")), "a volume read through the kernel was not vouched for")
            # the kernel gives a part that such a block had as erased and says nothing of it, so the blocks are asked
            with changed(case.nand, part + 1):
                damage_page(case.nand, part + 1, 64)
                said = state(machine, "system")
                require(said["volumes"]["unclear_blocks"] == 1 and not said["regions"]["system"]["whole"], f"an unclear block while attached: {said}")
            require(attached["regions"]["ubi"]["sha256"] is None, "the partition whole was read while it is attached")
            for region in ("ubi", "config", "data"):
                _, lines = tool(machine, f"zlktr-backup {region}", 1)
                require(lines[-1]["does"] == "refused" and lines[-1]["reason"] == "the running system has it in use", f"{region}'s copy while attached: {lines[-1]}")
            case.note("attached: the kernel gives the same volumes, and a copy of what it writes to is refused")
            # an update begun and not ended
            rc, said = answered(machine, "dd if=/dev/zero bs=1024 count=300 2>/dev/null | ubiupdatevol -s 1048576 /dev/ubi0_1 - 2>&1 || exit 1")
            require(rc != 0, "the cut update was taken for whole")
            cut = state(machine, "config")
            rc, said = answered(machine, "test ! -e /dev/ubi0 || ubidetach -m 5 2>&1 || exit 1")
            require(rc == 0, f"the volumes were not let go: {said}")
            again = state(machine, "config")
            for each in (cut, again):
                require(each["volumes"]["cut"] == ["config"] and not each["regions"]["config"]["whole"] and each["regions"]["config"]["sha256"], f"the cut update: {each}")
            require(cut["regions"]["config"]["sha256"] == again["regions"]["config"]["sha256"], "the cut volume's mark")
            require(refused(qmp) == 0, "a write outside the ubi partition")
            case.note("a volume whose update was cut is said, attached and not")
    return case.result


# What `zlktr-load` refuses, and the reason it gives.
NO_IMAGE = "it is no whole image"
LOADED_ALREADY = "a kernel is in memory already"
LOAD_REFUSALS = {
    "zlktr-load --slot c": "not what it can be asked",
    "zlktr-load --unload --start": "not what it can be asked",
    "zlktr-load </dev/null": NO_IMAGE,
    "zlktr-load </tmp/cut": NO_IMAGE,
    "zlktr-load </tmp/bit": NO_IMAGE,
    "zlktr-load </tmp/other": "the image is for another machine",
}


def put(machine, path, data, piece=512 * 1024):
    """A file on the machine, in pieces that each fit one connection's time on a busy host; one that fails is sent again."""
    for at in range(0, len(data), piece):
        guard = Guard(240)
        while machine.ssh(f"cat >{path}.{at // piece:04}", data[at:at + piece])[0]:
            require(not guard.passed(), f"{path} was not put on the machine in {guard.said()}")
    rc, said = answered(machine, f"cat {path}.???? >{path}")
    require(rc == 0, f"{path}: {said}")
    require(answered(machine, f"sha256sum <{path}")[1].split()[0] == hashlib.sha256(data).hexdigest(), f"{path} is not what was sent")


# The address in the identity the start chip has.
ADDRESS = re.search(rb"ethaddr=([0-9a-f:]+)", IDENTITY)[1].decode()


def ethernet(machine):
    return answered(machine, "cat /sys/class/net/eth0/address")[1]


def words(machine, image, source):
    """The running kernel's line: one origin, the copy that first ran, and its image, each said once. Returns the line."""
    rc, line = answered(machine, "cat /proc/cmdline")
    said = [word for word in line.split() if word.startswith("zlktr.")]
    require(rc == 0 and sorted(said) == sorted([f"zlktr.source={source}", "zlktr.copy=1", f"zlktr.image={image}"]), f"Linux was told {said}")
    return line


def slot_load(args, out, name):
    """`zlktr-load` on the running recovery: what it refuses, with no kernel left in memory; an image from standard input
    loaded, a second one refused, and taken out again; then recovery started from kernel_b by it, and the release from
    kernel_a by that recovery, with no reset of the SoC and no loader between. The flash is only read until the release
    mounts its volumes."""
    with Case(out, name) as case:
        released = ensure(args.run.image("release"), args.build)
        start_chip(args, case.directory / "start", case.nand, args.build, args.run.system_volume, {"a": released[0], "b": args.package[0]})
        # a page past the image's end, which neither the loader nor the tool needs
        damage_page(case.nand, sum(SLOTS["b"]) // PAGE - 1, 64)
        before = case.keep("before.img")
        image = args.package[1]["image_id"]
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port) as (console, qmp, _):
            machine = to_recovery(args, console, port, case.tftp, args.package)
            words(machine, image, "tftp")

            def loaded():
                return answered(machine, "cat /sys/kernel/kexec_loaded")[1]

            def refusal(command, reason, left="0"):
                given, lines = tool(machine, command, 1)
                require(lines[-1]["does"] == "refused" and lines[-1]["reason"] == reason and not given, f"{command}: {lines[-1]}, {given!r}")
                require(loaded() == left, f"{command}: kexec_loaded is {loaded()}, not {left}")

            require(ethernet(machine) == ADDRESS, "recovery has not the unit's Ethernet address")
            good = args.package[0].read_bytes()
            middle = len(good) // 2
            out_, _ = tool(machine, f"zlktr-backup kernel_b >/tmp/copy && head -c {len(good)} /tmp/copy >/tmp/good && rm /tmp/copy && sha256sum </tmp/good")
            require(out_.split()[0] == hashlib.sha256(good).hexdigest(), "the slot's copy is not the image put there")
            rc, said = answered(machine, f"head -c {middle} /tmp/good >/tmp/cut && cp /tmp/good /tmp/bit && printf '\\{good[middle] ^ 1:03o}' | dd of=/tmp/bit bs=1 seek={middle} conv=notrunc 2>/dev/null")
            require(rc == 0, f"the damaged images were not made: {said}")
            put(machine, "/tmp/other", ensure(args.run.image("recovery-hardware"), args.build)[0].read_bytes())
            for command, reason in LOAD_REFUSALS.items():
                refusal(command, reason)
            page = SLOTS["b"][0] // PAGE + 100
            with changed(case.nand, page):
                damage_page(case.nand, page, 64)
                refusal("zlktr-load --slot b", NO_IMAGE)
            case.note("refused, with nothing left in memory: no image, a cut one, a bit turned, the unit's own, and a slot with a page lost")
            given, _ = tool(machine, "zlktr-load </tmp/good")
            require(json.loads(given) == dict(image=image, address=True, start=False) and loaded() == "1", f"the image was not loaded: {given}")
            refusal("zlktr-load --slot b", LOADED_ALREADY, "1")
            for _ in range(2):
                tool(machine, "zlktr-load --unload")
                require(loaded() == "0", "the kernel was not taken out")
            case.note("an image loaded, a second refused beside it, and taken out, twice")
            counted = resets(qmp)

            def start(slot):
                at = len(console.data)
                rc, _ = machine.ssh(f"nohup zlktr-load --slot {slot} --start >/tmp/out 2>/tmp/err </dev/null &")
                require(rc == 0, "the start was not asked for")
                return at

            def came(at, until):
                console.until(until, args.seconds + 90, at)
                require(resets(qmp) == counted and BANNER.encode() not in console.data[at:], "the SoC was reset or a loader ran")
            at = start("b")
            came(at, RECOVERY_UP)
            machine = wait_ssh(port, args.seconds)
            case.result["recovery_line"] = words(machine, image, "kexec")
            require(ethernet(machine) == ADDRESS, "recovery started by kexec has another Ethernet address")
            require(loaded() == "0", "a kernel is in memory after the start")
            qmp.cmd("stop")
            require(refused(qmp) == 0, "a tool that only reads tried to write")
            case.unchanged(before, "the loads and the start of recovery")
            qmp.cmd("cont")
            case.note("recovery started from kernel_b, with the unit's address, the copy, and no reset")
            at = start("a")
            came(at, INIT)
            qmp.cmd("stop")   # the supervisor mounts its volumes two seconds after this
            require(refused(qmp) == 0, "the boot attempted a NAND write before its init")
            allow(qmp, ubi_only(args.build))
            qmp.cmd("cont")
            machine = wait_ssh(port, args.seconds)
            case.result["release_line"] = words(machine, released[1]["image_id"], "kexec")
            require(ethernet(machine) == ADDRESS, "the release started by kexec from recovery has another Ethernet address")
            came(at, INIT)
            require(refused(qmp) == 0, "a write outside the ubi partition")
            case.note("the release started from kernel_a, with the unit's address and the copy, and answers")
    return case.result
