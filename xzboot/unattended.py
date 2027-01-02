"""The loader's boot by its own policy, no key pressed but to stop the first copy: what it fetches, which kernel slot it
reads, and where it ends when there is nothing to start. Both copies hold the build under test."""
import errno
import re
import struct
import time

from .boot import (RECOVERY_UP, SECONDARY_BIT, STOPPED, BANNER, build_line, enter_copy_2, ran, selector, stop_loader, unwritten, verified)
from .chip import chip, erase
from .contract import PAGE, require
from .emulator import OTHER_FILE, PROMPT, Case, Guard, free_port, guest, machine_wait, resets
from .fit import ensure
from .nand import ERASE, SLOTS
from .published import ENV
from .recovery import verify

INIT_STARTED = b" as init process"  # the kernel's "Run /init as init process"


def damaged(package, part="kernel"):
    """The FIT with one bit of a part changed."""
    data, where = bytearray(package[0].read_bytes()), package[1]["image"]["components"][part]
    data[where["offset"] + where["bytes"] // 2] ^= 1
    return bytes(data)


def oversize(package):
    """The FIT saying it is longer than the 10 MiB slot."""
    data = bytearray(package[0].read_bytes())
    struct.pack_into(">I", data, 4, SLOTS["b"][1] + PAGE)
    return bytes(data)


def whole(package):
    return package[0].read_bytes()


def slot_order(info, entry):
    """Kernel slots in the order the build's contract gives for an entry: "primary" (the first copy, or
    the ROM's fallback) or "secondary" (a restart that named the second copy)."""
    steps = info["contract"]["boot"][{"primary": "order", "secondary": "recovery_order"}[entry]]
    return [step["source"].removeprefix("nand-") for step in steps if step["source"].startswith("nand-")]


def slot_said(slot, content, size):
    """The reader's console line for a slot's content."""
    if content in (whole, damaged):
        return f"Slot {slot.upper()}: FIT of {size} bytes read from kernel_{slot}"
    return f"Slot {slot.upper()}: no bootable FIT (-{errno.EFBIG if content is oversize else errno.ENOENT})"


def handed_over(text, package):
    """What holds for every Linux the loader starts: this kernel, every processor, and the lit panel given to it."""
    require(f"Linux version {package[1]['inputs']['kernel_release']} " in text, "another kernel was started")
    require("smp: Brought up 1 node, 4 CPUs" in text, "four CPUs did not start")
    require("IPU frame-end timeout" not in text and "frame handed over" in text, "the lit display was not handed over")
    # The simple-framebuffer node is filled only where the package's tree has one.
    with open(package[1]["inputs"]["artifacts"]["dtb"]["path"], "rb") as tree:
        has_node = b"simple-framebuffer" in tree.read()
    require(("no simple-framebuffer handover" in text) != has_node, "the simple-framebuffer handover does not match the package's tree")


def fetched(args, out, name):
    """A power-on with the image offered: the first copy fetches and starts it.

      auto-no-identity   The environment partition is erased: no factory address. The loader says so
                         and takes a random one (the machine's fuses hold none).
      auto-other-jack    The cable is in the switch's port 5, not port 0."""
    with Case(out, name) as case:
        other, nameless, recovery = name == "auto-other-jack", name == "auto-no-identity", name != "utility-tftp"
        chip(args, case.nand, args.build, args.build)
        if nameless:
            erase(case.nand, ENV["offset"], ENV["size"])
        before = case.keep("before.img")
        case.serve(args.package[0])
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port, link=not other) as (console, qmp, _):
            if other:
                qmp.cmd("qom-set", path="/machine/rtl8309", property="link-5", value=True)
            text = console.until(RECOVERY_UP if recovery else INIT_STARTED, args.seconds + 60).decode(errors="replace")
            ran(text, build_line(args.build))
            require(f"LAN hub: port {5 if other else 0} link up" in text and "XZ_NETWORK_SKIPPED" not in text, "the loader did not take the link")
            require(("Boot: no factory address, the processor's or a random one" in text and "using random MAC address" in text) if nameless
                    else "Boot: factory address read" in text, "the loader did not say where its address is from")
            require(f"Bytes transferred = {args.package[0].stat().st_size}" in text and "XZ_NETWORK_BOOT_FAILED" not in text and "Slot " not in text,
                    "the loader did not fetch the whole FIT")
            verified(text, "tftp")
            handed_over(text, args.package)
            if recovery:
                case.result["recovery"] = verify(case.directory / "boot-1", port, args.package, args.seconds, console)
            unwritten(qmp, case, before, "the boot")
    return case.result


def stops(args, out, name):
    """A power-on with nothing to start: the first copy tries everything once and stays at its console,
    since a restart would only enter it again. primary-stop: the boot server has no file. hub-no-link: no cable in
    any port, so the wait for a link runs out and the network is not tried."""
    with Case(out, name) as case:
        linked = name == "primary-stop"
        chip(args, case.nand, args.build, args.build)
        before = case.keep("before.img")
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, link=linked) as (console, qmp, _):
            console.until(STOPPED, args.seconds)
            require(PROMPT in console.until(PROMPT, 15, console.data.index(STOPPED)), "no prompt after the stop")
            text, counted = console.data.decode(errors="replace"), resets(qmp)
            ran(text, build_line(args.build))
            require("XZ_NETWORK_BOOT_FAILED" in text and "XZ_SLOT_BOOT_FAILED" in text, "the loader did not try the network's end and the slots")
            waited = re.search(r"LAN hub: no link on any port after (\d+) ms", text)
            require((waited is None, "XZ_NETWORK_SKIPPED" not in text, "DHCP client bound" in text) == (linked,) * 3,
                    "the network step is not what the cable allows")
            if waited:
                case.result["link_wait_ms"] = int(waited[1])
            order = case.result["slot_order"] = slot_order(args.info, "primary")
            said = [slot_said(slot, None, 0) for slot in order]
            at = [text.find(line) for line in said]
            require(-1 not in at and at == sorted(at), "the slots were not both tried, in the contract's order")
            machine_wait(5)
            require(resets(qmp) == counted and console.data.count(BANNER.encode()) == 1, "the stopped loader restarted")
            unwritten(qmp, case, before, "the boot")
    return case.result


def falls_back(args, out, name):
    """A power-on with no file served, kernel_a damaged and recovery in kernel_b: the first copy refuses A and
    starts B. It is the way back from a release that will not start (docs/cutover.md)."""
    with Case(out, name) as case:
        content, size = dict(a=damaged, b=whole), args.package[0].stat().st_size
        chip(args, case.nand, args.build, args.build, {slot: make(args.package) for slot, make in content.items()})
        before = case.keep("before.img")
        with guest(args, case.nand, case.directory / "boot-1", case.tftp) as (console, qmp, _):
            text = console.until(RECOVERY_UP, args.seconds + 60).decode(errors="replace")
            ran(text, build_line(args.build))
            require("XZ_NETWORK_BOOT_FAILED" in text and text.count("Bad Data Hash") == 1, "the network's end, or the one refusal, is missing")
            order = slot_order(args.info, "primary")
            at = [text.find(slot_said(slot, content[slot], size)) for slot in order]
            require(order == ["a", "b"] and -1 not in at and at == sorted(at), "kernel_a was not read first, then kernel_b")
            verified(text, "nand-b")
            handed_over(text, args.package)
            unwritten(qmp, case, before, "the boot")
    return case.result


# What each case puts in the kernel slots; `offered` has the FIT on the boot server too, `bad` marks a
# slot's first block, and its fourth, inside the FIT.
SLOT_CASES = {
    "auto-slot-b": dict(b=whole),
    "auto-slot-b-bad-block": dict(b=whole, bad=True),
    "auto-slot-b-corrupt": dict(b=damaged),
    "auto-slot-b-oversize": dict(b=oversize),
    "auto-tftp-first": dict(b=whole, offered=True),
    "auto-slot-a": dict(a=whole),
    "auto-slot-a-fallback": dict(b=damaged, a=whole),
    "auto-slot-recovery": dict(a=whole, b=whole),
}
# One fault of the network each, with both slots empty.
NETWORK_CASES = ("auto-dhcp-missing", "auto-server-missing", "auto-tftp-missing", "auto-fit-corrupt", "auto-linux-hang")


def second_copy(args, out, name):
    """A restart that names the second copy, which then boots by its own policy: the network first, then
    the slots in the contract's recovery order (B, then A, so auto-slot-recovery's A is not read). With
    nothing to start it restarts the first copy, as the watchdog does for a kernel that hangs."""
    layout = SLOT_CASES.get(name, {})
    content = {slot: layout[slot] for slot in SLOTS if slot in layout}
    package, size = args.package, args.package[0].stat().st_size
    with Case(out, name) as case:
        chip(args, case.nand, args.build, args.build, {slot: make(package) for slot, make in content.items()},
             bad=[SLOTS[slot][0] + n * ERASE for slot in content for n in (0, 3)] if layout.get("bad") else None)
        before = case.keep("before.img")
        if name == "auto-tftp-missing":
            case.serve(package[0], OTHER_FILE)       # a good FIT, but under the name the network's DHCP gives
        if name == "auto-fit-corrupt":
            case.serve(damaged(package))
        if name == "auto-linux-hang":
            # The recovery kernel with a tree whose own line runs an idle console shell: nothing services the watchdog.
            case.serve(ensure(args.run.image("recovery-hang"), args.build)[0])
        if layout.get("offered") or name == "auto-server-missing":
            case.serve(package[0])
        # auto-server-missing: the lease is given, and the network's own file server holds a good FIT under the
        # loader's name, which a loader reading the lease's server field would fetch. It takes its server only
        # from a boot server's answer, and there is none.
        with guest(args, case.nand, case.directory / "boot-1", None if name == "auto-dhcp-missing" else case.tftp,
                   boot_host=name != "auto-server-missing") as (console, qmp, void):
            start, counted = enter_copy_2(console, qmp, void, args.seconds)
            order = slot_order(args.info, "secondary")
            source = "tftp" if layout.get("offered") or name == "auto-linux-hang" else \
                next((f"nand-{slot}" for slot in order if content.get(slot) is whole), None)
            boots = source and name != "auto-linux-hang"
            if boots:
                console.until(RECOVERY_UP, args.seconds, start)
                text = console.data[start:].decode(errors="replace")
            else:
                if name == "auto-linux-hang":
                    # Read once the line is here, so at or after the watchdog's start: the period
                    # below is never read longer than it was.
                    console.until(b"Watchdog: WDOG1 started", args.seconds, start)
                    watched_from = qmp.cmd("qom-get", path="/machine", property="clock-ns") / 1e9
                end = second_start(console, args.seconds, start)
                stop_loader(console, void, args.seconds, end)
                text, first = (console.data[a:b].decode(errors="replace") for a, b in ((start, end), (end, None)))
                ran(first, build_line(args.build))
            ran(text, build_line(args.build), "secondary")
            if source:
                verified(text, source)
            else:
                require("Starting kernel" not in text, "a kernel was started with nothing good to start")
                require("XZ_SLOT_BOOT_FAILED" in text and STOPPED.decode() not in text, "the second copy did not try the slots, then restart the first")
            tried = [] if source == "tftp" else order[:order.index(source.removeprefix("nand-")) + 1] if source else order
            require(("XZ_NETWORK_BOOT_FAILED" in text) == (source != "tftp"), "the network step's end is not the one expected")
            for slot in order:
                line = slot_said(slot, content.get(slot), size)
                require(line in text if slot in tried else f"Slot {slot.upper()}:" not in text, f"kernel_{slot}: not as expected, which was {line if slot in tried else 'unread'}")
            bad_parts = sum(content.get(slot) is damaged for slot in tried) + (name == "auto-fit-corrupt")
            require(text.count("Bad Data Hash") == bad_parts, "a changed FIT was not refused by its hash, or a good one was")
            if name == "auto-server-missing":
                require("DHCP client bound to address" in text, "the loader got no lease from the network")
                require("TFTP from server" not in text and "`serverip' not set" in text, "the loader asked a server for its file with no boot server on the network")
            if name == "auto-linux-hang":
                # From the loader's start of the 60 s watchdog, which nothing kicks, to the reset it makes.
                fired = qmp.cmd("qom-get", path="/machine", property="reset-ns") / 1e9
                case.result["watchdog_seconds"] = round(fired - watched_from, 1)
                require(case.result["watchdog_seconds"] >= 55, f"the machine was reset {case.result['watchdog_seconds']} s after the watchdog's start, before its period")
            # The reset into the second copy; then the loader's own, or the watchdog's, back to the first.
            require(resets(qmp) - counted == (1 if boots else 2), f"{resets(qmp) - counted} resets")
            if boots:       # Linux owns the console now: read through the monitor.
                said = qmp.cmd("human-monitor-command", **{"command-line": "xp /1wx 0x20d8044"})
                held = int(said.split(":")[1].split()[0], 16)
                handed_over(text, package)
            else:
                held = selector(console)
            require(not held & SECONDARY_BIT, "the selection of the second copy was not used up")
            case.result.update(source=source, slots_read=tried)
            unwritten(qmp, case, before, "the boot")
    return case.result


def second_start(console, seconds, start):
    """Where the next loader start after the one at `start` begins on the console."""
    guard, banner = Guard(seconds), BANNER.encode()
    while console.data[start:].count(banner) < 2:
        console.alive()
        require(not guard.passed(), f"the second copy did not give way to the first in {guard.said()}")
        time.sleep(.01)
    return console.data.index(banner, console.data.index(banner, start) + 1)
