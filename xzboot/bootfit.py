"""Boot a packaged FIT in the emulator by the unit's own route and record what happened.

ROM reset → modern U-Boot in copy 1 (entered as primary; the unit's layout since
2026-11-22) → its own DHCP/TFTP of xdj/boot.itb → Linux. No typed commands. The record
(build/test/fit-<stamp>/result.json, with the machine's console.log and net.pcap) holds the
loader's fetch and hash checks, the kernel's command line and first lines, the DHCP
hostnames on the wire, whether WDOG1 reset the machine within the watch, the SSH
banner and, when the login's own key is accepted, a few reads from inside: the line,
addresses, the deck's pid and memory, the stick mounts. With `--stick`, a copy of the
shared exFAT stick is plugged in behind the deck's hub at 1-1.1 after the kernel starts.
With `--break ADDR`, a hardware breakpoint stops the machine there (through QEMU's debugger
stub) and the record keeps the registers, 512 bytes from 0x10000100 (where an ATAG list
sits) and the IOMUXC (0x020e0000-0x020e0900) at that moment.
"""
import socket
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import time
import traceback
from argparse import Namespace
from pathlib import Path

from .contract import ROOT, require, sha256
from .emulator import B_BOOT_FILE, RunDir, free_port, guest, hub_state, load_framework, Guard, machine_seconds, machine_wait, tftp_put
from .installation import ssh_banner, unit_fixture

# How long a wait for the stub or a command blocks, on the host's clock, between looks at its guard.
POLL_SECONDS = 0.5


class Stub:
    """The few GDB remote-protocol packets a breakpoint needs, over QEMU's stub socket."""

    def __init__(self, path, seconds=30):
        deadline = time.monotonic() + seconds
        while True:
            try:
                self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.s.connect(str(path))
                break
            except OSError:
                self.s.close()
                require(time.monotonic() < deadline, 'debugger stub socket not ready')
                time.sleep(.1)
        self.buffer = b''

    def _read_packet(self, seconds):
        self.s.settimeout(POLL_SECONDS)
        guard = Guard(seconds)          # the machine's clock: a breakpoint is waited for while the loader runs
        while True:
            start = self.buffer.find(b'$')
            end = self.buffer.find(b'#', start + 1) if start >= 0 else -1
            if start >= 0 and end >= 0 and len(self.buffer) >= end + 3:
                body = self.buffer[start + 1:end]
                self.buffer = self.buffer[end + 3:]
                self.s.sendall(b'+')
                return body.decode(errors='replace')
            try:
                chunk = self.s.recv(4096)
            except TimeoutError:
                require(not guard.passed(), f'the debugger stub did not answer in {guard.said()}')
                continue
            require(chunk, 'debugger stub closed')
            self.buffer += chunk

    def command(self, body, seconds=30):
        packet = body.encode()
        self.s.sendall(b'$' + packet + b'#' + f'{sum(packet) & 0xff:02x}'.encode())
        return self._read_packet(seconds)


def break_at(stub, qmp, address, seconds):
    """Stop at `address`, record the machine there, then let it run on without the breakpoint."""
    stub.command('?')
    require(stub.command(f'Z1,{address:x},4') == 'OK', 'hardware breakpoint refused')
    stop = stub.command('c', seconds)
    require(stop.startswith(('T', 'S')), f'unexpected stop: {stop}')
    hmp = lambda line: qmp.cmd('human-monitor-command', **{'command-line': line})
    record = dict(address=f'{address:#x}', stop=stop[:40], registers=hmp('info registers'),
                  memory_10000100=hmp('xp /128wx 0x10000100'), iomuxc=hmp('xp /576wx 0x020e0000'))
    stub.command(f'z1,{address:x},4')
    stub.s.sendall(b'$D#44')  # detach: the machine runs on
    return record


FEC_REGISTERS = dict(EIR=0x02188004, EIMR=0x02188008, RDAR=0x02188010, ECR=0x02188024, RCR=0x02188084, RDSR=0x02188180)
# Not the GIC distributor: an `xp` of 0x00a01210 ended QEMU 40ae87d0172e silently (2026-11-24).


def fec_state(qmp, entries=16):
    """The FEC's receive state as the model holds it: key registers and the receive ring's
    first `entries` descriptors (two words each; status halfword bit 15 = empty, the model's)."""
    def word(address):
        reply = qmp.cmd('human-monitor-command', **{'command-line': f'xp /1wx {address:#x}'})
        return int(reply.split(':')[1].split()[0], 16)
    state = {name: f'{word(address):#010x}' for name, address in FEC_REGISTERS.items()}
    regs = qmp.cmd('human-monitor-command', **{'command-line': 'info registers -a'})
    state['cpu_pc'] = re.findall(r'R15=([0-9a-f]{8})', regs)
    state['cpu_psr'] = re.findall(r'PSR=([0-9a-f]{8})', regs)
    ring = int(state['RDSR'], 16)
    if ring and entries:
        state['ring'] = qmp.cmd('human-monitor-command', **{'command-line': f'xp /{2 * entries}wx {ring:#x}'})
    return state


def in_guest(argv, seconds=60, data=None):
    """One SSH command to the guest, under a guard of `seconds` of the machine's clock."""
    process = subprocess.Popen(argv, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    guard = Guard(seconds)
    try:
        while True:
            try:
                out, err = process.communicate(data, timeout=POLL_SECONDS)
                return subprocess.CompletedProcess(argv, process.returncode, out.decode(errors='replace'), err.decode(errors='replace'))
            except subprocess.TimeoutExpired:
                data = None             # given once: communicate() keeps what is not yet sent
                require(not guard.passed(), f'a command in the guest was not done in {guard.said()}: {argv[-1][:120]}')
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


INSIDE = ('cat /proc/cmdline; ip -4 addr show 2>/dev/null | grep inet; echo deck_pid=$(pidof deck); cat /proc/uptime; '
          'grep /run/stick /proc/mounts; free; grep -E "VmRSS|VmSize" /proc/$(pidof deck)/status 2>/dev/null')


def store_file(guest_path):
    """The guest's command that stores its input as `guest_path` and says the hash of what it
    stored: `sha256:` or `md5:` and the digest. An old BusyBox (the stock image's 1.20) has only
    md5sum, and the recovery image has no `which` to ask with, so each is tried by running it."""
    at = shlex.quote(str(guest_path))
    return (f'cat > {at} && chmod 755 {at} && '
            f'if h=$(sha256sum {at} 2>/dev/null); then echo "sha256:$h"; '
            f'elif h=$(md5sum {at} 2>/dev/null); then echo "md5:$h"; else echo "no hash program" >&2; exit 1; fi')


def guest_ssh(port):
    """ssh to the guest, by the login's own key: the image's authorised key is its owner's, not
    a test key. A connection of its own for each command: a shared one would outlive the machine."""
    return ['ssh', '-S', 'none', '-p', str(port), '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
            '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=10', 'root@127.0.0.1']


# ssh's own status for a login that failed or a connection that was lost, before the command or
# under it (a command that restarts the guest). A guest command that ends with it reads the same.
SSH_FAILED = 255


def ask_guest(ssh, stage, then, result):
    """The reads from inside, the files staged and the commands run, each recorded in `result`.
    A read that fails is only recorded; a file that is not stored whole, or a command that was
    not run, is an error."""
    reply = in_guest(ssh + [INSIDE])
    result['inside'] = dict(rc=reply.returncode, out=reply.stdout.strip().splitlines(), err=reply.stderr.strip()[-300:])
    if stage:
        result['staged'] = []
    for path in map(Path, stage):
        data = path.read_bytes()
        put = in_guest(ssh + [store_file(f'/tmp/{path.name}')], data=data)
        require(put.returncode == 0, f'{path.name} was not stored and hashed in the guest: {put.stderr.strip()[-300:]}')
        kind, _, digest = put.stdout.strip().partition(':')
        digest = digest.split()[0] if digest else ''
        same = digest == (sha256(path) if kind == 'sha256' else hashlib.md5(data).hexdigest())
        result['staged'].append(dict(file=str(path), sha256=sha256(path), guest=f'/tmp/{path.name}', guest_check=f'{kind}:{digest}', matches=same))
        require(same, f'{path.name} arrived altered: {kind}:{digest} in the guest; no command run')
    if then:
        result['then'] = []
    for command in then:
        r = in_guest(ssh + [command])
        result['then'].append(dict(command=command, rc=r.returncode, out=r.stdout.strip().splitlines(), err=r.stderr.strip()[-300:]))
        require(r.returncode != SSH_FAILED, f'the command was not run in the guest, or its connection was lost: {command}: {r.stderr.strip()[-300:]}')


def unmet_inside(port, stage, then, watch, result):
    """What was asked of the guest and not done, as the error to raise, or None."""
    try:
        if result['ssh_banner'].startswith('SSH-'):
            ask_guest(guest_ssh(port), stage, then, result)
        else:
            require(not (stage or then), f'SSH did not answer in the {watch} s watched: no file staged and no command run')
    except ValueError as exc:
        return exc
    return None


# How long after the kernel's start, on the machine's clock, SSH is first tried.
QUIET_SECONDS = 20


def boot_fit(fit, run_file, build, out=None, stick=False, watch=90, lease_wait=600, breakpoint=None, stage=(), then=(), marker=None, fec=False, fec_entries=16, burst=0, link_after=None, burst_on=None):
    fit = Path(fit).resolve()
    require(fit.is_file() and fit.read_bytes()[:4] == b'\xd0\x0d\xfe\xed', f'not a FIT: {fit}')
    require(watch > QUIET_SECONDS or not (stage or then), f'SSH is first tried {QUIET_SECONDS} s after the kernel starts: --stage and --then need a longer --watch than {watch} s')
    out = Path(out) if out else ROOT / 'build/test' / ('fit-' + time.strftime('%Y%m%d-%H%M%S'))
    out.mkdir(parents=True, exist_ok=False)
    run_file.check()
    tree, rom = run_file.tools['framework'], run_file.captures['rom']
    args = Namespace(build=build, framework_dir=tree, rom=rom, run=run_file, lease_wait=lease_wait, seconds=120)
    result = dict(fit=str(fit), fit_sha256=sha256(fit), fit_bytes=fit.stat().st_size,
                  route='ROM -> modern U-Boot (copy 1, primary) -> DHCP/TFTP xdj/boot.itb', status='failed')
    run = RunDir()
    try:
        framework = load_framework(tree)
        nand = run.path / 'nand.img'
        unit_fixture(framework, args, None, nand)
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        tftp_put(tftp, B_BOOT_FILE, fit)
        port = free_port()
        gdb = run.path / 'gdb' if breakpoint is not None else None
        # Keep the whole capture up to 128 MB: a large FIT's own TFTP transfer would fill the
        # suites' 8 MB start-only cap before the image's first frames.
        with guest(framework, args, nand, out / 'boot-1', tftp, port, gdb=gdb, pcap_keep=128 * 1024 * 1024) as (console, qmp, void):
            resets = qmp.cmd('qom-get', path='/machine', property='resets')
            if breakpoint is not None:
                result['breakpoint'] = break_at(Stub(gdb), qmp, breakpoint, 300)
            console.until(b'Starting kernel', 240)
            jump = machine_seconds()
            watched = Guard(watch)
            if link_after is not None:
                # The loader has used the link; drop it so the kernel's link-up restarts happen
                # before any frame arrives, then raise it (the 3.0 FEC driver's cur_rx race).
                qmp.cmd('qom-set', path='/machine/rtl8309', property='link-0', value=False)
            text = console.data.decode(errors='replace')
            result['loader'] = dict(fetched=f'Bytes transferred = {fit.stat().st_size}' in text, sha256_ok=text.count('sha256+ OK'),
                                    watchdog='Watchdog: WDOG1 started' in text,
                                    entry='primary' if 'failure stops at the console' in text else 'secondary',
                                    lines=[l for l in text.splitlines() if l.startswith(('Boot:', 'Display:'))])
            try:
                console.until(b'Kernel command line:', 30)
            except TimeoutError:
                pass
            if stick:
                image = run.path / 'stick.img'
                shutil.copyfile(Path(tree) / 'build/emu/stick.img', image)
                machine_wait(8)
                qmp.cmd('blockdev-add', driver='raw', **{'node-name': 'stick0'}, file={'driver': 'file', 'filename': str(image)})
                qmp.cmd('device_add', driver='usb-storage', drive='stick0', id='stick', bus='usb-bus.1', port='1.1', removable=True)
                result['stick'] = 'shared exFAT stick (a copy) at usb-bus.1 port 1.1, 8 s after the kernel command line'
            banner = None
            marks = [watch * f for f in (0.4, 0.7)] if fec else []
            burst_at = watch * 0.5 if burst and not burst_on else None
            seen = len(console.data)
            if fec:
                result['fec'] = []
            # No probe in the first QUIET_SECONDS after the jump: nothing should be on the wire toward the guest
            # before its driver has enabled receive (an emulator once held such frames; the board drops them).
            while watched.short():
                if machine_seconds() - jump >= QUIET_SECONDS and not (banner or '').startswith('SSH-'):
                    banner = ssh_banner(port, 3)
                    if banner.startswith('SSH-'):
                        result['ssh_first_answer_after_jump'] = round(machine_seconds() - jump, 1)
                if link_after is not None and machine_seconds() - jump >= link_after:
                    qmp.cmd('qom-set', path='/machine/rtl8309', property='link-0', value=True)
                    result['link_raised_after_jump'] = round(machine_seconds() - jump, 1)
                    link_after = None
                if burst and burst_on and burst_at is None and 'burst' not in result and \
                        re.search(burst_on, console.data[seen:].decode(errors='replace')):
                    burst_at = 0  # the marker line arrived: burst now
                if burst_at is not None and machine_seconds() - jump >= burst_at:
                    # Frames toward the guest from outside: each connect to the forwarded SSH port makes
                    # the user network ARP for the guest (a broadcast into the receive ring) or send a SYN.
                    if fec:
                        result['fec'].append(dict(at='before burst', after_jump=round(machine_seconds() - jump, 1), **fec_state(qmp, fec_entries)))
                    sent = 0
                    for _ in range(burst):
                        s = socket.socket()
                        s.setblocking(False)
                        try:
                            s.connect_ex(('127.0.0.1', port))
                            sent += 1
                        finally:
                            s.close()
                        time.sleep(0.01)
                    result['burst'] = dict(after_jump=round(machine_seconds() - jump, 1), connects=sent, on=burst_on)
                    if fec:
                        result['fec'].append(dict(at='after burst', after_jump=round(machine_seconds() - jump, 1), **fec_state(qmp, fec_entries)))
                        # PCs a few times over a few seconds after the burst, for a running-or-dropped poll.
                        for _ in range(3):
                            time.sleep(1)
                            result['fec'].append(dict(at='pcs', after_jump=round(machine_seconds() - jump, 1), **fec_state(qmp, 0)))
                    burst_at = None
                if marks and machine_seconds() - jump >= marks[0]:
                    result['fec'].append(dict(after_jump=round(machine_seconds() - jump, 1), **fec_state(qmp, fec_entries)))
                    marks.pop(0)
                time.sleep(2)
            if fec:
                result['fec'].append(dict(after_jump=round(machine_seconds() - jump, 1), **fec_state(qmp, fec_entries)))
            result['ssh_banner'] = (banner or '').split('\r')[0]
            unmet = unmet_inside(port, stage, then, watch, result)
            if unmet:
                result['unmet'] = str(unmet)        # kept if a later read fails: the guest may be gone
            result['resets_during_watch'] = qmp.cmd('qom-get', path='/machine', property='resets') - resets
            result['lan_switch'] = hub_state(qmp)  # the rtl8309 model's registers and counters
            text = console.data.decode(errors='replace')
            lines = text.splitlines()
            start = next((i for i, l in enumerate(lines) if 'Starting kernel' in l), 0)
            result['kernel_command_line'] = next((l.split('Kernel command line: ', 1)[1] for l in lines if 'Kernel command line:' in l), None)
            result['kernel_first_lines'] = lines[start:start + 30]
            result['supervisor_lines'] = [l for l in lines if l.startswith(('info: supervisor', 'warning: supervisor', 'info: deck', 'info: disk'))][:40]
            result['uboot_banners'] = text.count('U-Boot 2026.10-xdj-xz')
        stamps = []
        times = out / 'boot-1/console.times'
        if times.exists():
            for row in times.read_bytes().decode(errors='replace').split('\n'):  # no universal newlines: TFTP progress uses \r
                if not row.strip():
                    continue
                seconds, _, line = row.strip().partition(' ')
                stamps.append((float(seconds), line))

        def first(pattern, after=0.0):
            return next(((t, l) for t, l in stamps if t >= after and re.search(pattern, l)), None)

        wdog = first(r'Watchdog: WDOG1 started')
        mark = first(marker) if marker else None
        result['host_times'] = dict(
            note="host seconds since the console opened (emulator time, not the unit's); every line is in boot-1/console.times",
            wdog1_started=wdog, starting_kernel=first(r'Starting kernel'), kernel_frees_initrd=first(r'Freeing initrd memory'),
            marker=dict(pattern=marker, line=mark, after_wdog1=round(mark[0] - wdog[0], 3) if mark and wdog else None) if marker else None)
        pcap = out / 'boot-1/net.pcap'
        if pcap.exists() and shutil.which('tcpdump'):
            dump = subprocess.run(['tcpdump', '-nvr', str(pcap), 'udp port 67 or udp port 68'], capture_output=True, text=True).stdout
            result['dhcp_hostnames'] = sorted(set(re.findall(r'Hostname[^:\n]*: "([^"]+)"', dump)))
        if unmet:           # raised once everything read of the boot is recorded
            raise unmet
        result['status'] = 'done'
    except BlockingIOError as exc:
        result.update(status='blocked', error=str(exc))
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return out / 'result.json', result
