"""What the captured ROM makes of each loader layout, and the board the loader brings up, seen from its prompt."""
import hashlib
import re
import tempfile
import zlib
from pathlib import Path

from .boot import BANNER, KERNEL_BITS, SECONDARY_BIT, build_line, ran, rom_start, selector, stop_loader, unwritten, verified
from .chip import chip
from .contract import FIT, PAGE, require
from .emulator import PROMPT, SHELL_PROMPTS, Case, guest, machine_wait, resets
from .nand import COPY_STARTS, FCB_PAGES, SLOTS, damage_page, erase_page, turn_bits
from .published import BOOTM
from .tree import compiled_leaves
from .unattended import handed_over

RAMOOPS_END = 0x4d100000  # recovery's pstore: 0x4d000000, 1 MiB
# The loader's two pictures, each one solid colour: as its console names it, and as it is scanned out.
PICTURES = {"magenta": "ff00ff", "amber": "ffa600"}


def lit(colour="magenta"):
    return f"Display: 800x480 {colour} RGB565 from the tree's panel, LVDS0 30000 kHz, backlight on after 1 whole frames"


def properties(qmp, device, *names):
    return {name: qmp.cmd("qom-get", path=f"/machine/{device}", property=name) for name in names}


def backlight_pwm(body):
    """PWM1's period and sample registers at the tree's default brightness, from the compiled backlight
    node, as U-Boot's drivers reach them: the duty in whole ns, then its share of the period's whole
    counts at 66 MHz; the period register holds two counts less than a period."""
    cells = lambda name: [int(v, 0) for v in re.search(rf"{name}\s*=\s*<([^>]+)>;", body)[1].split()]
    levels, steps, level = cells("brightness-levels"), cells("num-interpolated-steps")[0], cells("default-brightness-level")[0]
    at, rest = divmod(level, steps)
    value = levels[at] * steps + ((levels[at + 1] - levels[at]) * rest if rest else 0)
    period = cells("pwms")[2]
    counts, duty = period * 66 // 1000, period * value // (max(levels) * steps)
    return counts - 2, counts * duty // period


def picture_shown(qmp, colour="magenta"):
    """xz-emu's scan-out of IPU1 channel 23: the loader's frame must be 800x480 in one colour."""
    with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
        dump = Path(scratch) / "ipu1.ppm"
        qmp.cmd("screendump", filename=str(dump), device="ipu1")
        data = dump.read_bytes()
    head, _, pixels = data.partition(b"\n255\n")
    require(head.split() == [b"P6", b"800", b"480"] and pixels == bytes.fromhex(PICTURES[colour]) * (800 * 480),
            f"IPU1 picture is not the loader's {colour} frame: header {head[:20]!r}, first pixels {pixels[:9].hex()}")
    return dict(width=800, height=480, rgb=PICTURES[colour], sha256=hashlib.sha256(data).hexdigest())


# The pad groups the loader leaves on the pads whole: those it applies through the pin
# controller (iomuxc's pinctrl-0 and the devices it probes), and those its board code sets to
# the tree's values itself (backlight, NAND; the LAN switch reset is in enetgrp). Every other
# group's GPIO-mode pins it applies too (board_init), leaving function pads to their drivers.
LOADER_PAD_GROUPS = ("hoggrp", "uart1grp", "enetgrp", "backlightgrp", "gpmi_nandgrp")


def expected_pads(build):
    """{offset: value} the loader must leave in IOMUXC, from the compiled tree's six-cell pins as
    U-Boot's i.MX pin controller writes them: the mux mode (SION, bit 30 of the config, as mux
    bit 4), the pad control unless bit 31 (no pad control), the input select where there is one."""
    leaves = dict((name, body) for name, body in compiled_leaves(build)[2])
    want = {}
    for group in LOADER_PAD_GROUPS:
        require(re.search(r"fsl,pins\s*=", leaves.get(group, "")), f"no compiled pins for {group}")
    for group, body in leaves.items():
        cells = re.search(r"fsl,pins\s*=\s*<([^>]+)>;", body)
        if not cells:
            continue
        values = [int(v, 0) for v in cells[1].split()]
        for i in range(0, len(values), 6):
            mux_reg, conf_reg, input_reg, mux, select, config = values[i:i + 6]
            # Whole groups the loader applies; elsewhere every GPIO-mode pin (board_init).
            if group not in LOADER_PAD_GROUPS and mux & 7 != 5:
                continue
            for offset, value in ((mux_reg, mux | (0x10 if config & (1 << 30) else 0)),) + \
                    (((conf_reg, config & ~(1 << 30)),) if not config & (1 << 31) else ()) + \
                    (((input_reg, select),) if input_reg else ()):
                require(want.get(offset, value) == value, f"{group}: two values for IOMUXC {offset:#05x}")
                want[offset] = value
    return want


def pad_readback(qmp, build):
    """The loader's pads, read from xz-emu's IOMUXC, against the compiled tree."""
    lines = qmp.cmd("qom-get", path="/machine/iomuxc", property="dump").splitlines()
    regs = {}
    for line in lines:
        parts = line.split()
        if len(parts) >= 3:
            regs[int(parts[0], 16)] = (int(parts[1], 16), int(parts[2]), parts[3] if len(parts) > 3 else "")
    want = expected_pads(build)
    wrong = [f"{offset:03x} {regs.get(offset, (None,))[0] if offset in regs else 'absent'} != {value:08x} {regs.get(offset, (0, 0, ''))[2]}"
             for offset, value in sorted(want.items()) if regs.get(offset, (None,))[0] != value]
    unwritten = [f"{offset:03x} {regs[offset][2]}" for offset in sorted(want) if offset in regs and regs[offset][1] == 0]
    require(not wrong, f"{len(wrong)} pad registers are not the tree's: {wrong[:8]}")
    return dict(checked=len(want), groups=list(LOADER_PAD_GROUPS), already_at_reset=unwritten,
                no_register=qmp.cmd("qom-get", path="/machine/iomuxc", property="count-no-register"))


def display_registers(qmp):
    """The clock controller, GPIO and LVDS registers the display path sets."""
    values = {}
    for name, address in (("gpio5_dr", 0x020ac000), ("gpio5_gdir", 0x020ac004),
                          ("pll_video", 0x020c80a0), ("cscmr2", 0x020c4020),
                          ("cs2cdr", 0x020c402c), ("chsccdr", 0x020c4034),
                          ("gpr2", 0x020e0008), ("gpr3", 0x020e000c)):
        reply = qmp.cmd("human-monitor-command", **{"command-line": f"xp /1wx {address:#x}"})
        match = re.search(r":\s+0x([0-9a-fA-F]+)", reply)
        require(match is not None, f"cannot read display register {name}: {reply!r}")
        values[name] = int(match[1], 16)
    return values


def inspect_board(console, qmp, build):
    """The board as the loader leaves it at its prompt. Returns what was read."""
    boot = console.data.decode(errors="replace")
    require(BANNER in boot and "Board: Pioneer DJ XDJ-XZ" in boot, "board banner missing")
    # The panel is lit and IPU1 scans the loader's picture out.
    require(lit() in boot, "the display did not come up lit")
    ipu = properties(qmp, "ipu1", "scanning", "cha-en", "count-frames")
    require(ipu["scanning"] and ipu["cha-en"] & (1 << 23), f"IPU1 is not scanning channel 23: {ipu}")
    machine_wait(1)  # frames count by the machine's time, also while the loader polls at its prompt
    require(properties(qmp, "ipu1", "count-frames")["count-frames"] > ipu["count-frames"], f"IPU1's frames do not advance: {ipu}")
    picture = picture_shown(qmp)
    # The loader's hub set-up reached the modelled RTL8309M: Ext0 forced to RMII 100/full, link up.
    hub = properties(qmp, "rtl8309", "ext0-mode", "ext0-ability")
    require(hub["ext0-mode"] & 7 == 3 and hub["ext0-ability"] & 0xff == 0x0f, f"LAN hub Ext0 not forced: {hub}")
    require("LAN hub: Ext0 RMII 100/full forced" in boot and "LAN hub: port 0 link up" in boot, "LAN hub set-up not reported")
    require("bootdelay=1" in console.command("printenv bootdelay") and "Boot: factory address read; DHCP/TFTP, then kernel slots" in boot,
            "the loader did not set its boot policy")
    # The board tree's pad group (iomuxc's pinctrl-0, hoggrp: the parked pads at the board's
    # pulls) is applied when the loader probes the pin controller. xz-emu has no pad
    # registers, so the probe is what can be seen; the values are the compiled tree's.
    tree = console.command("dm tree")
    require(re.search(r"pinctrl\s+\d+\s+\[ \+ \]\s+fsl_imx6q_iomuxc\s", tree), "the loader did not probe iomuxc")
    require(re.search(r"pinconfig\s+\d+\s+\[ \+ \]\s+pinconfig\s+.*hoggrp", tree), "the board's pad group (hoggrp) was not applied")
    # The boot ROM's last page (0x17000-0x17fff) is a bus error on the unit; neither the ROM's
    # path into the loader nor the loader may touch it.
    require(qmp.cmd("qom-get", path="/machine", property="rom-page-refused") == 0, "an access reached the boot ROM's refused last page")
    pads = pad_readback(qmp, build)
    # The tree's GPIO hogs (CONFIG_GPIO_HOG), both output-high: USBAHUB_xRST (gpio3_31), the
    # USB-A hub out of reset; LANHUB_xRST (gpio4_31), the LAN switch out of reset.
    for name, base in (("gpio3", 0x020a4000), ("gpio4", 0x020a8000)):
        dr, gdir = (int(re.search(r":\s+0x([0-9a-fA-F]+)", qmp.cmd("human-monitor-command", **{"command-line": f"xp /1wx {base + o:#x}"}))[1], 16)
                    for o in (0, 4))
        require(dr & gdir & (1 << 31), f"{name}_31 is not driven high as the tree's hog holds it: DR {dr:#x} GDIR {gdir:#x}")
    pwm = properties(qmp, "pwm1", "enabled", "period", "sample")
    want = backlight_pwm(dict(compiled_leaves(build)[2])["backlight"])
    require(pwm["enabled"] and (pwm["period"], pwm["sample"]) == want, f"PWM1's period and sample are not the board tree's {want}: {pwm}")
    regs = display_registers(qmp)
    require(regs["gpio5_dr"] & regs["gpio5_gdir"] & (1 << 19), "the backlight is not enabled")
    require(regs["pll_video"] & 0x801b307f == 0x80002023 and regs["cscmr2"] & (1 << 10) and
            not (regs["cs2cdr"] & (7 << 9)) and regs["chsccdr"] & 7 == 3, "display CCM clock mismatch")
    memory = console.command("bdinfo")
    require(re.search(r"-> start\s*=\s*0x10000000", memory) and re.search(r"-> size\s*=\s*0x40000000", memory), "wrong DDR geometry")
    fb = re.search(r"FB base\s*=\s*0x([0-9a-fA-F]+)", memory)
    reloc = re.search(r"relocaddr\s*=\s*0x([0-9a-fA-F]+)", memory)
    require(fb and reloc and "800x480x16" in memory, "missing RGB565 reservation")
    require(0x20000000 <= int(reloc[1], 16) < int(fb[1], 16) and int(fb[1], 16) + 768000 <= 0x50000000, "display/U-Boot overlaps Linux")
    # Recovery's ramoops region (reserved in the control tree) must lie below
    # all of U-Boot, its stack included, with 1 MiB of stack margin.
    stack = re.search(r"sp start\s*=\s*0x([0-9a-fA-F]+)", memory)
    require(stack and int(stack[1], 16) - 0x100000 >= RAMOOPS_END, "U-Boot reaches the ramoops region")
    geometry = console.command("nand info")
    for name, value, unit in (("Page size", 2048, "b"), ("OOB size", 64, "b"), ("Erase size", 131072, "b"),
                              ("ecc strength", 8, "bits"), ("ecc step size", 512, "b")):
        require(re.search(name + r"\s+" + str(value) + " " + unit, geometry), f"wrong NAND {name}")
    return dict(registers=regs, framebuffer=int(fb[1], 16), relocation=int(reloc[1], 16), ipu=ipu, pwm=pwm, pads=pads, picture=picture)


def start_linux(console, package, seconds):
    """The FIT in memory checked and started by the loader's own boot command, up to a shell that answers."""
    console.command("setenv verify yes")
    console.command("setenv bootargs " + package[1]["bootargs"])
    start = len(console.data)
    console.send(BOOTM)
    text = console.until(SHELL_PROMPTS + (PROMPT,), seconds, start).decode(errors="replace")
    require("Starting kernel" in text and text.count("sha256+ OK") == 3, "the FIT was not verified and started")
    handed_over(text, package)
    start = len(console.data)
    console.send("echo XZ_BOOT_OK")
    require(re.search(rb"[\r\n]XZ_BOOT_OK\r?\n", console.until(SHELL_PROMPTS, 15, start)), "the Linux shell did not run a command")


def rejected(console, part):
    """Each part of the FIT in memory is checked before anything starts."""
    console.command("setenv verify yes")
    said = console.command(BOOTM)
    require("Bad Data Hash" in said and "Starting kernel" not in said, f"a FIT with a changed {part} was accepted")


# What each case does to a chip that would start: the pages damaged (one that reads, whose header or
# body ECC cannot mend), or erased. The ROM is to start a loader from it, or find none.
COPY = [start // PAGE for start in COPY_STARTS]
ROM_CASES = {
    "loader-header-fallback": dict(damage=COPY[:1]),
    "loader-headers-missing": dict(damage=COPY, starts=False),
    "loader-body-fault": dict(damage=[COPY[0] + 50], starts=False),
    # The same broken first copy, with every FCB starting firmware 1 at copy 2: the state copy 1 is rewritten in.
    "fcb-redirect": dict(damage=[COPY[0] + 50], redirect=True),
    "fcb-fallback": dict(erase=FCB_PAGES[:1]),
    # One control block left, a bit turned in every byte the ROM mends.
    "fcb-mended": dict(erase=FCB_PAGES[1:], turn=FCB_PAGES[:1]),
    "fcb-missing": dict(erase=FCB_PAGES, starts=False),
}


def rom(args, out, name):
    """What the captured ROM starts from a damaged layout: the rules states.py's model applies."""
    layout = ROM_CASES[name]
    with Case(out, name) as case:
        chip(args, case.nand, args.build, args.build, redirect=layout.get("redirect", False))
        for page in layout.get("damage", ()):
            damage_page(case.nand, page)
        for page in layout.get("erase", ()):
            erase_page(case.nand, page)
        for page in layout.get("turn", ()):
            turn_bits(case.nand, page)
        before = case.keep("before.img")
        with guest(args, case.nand, case.directory / "boot-1") as (console, qmp, void):
            ended = case.result["rom_end"] = rom_start(console, void, args.seconds)
            require(ended == ("prompt" if layout.get("starts", True) else "downloader"), f"the ROM ended at the {ended}")
            if ended == "prompt":
                text = console.data.decode(errors="replace")
                ran(text, build_line(args.build))
                # Started as the second copy because the first's header is past reading: a restart would do the same
                # again without end, so this loader must stop at its console and not restart.
                require(("primary header unusable" in text) == (name == "loader-header-fallback"), "the loader misread why it was started")
            # A redirected FCB never leads to the broken copy; every other damaged page was read and failed.
            read = qmp.cmd("qom-get", path="/machine/gpmi", property="bch-stat-blocks-uncorrectable")
            require((read > 0) == bool(layout.get("damage") and not layout.get("redirect")), f"{read} blocks were past mending")
            unwritten(qmp, case, before, "the boot")
    return case.result


# The audio links' pads, each its mux register and function there: deck 1's bit clock, data, word
# clock and data in (CSI0_DAT4 to 7, AUD3), then deck 2's (KEY_COL0, ROW0, COL1, ROW1, AUD5).
AUDIO_PADS = dict.fromkeys((0x268, 0x26c, 0x270, 0x274), 4) | dict.fromkeys((0x1f8, 0x1fc, 0x200, 0x204), 2)


def audio_pads(args, out, name):
    """A restart with the audio links' pads still on the links, as a panic or the watchdog leaves
    them: the SoC keeps the pads' functions and not the audio mux's routes, whose defaults drive the
    mixer DSP's clocks and deck 1's data. The loader makes every one of them an input twice: in the
    ROM plugin, its first code, and again in board_init, from the tree. Only the count tells the two
    apart, so each pad is to be written exactly twice from the reset to the prompt. The functions are
    set at the loader's prompt, then the SoC is reset."""
    with Case(out, name) as case:
        chip(args, case.nand, args.build, args.build)
        before = case.keep("before.img")
        with guest(args, case.nand, case.directory / "boot-1") as (console, qmp, void):
            def pads(what):
                return [qmp.cmd("qom-get", path="/machine/iomuxc", property=f"{what}-{at:03x}") for at in AUDIO_PADS]

            def functions():
                return [value & 7 for value in pads("reg")]

            stop_loader(console, void, args.seconds)
            require(functions() == [5] * len(AUDIO_PADS), "the pads are not inputs after a power-on")
            for at, function in AUDIO_PADS.items():
                console.command(f"mw.l {0x020e0000 + at:x} {function:x}")
            require(functions() == list(AUDIO_PADS.values()), "the pads were not put on the links")
            counted, again, written = resets(qmp), len(console.data), pads("writes")
            console.send("reset")
            stop_loader(console, void, args.seconds, again)
            require(resets(qmp) == counted + 1, "the SoC was not reset once")
            require(functions() == [5] * len(AUDIO_PADS), f"the audio pads' functions are {functions()} at the prompt, not all inputs (5)")
            writes = case.result["writes"] = [now - then for now, then in zip(pads("writes"), written, strict=True)]
            require(writes == [2] * len(AUDIO_PADS), f"the audio pads were written {writes} times, not once by the plugin and once by board_init")
            unwritten(qmp, case, before, "the restart")
    return case.result


def prompt(args, out, name):
    """A kernel slot read and started by typed commands. slot-a also inspects the board; the ECC cases
    damage one page inside the FIT; fit-components changes each part in memory in turn."""
    with Case(out, name) as case:
        fit = args.package[0].read_bytes()
        chip(args, case.nand, args.build, args.build, {"a": fit})
        start = SLOTS["a"][0]
        if name.startswith("slot-ecc-"):
            damage_page(case.nand, start // PAGE + 100, 1 if name == "slot-ecc-correctable" else 64)
        before = case.keep("before.img")
        with guest(args, case.nand, case.directory / "boot-1") as (console, qmp, void):
            stop_loader(console, void, args.seconds)
            ran(console.data.decode(errors="replace"), build_line(args.build))
            if name == "slot-a":
                case.result["board"] = inspect_board(console, qmp, args.build)
            said = console.command(f"nand read {FIT:x} {start:x} {len(fit):x}", 60)
            counts = properties(qmp, "gpmi", "bch-stat-blocks-corrected", "bch-stat-blocks-uncorrectable")
            if name == "slot-ecc-uncorrectable":
                require("bytes read: ERROR" in said and counts["bch-stat-blocks-uncorrectable"] > 0, "a page past mending was read as good")
            else:
                require(f"{len(fit)} bytes read: OK" in said, "the FIT was not read")
                require(re.search(rf"==>\s*{zlib.crc32(fit):08x}\b", console.command(f"crc32 {FIT:x} {len(fit):x}")), "the FIT read is not the one stored")
                require((counts["bch-stat-blocks-corrected"] > 0) == (name == "slot-ecc-correctable"), f"ECC corrected {counts}")
                if name == "fit-components":
                    for part, where in args.package[1]["image"]["components"].items():
                        at = where["offset"] + where["bytes"] // 2
                        console.command(f"mw.b {FIT + at:x} {fit[at] ^ 1:x} 1")
                        rejected(console, part)
                        console.command(f"mw.b {FIT + at:x} {fit[at]:x} 1")
                        case.note(f"a changed {part} is refused")
                start_linux(console, args.package, args.seconds)
            unwritten(qmp, case, before, "the boot")
    return case.result


# A restart's word and copy (SRC_GPR10 bits 4:2 and 30), then what the start does: what it calls itself, its
# picture, the slot it starts and the word Linux gets.
START_WORDS = (
    (1, False, "magenta", "a", None), (2, False, "amber", "b", "maintenance"), (3, False, "amber", "b", "update"),
    (4, False, "amber", "b", "failed"), (5, False, "magenta", "a", None),
    (1, True, "amber", "b", None), (3, True, "amber", "b", "update"),
)


def start_words(args, out, name):
    """Each word a restart can leave, on a unit with the image in both slots and no file served: the loader takes the word
    and clears it, keeps the register's bits that are the kernel's, shows the picture that goes with it, reads the slot
    it asks for first, and tells Linux the word and the copy. One machine, which a reset takes from each start to the next."""
    with Case(out, name) as case:
        package = args.package[0].read_bytes()
        chip(args, case.nand, args.build, args.build, dict(a=package, b=package))
        before = case.keep("before.img")
        with guest(args, case.nand, case.directory / "boot-1", case.tftp) as (console, qmp, void):
            stop_loader(console, void, args.seconds)
            require("Start: copy 1, no word" in console.data.decode(errors="replace"), "a power-on left a word")
            for word, second, colour, slot, told in START_WORDS:
                what = f"word {word}{' and copy 2' if second else ''}"
                console.command(f"mw.l 20d8044 {word << 2 | KERNEL_BITS | (SECONDARY_BIT if second else 0):x} 1")
                start = len(console.data)
                console.send("reset")
                stop_loader(console, void, args.seconds, start)
                said = console.data[start:].decode(errors="replace")
                ran(said, build_line(args.build), "secondary" if second else "primary")
                require(f"Start: copy {2 if second else 1}, {told or 'no word'}" in said and lit(colour) in said, f"{what}: not the start it asks for")
                require(selector(console) == KERNEL_BITS, f"{what}: the register holds {selector(console):#x}")
                picture_shown(qmp, colour)
                at = len(console.data)
                console.send("run bootcmd")
                console.until(b" as init process", args.seconds, at)
                text = console.data[at:].decode(errors="replace")
                verified(text, f"nand-{slot}")
                line = re.search(r"Kernel command line: (.*)", text)[1].split()
                require([w for w in line if w.startswith(("zlktr.copy=", "zlktr.start="))] == [f"zlktr.copy={2 if second else 1}"] + [f"zlktr.start={told}"] * bool(told),
                        f"{what}: Linux was told {line}")
                other = "b" if slot == "a" else "a"
                require(f"Slot {other.upper()}:" not in text, f"{what}: the other slot was read")
                start = len(console.data)
                qmp.cmd("system_reset")
                stop_loader(console, void, args.seconds, start)
                require(selector(console) == KERNEL_BITS, f"{what}: the word came back")
                case.note(f"{what}: {colour}, kernel_{slot}, {told or 'no word'} for Linux")
            unwritten(qmp, case, before, "the starts")
    return case.result
