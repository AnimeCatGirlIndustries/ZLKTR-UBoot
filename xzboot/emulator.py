"""Host transport and xzii framework integration for ROM-started guests."""
import importlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from contextlib import contextmanager
from .contract import ROOT, require

PROMPT = b"XDJ-XZ=> "
SHELL_PROMPTS = (b"\n/ # ", b"\n~ # ")


def load_framework(xzii):
    # Read the sibling tree without creating caches or changing its build products.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(xzii))
    modules = {key: importlib.import_module(name) for key, name in (
        ("launch", "emulator.launch"), ("rundir", "emulator.rundir"),
        ("nandpack", "images.nand.nandpack"),
        ("stamps", "tools.build.stamps"), ("steps", "tools.build.steps"),
        ("monitor", "tests.e2e.emulator.lib"),
        *[(name, f"tests.e2e.emulator.cases.{name}") for name in ("devices", "frames", "display")])}
    stamps = modules["stamps"]
    wrong = stamps.unfit(stamps.status(xzii, xzii / "build"), ["qemu"])
    if wrong:
        raise BlockingIOError(f"QEMU {wrong[0]['state']}: {wrong[0]['why']}; run make qemu in {xzii}")
    # nandpack exposes its build destination as TOOL. Set it explicitly to this
    # workspace so the shared source/codec API is reused without writing xzii's
    # checkout. Compile the unchanged framework sources with a native C compiler.
    codec = ROOT / "build/host/nandpack"
    sources = [xzii / "images/nand/nandpack.c"] + [xzii / "emulator/machine" / name for name in ("bch.c", "bch.h", "apbh.h")]
    codec.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([os.environ.get("HOSTCC", "clang"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                    "-DXZ_HOST_TEST", "-I", str(xzii / "emulator/machine"), str(sources[1]), str(sources[0]),
                    "-o", str(codec)], check=True)
    modules["nandpack"].TOOL = str(codec)
    print(f"xzii NAND codec build destination: {codec}", flush=True)
    require(modules["launch"].QEMU.is_file(), "xzii's QEMU build is missing")
    return modules


class Console:
    def __init__(self, uart, process, path):
        self.uart, self.process = uart, process
        self.data = bytearray()
        self.prompt = PROMPT
        self.log = path.open("wb")
        self.uart.settimeout(0.1)
        self.error = None
        self.stopping = threading.Event()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        # Keep UART flowing while host-side SSH/QMP checks run. A full socket
        # otherwise stalls guest console writers and hides late boot failures.
        while not self.stopping.is_set():
            try:
                block = self.uart.recv(65536)
                if not block:
                    raise EOFError("emulator console closed")
                self.log.write(block)
                self.log.flush()
                self.data.extend(block)
                require(len(self.data) <= 2 * 1024 * 1024, "console exceeded 2 MiB bound")
            except socket.timeout:
                pass
            except Exception as exc:
                if not self.stopping.is_set():
                    self.error = exc
                return

    def close(self):
        self.stopping.set()
        try:
            self.uart.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.reader.join(2)
        self.uart.close()
        self.log.close()

    def until(self, needle, seconds, start=0):
        if self.error:
            raise self.error
        needles = (needle,) if isinstance(needle, bytes) else needle
        deadline = time.monotonic() + seconds
        while not any(value in self.data[start:] for value in needles):
            if self.error:
                raise self.error
            if self.process.poll() is not None:
                raise RuntimeError(f"emulator exited with {self.process.returncode}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"console did not produce {needle!r} in {seconds}s")
            time.sleep(.01)
        if self.error:
            raise self.error
        return bytes(self.data[start:])

    def send(self, command):
        for byte in (command + "\n").encode("ascii"):
            self.uart.sendall(bytes([byte]))
            time.sleep(0.01)  # xzii UART input FIFO pacing, as in its stock probes

    def command(self, command, seconds=30):
        start = len(self.data)
        self.send(command)
        return self.until(self.prompt, seconds, start).decode(errors="replace")


def qmp_connect(framework, path):
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(3)
    try:
        return framework["monitor"].Qmp(str(path))
    finally:
        socket.setdefaulttimeout(previous)


def display_registers(qmp):
    """Read CCM/GPIO and record unmodeled IOMUX; this is not a display pass."""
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


COUNTERS = ("bch-stat-pages-decoded", "bch-stat-pages-encoded", "bch-stat-blocks-corrected",
            "bch-stat-blocks-uncorrectable", "fault-fired-fail")


@contextmanager
def guest(framework, args, nand, directory, tftp=None, utility_port=None):
    """A new CPU/RAM instance from the ROM reset vector; never restore VM state."""
    directory.mkdir(parents=True, exist_ok=True)
    run = framework["rundir"].RunDir(root=ROOT)
    process = uart = console = qmp = None
    error = (directory / "qemu.stderr").open("wb")
    try:
        machine = framework["launch"].boot_rom(run.path, args.rom, nand, halted=True)
        machine.smp = 4
        machine.serial = "chardev:uart"
        machine.chardevs = [f"socket,path={run.path / 'uart'},server=on,wait=off,id=uart"]
        machine.lease_wait = args.lease_wait
        if utility_port is not None:
            require(tftp is not None, "utility acceptance needs its TFTP backend")
            machine.deck_devices = True
            machine.mcu_dir = run.path
        machine.nand_fault = "fail program 0-131071 times=always;fail erase 0-131071 times=always"
        require(machine.loads == [(args.rom, 0)] and machine.entry is None and
                machine.kernel is None and machine.initrd is None and machine.dtb is None,
                "test would bypass ROM media loading")
        argv = machine.argv()
        if tftp:
            # The shared launcher currently exposes virtio networking only. Keep
            # its machine/lease setup and attach QEMU's existing on-chip FEC to
            # an isolated user-network TFTP backend. No guest code is replaced.
            index = argv.index("-net")
            require(argv[index + 1] == "none", "unexpected shared network setup")
            del argv[index:index + 2]
            require("," not in str(tftp), "TFTP directory cannot contain a comma")
            backend = f"user,model=imx.enet,restrict=on,tftp={tftp},bootfile=boot.itb"
            if utility_port is not None:
                backend += f",hostfwd=tcp:127.0.0.1:{utility_port}-:22"
            argv += ["-nic", backend]
        (directory / "argv.json").write_text(json.dumps(argv, indent=2) + "\n")
        process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=error,
                                   env=dict(os.environ, XZII_HOLDER=os.environ.get("XZII_HOLDER", "xz-uboot")))
        deadline = time.monotonic() + args.lease_wait + 10
        while not (run.path / "qmp").exists() or not (run.path / "uart").exists():
            if process.poll() is not None:
                if process.returncode == 75:
                    raise BlockingIOError("shared emulator lease unavailable; see qemu.stderr")
                raise RuntimeError(f"launcher exited {process.returncode}; see qemu.stderr")
            require(time.monotonic() < deadline, "launcher socket timeout")
            time.sleep(.05)
        uart = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        uart.connect(str(run.path / "uart"))
        console = Console(uart, process, directory / "console.log")
        if utility_port is not None:
            (run.path / "console.log").symlink_to((directory / "console.log").resolve())
        qmp = qmp_connect(framework, run.path / "qmp")
        qmp.cmd("cont")
        yield console, qmp, run.path / "void.log"
    finally:
        if qmp:
            try:
                qmp.cmd("stop")
                (directory / "registers.txt").write_text(qmp.cmd("human-monitor-command", **{"command-line": "info registers"}))
            except (OSError, EOFError, ValueError, RuntimeError):
                pass  # primary failure is retained by the runner; still release the process/lease
            finally:
                qmp.f.close(); qmp.s.close()
        if console:
            console.close()
        elif uart:
            uart.close()
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(5)
        if (run.path / "void.log").exists():
            shutil.copyfile(run.path / "void.log", directory / "void.log")
        error.close()
        run.close(True)


