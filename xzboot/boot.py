"""A start of the loader, seen from its console: which one ran, as which copy, and what it started."""
import json
import re
import socket
import time
from pathlib import Path

from . import services
from .contract import require
from .emulator import BOOT_FILE, PROMPT, Guard, Machine, allow, answered, refused, resets, tftp_put

BANNER = "U-Boot 2026.10-xdj-xz"
AUTOBOOT = b"Hit any key to stop autoboot:"
STOPPED = b"XZ_PRIMARY_STOPPED"
RECOVERY_UP = b"Not backgrounding"       # recovery's SSH server, its last program
SECONDARY_BIT = 1 << 30                  # SRC_GPR10: the ROM's next start is copy 2
KERNEL_BITS = 3                          # SRC_GPR10: what the kernel keeps there, which the loader leaves
SAVED_RAN = "SAVED_ENVIRONMENT_RAN"      # what every chip's saved boot command says (chip.py); no loader may run it
DOWNLOADER = range(0x02184800, 0x02185000)   # the USB controller the ROM's downloader sets up
ROM_CODE = range(0x18000)                    # the boot ROM: 96 KiB at address 0


def downloader_seen(path):
    """Whether the ROM has touched the USB controller, by the machine's log of unmodelled accesses: each a line with the
    address and, last, the code's own. Linux sets that controller up too, so only an access from the ROM's code is one."""
    if not path.exists():
        return False
    whole = path.read_text(errors="replace").rpartition("\n")[0]   # the last line may still be being written
    accesses = re.findall(r"^\w+ 0x([0-9a-f]+) .*pc 0x([0-9a-f]+)$", whole, re.MULTILINE)
    return any(int(address, 16) in DOWNLOADER and int(code, 16) in ROM_CODE for address, code in accesses)


def rom_start(console, void, seconds, start=0):
    """What the ROM started: "prompt" with the loader stopped at its prompt by a key, before its
    boot command, or "downloader" when the ROM found nothing to start."""
    guard, pressed = Guard(seconds), False
    while not guard.passed():
        if downloader_seen(void):
            require(BANNER.encode() not in console.data[start:], "partial firmware entered before the downloader")
            return "downloader"
        said = console.data[start:]
        if PROMPT in said:
            return "prompt"
        if AUTOBOOT in said and not pressed:
            console.uart.sendall(b" ")
            pressed = True
        console.alive()
        time.sleep(.01)
    raise TimeoutError(f"the ROM reached neither the loader's prompt nor its downloader in {guard.said()}")


def stop_loader(console, void, seconds, start=0):
    require(rom_start(console, void, seconds, start) == "prompt", "the ROM entered its downloader: no loader copy was startable")


def build_line(build):
    """What a build says of itself at every start."""
    return f"Build: {json.loads((Path(build) / 'manifest.json').read_text())['build_id']}\r"


def ran(text, line, entry="primary"):
    """One loader start, and it is this build's, entered as named: both copies say one version, so only
    the build line and the entry tell them apart."""
    require(text.count(BANNER) == 1 and line in text, f"the loader that started is not the one that says {line.strip()}")
    require({"primary": "failure stops at the console", "secondary": "failure restarts primary"}[entry] in text,
            f"the loader was not entered as {entry}")
    require(SAVED_RAN not in text, "the saved environment was run")


def verified(text, source, parts=3):
    """The loader checked every part of one FIT and started it, and Linux was told where it is from."""
    require(text.count("sha256+ OK") == parts, f"the FIT's {parts} parts were not each verified once")
    require("Starting kernel" in text and f"zlktr.source={source}" in text, f"Linux was not started from {source}")


def selector(console):
    """SRC_GPR10, read at the loader's prompt."""
    found = re.search(r"020d8044:\s*([0-9a-fA-F]{8})", console.command("md.l 20d8044 1"))
    require(found is not None, "cannot read the secondary boot selector")
    return int(found[1], 16)


def enter_copy_2(console, qmp, void, seconds):
    """From a power-on: the first copy is stopped at its prompt, the selector set, and a reset
    makes the ROM start the second. Returns where that start begins on the console, and the resets
    counted before it."""
    stop_loader(console, void, seconds)
    before = selector(console)
    require(not before & SECONDARY_BIT, "a power-on selected the second copy")
    console.command(f"mw.l 20d8044 {before | SECONDARY_BIT:x} 1")
    require(selector(console) & SECONDARY_BIT, "the selector did not take the second copy")
    counted, start = resets(qmp), len(console.data)
    console.send("reset")
    return start, counted


def ssh_banner(port, seconds=5):
    """What the forwarded SSH port sends unprompted: dropbear's identification line, or nothing."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=seconds) as probe:
            probe.settimeout(seconds)
            return probe.recv(256).decode(errors="replace").strip() or "(connection closed, no banner)"
    except OSError as exc:
        return f"({type(exc).__name__}: {exc})"


def wait_ssh(port, seconds):
    machine, guard = Machine(port), Guard(seconds)
    while not guard.passed():
        if machine.ssh("true")[0] == 0:
            return machine
        time.sleep(1)
    # The machine's net.pcap (kept beside console.log) holds both directions of every session.
    raise TimeoutError(f"recovery SSH unavailable; banner probe: {ssh_banner(port)}")


def to_recovery(args, console, port, tftp, recovery, start=0):
    """Recovery served, and fetched and started by whichever loader is starting, by its own policy. Returns the machine."""
    tftp_put(tftp, BOOT_FILE, recovery[0])
    console.until(RECOVERY_UP, args.seconds + 60, start)
    verified(console.data[start:].decode(errors="replace"), "tftp")
    machine = wait_ssh(port, args.seconds)
    rc, line = answered(machine, "cat /proc/cmdline")
    require(rc == 0 and {"recovery", "zlktr.source=tftp", "zlktr.image=" + recovery[1]["image_id"]} <= set(line.split()),
            "the loader started another image than recovery")
    return machine


def unwritten(qmp, case, copy, what):
    """The machine stopped, and no program or erase tried since the guard was last set: the chip is the kept copy."""
    qmp.cmd("stop")
    require(refused(qmp) == 0, f"{what} attempted a NAND write")
    case.unchanged(copy, what)


def restart(args, console, qmp, port, package, mode, out):
    """A named restart by the loader writer's tool, to a recovery that answers; the chip locked. Returns what was said."""
    allow(qmp)
    start = len(console.data)
    services.run(port, "bootloader", "restart", package, out, "--mode", mode)
    console.until(RECOVERY_UP, args.seconds + 60, start)
    wait_ssh(port, args.seconds)
    require(refused(qmp) == 0, "the restart attempted a NAND write")
    return console.data[start:].decode(errors="replace")
