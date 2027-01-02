"""The release: a FIT with a kernel and tree and no ramdisk, whose kernel mounts its root from flash.

Its line (`ubi.mtd=ubi root=ubi0:system ... init=/sbin/supervisor`) has no rdinit, so the loader's
`boot.ramdisk = optional` is what these cases prove. The chip holds the run file's system volume,
put there as on the unit (chip.start_chip).
"""
import re

from .boot import BANNER, build_line, ran, verified, wait_ssh
from .chip import start_chip, ubi_only
from .contract import require
from .emulator import Case, allow, answered, free_port, guest, machine_seconds, machine_wait, refused
from .unattended import slot_order, slot_said, whole

MOUNTED = b"VFS: Mounted root (ubifs filesystem) readonly"
INIT = b"Run /sbin/supervisor as init process"
# Seconds a release must stay up with no reset: past the kernel's watchdog open time-out (30 s,
# CONFIG_WATCHDOG_OPEN_TIMEOUT) and the loader's WDOG1 period (60 s) after it, twice over. A
# release whose init does not take the watchdog over resets inside it, and on the unit would loop.
HOLD = 180


def released(console, qmp, fit, build, seconds, start=0, source="nand-a", hold=HOLD):
    """The first copy, holding `build`, starts the release from `source` and it stays up: no write up to its init,
    then only in the ubi partition. The guard is LOCKED when this is called."""
    began = machine_seconds()
    console.until(MOUNTED, seconds + 90, start)
    took = round(machine_seconds() - began, 1)
    console.until(INIT, 30, start)
    text = console.data[start:].decode(errors="replace")
    ran(text, build_line(build))
    size = fit[0].stat().st_size
    if source == "tftp":
        require(f"Bytes transferred = {size}" in text and "XZ_NETWORK_BOOT_FAILED" not in text and "Slot " not in text, "the loader did not fetch the whole FIT")
    else:
        require("XZ_NETWORK_BOOT_FAILED" in text, "the network step did not fail with no file served")
        require(slot_said("a", whole, size) in text and "Slot B:" not in text, "the loader did not read the release from kernel_a first")
    verified(text, source, parts=2)
    line = re.search(r"Kernel command line: (.*)", text)
    require(line and "root=ubi0:system" in line[1] and "rdinit=" not in line[1] and "Loading Ramdisk" not in text, "Linux was not started on the release's line")
    require(refused(qmp) == 0, "the boot attempted a NAND write before its init")
    allow(qmp, ubi_only(build))   # the supervisor mounts config and data read-write

    def up():
        later = console.data[start:].decode(errors="replace")
        require(later.count(BANNER) == 1 and "Kernel panic" not in later,
                f"the release did not stay up: reset or panic {round(machine_seconds() - began)} s of the machine's clock after its start")

    machine_wait(hold, check=up, poll=1)   # on the machine's clock: with no reset in it, the guest's uptime
    require(refused(qmp) == 0, "the running release wrote outside the ubi partition")
    return dict(seconds_to_root=took, source=source, held_seconds=hold, command_line=line[1].strip())


def release(args, out, name):
    """A power-on into the release: release-tftp by the loader's own fetch, release-slot-a from kernel_a with
    nothing served, in the plain start's slot order."""
    with Case(out, name) as case:
        served = name == "release-tftp"
        require(slot_order(args.info, "primary") == ["a", "b"], "the build's plain start does not read kernel_a first")
        case.result["start"] = start_chip(args, case.directory / "start", case.nand, args.build, args.run.system_volume,
                                          None if served else {"a": args.package[0]})
        if served:
            case.serve(args.package[0])
        port = free_port()
        with guest(args, case.nand, case.directory / "boot-1", case.tftp, port) as (console, qmp, _):
            case.result.update(released(console, qmp, args.package, args.build, args.seconds, source="tftp" if served else "nand-a"))
            # A deck under development runs the supervisor's dev plan from flash: SSH by key, its
            # host key made once on config (the root is read-only), so a unit on the release can be
            # read and restarted over the network.
            rc, said = answered(wait_ssh(port, 60), "cat /proc/cmdline; ls /var/lib/config/dropbear")
            require(rc == 0 and " dev " in f" {said.splitlines()[0]} " and "dropbear_ed25519_host_key" in said,
                    f"no SSH login on the release with its host key on config: {said[:200]!r}")
    return case.result
