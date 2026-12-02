"""Recovery acceptance: no deck/media, then the production FIT kexec handoff."""
import json
import re
import shutil
import subprocess
import time

from .contract import ROOT, require, sha256
from .fit import XS, load_spec, verify_package


def handoff(framework, args, run, directory, port, console, qmp):
    """Exercise a disconnected mount held open in the app cgroup, then the real loader."""
    _, inputs = load_spec(ROOT / 'specs/recovery-emulator.toml', args.build)
    target = verify_package(ROOT / 'build/packages/recovery-emulator', args.build, inputs)
    machine = framework['monitor'].Machine(str(run), port)
    machine.qmp = qmp
    stick = args.xzii / 'build/emu/stick.img'
    require(stick.is_file(), 'missing shared USB fixture; run make test-e2e in xzii')
    image = run / 'detached-stick.img'
    shutil.copyfile(stick, image)
    require(machine.stick_attach(str(image)), 'USB fixture did not attach')
    # A held working directory reproduces the detached mount independently of
    # whether this deck version has already fixed its disk-ring release.
    rc, _ = machine.ssh('mkdir -p /run/stick/sda1; mount -t exfat /dev/sda1 /run/stick/sda1; '
                        "nohup sh -c 'echo $$ > /sys/fs/cgroup/rt/cgroup.procs; cd /run/stick/sda1; exec sleep 300' >/dev/null 2>&1 &")
    require(rc == 0, 'could not hold test USB mount')
    time.sleep(1)
    machine.stick_pull()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        rc, block = machine.ssh('ls /sys/class/block')
        if rc == 0 and not block.strip():
            break
        time.sleep(.2)
    else:
        raise ValueError('disconnected USB device remains')
    rc, before = machine.ssh('cat /proc/mounts; pidof deck; cat /sys/fs/cgroup/rt/cgroup.freeze')
    require(rc == 0 and '/run/stick/sda1 exfat' in before and before.splitlines()[-1] == '0', 'detached-mount test precondition absent')
    (directory / 'handoff-before.log').write_text(before)
    result_path = directory / 'handoff-result.json'
    start = len(console.data)
    runner = XS.parents[2] / 'tests/emulator/load.py'
    sources = list((XS.parents[2] / 'src/xzii_services/delivery').glob('*.py')) + [runner]
    hashes = {str(p.relative_to(XS.parents[2])): sha256(p) for p in sources}
    result = subprocess.run([str(XS.parent / 'python'), str(runner), '--port', str(port), '--out', str(result_path),
                             '--stop-deck', str(target[0])], cwd=XS.parents[2], capture_output=True, text=True, timeout=args.seconds + 120)
    (directory / 'handoff.log').write_text(result.stdout + result.stderr)
    require(result.returncode == 0, 'utility to recovery handoff failed; see handoff.log')
    rc, after = machine.ssh('cat /proc/mounts; test ! -e /usr/bin/deck; echo XZ_HANDOFF_COMPLETE > /dev/console')
    require(rc == 0 and '/run/stick' not in after, 'recovery still has deck/media')
    console.until(b'XZ_HANDOFF_COMPLETE', 15, start)
    log = console.data[start:].decode(errors='replace')
    require(not re.search(r'Kernel panic|Oops:|BUG:|nobody cared|Disabling IRQ|deck: ready', log), 'handoff fault or deck in recovery')
    require(all(sha256(XS.parents[2] / p) == digest for p, digest in hashes.items()), 'services changed during handoff')
    return dict(detached_mount_released=True, target_manifest_sha256=sha256(target[0].parent / 'manifest.json'),
                services_sha256=hashes, **json.loads(result_path.read_text()))


def verify(framework, run, directory, port, package, seconds, console):
    machine = framework['monitor'].Machine(str(run), port)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        rc, _ = machine.ssh('true')
        if rc == 0:
            break
        time.sleep(1)
    else:
        raise TimeoutError('recovery SSH did not become ready')
    rc, state = machine.ssh('set -e; uname -r; readlink /proc/1/exe; cat /proc/cmdline; cat /sys/devices/system/cpu/online; '
                            "test ! -e /usr/bin/deck; test -z \"$(find /usr/bin -name '*-probe')\"; "
                            'test -e /dev/mcu-power; test ! -e /dev/mcu-panel; test ! -e /dev/dri/card0; '
                            'command -v kexec nanddump mtd-block-write recovery-reboot strace; cat /proc/mounts')
    (directory / 'recovery-state.log').write_text(state)
    require(rc == 0, 'recovery contents/device checks failed')
    require(state.splitlines()[0] == package[1]['inputs']['kernel_release'] and '/sbin/supervisor' in state, 'wrong recovery kernel/init')
    require('0-3' in state.splitlines() and all(w in state.split() for w in package[1]['bootargs'].split()), 'recovery CPUs/identity differ')
    stages = bootstage(machine, directory)
    result_path = directory / 'kexec-result.json'
    start = len(console.data)
    result = subprocess.run([str(XS.parent / 'python'), str(XS.parents[2] / 'tests/emulator/load.py'),
                             '--port', str(port), '--out', str(result_path), str(package[0])],
                            cwd=XS.parents[2], capture_output=True, text=True, timeout=seconds + 120)
    (directory / 'kexec.log').write_text(result.stdout + result.stderr)
    require(result.returncode == 0, 'recovery kexec regression failed; see kexec.log')
    rc, _ = machine.ssh('echo XZ_RECOVERY_ACCEPTANCE_COMPLETE > /dev/console')
    require(rc == 0, 'recovery completion marker failed')
    console.until(b'XZ_RECOVERY_ACCEPTANCE_COMPLETE', 15, start)
    log = console.data.decode(errors='replace')
    require(not re.search(r'Kernel panic|Oops:|BUG:|nobody cared|Disabling IRQ|deck: ready', log), 'recovery fault or unexpected deck startup')
    require(log.count('Linux version ') == 2, 'expected initial recovery plus FIT kexec boot')
    result = json.loads(result_path.read_text())
    result['bootstage'] = stages
    return result



STAGES = ('magenta visible', 'handover', 'ipu running', 'kernel jump')


def bootstage(machine, directory):
    """B's /bootstage records as Linux sees them. The emulator has no panel, so
    the magenta record stays empty; the three handoff records must be ordered."""
    # hexdump, not od: the recovery root's BusyBox has no od applet.
    hexbytes = "hexdump -v -e '1/1 \"%02x \"'"
    rc, text = machine.ssh(f'cd /proc/device-tree/bootstage && {hexbytes} snvs-lpcr && echo && '
                           f'for n in 0 1 2 3; do echo; cat stage@$n/name; echo; '
                           f'{hexbytes} stage@$n/mark stage@$n/snvs-lp-srtc; echo; done')
    (directory / 'bootstage.log').write_text(text)
    require(rc == 0, 'B /bootstage records missing in Linux')
    blocks = text.split('\n\n')
    lpcr = int(''.join(blocks[0].split()), 16)
    records = []
    for block, name in zip(blocks[1:], STAGES):
        lines = block.strip().splitlines()
        require(lines[0].rstrip('\0') == name, f'bootstage record differs: {lines[0]!r}')
        raw = ''.join(''.join(lines[1:]).split())
        require(len(raw) == 24, f'bootstage {name} has wrong value sizes')
        records.append(dict(name=name, mark_us=int(raw[:8], 16), snvs_lp_srtc=int(raw[8:16], 16) << 32 | int(raw[16:], 16)))
    require(len(records) == 4, 'bootstage needs four records')
    marks = [r['mark_us'] for r in records[1:]]
    require(all(marks) and marks == sorted(marks), 'B handoff records are missing or out of order')
    return dict(snvs_lpcr=lpcr, records=records)
