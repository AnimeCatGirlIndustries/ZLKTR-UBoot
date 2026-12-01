"""Display handover on xz-emu: B's lit frame through Linux's simpledrm to imx-drm's takeover.

The package is a utility FIT whose tree keeps the display path on (the kernel
project's emulator tree, which keeps the display path on). The machine has no
virtio display, so the program's own first mode set lands on imx-drm and is the
takeover, as on a deck. Expected strings are the kernel's (clk-imx6q.c, ipu-common.c).
"""
import json
import re
import shutil
import time
import traceback

from .contract import ROOT, require, sha256
from .emulator import RunDir, free_port, guest, tftp_put
from .nand import make_fixture
from .published import BOOTM

KEPT_CLOCK = b"ccm: an LDB clock runs from the video PLL as assigned: kept running"
KEPT_IPU = b"imx-ipuv3 2400000.ipu: a display is scanning out: kept until the first mode set"
TAKEN = b"imx-ipuv3 2400000.ipu: the display handed over is taken over"
READY = b"deck: ready"


def frames_advance(qmp, ipu_model):
    first = ipu_model(qmp)["count-frames"]
    time.sleep(1)
    second = ipu_model(qmp)["count-frames"]
    return first, second


def ordered(text, *needles):
    """Each needle present, each after the one before; returns their offsets."""
    offsets, at = [], 0
    for needle in needles:
        found = text.find(needle, at)
        require(found >= 0, f"missing or out of order: {needle.decode(errors='replace')}")
        offsets.append(found)
        at = found + len(needle)
    return offsets


def run_case(framework, args, info, package, out, case):
    from .rehearse import inspect_board, ipu_model, pwm_model, readback, rom_start, transfer
    directory = out / case; directory.mkdir()
    run = RunDir()
    nand, baseline = run.path / "nand.img", run.path / "baseline.img"
    result = dict(case=case, status="failed", checks=[], kernel_delivery=None)
    try:
        result["fixture"] = make_fixture(framework, nand, args.boot_raw, args.build, info, package, case)
        shutil.copyfile(nand, baseline)
        result["nand_before_sha256"] = sha256(nand)
        tftp = run.path / "tftp"; tftp.mkdir(); tftp_put(tftp, "boot.itb", package[0])
        port = free_port()
        with guest(framework, args, nand, directory / "boot-1", tftp, port) as (console, qmp, void):
            rom_start(console, void, args.seconds)
            board = result["display"] = inspect_board(console, qmp)
            require(board["lit"], "display case needs xz-emu's IPU model")
            before = board["ipu"]
            size = package[0].stat().st_size
            delivered = transfer(console, "boot.itb", args.seconds)
            require(f"Bytes transferred = {size}" in delivered, "TFTP transfer missing or wrong size")
            result["kernel_delivery"] = "tftp via modeled FEC"
            console.command("setenv verify yes")
            console.command("setenv bootargs " + package[1]["bootargs"])
            start = len(console.data); console.send(BOOTM)
            linux = console.until(READY, args.seconds, start)
            # B's side: the frame handed over and the node filled.
            require(b"frame handed over" in linux and b"no simple-framebuffer handover" not in linux,
                    "B did not hand the frame and node over")
            fb = f"{board['framebuffer']:x}".encode()
            ordered(linux, b"Starting kernel", b"reserved mem: 0x" + fb, KEPT_CLOCK,
                    b"Initialized simpledrm", b"for " + fb + b".framebuffer", KEPT_IPU, TAKEN, READY)
            require(b"IPU frame-end timeout" not in linux, "IPU shutdown ran despite the handover")
            result["checks"].append("B lit -> node filled and reserved -> clock kept -> simpledrm on B's frame -> "
                                    "IPU kept at probe -> taken over at the program's mode set -> ready")
            after = result["ipu_after_takeover"] = ipu_model(qmp)
            result["pwm_after_takeover"] = pwm_model(qmp)  # recorded: B's level kept through Linux's backlight probe
            result["backlight_log"] = [l for l in linux.decode(errors="replace").splitlines() if "backlight" in l.lower()]
            # One reset and one memory reset since B: the takeover's, none at probe.
            require(after["count-resets"] == before["count-resets"] + 1 and
                    after["count-mem-resets"] == before["count-mem-resets"] + 1,
                    f"IPU resets since B differ from one takeover: before {before} after {after}")
            require(after["scanning"] and after["count-no-register"] == 0, f"IPU not scanning after takeover: {after}")
            result["frames_after_takeover"] = frames_advance(qmp, ipu_model)
            require(result["frames_after_takeover"][1] > result["frames_after_takeover"][0], "frames stopped after takeover")
            machine = framework["monitor"].Machine(str(void.parent), port)
            deadline = time.monotonic() + args.seconds
            while machine.ssh("true")[0] != 0:
                require(time.monotonic() < deadline, "utility SSH did not become ready")
                time.sleep(1)
            rc, drivers = machine.ssh("for c in /sys/class/drm/card[0-9]; do basename $(readlink $c/device/driver); done")
            result["drm_drivers"] = drivers.split()
            # etnaviv is the GPU's render-only card; the one display card must be imx-drm's.
            display_cards = [d for d in result["drm_drivers"] if d != "etnaviv"]
            require(rc == 0 and display_cards == ["imx-drm"], f"simpledrm's card not replaced by imx-drm's: {drivers!r}")
            rc, clocks = machine.ssh("mount -t debugfs none /sys/kernel/debug 2>/dev/null; "
                                     "grep -E ' (ldb_di0|ipu1_di0) ' /sys/kernel/debug/clk/clk_summary")
            result["clk_summary"] = clocks
            enabled = {f[0]: int(f[1]) for f in (line.split() for line in clocks.splitlines()) if len(f) > 1}
            require(rc == 0 and enabled.get("ldb_di0", 0) > 0 and enabled.get("ipu1_di0", 0) > 0,
                    f"display clocks not enabled after takeover: {clocks!r}")
            require(console.data[start:].count(READY) == 1, "program restarted")
            require(not re.search(rb"Kernel panic|Oops:|BUG:|deck: stopping", console.data[start:]), "kernel or program fault")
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
        (directory / "result.json").write_text(json.dumps(result, indent=2, default=str) + "\n")
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if "error" in result else ""), flush=True)
    return result
