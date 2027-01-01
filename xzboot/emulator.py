"""Machines started from the boot ROM's reset: the launcher, the console, the monitor, SSH and the machine's clock."""
import filecmp
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path
from contextlib import contextmanager
from .contract import ROOT, require, sha256

PROMPT = b"XDJ-XZ=> "
SHELL_PROMPTS = (b"\n/ # ", b"\n~ # ")


# The file the loader asks the boot server for, and the other one the network's DHCP answer
# names, which the loader must not fetch.
BOOT_FILE = "xdj/boot.itb"
OTHER_FILE = "other.itb"


# What a start is allowed, on the host's clock, before its sockets must exist.
START_SECONDS = 30
# The one bound on the host's clock a guard has: past it the machine is taken as stopped or
# hung.
HUNG_HOST_SECONDS = 3600
# How long the monitor has, on the host's clock, to stop a machine whose case is over and give
# its registers; past it they are left out and the emulator is ended.
STOP_SECONDS = 30
# How long, on the host's clock, a runner that is over has to be reaped and its last words read.
REAP_SECONDS = 10
# How often, on the host's clock, a guard reads the machine's clock again.
CLOCK_READ_SECONDS = 0.1

# The running machine's clock, in seconds: set by guest() for its machine's life. Every machine
# is counted (the launcher's --counted): its clock is counted from the instructions the guest
# runs and stands while the machine is stopped, so a wait counted on it is a wait in the
# guest's time whatever else the host does (xz-emu, docs/interface.md).
_clock = None


def machine_seconds():
    """The running machine's clock now, in seconds (`/machine` `clock-ns`)."""
    require(_clock is not None, "no machine is running: there is no machine's clock to read")
    return _clock()


class MachineGone(RuntimeError):
    """The emulator has exited or its monitor no longer answers: there is no machine to wait for."""


def monitor_clock(qmp, process, host=time.monotonic):
    """A machine's clock read over its monitor, at most once every CLOCK_READ_SECONDS of the
    host's. An emulator that has exited, or whose monitor fails, is an error at the next look
    and never a clock that stands."""
    last = [None, None]

    def read():
        if process.poll() is not None:
            raise MachineGone(f"the emulator exited with {process.returncode}")
        now = host()
        if last[0] is None or now - last[0] >= CLOCK_READ_SECONDS:
            try:
                last[1] = qmp.cmd("qom-get", path="/machine", property="clock-ns") / 1e9
            except (OSError, EOFError, ValueError, RuntimeError) as exc:
                raise MachineGone(f"the emulator's monitor gave no clock: {type(exc).__name__}: {exc}") from exc
            last[0] = now
        return last[1]
    return read


class Guard:
    """A wait's bound: `seconds` of the running machine's clock, and HUNG_HOST_SECONDS of the
    host's for a machine that has stopped. What the guest computes is counted, so a machine
    slowed by other work has the same seconds for it. An idle guest's clock runs at the host's
    pace, so a wait for a host program is bounded only as well as that program gets to run:
    the seconds of such a wait are far above what it takes. With no machine running
    (`clock` None and none set) the seconds are the host's."""
    def __init__(self, seconds, clock=None, host=time.monotonic):
        self.seconds, self.clock, self.host = seconds, clock or _clock, host
        self.host_began = host()
        self.began = self.clock() if self.clock else None

    def spent(self):
        """Seconds of the machine's clock since the guard began (the host's with no machine)."""
        return (self.clock() - self.began) if self.clock else self.host() - self.host_began

    def host_spent(self):
        return self.host() - self.host_began

    def passed(self):
        return self.spent() >= self.seconds or self.host_spent() >= HUNG_HOST_SECONDS

    def short(self):
        """Whether the machine's clock has still to reach the seconds: for a hold, which must
        see them pass. A machine that does not get there within the host bound is an error."""
        spent = self.spent()
        if spent >= self.seconds:
            return False
        require(self.host_spent() < HUNG_HOST_SECONDS,
                f"the machine's clock moved {spent:.1f} s of {self.seconds} in {HUNG_HOST_SECONDS} s of the host's: stopped or hung")
        return True

    def said(self):
        return (f"{self.seconds} s of the machine's clock" if self.spent() >= self.seconds else
                f"{HUNG_HOST_SECONDS} s of the host's clock with the machine's at {self.spent():.1f} of {self.seconds} s: stopped or hung")


def machine_wait(seconds, check=None, poll=0.2):
    """Wait until the running machine's clock has moved on by `seconds`: a hold in the guest's
    time (with no reset in it, the guest's uptime moves by the same). `check` is called after
    each look at the clock, the last time when the seconds are up. A machine that does not get
    there within the host bound is hung, and with no machine running there is nothing to hold."""
    machine_seconds()
    guard = Guard(seconds)
    while guard.short():
        if check:
            check()
        time.sleep(poll)
    if check:
        check()


def guarded(process, seconds, what, stop=None, poll=0.2):
    """Wait for a host process that works on the running machine, under a guard of `seconds`
    of the machine's clock. `stop`: called each poll, and a true answer ends the wait with the
    process still running (the caller ends it). Returns the guard."""
    guard = Guard(seconds)
    while process.poll() is None:
        if stop and stop():
            break
        require(not guard.passed(), f"{what}: not done in {guard.said()}")
        time.sleep(poll)
    return guard


class Runner:
    """A services runner that works on the running machine, in a process group of its own; what
    it says is read as it says it (`runner`)."""
    def __init__(self, argv, **popen):
        self.process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True, **popen)
        self.said, self.waiting = [], queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.process.stdout:
            self.said.append(line)
            self.waiting.put(line)
        self.waiting.put(None)

    def lines(self, seconds, what):
        """Each line as it comes, until the runner has said its last. A runner that says nothing
        for `seconds` of the machine's clock while a line is waited for is an error."""
        while True:
            guard = Guard(seconds)
            while True:
                try:
                    line = self.waiting.get(timeout=0.2)
                    break
                except queue.Empty:
                    require(not guard.passed(), f"{what}: silent for {guard.said()}")
            if line is None:
                return
            yield line

    def text(self):
        return "".join(self.said)


def end_group(process):
    """End a process and every program of its group. The signal is sent until no group is left:
    a program being started as it is sent can miss it."""
    deadline = time.monotonic() + REAP_SECONDS
    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            break                                   # nothing left that can be signalled
        process.poll()                              # reaped, the leader no longer keeps the group
        time.sleep(0.02)
    process.wait(REAP_SECONDS)


@contextmanager
def runner(argv, log, **popen):
    """A Runner for the block's life. On leaving, however that happens, its group is ended at
    once (the host's program and its connection), it is reaped, and what it said is in `log`."""
    started = Runner(argv, **popen)
    try:
        yield started
        if started.process.poll() is not None:
            started.reader.join(REAP_SECONDS)
    finally:
        end_group(started.process)
        started.reader.join(REAP_SECONDS)
        if not started.reader.is_alive():           # a reader still in its read holds the pipe: closing it would wait for that
            started.process.stdout.close()
        Path(log).write_text(started.text())


def answered(machine, command, seconds=240):
    """A command's answer from the guest: (its status, what it said). A connection that fails or
    times out, which a machine beside other work can do to one that is right, is made again
    until the guest answers, under a guard. So `command` must be one that can run twice."""
    guard = Guard(seconds)
    while True:
        rc, said = machine.ssh(command)
        if rc != 255:
            return rc, said.strip()
        require(not guard.passed(), f"no answer over SSH in {guard.said()}: {command[:120]}")
        time.sleep(1)


def start_argv(args, command, run, nand):
    """The launcher's command for a machine from the ROM's reset, on the counted clock."""
    return [str(command), "boot", "--run", str(run), "--rom", str(args.rom), "--nand", str(nand),
            "--uart", "--halted", "--counted", "--fault", ALL_PAGES]


# The emulator project, a checkout or a tagged store entry: machines are started only by its
# command, never imported. Set from the run file before any machine starts (Run.select).
PROJECT = None

ALL_PAGES = "fail program 0-131071 times=always;fail erase 0-131071 times=always"
# The write guard with no block let through.
LOCKED = f"clear;{ALL_PAGES}"


def allow(qmp, rules=LOCKED):
    """Put the write guard's rules in force: by default every program and erase is refused."""
    qmp.cmd("qom-set", path="/machine/gpmi", property="fault", value=rules)


def refused(qmp):
    """How many programs and erases the guard has refused under the rules in force."""
    return qmp.cmd("qom-get", path="/machine/gpmi", property="fault-fired-fail")


def resets(qmp):
    return qmp.cmd("qom-get", path="/machine", property="resets")


def except_pages(ranges):
    """The write guard's rules that let through only these page ranges, (first, last) each."""
    shut, cursor = [], 0
    for first, last in sorted(ranges):
        if cursor < first:
            shut.append((cursor, first - 1))
        cursor = last + 1
    shut.append((cursor, 131071))
    return "clear;" + ";".join(f"fail {op} {a}-{b} times=always" for a, b in shut for op in ("program", "erase"))


def emu_command():
    command = PROJECT / ".venv/bin/zlktr-emu"
    require(command.is_file(), f"xz-emu is not installed at {command}; run uv sync there")
    return command


def emulator_build():
    """xz-emu's published build record: its commit, QEMU's SHA-256 and every model source's."""
    path = PROJECT / "build/qemu/build.json"
    require(path.is_file(), f"no QEMU build at {PROJECT}; run xz-emu build there")
    build = json.loads(path.read_text())
    require(not build["modified"], "xz-emu QEMU was built from modified sources")
    require(sha256(PROJECT / "build/qemu/qemu-system-arm") == build["qemu_sha256"], "xz-emu QEMU differs from its build record")
    return dict(build, record_sha256=sha256(path))


def launcher_sources():
    """The launcher's Python sources by SHA-256: a suite's report names them and checks them at its end."""
    found = {str(p.relative_to(PROJECT)): sha256(p) for p in sorted((PROJECT / "src/zlktr_emu").glob("*.py"))}
    require(found, f"no launcher sources at {PROJECT / 'src/zlktr_emu'}")
    return found


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def tftp_put(tftp, name, data):
    """Write one boot file, a path's or bytes, and the tree's manifest, which the launcher records."""
    target = Path(tftp) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data if isinstance(data, bytes) else Path(data).read_bytes())
    write_tftp_manifest(tftp)


def write_tftp_manifest(tftp):
    names = {str(p.relative_to(tftp)): dict(bytes=p.stat().st_size, sha256=sha256(p))
             for p in sorted(Path(tftp).rglob("*")) if p.is_file() and p.name != "manifest.json"}
    (Path(tftp) / "manifest.json").write_text(json.dumps(dict(schema=1, kind="tftp-tree", names=names), indent=2) + "\n")


class RunDir:
    """One guest run's large files, under this checkout's .tmp/runs (never the system's
    temporary directory), reached through a short /tmp link because Unix socket paths are
    short. close(True) removes it; close(False) keeps its logs, not its images."""

    def __init__(self):
        runs = ROOT / ".tmp/runs"
        runs.mkdir(parents=True, exist_ok=True)
        self.real = Path(tempfile.mkdtemp(prefix="xdj-xz.", dir=runs))
        self.path = Path(tempfile.mkdtemp(prefix="xz.", dir="/tmp"))
        self.path.rmdir()
        os.symlink(self.real, self.path)

    def close(self, ok):
        if ok:
            shutil.rmtree(self.real, ignore_errors=True)
        else:
            for entry in self.real.rglob("*"):
                if entry.is_file() and not entry.is_symlink() and entry.stat().st_size >= 1 << 20:
                    entry.unlink()
        if os.path.islink(self.path):
            os.unlink(self.path)


class Case:
    """One case: its directory of logs, its machine files, its result. A with block: a failure in
    it is the case's result, never the suite's; result.json is written and the files removed
    however it ends."""

    def __init__(self, out, name):
        self.name, self.directory = name, Path(out) / name
        self.directory.mkdir(parents=True)
        self.run = RunDir()
        self.nand, self.tftp = self.run.path / "nand.img", self.run.path / "tftp"
        self.tftp.mkdir()
        self.result = dict(case=name, status="failed", steps=[])

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind is not None and not issubclass(kind, Exception):
            self.run.close(True)
            return False
        if error is None:
            self.result["status"] = "passed"
        else:
            self.result.update(error=f"{kind.__name__}: {error}", traceback="".join(traceback.format_exception(error)))
        self.run.close(True)
        (self.directory / "result.json").write_text(json.dumps(self.result, indent=2) + "\n")
        print(f"{self.result['status'].upper()}: {self.name}" + (f": {self.result['error']}" if error else ""), flush=True)
        return True

    def note(self, text):
        self.result["steps"].append(text)
        print(f"  {self.name}: {text}", flush=True)

    def serve(self, data, name=BOOT_FILE):
        """What the boot server offers under `name`: a file's path or its bytes."""
        tftp_put(self.tftp, name, data)

    def withdraw(self):
        """The boot server offers no boot file."""
        (self.tftp / BOOT_FILE).unlink(missing_ok=True)

    def keep(self, name):
        """A copy of the chip as it is now, for `unchanged`."""
        copy = self.run.path / name
        shutil.copyfile(self.nand, copy)
        return copy

    def unchanged(self, copy, what):
        """The whole chip, spare bytes with it, is the kept copy's."""
        filecmp.clear_cache()
        require(filecmp.cmp(self.nand, copy, shallow=False), f"{what} changed the chip")


class Console:
    def __init__(self, uart, process, path):
        self.uart, self.process = uart, process
        self.data = bytearray()
        self.log = path.open("wb")
        # console.times: each complete line with the host's seconds since this console opened:
        # when this host read the line, not the machine's clock and not the unit's time.
        self.times = path.with_suffix(".times").open("w")
        self.opened, self.partial = time.monotonic(), b""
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
                *lines, self.partial = (self.partial + block).split(b"\n")
                stamp = time.monotonic() - self.opened
                for line in lines:
                    self.times.write(f"{stamp:9.3f} {line.rstrip(b'\r').decode(errors='replace')}\n")
                self.times.flush()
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
        self.times.close()

    def alive(self):
        """An error if the console or the emulator has ended."""
        if self.error:
            raise self.error
        if self.process.poll() is not None:
            raise RuntimeError(f"emulator exited with {self.process.returncode}")

    def until(self, needle, seconds, start=0):
        needles = (needle,) if isinstance(needle, bytes) else needle
        guard = Guard(seconds)
        while not any(value in self.data[start:] for value in needles):
            self.alive()
            if guard.passed():
                raise TimeoutError(f"console did not produce {needle!r} in {guard.said()}")
            time.sleep(.01)
        return bytes(self.data[start:])

    def send(self, command):
        for byte in (command + "\n").encode("ascii"):
            self.uart.sendall(bytes([byte]))
            time.sleep(0.01)  # paced, so the guest's UART input FIFO is not overrun

    def command(self, command, seconds=30):
        start = len(self.data)
        self.send(command)
        return self.until(PROMPT, seconds, start).decode(errors="replace")


class Qmp:
    """QEMU's monitor protocol over its Unix socket; events are passed over."""
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(str(path))
        self.f = self.s.makefile("rwb", buffering=0)
        self._answer()                              # the greeting
        self.cmd("qmp_capabilities")

    def _answer(self):
        while True:
            line = self.f.readline()
            if not line:
                raise EOFError("qmp closed")
            message = json.loads(line)
            if "event" not in message:
                return message

    def cmd(self, name, **arguments):
        self.f.write((json.dumps({"execute": name, "arguments": arguments}) + "\n").encode())
        answer = self._answer()
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer.get("return")


class Machine:
    """A booted guest, reached by SSH through the port its launcher forwards."""
    def __init__(self, port):
        self.port = port

    def ssh(self, command):
        """(ssh's status, what the command said); 255 for a guest that did not answer or went away."""
        try:
            done = subprocess.run(["ssh", "-S", "none", "-p", str(self.port), "-o", "StrictHostKeyChecking=no",
                                   "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "BatchMode=yes",
                                   "-o", "ConnectTimeout=5", "root@127.0.0.1", command], capture_output=True, timeout=40)
        except subprocess.TimeoutExpired:
            return 255, ""
        return done.returncode, done.stdout.decode(errors="replace").strip()


def qmp_connect(path):
    """The machine's monitor. An answer is waited for as long as a machine may be stalled before
    it is taken as hung: after one time-out the connection can never be read again."""
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(HUNG_HOST_SECONDS)
    try:
        return Qmp(path)
    finally:
        socket.setdefaulttimeout(previous)


COUNTERS = ("bch-stat-pages-decoded", "bch-stat-pages-encoded", "bch-stat-blocks-corrected",
            "bch-stat-blocks-uncorrectable", "fault-fired-fail")


PCAP_KEEP = 8 * 1024 * 1024  # bytes of each SSH machine's network capture kept with its logs


@contextmanager
def guest(args, nand, directory, tftp=None, utility_port=None, link=True, boot_host=True):
    """A new CPU/RAM instance from the ROM reset vector, started by xz-emu; never restore VM state."""
    directory.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="xzb.", dir="/tmp"))  # Unix socket paths are short
    global _clock
    process = uart = console = qmp = None
    error = (directory / "qemu.stderr").open("wb")
    try:
        argv = start_argv(args, emu_command(), run, nand)
        if tftp:
            require("," not in str(tftp), "TFTP directory cannot contain a comma")
            write_tftp_manifest(tftp)
            argv += ["--tftp", str(tftp), "--bootfile", OTHER_FILE]
            if not boot_host:
                argv += ["--no-boot-host"]  # nothing on the network answers the loader's vendor class
            if utility_port is not None:
                # SSH machines also capture their network (net.pcap, tens of KB): recovery's
                # rare SSH stall can only be read from outside, since its console has no shell.
                argv += ["--ssh-port", str(utility_port), "--deck", "--pcap"]
        else:
            require(utility_port is None, "utility acceptance needs its TFTP backend")
        (directory / "argv.json").write_text(json.dumps(argv, indent=2) + "\n")
        # xz-emu becomes QEMU with this process id. The holder is the name `zlktr-emu status` shows.
        process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=error,
                                   env=dict(os.environ, ZLKTR_HOLDER=os.environ.get("ZLKTR_HOLDER", "xz-uboot")))
        deadline = time.monotonic() + START_SECONDS
        while not (run / "qmp").exists() or not (run / "uart").exists():
            if process.poll() is not None:
                raise RuntimeError(f"xz-emu exited {process.returncode}; see qemu.stderr")
            require(time.monotonic() < deadline, "emulator socket timeout")
            time.sleep(.05)
        record = json.loads((run / "machine.json").read_text())
        require(record["pid"] == process.pid, "xz-emu did not become the machine process")
        uart = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        uart.connect(str(run / "uart"))
        console = Console(uart, process, directory / "console.log")
        qmp = qmp_connect(run / "qmp")
        _clock = monitor_clock(qmp, process)
        # The LINK cable is in, as on the unit, so the loaders' link waits end at
        # once; hub-no-link leaves it out to run them to their ends.
        qmp.cmd("qom-set", path="/machine/rtl8309", property="link-0", value=link)
        qmp.cmd("cont")
        yield console, qmp, run / "void.log"
    finally:
        _clock = None
        if qmp:
            try:
                qmp.s.settimeout(STOP_SECONDS)
                qmp.cmd("stop")
                (directory / "registers.txt").write_text(qmp.cmd("human-monitor-command", **{"command-line": "info registers"}))
            except (OSError, EOFError, ValueError, RuntimeError):
                pass  # primary failure is retained by the runner; still release the process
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
        for name in ("void.log", "machine.json"):
            if (run / name).exists():
                shutil.copyfile(run / name, directory / name)
        if (run / "net.pcap").exists():
            # Keep the start only: recovery's SSH stall shows in the first sessions, while an
            # installation streams whole partitions (hundreds of MB). A reader stops at the cut.
            with (run / "net.pcap").open("rb") as source, (directory / "net.pcap").open("wb") as kept:
                kept.write(source.read(PCAP_KEEP))
        error.close()
        shutil.rmtree(run, ignore_errors=True)
