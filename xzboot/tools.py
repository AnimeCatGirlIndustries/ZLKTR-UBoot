"""The unit's own tools (zlktr-tools) in the recovery image: what they say of a chip is what it was prepared with."""
import hashlib
import json
import time

from . import codec
from .boot import to_recovery
from .chip import start_chip, ubi_only
from .contract import PAGE, published_image, require
from .emulator import Case, Guard, allow, answered, free_port, guest, refused
from .fit import ensure
from .nand import COPY_SIZE, COPY_STARTS, ERASE, FCB_PAGES, SLOTS, boot_partition, damage_page, firmware_payload
from .published import ENV
from .tree import partition

# A read of the whole UBI partition, twice, on the emulator: seconds of the machine's clock.
READ_SECONDS = 1200


def content(data):
    """(SHA-256, length) of a region's content by the tools' rule: its bytes up to the last that is not erased."""
    kept = data.rstrip(b"\xff")
    return hashlib.sha256(kept).hexdigest(), len(kept)


def tool(machine, command, status=0):
    """A tool run on the machine to its end: (its standard output, its lines on standard error). It outlives the
    connection, so that a slow one is asked for again and never run twice."""
    rc, _ = machine.ssh(f"rm -f /tmp/tool.*; nohup sh -c '{command}; echo $? >/tmp/tool.end; mv /tmp/tool.end /tmp/tool.rc' >/tmp/tool.out 2>/tmp/tool.err </dev/null &")
    require(rc == 0, f"{command} was not started")
    guard = Guard(READ_SECONDS)
    while answered(machine, "test -e /tmp/tool.rc")[0]:
        require(not guard.passed(), f"{command} did not end in {guard.said()}")
        time.sleep(1)
    out, lines, ended = (answered(machine, f"cat /tmp/tool.{name}")[1] for name in ("out", "err", "rc"))
    lines = [json.loads(line) for line in lines.splitlines()]
    require(int(ended) == status, f"{command} ended with {ended}: {lines[-1:]}")
    return out, lines


def state(machine, *regions):
    """What `zlktr-state` says, its regions by name."""
    out, lines = tool(machine, " ".join(("zlktr-state", *regions)))
    require(lines[-1]["does"] == "done" and all(line["tool"] == "zlktr-state" for line in lines), f"its last line is {lines[-1]}")
    said = json.loads(out)
    return said | dict(regions={entry.pop("region"): entry for entry in said["regions"]})


def flash_state(args, out, name):
    """`zlktr-state` and `zlktr-backup` against a chip whose every region is known here: two loaders, both slots, the
    system volume and the identity; one page that is mended, one past mending, one control block that is none. Then the
    same volumes read through the kernel once it has them attached, and one whose update was cut. Nothing is written
    but what the kernel writes to attach and the cut update."""
    present, build = args.run.present_build, args.build
    with Case(out, name) as case:
        start_chip(args, case.directory / "start", case.nand, build, args.run.system_volume,
                   {"a": ensure(args.run.image("installed-release"), build)[0], "b": args.package[0]})
        firmwares = [firmware_payload(each, {"image": published_image(each)}) for each in (build, present)]
        boot_partition(case.nand, args.run.captures["boot_template"], firmwares)
        damage_page(case.nand, SLOTS["a"][0] // PAGE + 100, 1)
        damage_page(case.nand, SLOTS["b"][0] // PAGE + 100, 64)
        damage_page(case.nand, FCB_PAGES[1], 64)
        before = case.keep("before.img")
        places = {"loader-1": (COPY_STARTS[0], COPY_SIZE), "loader-2": (COPY_STARTS[1], COPY_SIZE),
                  "kernel_a": SLOTS["a"], "env": (ENV["offset"], ENV["size"])}
        known = {region: content(codec.unpack(str(before), *place)[0]) for region, place in places.items()}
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
            require(regions["kernel_a"]["verified"] and regions["kernel_a"]["corrected_pages"] == 1 and regions["kernel_a"]["worst_bits"] == 1, "the page that is mended was not counted")
            require(not regions["kernel_b"]["whole"] and regions["kernel_b"]["lost_pages"] == 1 and not regions["kernel_b"]["verified"], "the page past mending was not said")
            require(regions["kernel_b"]["name"] == args.package[1]["image_id"], "the FIT's name")
            require(regions["env"]["verified"] and regions["env"]["name"] is None, "the identity")
            require(found["control"] == ["loader-1", None, "loader-1", "loader-1"], f"the control blocks: {found['control']}")
            require(found["volumes"] == dict(laid_out=True, attached=False, bad_blocks=0, unclear_blocks=0, cut=[]), f"the volumes: {found['volumes']}")
            case.note("each region by its content, the page mended, the page lost, and the control block that is none")
            # a copy out is the content, and its last line has its hash; `ubi` has each block's
            for region in ("kernel_a", "system", "ubi"):
                out_, lines = tool(machine, f"zlktr-backup {region} | sha256sum")
                last = lines[-1]
                require(last["does"] == "done" and last["whole"] and last["sha256"] == out_.split()[0], f"{region}'s copy is not what its last line says")
                require(region == "ubi" or (last["sha256"], last["bytes"]) == known[region], f"{region}'s copy is not its content")
            ubi = partition("ubi", args.build)
            data = codec.unpack(str(before), ubi["offset"], ubi["bytes"])[0]
            require(last["bad"] == [] and last["block_sha256"] == [content(data[at:at + ERASE])[0] for at in range(0, len(data), ERASE)], "ubi's blocks")
            _, lines = tool(machine, "zlktr-backup kernel_b >/dev/null")
            require(not lines[-1]["whole"] and lines[-1]["lost_pages"] == 1 and lines[-1]["sha256"] == regions["kernel_b"]["sha256"], "a copy of a region that is not whole")
            case.note("the copies out: a slot, a volume, and the partition by its blocks")
            for refusal in ("zlktr-state bb1", "zlktr-state env env", "zlktr-backup", "zlktr-backup bbt"):
                _, lines = tool(machine, refusal, 1)
                require(lines[-1]["does"] == "refused" and 0 < len(lines[-1]["reason"]) <= 56, f"{refusal}: {lines[-1]}")
            qmp.cmd("stop")
            require(refused(qmp) == 0, "a tool that only reads tried to write")
            case.unchanged(before, "the reads")
            qmp.cmd("cont")
            # attached, the kernel reads the volumes: the same hashes as from the blocks
            allow(qmp, ubi_only(args.build))
            rc, said = answered(machine, "ls /dev/ubi0 2>/dev/null || ubiattach -m 5 2>&1")
            require(rc == 0, f"the volumes were not attached: {said}")
            attached = state(machine, "system", "config", "data", "ubi")
            require(attached["volumes"]["attached"] and attached["volumes"]["laid_out"], f"the volumes attached: {attached['volumes']}")
            for region in ("system", "config", "data"):
                require(attached["regions"][region]["sha256"] == regions[region]["sha256"], f"{region} reads otherwise through the kernel")
            require(attached["regions"]["ubi"]["sha256"] is None, "the partition whole was read while it is attached")
            for region in ("ubi", "config", "data"):
                tool(machine, f"zlktr-backup {region}", 1)
            case.note("attached: the kernel gives the same volumes, and a copy of what it writes to is refused")
            # an update begun and not ended
            rc, said = machine.ssh("dd if=/dev/zero bs=1024 count=300 2>/dev/null | ubiupdatevol -s 1048576 /dev/ubi0_1 - 2>&1")
            require(rc != 0, "the cut update was taken for whole")
            cut = state(machine, "config")
            rc, said = answered(machine, "test ! -e /dev/ubi0 || ubidetach -m 5 2>&1")
            require(rc == 0, f"the volumes were not let go: {said}")
            again = state(machine, "config")
            for each in (cut, again):
                require(each["volumes"]["cut"] == ["config"] and not each["regions"]["config"]["whole"] and each["regions"]["config"]["sha256"], f"the cut update: {each}")
            require(cut["regions"]["config"]["sha256"] == again["regions"]["config"]["sha256"], "the cut volume's mark")
            require(refused(qmp) == 0, "a write outside the ubi partition")
            case.note("a volume whose update was cut is said, attached and not")
    return case.result
