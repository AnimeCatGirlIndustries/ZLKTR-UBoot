"""Host transport and the archived deck project's test framework for ROM-started guests."""
import hashlib
import importlib
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from contextlib import contextmanager
from .contract import ROOT, require, sha256

PROMPT = b"XDJ-XZ=> "
SHELL_PROMPTS = (b"\n/ # ", b"\n~ # ")


# The router's DHCP answer names stock A's legacy file; B asks for B_BOOT_FILE.
DHCP_BOOT_FILE = 'xdj/boot.img'
B_BOOT_FILE = 'xdj/boot.itb'


# How a case's error begins when the lease refused its machine (guest() raises BlockingIOError).
REFUSED = "BlockingIOError:"
# What a start is allowed beyond the lease's wait before its sockets must exist: the launcher's
# and the lease command's own start-up and the lease's polling. Host time: no machine runs yet.
START_MARGIN_SECONDS = 30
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


def recorded(out, case, run):
    """Run a case and write its result as the case's result.json. A case that raises still gets
    its result. A case whose machine the lease refused, or one of whose trials' was, is
    `blocked`: not run."""
    try:
        result = run()
    except BlockingIOError as exc:
        result = dict(case=case, status="blocked", error=f"{REFUSED} {exc}")
    except Exception as exc:
        result = dict(case=case, status="failed", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc())
    if result.get("status") == "failed" and (str(result.get("error", "")).startswith(REFUSED)
                                             or any(t.get("status") == "blocked" for t in result.get("trials", []))):
        result["status"] = "blocked"
    directory = Path(out) / case
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def prerequisite(args, out, case, run):
    """A case another case needs first and runs itself: recorded as a case of its own; a
    refused machine there blocks the case that needs it."""
    result = recorded(out, case, run)
    if result["status"] == "blocked":
        raise BlockingIOError(result["error"].removeprefix(REFUSED).strip())
    return result


def start_argv(args, command, run, nand):
    """The launcher's command for a machine from the ROM's reset, on the counted clock."""
    return [str(command), "boot", "--run", str(run), "--rom", str(args.rom), "--nand", str(nand),
            "--uart", "--halted", "--counted", "--wait", str(args.lease_wait), "--fault", WRITE_GUARD]


# The emulator project: machines are started only by its command, never imported.
def emu():
    """The emulator project: the run file's (XZ_EMU, set before any machine starts), a checkout
    or a tagged store entry. Read when used, never at import: the command-line parser imports
    this module before the run file is read."""
    return Path(os.environ.get("XZ_EMU", ROOT.parent / "xz-emu"))
WRITE_GUARD = "fail program 0-131071 times=always;fail erase 0-131071 times=always"


def emu_command():
    command = emu() / ".venv/bin/zlktr-emu"
    require(command.is_file(), f"xz-emu is not installed at {command}; run uv sync there")
    return command


def emulator_build():
    """xz-emu's published build record: its commit, QEMU's SHA-256 and every model source's."""
    path = emu() / "build/qemu/build.json"
    require(path.is_file(), f"no QEMU build at {emu()}; run xz-emu build there")
    build = json.loads(path.read_text())
    require(not build["modified"], "xz-emu QEMU was built from modified sources")
    require(sha256(emu() / "build/qemu/qemu-system-arm") == build["qemu_sha256"], "xz-emu QEMU differs from its build record")
    return dict(build, record_sha256=sha256(path))


def launcher_sources():
    """The launcher's Python sources by SHA-256: a suite's report names them and checks them at its end."""
    found = {str(p.relative_to(emu())): sha256(p) for p in sorted((emu() / "src/zlktr_emu").glob("*.py"))}
    require(found, f"no launcher sources at {emu() / 'src/zlktr_emu'}")
    return found


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def image_format(data):
    if data[:4] == b"\xd0\x0d\xfe\xed":
        return "fit"
    if data[:4] == b"\x27\x05\x19\x56":
        return "legacy"
    return "other"


def tftp_put(tftp, name, data):
    """Write one boot file and refresh the tree's manifest, in xs export-tftp's form."""
    target = Path(tftp) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data if isinstance(data, bytes) else Path(data).read_bytes())
    write_tftp_manifest(tftp)


def write_tftp_manifest(tftp):
    tftp = Path(tftp)
    names = {}
    for path in sorted(p for p in tftp.rglob("*") if p.is_file() and p.name != "manifest.json"):
        data = path.read_bytes()
        names[str(path.relative_to(tftp))] = dict(image=f"xzboot test file {path.name}", loader=None, format=image_format(data),
                                                  image_id=None, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    (tftp / "manifest.json").write_text(json.dumps(dict(schema=1, kind="tftp-tree", names=names, catalog_sha256=None),
                                                   indent=2, sort_keys=True) + "\n")


def check_tftp_tree(tftp):
    """Every file is listed with matching bytes and every listed name exists; fewer names, or none, is valid."""
    tftp = Path(tftp)
    manifest = json.loads((tftp / "manifest.json").read_text())
    require(manifest.get("kind") == "tftp-tree", "not a TFTP tree manifest")
    files = {str(p.relative_to(tftp)) for p in tftp.rglob("*") if p.is_file() and p.name != "manifest.json"}
    require(files == set(manifest["names"]), "TFTP tree files differ from its manifest")
    for name, entry in manifest["names"].items():
        data = (tftp / name).read_bytes()
        require(len(data) == entry["bytes"] and hashlib.sha256(data).hexdigest() == entry["sha256"], f"TFTP file differs from manifest: {name}")
    return manifest


def framework_commit(tree):
    """The commit a framework tree came from: a checkout's HEAD, or a snapshot's record."""
    record = Path(tree) / ".framework-commit"
    if record.is_file():
        return record.read_text().strip()
    return subprocess.check_output(["git", "-C", str(tree), "rev-parse", "HEAD"], text=True).strip()


RECOVERY_TOOLS = ("app/sbin/mtd-block-write", "app/sbin/recovery-reboot")
FIXTURES = ("emu/stick.img",)  # the shared USB stick the utility-recovery case detaches


def framework_snapshot(tree):
    """A suite's pinned copy of a checkout of the archived deck project: its tracked tree at HEAD plus the recovery
    tools of its app build when that build is current (only the installer cases need them),
    under this checkout's .tmp. A moving checkout cannot then change a running suite. The
    checkout must be clean."""
    tree = Path(tree)
    if (tree / ".framework-commit").is_file():
        return tree  # already a snapshot
    commit = framework_commit(tree)
    require(not subprocess.check_output(["git", "-C", str(tree), "status", "--porcelain", "--untracked-files=no"], text=True).strip(),
            "the framework checkout has tracked changes; snapshot needs a clean tree")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    stamps = importlib.import_module("tools.build.stamps")
    sys.path.remove(str(tree))
    unfit = stamps.unfit(stamps.status(tree, tree / "build"), ["app"])
    target = ROOT / ".tmp" / f"framework-{commit[:12]}"
    if not (target / ".framework-commit").is_file():
        stage = Path(tempfile.mkdtemp(prefix="framework-stage.", dir=ROOT / ".tmp"))
        archive = subprocess.run(["git", "-C", str(tree), "archive", commit], check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(stage)], input=archive, check=True)
        tools = {}
        for name in RECOVERY_TOOLS if not unfit else ():
            (stage / "build" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tree / "build" / name, stage / "build" / name)
            os.chmod(stage / "build" / name, 0o755)
            tools[name] = sha256(stage / "build" / name)
        fixtures = {}
        for name in FIXTURES:
            (stage / "build" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tree / "build" / name, stage / "build" / name)
            fixtures[name] = sha256(stage / "build" / name)
        (stage / ".framework-app.json").write_text(json.dumps(dict(commit=commit, tools=tools, fixtures=fixtures,
                                                             app_build=unfit[0]["why"] if unfit else "current"), indent=2) + "\n")
        (stage / ".framework-commit").write_text(commit + "\n")
        shutil.rmtree(target, ignore_errors=True)
        stage.rename(target)
    return target


def display_tree(dtb):
    """True for a tree that keeps the display path on (IPU1 enabled), such as the kernel
    project's emulator display tree. Other trees carry a disabled /chosen/framebuffer too."""
    node = subprocess.run(["fdtget", "-p", str(dtb), "/soc/ipu@2400000"], capture_output=True, text=True)
    require(node.returncode == 0, f"no IPU1 node in {dtb}: {node.stderr.strip()}")
    if "status" not in node.stdout.split():
        return True  # a node without status is enabled
    status = subprocess.run(["fdtget", str(dtb), "/soc/ipu@2400000", "status"], capture_output=True, text=True, check=True)
    return status.stdout.strip() in ("okay", "ok")


def load_framework(tree):
    """The archived deck project's monitor library, MCU cases and NAND packer, read from `tree` (a checkout or a
    pinned snapshot) without creating caches or build products there."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    modules = {key: importlib.import_module(name) for key, name in (
        ("stamps", "tools.build.stamps"), ("steps", "tools.build.steps"),
        ("monitor", "tests.e2e.emulator.lib"),
        *[(name, f"tests.e2e.emulator.cases.{name}") for name in ("devices", "frames", "display")])}
    # The NAND codec is this checkout's (xzboot/codec.py), built against xz-emu's BCH source.
    from . import codec
    print(f"NAND codec build destination: {codec.build()}", flush=True)
    return dict(modules, nandpack=codec)


class RunDir:
    """One guest run's large files, under this checkout's .tmp/runs (never the system's
    temporary directory), reached through a short /tmp link because Unix socket paths are
    short. close(True) removes it; close(False) keeps its logs, not its images."""

    def __init__(self, root=ROOT):
        runs = Path(root) / ".tmp/runs"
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


class Console:
    def __init__(self, uart, process, path):
        self.uart, self.process = uart, process
        self.data = bytearray()
        self.prompt = PROMPT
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

    def until(self, needle, seconds, start=0):
        if self.error:
            raise self.error
        needles = (needle,) if isinstance(needle, bytes) else needle
        guard = Guard(seconds)
        while not any(value in self.data[start:] for value in needles):
            if self.error:
                raise self.error
            if self.process.poll() is not None:
                raise RuntimeError(f"emulator exited with {self.process.returncode}")
            if guard.passed():
                raise TimeoutError(f"console did not produce {needle!r} in {guard.said()}")
            time.sleep(.01)
        if self.error:
            raise self.error
        return bytes(self.data[start:])

    def send(self, command):
        for byte in (command + "\n").encode("ascii"):
            self.uart.sendall(bytes([byte]))
            time.sleep(0.01)  # the framework's UART input FIFO pacing, as in its stock probes

    def command(self, command, seconds=30):
        start = len(self.data)
        self.send(command)
        return self.until(self.prompt, seconds, start).decode(errors="replace")


def qmp_connect(framework, path):
    """The machine's monitor. An answer is waited for as long as a machine may be stalled before
    it is taken as hung: after one time-out the connection can never be read again."""
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(HUNG_HOST_SECONDS)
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


HUB_PROPERTIES = ("ext0-mode", "ext0-ability", "select", "released", "count-resets", "count-writes", "count-reads",
                  "count-no-page", "count-other-address", "count-status-writes")


def hub_state(qmp):
    """The modelled RTL8309M's registers and access counters, recorded for xz-emu; not a pass criterion."""
    state = {}
    for name in HUB_PROPERTIES:
        try:
            state[name] = qmp.cmd("qom-get", path="/machine/rtl8309", property=name)
        except Exception as exc:  # an older model without the property
            state[name] = f"unavailable: {exc}"
    return state


COUNTERS = ("bch-stat-pages-decoded", "bch-stat-pages-encoded", "bch-stat-blocks-corrected",
            "bch-stat-blocks-uncorrectable", "fault-fired-fail")


PCAP_KEEP = 8 * 1024 * 1024  # bytes of each SSH machine's network capture kept with its logs


@contextmanager
def guest(framework, args, nand, directory, tftp=None, utility_port=None, link=True, gdb=None, pcap_keep=None, boot_host=True):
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
            argv += ["--tftp", str(tftp), "--bootfile", DHCP_BOOT_FILE]
            if not boot_host:
                argv += ["--no-boot-host"]  # nothing on the network answers the loader's vendor class
            if utility_port is not None:
                # SSH machines also capture their network (net.pcap, tens of KB): recovery's
                # rare SSH stall can only be read from outside, since its console has no shell.
                argv += ["--ssh-port", str(utility_port), "--deck", "--pcap"]
        else:
            require(utility_port is None, "utility acceptance needs its TFTP backend")
        if gdb is not None:
            argv += ["--gdb", str(gdb)]  # QEMU's debugger stub on a Unix socket (boot-fit --break)
        (directory / "argv.json").write_text(json.dumps(argv, indent=2) + "\n")
        # xz-emu takes the lease and becomes QEMU with this process id.
        process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=error,
                                   env=dict(os.environ, ZLKTR_HOLDER=os.environ.get("ZLKTR_HOLDER", "xz-uboot")))
        deadline = time.monotonic() + args.lease_wait + START_MARGIN_SECONDS
        while not (run / "qmp").exists() or not (run / "uart").exists():
            if process.poll() is not None:
                if process.returncode == 75:
                    raise BlockingIOError("shared emulator lease unavailable; see qemu.stderr")
                raise RuntimeError(f"xz-emu exited {process.returncode}; see qemu.stderr")
            require(time.monotonic() < deadline, "emulator socket timeout")
            time.sleep(.05)
        record = json.loads((run / "machine.json").read_text())
        require(record["pid"] == process.pid, "xz-emu did not become the machine process")
        uart = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        uart.connect(str(run / "uart"))
        console = Console(uart, process, directory / "console.log")
        qmp = qmp_connect(framework, run / "qmp")
        _clock = monitor_clock(qmp, process)
        # The LINK cable is in, as on the unit, so the loaders' hub link waits end at
        # once; hub-no-link leaves it out to run both 20 s waits.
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
        for name in ("void.log", "machine.json"):
            if (run / name).exists():
                shutil.copyfile(run / name, directory / name)
        if (run / "net.pcap").exists():
            # Keep the start only: recovery's SSH stall shows in the first sessions, while an
            # installation streams whole partitions (hundreds of MB). A reader stops at the cut.
            with (run / "net.pcap").open("rb") as source, (directory / "net.pcap").open("wb") as kept:
                kept.write(source.read(pcap_keep or PCAP_KEEP))
        error.close()
        shutil.rmtree(run, ignore_errors=True)
