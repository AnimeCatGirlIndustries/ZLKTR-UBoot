"""Captured ROM -> NAND U-Boot -> one FIT, delivered by NAND or real TFTP."""
import filecmp
import hashlib
import json
import re
import shutil
import tempfile
import time
import traceback
import zlib

from .contract import ROOT, FIT, require, sha256, verify_build, check_ranges
from .emulator import (COUNTERS, Guard, emu, machine_seconds, machine_wait, recorded, PROMPT, SHELL_PROMPTS, RunDir, display_registers, emulator_build, free_port, framework_commit, framework_snapshot, launcher_sources,
                       guest, hub_state, load_framework, tftp_put)
from .fit import XS, load_spec, load_regions, verify_package
from .published import BOOTM
from .nand import SLOTS, make_fixture
from pathlib import Path

DIAGNOSTIC_CASES = ("slot-a", "slot-b", "slot-bad-block", "slot-ecc-correctable", "slot-ecc-uncorrectable",
         "slot-hash-invalid", "fit-components", "slot-fallback", "environment", "loader-header-fallback",
         "fcb-fallback", "fcb-missing", "fcb-redirect", "loader-headers-missing", "loader-body-fault",
         "tftp-cycle", "tftp-missing", "tftp-corrupt", "secondary-cycle", "hub-no-link")
# The utility image through the loader: fetched, verified, started, its init run. What the
# image then does (the deck, the display takeover, loading recovery) is its own projects' test.
UTILITY_CASES = ("utility-tftp",)
INIT_STARTED = b" as init process"  # the kernel's "Run /init as init process"
RECOVERY_CASES = ("recovery-tftp", "auto-dhcp-missing", "auto-server-missing", "auto-tftp-missing", "auto-fit-corrupt", "auto-linux-hang",
                  "auto-slot-b", "auto-slot-b-bad-block", "auto-slot-b-corrupt", "auto-slot-b-oversize", "auto-tftp-first",
                  "auto-slot-a", "auto-slot-a-fallback", "auto-slot-b-fallback", "auto-slot-recovery", "auto-no-identity", "auto-other-jack", "primary-stop",
                  "loader-states", "loader-a-states", "rollout",
                  "release-write", "release-write-cut-firmware", "release-write-cut-fcb", "release-write-admitted", "release-write-refused",
                  "loader-install", "loader-install-lost", "loader-faults", "kernel-install", "kernel-install-a", "kernel-faults",
                  "loader-a-install", "loader-a-faults")
RELEASE_CASES = ("release-tftp", "release-slot-a")  # xzboot/release.py
CASES = DIAGNOSTIC_CASES + UTILITY_CASES + RECOVERY_CASES + RELEASE_CASES
RAMOOPS_END = 0x4d100000  # recovery's pstore: 0x4d000000, 1 MiB

STOCK_PROMPT = b"U-Boot(NAND) > "
SECONDARY_BIT = 1 << 30


def stock_prompt(console, seconds, start=0):
    console.prompt = STOCK_PROMPT
    text = console.until(STOCK_PROMPT, seconds, start)
    require(b"U-Boot 2009.08" in text, "stock primary banner missing")
    require(b"using default environment" not in text, "stock defaulted its environment")


def secondary_register(console):
    text = console.command("md.l 20d8044 1")
    match = re.search(r"020d8044:\s*([0-9a-fA-F]{8})", text)
    require(match is not None, "cannot read secondary boot selector")
    return int(match[1], 16)


def downloader_seen(path):
    if not path.exists():
        return False
    for line in path.read_text(errors="replace").splitlines():
        fields = line.split()
        if len(fields) > 1:
            try:
                address = int(fields[1], 16)
            except ValueError:
                continue
            if 0x02184800 <= address < 0x02185000:
                return True
    return False


def rom_start(console, void_log, seconds, expect_downloader=False):
    guard = Guard(seconds)
    interrupted = False
    while not guard.passed():
        if downloader_seen(void_log):
            require(expect_downloader, "ROM entered downloader instead of U-Boot")
            require(b"U-Boot 2026.10" not in console.data, "partial firmware entered before recovery")
            return "downloader"
        try:
            text = console.until(PROMPT if interrupted else (PROMPT, b'Hit any key to stop autoboot:'),
                                 1)
            if PROMPT not in text:
                console.uart.sendall(b' ')
                interrupted = True
                continue
            require(not expect_downloader, "corrupt boot image entered U-Boot")
            return "prompt"
        except TimeoutError:
            pass
    raise TimeoutError("ROM did not reach the expected prompt/downloader")


LIT = "Display: 800x480 magenta RGB565 from the tree's panel, LVDS0 30000 kHz, backlight on after 1 whole frames"
DARK = "Display: initialization failed (-19); backlight off"


def ipu_model(qmp):
    """xz-emu's IPU1 state, or None for a machine without the IPU model (B must then fail closed)."""
    try:
        return {name: qmp.cmd("qom-get", path="/machine/ipu1", property=name)
                for name in ("scanning", "conf", "cha-en", "count-resets", "count-mem-resets", "count-frames",
                             "count-no-register")}
    except Exception:
        return None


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


def pwm_model(qmp):
    """xz-emu's PWM1 state, or None for a machine without the PWM model."""
    try:
        return {name: qmp.cmd("qom-get", path="/machine/pwm1", property=name)
                for name in ("enabled", "period", "sample", "duty-permille", "count-samples",
                             "count-soft-resets", "count-no-register")}
    except Exception:
        return None


def magenta_picture(qmp):
    """xz-emu's scan-out of IPU1 channel 23: B's frame must be 800x480 solid magenta."""
    with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
        dump = Path(scratch) / "ipu1.ppm"
        qmp.cmd("screendump", filename=str(dump), device="ipu1")
        data = dump.read_bytes()
    head, _, pixels = data.partition(b"\n255\n")
    require(head.split() == [b"P6", b"800", b"480"] and pixels == b"\xff\x00\xff" * (800 * 480),
            f"IPU1 picture is not B's magenta frame: header {head[:20]!r}, first pixels {pixels[:9].hex()}")
    return dict(width=800, height=480, rgb="ff00ff", sha256=hashlib.sha256(data).hexdigest())


# The pad groups the loader leaves on the pads whole: those it applies through the pin
# controller (iomuxc's pinctrl-0 and the devices it probes), and those its board code sets to
# the tree's values itself (backlight, NAND; the LAN switch reset is in enetgrp). Every other
# group's GPIO-mode pins it applies too (board_init), leaving function pads to their drivers.
LOADER_PAD_GROUPS = ("hoggrp", "uart1grp", "enetgrp", "backlightgrp", "gpmi_nandgrp")


def expected_pads(build):
    """{offset: value} the loader must leave in IOMUXC, from the compiled tree's six-cell pins as
    U-Boot's i.MX pin controller writes them: the mux mode (SION, bit 30 of the config, as mux
    bit 4), the pad control unless bit 31 (no pad control), the input select where there is one."""
    from .tree import compiled_leaves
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


def inspect_board(console, qmp, build=None):
    boot = console.data.decode(errors="replace")
    require("U-Boot 2026.10-xdj-xz" in boot and "Board: Pioneer DJ XDJ-XZ" in boot, "modern board banner missing")
    require("PERSISTENT_ENV_USED" not in boot, "saved environment was executed")
    # The machine decides the display path: with xz-emu's IPU model B must light the
    # panel and scan out; without it, B's read-back gate must refuse and stay dark.
    ipu = ipu_model(qmp)
    lit = ipu is not None
    if lit:
        require(LIT in boot and DARK not in boot, "modelled IPU did not come up lit")
        require(ipu["scanning"] and ipu["cha-en"] & (1 << 23), f"IPU1 is not scanning channel 23: {ipu}")
        machine_wait(1)  # frames count by the machine's time, also while B polls at its prompt
        ipu["count-frames-1s-later"] = ipu_model(qmp)["count-frames"]
        require(ipu["count-frames-1s-later"] > ipu["count-frames"], f"IPU frames do not advance under B: {ipu}")
        ipu["picture"] = magenta_picture(qmp)
    else:
        require(DARK in boot, "missing IPU did not fail safely")
    # B's stock hub set-up reached the modelled RTL8309M: Ext0 forced to RMII 100/full, link up.
    mode = qmp.cmd("qom-get", path="/machine/rtl8309", property="ext0-mode")
    ability = qmp.cmd("qom-get", path="/machine/rtl8309", property="ext0-ability")
    require(mode & 7 == 3 and ability & 0xff == 0x0f, f"LAN hub Ext0 not forced: mode {mode:#x} ability {ability:#x}")
    require("LAN hub: Ext0 RMII 100/full forced" in boot and "LAN hub: port 0 link up" in boot, "LAN hub set-up not reported")
    # The boot command is set whether or not the chip holds a factory record.
    require("bootdelay=1" in console.command("printenv bootdelay") and "Boot: " in boot and "DHCP/TFTP, then kernel slots" in boot,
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
    pads = pad_readback(qmp, build) if build is not None else None
    # The tree's GPIO hogs (CONFIG_GPIO_HOG), both output-high: USBAHUB_xRST (gpio3_31), the
    # USB-A hub out of reset; LANHUB_xRST (gpio4_31), the LAN switch out of reset.
    for name, base in (("gpio3", 0x020a4000), ("gpio4", 0x020a8000)):
        dr, gdir = (int(re.search(r":\s+0x([0-9a-fA-F]+)", qmp.cmd("human-monitor-command", **{"command-line": f"xp /1wx {base + o:#x}"}))[1], 16)
                    for o in (0, 4))
        require(dr & gdir & (1 << 31), f"{name}_31 is not driven high as the tree's hog holds it: DR {dr:#x} GDIR {gdir:#x}")
    pwm = pwm_model(qmp)
    if pwm is not None and lit:
        require(pwm["enabled"], f"PWM1 is not running: {pwm}")
        if build is not None:
            from .tree import compiled_leaves
            want = backlight_pwm(dict(compiled_leaves(build)[2])["backlight"])
            require((pwm["period"], pwm["sample"]) == want, f"PWM1's period and sample are not the board tree's {want}: {pwm}")
    regs = display_registers(qmp)
    require(bool(regs["gpio5_dr"] & (1 << 19)) == lit and regs["gpio5_gdir"] & (1 << 19),
            "backlight enable does not match the display path")
    require(regs["pll_video"] & 0x801b307f == 0x80002023 and regs["cscmr2"] & (1 << 10) and
            not (regs["cs2cdr"] & (7 << 9)) and regs["chsccdr"] & 7 == 3, "display CCM clock mismatch")
    memory = console.command("bdinfo")
    require(re.search(r"-> start\s*=\s*0x10000000", memory) and re.search(r"-> size\s*=\s*0x40000000", memory), "wrong DDR geometry")
    fb = re.search(r"FB base\s*=\s*0x([0-9a-fA-F]+)", memory)
    reloc = re.search(r"relocaddr\s*=\s*0x([0-9a-fA-F]+)", memory)
    require(fb and reloc and "800x480x16" in memory, "missing RGB565 reservation")
    require(0x20000000 <= int(reloc[1], 16) < int(fb[1], 16) and int(fb[1], 16) + 768000 <= 0x50000000, "display/U-Boot overlaps Linux")
    # the archived deck project's recovery ramoops region (reserved in the control tree) must lie below
    # all of U-Boot, its stack included, with 1 MiB of stack margin.
    stack = re.search(r"sp start\s*=\s*0x([0-9a-fA-F]+)", memory)
    require(stack and int(stack[1], 16) - 0x100000 >= RAMOOPS_END, "U-Boot reaches the ramoops region")
    geometry = console.command("nand info")
    for name, value, unit in (("Page size", 2048, "b"), ("OOB size", 64, "b"), ("Erase size", 131072, "b"),
                              ("ecc strength", 8, "bits"), ("ecc step size", 512, "b")):
        require(re.search(name + r"\s+" + str(value) + " " + unit, geometry), f"wrong NAND {name}")
    return dict(registers=regs, framebuffer=int(fb[1], 16), relocation=int(reloc[1], 16), lit=lit, ipu=ipu,
                pwm=pwm, pads=pads,
                scanout_tested=lit, picture_tested=False)


def check_crc(console, size, expected):
    text = console.command(f"crc32 {FIT:x} {size:x}")
    require(re.search(r"==>\s*" + f"{expected:08x}" + r"\b", text), "delivered FIT differs from source")


def nand_read(console, slot, size):
    start, span = SLOTS[slot]
    require(size <= span, "FIT exceeds slot")
    # Fixture admission bounds these cases. A production reader must also bound
    # arbitrary skip-bad expansion at the partition end.
    return console.command(f"nand read {FIT:x} {start:x} {size:x}", 60)


def boot_linux(console, package, seconds, fallback=False, utility=False, recovery=False, lit=False):
    console.command("setenv verify yes")
    console.command("setenv bootargs " + package[1]["bootargs"])
    command = BOOTM
    if fallback:
        size = package[0].stat().st_size
        command = (f"if nand read {FIT:x} 500000 {size:x}; then {command}; fi; echo XZ_SLOT_FALLBACK_B; "
                   f"if nand read {FIT:x} f00000 {size:x}; then {command}; fi")
    start = len(console.data); console.send(command)
    linux = console.until((b"Not backgrounding", PROMPT) if recovery else (INIT_STARTED, PROMPT) if utility else SHELL_PROMPTS + (PROMPT,), seconds, start)
    expected_version = ("Linux version " + package[1]["inputs"]["kernel_release"] + " ").encode()
    require(b"Starting kernel" in linux and expected_version in linux, "expected Linux banner missing")
    require(b"smp: Brought up 1 node, 4 CPUs" in linux, "four CPUs did not start")
    require(linux.count(b"sha256+ OK") == 3, "FIT hashes did not all pass")
    # VIDEO_IPUV3_HANDOFF: B never runs the IPU shutdown. A lit panel is handed over,
    # and the simple-framebuffer node is filled only if the package's tree has one;
    # after a display fault nothing is handed over.
    require(b"IPU frame-end timeout" not in linux, "IPU shutdown ran despite the handover")
    if lit:
        dtb = package[1]["inputs"]["artifacts"]["dtb"]["path"]
        has_node = b"simple-framebuffer" in Path(dtb).read_bytes()
        require(b"frame handed over" in linux, "lit display was not handed over")
        require((b"no simple-framebuffer handover" in linux) != has_node,
                "simple-framebuffer handover does not match the package tree")
    else:
        require(b"frame handed over" not in linux and b"no simple-framebuffer handover" not in linux,
                "display handover ran without an active display")
    if fallback:
        require(b"Bad Data Hash" in linux and re.search(rb"[\r\n]XZ_SLOT_FALLBACK_B\r?\n", linux), "A was not rejected before B")
    if utility:
        require(INIT_STARTED in linux and b"Kernel panic" not in linux, "the utility image's kernel did not reach its init")
    elif not recovery:
        start = len(console.data); console.send("echo XZ_BOOT_OK")
        reply = console.until(SHELL_PROMPTS, 15, start)
        require(re.search(rb"[\r\n]XZ_BOOT_OK\r?\n", reply), "Linux shell did not execute marker")
    return command


def reject_fit(console, package):
    console.command("setenv verify yes")
    text = console.command(BOOTM)
    require("Bad Data Hash" in text and "Starting kernel" not in text, "corrupt FIT was accepted")


def transfer(console, filename, seconds):
    # Isolated QEMU user-network addresses and a synthetic locally administered MAC.
    for command in ("setenv ethaddr 02:00:00:00:00:01", "setenv ipaddr 10.0.2.15", "setenv serverip 10.0.2.2",
                    "setenv netmask 255.255.255.0", "setenv netretry no", "setenv tftptimeout 1000", "setenv tftptimeoutcountmax 2"):
        console.command(command)
    return console.command(f"tftpboot {FIT:x} {filename}", seconds)


def readback(qmp, nand, baseline, attaches_ubi=False):
    """The flash is byte-for-byte what it was. A loader never programs or erases. A kernel whose
    line says ubi.mtd= lays out a chip that has no UBI yet: the write guard refuses those, and
    they are counted, not failed (`attaches_ubi`)."""
    qmp.cmd("stop")
    counts = {n: qmp.cmd("qom-get", path="/machine/gpmi", property=n) for n in COUNTERS}
    require(counts["bch-stat-pages-encoded"] == 0, "guest programmed NAND")
    require(attaches_ubi or counts["fault-fired-fail"] == 0, "guest attempted NAND program/erase")
    filecmp.clear_cache()
    require(filecmp.cmp(nand, baseline, shallow=False), "raw NAND data/OOB changed")
    return dict(counters=counts, nand_sha256=sha256(nand), raw_byte_compare=True)


def hub_no_link(framework, args, info, package, out, case):
    """LINK cable out: stock A's 20 s port-0 wait and B's wait on every port expire; B records the link as down
    (xz_link=down), so its boot command skips the network and goes to the kernel slots.

    The hub's registers after each loader are recorded for xz-emu, not asserted.
    """
    directory = out / case; directory.mkdir()
    run = RunDir()
    nand, baseline = run.path / "nand.img", run.path / "baseline.img"
    result = dict(case=case, status="failed", checks=[], hub={})
    try:
        result["fixture"] = make_fixture(framework, nand, args.boot_raw, args.build, info, package, case)
        shutil.copyfile(nand, baseline)
        result["nand_before_sha256"] = sha256(nand)
        tftp = run.path / "tftp"; tftp.mkdir(); tftp_put(tftp, "boot.itb", package[0])
        with guest(framework, args, nand, directory / "boot-1", tftp, link=False) as (console, qmp, void):
            began = machine_seconds()
            stock_prompt(console, args.seconds)
            result["stock_prompt_seconds"] = round(machine_seconds() - began, 1)
            result["hub"]["after_stock_A"] = hub_state(qmp)
            # A's own hub code runs only when it uses the network: one DHCP, no download.
            console.command("setenv autoload no")
            # With the cable out A's BOOTP retries without end; stop it after three.
            began, at = machine_seconds(), len(console.data)
            console.send("dhcp")
            console.until(b"BOOTP broadcast 3", args.seconds, at)
            console.uart.sendall(b"\x03")
            reply = console.until(STOCK_PROMPT, 30, at).decode(errors="replace")
            result["stock_dhcp"] = dict(seconds_to_third_broadcast=round(machine_seconds() - began, 1),
                                        hub_lines=[l for l in reply.splitlines() if "LANHUB" in l or "rtl8309" in l],
                                        fec_link_down="Link is down" in reply)
            result["hub"]["after_stock_A_dhcp"] = hub_state(qmp)
            before = secondary_register(console)
            console.command(f"mw.l 20d8044 {before | SECONDARY_BIT:x} 1")
            start = len(console.data)
            console.send("reset")
            console.prompt = PROMPT
            require(rom_start(console, void, args.seconds) == "prompt", "secondary B did not reach its prompt")
            boot = console.data[start:].decode(errors="replace")
            require("LAN hub: Ext0 RMII 100/full forced" in boot, "B did not force the hub's Ext0")
            wait = re.search(r"LAN hub: no link on any port after (\d+) ms", boot)
            require(wait is not None, "B's link wait did not expire")
            result["b_link_wait_ms"] = int(wait[1])
            result["hub"]["after_B"] = hub_state(qmp)
            link = console.command("printenv xz_link")
            require("xz_link=down" in link, f"B did not record the link as down: {link!r}")
            result["checks"].append("stock A and B link waits expire with the LINK cable out; B records xz_link=down, "
                                    "on which its boot command skips the network")
            result["cold_boots"] = [readback(qmp, nand, baseline)]
        result["nand_after_sha256"] = sha256(nand)
        require(result["nand_before_sha256"] == result["nand_after_sha256"], "NAND changed after guest exit")
        result["status"] = "passed"
    except BlockingIOError as exc:
        result.update(status="blocked", error=str(exc))
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result


def run_case(framework, args, info, package, out, case):
    if case == 'hub-no-link':
        return hub_no_link(framework, args, info, package, out, case)
    if case == 'primary-stop':
        from .installation import primary_stop
        return primary_stop(framework, args, info, package, out, case)
    if case in ('auto-no-identity', 'auto-other-jack'):
        from .installation import any_network
        return any_network(framework, args, info, package, out, case)
    if case.startswith('auto-'):
        from .installation import network_failure
        return network_failure(framework, args, info, package, out, case)
    if case == 'rollout':
        from .rollout import rollout
        return rollout(framework, args, info, package, out)
    from . import release_write
    if case.startswith('release-write') or case == release_write.LOST:
        if not hasattr(args, 'release_write_start'):       # the chip the unit holds, made once for these cases
            args.release_write_start = release_write.start_chip(framework, args, out)
            (out / 'release-write-start.json').write_text(json.dumps(args.release_write_start[2], indent=2) + '\n')
        run = release_write.install_lost if case == release_write.LOST else release_write.release_write
        return run(framework, args, info, args.release_write_start[1], out, case)
    if case in ('loader-states', 'loader-a-states'):
        from .installation import copy_states
        return copy_states(framework, args, info, package, out, case)
    if case == 'loader-faults':
        from .installation import fault_campaign
        return fault_campaign(framework, args, info, package, out)
    if case == 'loader-a-install':
        from .installation import copy_case
        return copy_case(framework, args, info, package, out, case)
    if case == 'loader-a-faults':
        from .installation import copy_faults
        return copy_faults(framework, args, info, package, out)
    if case in ('kernel-install', 'kernel-install-a'):
        from .installation import slot_case
        return slot_case(framework, args, info, package, out, case)
    if case == 'kernel-faults':
        from .installation import slot_faults
        return slot_faults(framework, args, info, package, out)
    if case == 'loader-install':
        from .installation import run_case as install_case
        return install_case(framework, args, info, package, out, case)
    directory = out / case; directory.mkdir()
    run = RunDir()
    nand, baseline = run.path / "nand.img", run.path / "baseline.img"
    result = dict(case=case, status="failed", checks=[], cold_boots=[], kernel_delivery=None)
    try:
        result["fixture"] = make_fixture(framework, nand, args.boot_raw, args.build, info, package, case)
        if case in UTILITY_CASES:
            # The unit's ubi is laid out (system, config, data), and the utility kernel attaches
            # it at boot. An erased one makes UBI try to format it, against a guard that refuses
            # every erase, and its retries can outlast the loader's watchdog on a loaded host.
            from .tree import compiled_leaves, compiled_partitions
            ubi = next(p for p in compiled_partitions(compiled_leaves(args.build)[2]) if p["name"] == "ubi")
            u0, u1 = ubi["offset"] // 2048 * 2112, (ubi["offset"] + ubi["bytes"]) // 2048 * 2112
            laid = args.run.captures["release_chip"].read_bytes()
            with nand.open("r+b") as stream:
                stream.seek(u0)
                stream.write(laid[u0:u1])
            result["fixture"]["ubi"] = f"laid out, from the run file's release_chip ({args.run.record['release_chip'][:12]})"
        shutil.copyfile(nand, baseline)
        result["nand_before_sha256"] = sha256(nand)
        secondary = case == "secondary-cycle"
        utility = case in UTILITY_CASES
        recovery = case == "recovery-tftp"
        network = case.startswith("tftp-") or secondary or utility or recovery
        port = free_port() if utility or recovery else None
        tftp = run.path / "tftp" if network else None
        if network:
            tftp.mkdir(); tftp_put(tftp, "boot.itb", package[0])
            if case == "tftp-corrupt":
                image = bytearray((tftp / "boot.itb").read_bytes())
                part = package[1]["image"]["components"]["kernel"]
                image[part["offset"] + part["bytes"] // 2] ^= 1
                tftp_put(tftp, "boot.itb", bytes(image))
        with guest(framework, args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            if secondary:
                stock_prompt(console, args.seconds)
                result["hub_after_stock_A"] = hub_state(qmp)  # for xz-emu; not asserted
                before = secondary_register(console)
                require(not before & SECONDARY_BIT, "cold start selected secondary")
                console.command(f"mw.l 20d8044 {before | SECONDARY_BIT:x} 1")
                require(secondary_register(console) == before | SECONDARY_BIT, "secondary selector did not latch")
                result["warm_reset_checks"] = [readback(qmp, nand, baseline)]
                qmp.cmd("cont")
                console.send("reset")
                console.prompt = PROMPT
            expected = case in ("fcb-missing", "loader-headers-missing", "loader-body-fault")
            result["rom_end"] = rom_start(console, void, args.seconds, expected)
            if expected:
                result["checks"].append("ROM downloader setup; USB recovery transport remains unmodeled")
            else:
                result["display"] = inspect_board(console, qmp, args.build)
                result["hub_after_B"] = hub_state(qmp)  # for xz-emu; not asserted
                if secondary:
                    require(not secondary_register(console) & SECONDARY_BIT, "modern loader did not consume secondary selection")
                size = package[0].stat().st_size
                if network:
                    console.command("setenv xz_trial RAM_ONLY")
                    delivered = transfer(console, "missing.itb" if case == "tftp-missing" else "boot.itb", args.seconds)
                    if case == "tftp-missing":
                        require("File not found" in delivered and "Bytes transferred" not in delivered, "missing TFTP file accepted")
                        result["checks"].append("real TFTP missing-file error returns to prompt")
                    else:
                        require(f"Bytes transferred = {size}" in delivered, "TFTP transfer missing or wrong size")
                        check_crc(console, size, zlib.crc32((tftp / "boot.itb").read_bytes()))
                        result["kernel_delivery"] = "tftp via modeled FEC"
                        if case == "tftp-corrupt":
                            reject_fit(console, package)
                        else:
                            result["boot_command"] = boot_linux(console, package, args.seconds, utility=utility, recovery=recovery,
                                                                 lit=result["display"]["lit"])
                            if recovery:
                                from .recovery import verify
                                result["recovery"] = verify(framework, void.parent, directory / "boot-1", port, package, args.seconds, console)
                else:
                    delivered = nand_read(console, result["fixture"]["selected_slot"], size)
                    if case == "slot-ecc-uncorrectable":
                        require("bytes read: ERROR" in delivered, "uncorrectable read accepted")
                    else:
                        require(f"{size} bytes read: OK" in delivered, "NAND FIT read failed")
                        check_crc(console, size, result["fixture"]["stored_fit_crc32"])
                        result["kernel_delivery"] = "nand"
                        if case == "slot-hash-invalid":
                            reject_fit(console, package)
                        elif case == "fit-components":
                            image = package[0].read_bytes()
                            for name, part in package[1]["image"]["components"].items():
                                offset = part["offset"] + part["bytes"] // 2
                                console.command(f"mw.b {FIT + offset:x} {image[offset] ^ 1:x} 1")
                                reject_fit(console, package)
                                console.command(f"mw.b {FIT + offset:x} {image[offset]:x} 1")
                                result["checks"].append(f"corrupt {name} rejected")
                            check_crc(console, size, zlib.crc32(image))
                        else:
                            result["boot_command"] = boot_linux(console, package, args.seconds, case == "slot-fallback",
                                                                 lit=result["display"]["lit"])
                if result["display"]["lit"]:
                    result["display"]["ipu_after_linux"] = ipu_model(qmp)  # Linux owns it now; recorded
                else:
                    require(not display_registers(qmp)["gpio5_dr"] & (1 << 19), "backlight enabled at handoff")
            ubi = "ubi.mtd=" in package[1]["bootargs"] and result.get("boot_command") is not None
            result["cold_boots"].append(readback(qmp, nand, baseline, attaches_ubi=ubi))
            if ubi:
                result["nand_writes_refused"] = result["cold_boots"][-1]["counters"]["fault-fired-fail"]
            if secondary:
                qmp.cmd("cont")
                start = len(console.data)
                console.send("reboot -f")
                stock_prompt(console, args.seconds, start)
                require(not secondary_register(console) & SECONDARY_BIT, "restart retained secondary selection")
                result["warm_reset_checks"].append(readback(qmp, nand, baseline))
                result["checks"].append("stock reset -> modern secondary -> real TFTP/Linux -> Linux reboot -f -> stock primary")
        if case in ("tftp-cycle", "secondary-cycle", *UTILITY_CASES, "recovery-tftp"):
            # A different QEMU process gives a fresh CPU/RAM state.
            # Reuse the same NAND cells; no host restore or regenerated fixture.
            with guest(framework, args, nand, directory / "boot-2") as (console, qmp, void):
                if secondary:
                    stock_prompt(console, args.seconds)
                    require(not secondary_register(console) & SECONDARY_BIT, "power-on retained secondary selection")
                else:
                    require(rom_start(console, void, args.seconds) == "prompt", "second cold boot failed")
                    inspect_board(console, qmp, args.build)
                require("not defined" in console.command("printenv xz_trial"), "RAM environment survived cold start")
                result["cold_boots"].append(readback(qmp, nand, baseline))
            result["checks"].append("fresh second CPU/RAM; RAM environment discarded; same raw NAND bytes including OOB")
        counts = result["cold_boots"][0]["counters"]
        if case == "slot-ecc-correctable":
            require(counts["bch-stat-blocks-corrected"] > 0, "correctable ECC not exercised")
        if case in ("slot-ecc-uncorrectable", "loader-header-fallback", "loader-headers-missing", "loader-body-fault"):
            require(counts["bch-stat-blocks-uncorrectable"] > 0, "uncorrectable ECC not exercised")
        result["nand_after_sha256"] = sha256(nand)
        require(result["nand_before_sha256"] == result["nand_after_sha256"], "NAND changed after guest exit")
        result["status"] = "passed"
    except BlockingIOError as exc:
        result.update(status="blocked", error=str(exc))
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result


def suite_setup(args, suite):
    """The results directory and report every suite starts with; captures checked."""
    args.rom, args.boot_raw = args.run.captures["rom"], args.run.captures["boot_template"]
    require(5 <= args.seconds <= 300 and 0 <= args.lease_wait <= 600, "invalid timeout bounds")
    out = args.out or ROOT / "build/test" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=False)
    report = dict(status="failed", suite=suite, run=args.run.report(), profile="captured ROM -> NAND U-Boot -> FIT", cases=[],
                  host_preloads="SoC ROM only", normal_init_tested=False, display_scanout_tested=False,
                  hardware_qualified=False, production_boot_policy=False, automatic_loader_body_fallback=False)
    try:
        args.run.check()
    except BlockingIOError as exc:
        report.update(status="blocked", error=str(exc))
        return out, report, False
    except ValueError as exc:
        report["error"] = str(exc)
        return out, report, False
    if args.rom.stat().st_size != 0x18000:
        report["error"] = "expected 96 KiB ROM capture"
        return out, report, False
    return out, report, True


def source_record(args, framework):
    """Every input a suite's result depends on, by hash, to check unchanged at its end."""
    emulator = emulator_build()
    services = XS.parents[2]
    return dict(build_manifest_sha256=sha256(args.build / "manifest.json"),
                rom=dict(path=str(args.rom), sha256=sha256(args.rom), capture_limit="last 4 KiB unreadable/zero-filled in known capture"),
                boot_template=dict(path=str(args.boot_raw), sha256=sha256(args.boot_raw)),
                qemu_sha256=emulator["qemu_sha256"],
                emulator=dict(checkout=str(emu()), commit=emulator["commit"], build_record_sha256=emulator["record_sha256"],
                              launcher_sha256=launcher_sources()),
                framework_checkout=str(args.framework_dir), framework_commit=framework_commit(args.framework_dir),
                framework_sha256={str(Path(m.__file__).relative_to(args.framework_dir)): sha256(m.__file__)
                                  for key, m in framework.items() if key != "nandpack"},
                sources_sha256={str(p.relative_to(ROOT)): sha256(p) for p in sorted((ROOT / "xzboot").glob("*.py")) +
                                sorted((ROOT / "xzboot/codec").glob("*.c"))},
                services_sha256={str(p.relative_to(services)): sha256(p) for p in
                                 sorted((services / 'src/zlktr_services').rglob('*.py')) +
                                 sorted((services / 'tests/emulator').glob('*.py'))})


def prune(out, report):
    """A passed case keeps its logs and records, not its bulk: flash captures, package images
    and network captures are reproducible from the inputs the report names. A failed case
    keeps everything."""
    for case in report["cases"]:
        if case.get("status") == "passed":
            for path in (out / case["case"]).rglob("*"):
                if path.is_file() and path.suffix in (".raw", ".pcap", ".bin", ".img", ".itb") and path.stat().st_size > 1 << 20:
                    path.unlink()
    for trial in out.glob("*-*/result.json"):
        if json.loads(trial.read_text()).get("status") == "passed":
            for path in trial.parent.rglob("*"):
                if path.is_file() and path.suffix in (".raw", ".pcap", ".bin", ".img", ".itb") and path.stat().st_size > 1 << 20:
                    path.unlink()


def suite_finish(args, out, report):
    """End checks (no input moved during the suite), result.json, and on a full pass the
    suite's entry in reference/validation.json."""
    try:
        if report["status"] in ("passed", "failed") and "sources_sha256" in report:
            services = XS.parents[2]
            for name, digest in report["sources_sha256"].items():
                require(sha256(ROOT / name) == digest, f"tooling changed during suite: {name}")
            for name, digest in report["framework_sha256"].items():
                require(sha256(args.framework_dir / name) == digest, f"framework changed during suite: {name}")
            for name, digest in report['services_sha256'].items():
                require(sha256(services / name) == digest, f"services changed during suite: {name}")
            require(emulator_build()["record_sha256"] == report["emulator"]["build_record_sha256"] and
                    launcher_sources() == report["emulator"]["launcher_sha256"], "emulator changed during suite")
            require(sha256(args.build / "manifest.json") == report["build_manifest_sha256"], "build changed during suite")
    except Exception as exc:
        report.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        print(report["error"], flush=True)
    finally:
        (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        prune(out, report)
        print(f"evidence: {out}", flush=True)
    if report["status"] == "passed":
        evidence = out / "result.json"
        summary = dict(status="passed", evidence=str(evidence.relative_to(ROOT) if evidence.is_relative_to(ROOT) else evidence),
                       evidence_sha256=sha256(out / "result.json"), build_manifest_sha256=report["build_manifest_sha256"],
                       emulator={key: report["emulator"][key] for key in ("commit", "build_record_sha256")},
                       run_file=dict(name=Path(report["run"]["file"]).name, sha256=report["run"]["sha256"]),
                       cases=[dict(case=c["case"], status=c["status"]) for c in report["cases"]],
                       sources_sha256=report["sources_sha256"], normal_init_tested=report["normal_init_tested"], hardware_qualified=False,
                       automatic_loader_body_fallback=False)
        index_path = ROOT / "reference/validation.json"
        index = json.loads(index_path.read_text()) if index_path.exists() else {"suites": {}}
        if args.only:
            # A run of selected cases stands beside the suite's last full pass, never in its place:
            # for a change to an input only those cases read (another kernel in the run file's images).
            index.setdefault("selected", {}).setdefault(report["suite"], []).append(summary)
        else:
            index["suites"][report["suite"]] = summary
            index.get("selected", {}).pop(report["suite"], None)   # the full pass covers them
        index_path.write_text(json.dumps(index, indent=2) + "\n")
    return 0 if report["status"] == "passed" else 75 if report["status"] == "blocked" else 1


def run(args):
    out, report, ok = suite_setup(args, None)
    if not ok:
        return suite_finish(args, out, report)
    try:
        info = verify_build(ROOT, args.build)
        artifacts, inputs = load_spec(args.spec, args.build)
        words = inputs["bootargs"].split()
        require(inputs["target"] == "emulator" and sum(w in words for w in ("rdinit=/bin/sh", "rdinit=/init")) == 1,
                "suite requires an emulator spec with explicit diagnostic shell or utility init")
        recovery = inputs["profile"] == "recovery"
        utility = inputs["profile"] == "utility"
        cases = RECOVERY_CASES if recovery else UTILITY_CASES if utility else DIAGNOSTIC_CASES
        report["suite"] = "recovery" if recovery else "utility" if utility else "diagnostic"
        require(not args.only or set(args.only) <= set(cases), "selected cases do not match the spec's init program")
        package = verify_package(args.package, args.build, inputs)
        check_ranges(load_regions(info, artifacts) + [("FIT", FIT, package[0].stat().st_size)])
        args.framework_dir = framework_snapshot(args.framework_dir)
        framework = load_framework(args.framework_dir)
        shutil.copyfile(args.build / "manifest.json", out / "build-manifest.json")
        shutil.copyfile(args.package / "manifest.json", out / "package-manifest.json")
        shutil.copyfile(emu() / "build/qemu/build.json", out / "qemu-build.json")
        report.update(source_record(args, framework), inputs=inputs,
                      package_manifest_sha256=sha256(args.package / "manifest.json"))
        for case in args.only or cases:
            result = recorded(out, case, lambda: run_case(framework, args, info, package, out, case))
            report["cases"].append(result)
            if result["status"] != "passed":
                break
        require(sha256(args.package / "manifest.json") == report["package_manifest_sha256"], "package changed during suite")
        report["status"] = ("blocked" if any(c["status"] == "blocked" for c in report["cases"]) else
                            "passed" if all(c["status"] == "passed" for c in report["cases"]) else "failed")
        report["normal_init_tested"] = (utility or recovery) and report["status"] == "passed"
    except BlockingIOError as exc:
        report.update(status="blocked", error=str(exc))
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(report["error"], flush=True)
    finally:
        if hasattr(args, "release_write_start"):
            args.release_write_start[0].close(True)
    return suite_finish(args, out, report)
