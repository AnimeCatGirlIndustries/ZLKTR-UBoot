"""Host transport and the archived deck project's test framework for ROM-started guests."""
import hashlib
import importlib
import json
import os
import re
import shutil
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


# The cases that take the emulator timed (the lease's --timed: the host to the machine and quiet,
# a wide build stopped for its life): the power-cut families, whose cut is placed by time, and
# the release-write cases, which capture from the running release image, whose guest runs the
# deck program and does not hold the capture's guard on a busy host (docs/testing.md).
TIMED_CASES = ("loader-faults", "loader-a-faults", "kernel-faults", "loader-states", "loader-a-states",
               "release-write", "release-write-cut-firmware", "release-write-cut-fcb",
               "release-write-lost", "release-write-refused")
# How long the lease may hold a timed start for a quiet host, when the lease command gives no figure.
TIMED_WAIT_SECONDS = 120
# What a start is allowed beyond the lease's two waits before its sockets must exist: the
# launcher's and the lease command's own start-up and the lease's polling, on a busy host.
START_MARGIN_SECONDS = 30


# How a case's error begins when the lease refused its machine (guest() raises BlockingIOError).
REFUSED = "BlockingIOError:"


def timed(case):
    return case in TIMED_CASES


def host_load(xs=None):
    """The host's 1-minute load, the limit a timed run starts under and the wait for it, as the
    lease command reads them (`xs lease load --json`); None when it gives no reading."""
    if xs is None:
        from .fit import XS as xs
    try:
        done = subprocess.run([str(xs), "lease", "load", "--json"], capture_output=True, text=True, timeout=30)
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def with_load(out, case, run, read=host_load):
    """Run a case and put the host's load at its start and end in its result (`load_start`,
    `load_end`, and `load_limit` when the lease command gives one), and write that result as
    the case's result.json. A case that raises still gets its result and its readings. A case
    whose machine the lease refused, or one of whose trials' was, is `blocked`: not run."""
    before = read()
    try:
        result = run()
    except BlockingIOError as exc:
        result = dict(case=case, status="blocked", error=f"{REFUSED} {exc}")
    except Exception as exc:
        result = dict(case=case, status="failed", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc())
    after = read()
    result.update(load_start=before and before["load"], load_end=after and after["load"])
    if after or before:
        result["load_limit"] = (after or before)["limit"]
    if result.get("status") == "failed" and (str(result.get("error", "")).startswith(REFUSED)
                                             or any(t.get("status") == "blocked" for t in result.get("trials", []))):
        result["status"] = "blocked"
    directory = Path(out) / case
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def prerequisite(args, out, case, run):
    """A case another case needs first and runs itself: started as that case is (timed or
    not), with its own load readings; a refused machine there blocks the case that needs it."""
    was, args.timed = getattr(args, "timed", False), timed(case)
    try:
        result = with_load(out, case, run)
    finally:
        args.timed = was
    if result["status"] == "blocked":
        raise BlockingIOError(result["error"].removeprefix(REFUSED).strip())
    return result


# TRIAL ONLY, not for landing: the running machine's clock (QEMU's virtual clock, `/machine`
# `clock-ns`: never ahead of the machine, so a wait counted on it ends no earlier than asked),
# for guards that mean hung and not slow. None on a machine that is not counted.
MACHINE_CLOCK = None
HUNG_HOST_SECONDS = 3600


class Guard:
    """A guard of `seconds` on the machine's clock when there is one, else on the host's; with
    one large host bound for a machine that has stopped."""
    def __init__(self, seconds):
        self.clock = MACHINE_CLOCK if os.environ.get("XZ_TRIAL_COUNTED") else None
        self.seconds, self.host = seconds, time.monotonic()
        self.began = self.clock() if self.clock else None

    def passed(self):
        if self.clock is None:
            return time.monotonic() - self.host >= self.seconds
        return (self.clock() - self.began) / 1e9 >= self.seconds or time.monotonic() - self.host >= HUNG_HOST_SECONDS

    def spent(self):
        return dict(host_seconds=round(time.monotonic() - self.host, 1),
                    machine_seconds=round((self.clock() - self.began) / 1e9, 1) if self.clock else None)


def start_argv(args, command, run, nand):
    """The launcher's command for a machine from the ROM's reset: with --timed for a timed case."""
    argv = [str(command), "boot", "--run", str(run), "--rom", str(args.rom), "--nand", str(nand),
            "--uart", "--halted", "--wait", str(args.lease_wait), "--fault", WRITE_GUARD]
    if os.environ.get("XZ_TRIAL_COUNTED"):  # TRIAL ONLY, not for landing: the counted clock, and no timed lease
        return argv + ["--counted"]
    return argv + (["--timed"] if getattr(args, "timed", False) else [])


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
        # console.times: each complete line with the host's seconds since this console opened
        # (emulator time, not the unit's): spans loader and kernel alike, image unchanged.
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
            time.sleep(0.01)  # the framework's UART input FIFO pacing, as in its stock probes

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
        # a timed start may also be held, under the lease, until the host is quiet
        quiet = ((host_load() or {}).get("wait", TIMED_WAIT_SECONDS)) if getattr(args, "timed", False) else 0
        deadline = time.monotonic() + args.lease_wait + quiet + START_MARGIN_SECONDS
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
        global MACHINE_CLOCK
        MACHINE_CLOCK = (lambda: qmp.cmd("qom-get", path="/machine", property="clock-ns")) if os.environ.get("XZ_TRIAL_COUNTED") else None
        # The LINK cable is in, as on the unit, so the loaders' hub link waits end at
        # once; hub-no-link leaves it out to run both 20 s waits.
        qmp.cmd("qom-set", path="/machine/rtl8309", property="link-0", value=link)
        qmp.cmd("cont")
        yield console, qmp, run / "void.log"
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
