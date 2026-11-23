"""Boot a packaged FIT in the emulator by the unit's own route and record what happened.

ROM reset → modern U-Boot in copy 1 (entered as primary; the unit's layout since
2026-11-22) → its own DHCP/TFTP of xdj/boot.itb → Linux. No typed commands. The record
(build/test/fit-<stamp>/result.json, with the machine's console.log and net.pcap) holds the
loader's fetch and hash checks, the kernel's command line and first lines, the DHCP
hostnames on the wire, whether WDOG1 reset the machine within the watch, the SSH
banner and, when the login's own key is accepted, a few reads from inside: the line,
addresses, the deck's pid and memory, the stick mounts. With `--stick`, a copy of the
shared exFAT stick is plugged in behind the deck's hub at 1-1.1 after the kernel starts.
"""
import json
import re
import shutil
import subprocess
import time
import traceback
from argparse import Namespace
from pathlib import Path

from .contract import ROOT, require, sha256
from .emulator import B_BOOT_FILE, RunDir, free_port, guest, load_framework, tftp_put
from .installation import ssh_banner, unit_fixture

INSIDE = ('cat /proc/cmdline; ip -4 addr show 2>/dev/null | grep inet; echo deck_pid=$(pidof deck); cat /proc/uptime; '
          'grep /run/stick /proc/mounts; free; grep -E "VmRSS|VmSize" /proc/$(pidof deck)/status 2>/dev/null')


def boot_fit(fit, xzii, build, rom, out=None, stick=False, watch=90, lease_wait=600):
    fit = Path(fit).resolve()
    require(fit.is_file() and fit.read_bytes()[:4] == b'\xd0\x0d\xfe\xed', f'not a FIT: {fit}')
    out = Path(out) if out else ROOT / 'build/test' / ('fit-' + time.strftime('%Y%m%d-%H%M%S'))
    out.mkdir(parents=True, exist_ok=False)
    args = Namespace(build=build, xzii=xzii, rom=rom, lease_wait=lease_wait, seconds=120)
    result = dict(fit=str(fit), fit_sha256=sha256(fit), fit_bytes=fit.stat().st_size,
                  route='ROM -> modern U-Boot (copy 1, primary) -> DHCP/TFTP xdj/boot.itb', status='failed')
    run = RunDir()
    try:
        framework = load_framework(xzii)
        nand = run.path / 'nand.img'
        unit_fixture(framework, args, None, nand)
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        tftp_put(tftp, B_BOOT_FILE, fit)
        port = free_port()
        with guest(framework, args, nand, out / 'boot-1', tftp, port) as (console, qmp, void):
            resets = qmp.cmd('qom-get', path='/machine', property='resets')
            console.until(b'Starting kernel', 240)
            jump = time.monotonic()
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
                shutil.copyfile(Path(xzii) / 'build/emu/stick.img', image)
                time.sleep(8)
                qmp.cmd('blockdev-add', driver='raw', **{'node-name': 'stick0'}, file={'driver': 'file', 'filename': str(image)})
                qmp.cmd('device_add', driver='usb-storage', drive='stick0', id='stick', bus='usb-bus.1', port='1.1', removable=True)
                result['stick'] = 'shared exFAT stick (a copy) at usb-bus.1 port 1.1, 8 s after the kernel command line'
            banner = None
            while time.monotonic() - jump < watch:
                if not (banner or '').startswith('SSH-'):
                    banner = ssh_banner(port, 3)
                time.sleep(2)
            result['ssh_banner'] = (banner or '').split('\r')[0]
            if result['ssh_banner'].startswith('SSH-'):
                # The login's own key: the image's authorised key is its owner's, not a test key.
                reply = subprocess.run(['ssh', '-p', str(port), '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
                                        '-o', 'UserKnownHostsFile=/dev/null', '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=10',
                                        'root@127.0.0.1', INSIDE], capture_output=True, text=True, timeout=60)
                result['inside'] = dict(rc=reply.returncode, out=reply.stdout.strip().splitlines(), err=reply.stderr.strip()[-300:])
            result['resets_during_watch'] = qmp.cmd('qom-get', path='/machine', property='resets') - resets
            text = console.data.decode(errors='replace')
            lines = text.splitlines()
            start = next((i for i, l in enumerate(lines) if 'Starting kernel' in l), 0)
            result['kernel_command_line'] = next((l.split('Kernel command line: ', 1)[1] for l in lines if 'Kernel command line:' in l), None)
            result['kernel_first_lines'] = lines[start:start + 30]
            result['supervisor_lines'] = [l for l in lines if l.startswith(('info: supervisor', 'warning: supervisor', 'info: deck', 'info: disk'))][:40]
            result['uboot_banners'] = text.count('U-Boot 2026.10-xdj-xz-dev')
        pcap = out / 'boot-1/net.pcap'
        if pcap.exists() and shutil.which('tcpdump'):
            dump = subprocess.run(['tcpdump', '-nvr', str(pcap), 'udp port 67 or udp port 68'], capture_output=True, text=True).stdout
            result['dhcp_hostnames'] = sorted(set(re.findall(r'Hostname[^:\n]*: "([^"]+)"', dump)))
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
