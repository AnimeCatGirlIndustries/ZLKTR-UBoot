"""Linux MTD install, named warm selection, unattended B/TFTP and stock cold return."""
import filecmp
import errno
import json
import os
import re
import shutil
import struct
import tempfile
import time
import traceback
from pathlib import Path
import zlib

from .contract import PAGE
from .nand import BOOT_SIZE, RAW_PAGE, physical

from .contract import ROOT, require, sha256
from .emulator import (B_BOOT_FILE, DHCP_BOOT_FILE, Guard, RunDir, answered, free_port, guarded, guest, machine_wait, recorded, runner, tftp_put,
                       prerequisite as needed)
from .fit import XS, ensure
from .nand import put_payload



# The loader's source word is zlktr.source= (the contract's source_word). The loader copies in
# the unit's older captures, which some cases start from, were built before that name and report
# the same thing under another prefix; a word of that shape from them is that loader's report.
SOURCE_WORD = re.compile(r"(?:^|\s)[a-z]+\.source=(\S+)")


def names_source(words, source):
    """Whether a kernel line (text or its words) names `source` in a loader's source word."""
    text = words if isinstance(words, str) else " ".join(words)
    return source in SOURCE_WORD.findall(text)

def runner_env(out):
    """The environment of a services runner: its records go to a store of the case's own, beside
    its output (`xs-store`), made here, never to the machine's store, which holds the unit's."""
    store = Path(out).parent / 'xs-store'
    store.mkdir(parents=True, exist_ok=True)
    return dict(os.environ, XS_STORE=str(store))


def delivery_argv(port, operation, path, out, mode='secondary', writer=None):
    """The services project's loader runner, as a command: `writer` names the block writer for a release."""
    runner = XS.parents[2] / 'tests/emulator/bootloader.py'
    return ([str(XS.parent / 'python'), '-u', str(runner), '--port', str(port), '--out', str(out), '--mode', mode]
            + (['--writer', str(writer)] if writer else []) + [operation, str(path)])


def run_through(argv, out, seconds, what, stop, check):
    """A services runner run to its end, or ended with its connection when `stop` says so:
    what it wrote to `out`, or its status alone without `check`. What it said is in the log
    beside `out`, however it ended."""
    log = out.with_suffix('.log')
    with runner(argv, log, cwd=XS.parents[2], env=runner_env(out)) as run:
        guarded(run.process, seconds, what, stop=stop)
    if not check:
        return dict(returncode=run.process.returncode)
    require(run.process.returncode == 0, f'{what} failed: see {log}')
    return json.loads(out.read_text())


def delivery(port, operation, path, out, mode='secondary', timeout=240, check=True, cut_console=None, writer=None):
    """The services project's loader runner, run to its end. `timeout`: seconds of the machine's clock."""
    argv = delivery_argv(port, operation, path, out, mode, writer)
    start = len(cut_console.data) if cut_console else 0

    def cut():
        # A model power cut has already killed Linux. Stop the host client once
        # a loader is up again: stock A's prompt, or (loader A headerless) modern
        # copy 2 stopped as primary. Waiting for a dead TCP flow adds no proof.
        seen = cut_console.data[start:] if cut_console else b''
        return b'U-Boot(NAND) > ' in seen or b'XZ_PRIMARY_STOPPED' in seen

    return run_through(argv, out, timeout, f'loader {operation}', cut, check)


def ssh_banner(port, seconds=5):
    """What the forwarded SSH port sends unprompted: dropbear's identification line, or nothing."""
    import socket
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=seconds) as probe:
            probe.settimeout(seconds)
            return probe.recv(256).decode(errors='replace').strip() or '(connection closed, no banner)'
    except OSError as exc:
        return f'({type(exc).__name__}: {exc})'


def wait_ssh(framework, run, port, seconds):
    machine = framework['monitor'].Machine(str(run), port)
    guard = Guard(seconds)
    while not guard.passed():
        if machine.ssh('true')[0] == 0:
            return machine
        time.sleep(1)
    # The machine's net.pcap (kept beside console.log) holds both directions of every session.
    raise TimeoutError(f'recovery SSH unavailable; banner probe: {ssh_banner(port)}')




def to_recovery(framework, args, console, run, port, tftp, recovery, start=0):
    """Reach the recovery FIT through a modern loader's own policy (DHCP/TFTP of xdj/boot.itb):
    from stock A's prompt, select copy 2 through SRC_GPR10 and reset; from a modern loader that
    stopped at its console, reset; a modern primary already booting fetches it itself."""
    from .emulator import PROMPT
    from .rehearse import SECONDARY_BIT, STOCK_PROMPT, secondary_register
    tftp_put(tftp, B_BOOT_FILE, recovery[0])
    text = console.until((STOCK_PROMPT, b'XZ_PRIMARY_STOPPED', b'Not backgrounding'), args.seconds, start)
    if b'Not backgrounding' not in text:
        if STOCK_PROMPT in text:
            console.prompt = STOCK_PROMPT
            selector = secondary_register(console)
            console.command(f'mw.l 20d8044 {selector | SECONDARY_BIT:x} 1')
        else:
            console.until(PROMPT, 15, start)
        start = len(console.data)
        console.send('reset')
        console.until(b'Not backgrounding', args.seconds, start)
    machine = wait_ssh(framework, run, port, args.seconds)
    rc, command_line = answered(machine, 'cat /proc/cmdline')
    words = command_line.split()
    require(rc == 0 and 'zlktr.image=' + recovery[1]['image_id'] in words and names_source(words, 'tftp'),
            'the modern loader booted another recovery')
    return machine


def unit_fixture(framework, args, info, nand):
    """Today's unit before a B update: modern U-Boot (this build) in copy 1, the previous loader B
    (6466dfd8, from the unit's 2026-11-22 boot capture) in copy 2, a synthetic environment and
    erased kernel slots. Modern A reaches recovery itself, also after a fault in copy 2."""

    from . import bootcopy
    with tempfile.TemporaryDirectory(dir=ROOT / '.tmp') as tmp:
        package = Path(tmp) / 'copy1'
        bootcopy.install(framework, args.build, 1, args.run.captures['unit_boot'], package, 'emulator')
        boot = physical((package / 'boot-after.raw').read_bytes())
    require(len(boot) == BOOT_SIZE // PAGE * RAW_PAGE, 'unit boot capture length differs')
    with nand.open('wb') as stream:
        stream.write(boot)
        blank = b'\xff' * (0x100000 // PAGE * RAW_PAGE)
        for _ in range(253):
            stream.write(blank)
    values = b'bootdelay=-1\0bootcmd=echo STOCK_PRIMARY\0baudrate=115200\0ethaddr=02:00:00:00:00:01\0serial_num=EMULATOR0001\0\0'
    env = values.ljust(0x20000 - 4, b'\0')
    put_payload(framework['nandpack'], nand, 0x400000, 0x100000, struct.pack('<I', zlib.crc32(env)) + env)


def run_case(framework, args, info, recovery, out, case, fault=None):
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand, before, installed = (run.path / name for name in ('nand.img', 'before.img', 'installed.img'))
    result = dict(case=case, status='failed', checks=[],
                  kernel_delivery='modern A primary -> automatic FIT TFTP -> Linux MTD -> secondary ROM -> new B -> automatic FIT TFTP')
    try:
        unit_fixture(framework, args, info, nand)
        shutil.copyfile(nand, before)
        port = free_port()
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        with guest(framework, args, nand, directory / 'boot-1', tftp, port) as (console, qmp, void):
            to_recovery(framework, args, console, void.parent, port, tftp, recovery)
            # After a cut, modern A must find no FIT and stop, not boot recovery again unseen.
            (tftp / B_BOOT_FILE).unlink()
            snapshot = directory / 'snapshot'
            delivery(port, 'capture', snapshot, directory / 'capture.json')
            update = directory / 'update'
            from . import bootcopy
            manifest = bootcopy.install(framework, args.build, 2, snapshot, update, 'emulator')
            result['update_steps'] = manifest['steps']
            result['update_manifest_sha256'] = sha256(update / 'manifest.json')
            # Allow only the declared erase blocks; all other NAND still traps
            # program/erase. The fixture is never rewritten after Linux starts.
            allowed_guard = guard_rows(manifest['steps'], 0)
            guard = allowed_guard
            if fault:
                guard += ';' + fault['rule']
            qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard)
            result['installation'] = delivery(port, 'install', update, directory / 'install.json', check=not fault,
                                              cut_console=console if fault and fault['kind'] == 'cut' else None)
            if fault:
                require(result['installation']['returncode'] != 0, 'injected fault was ignored')
                qmp.cmd('stop')
                fired = qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-' + fault['kind'])
                require(fired == 1, 'fault did not fire exactly once; unexpected retry/protected write')
                if fault['kind'] == 'cut':
                    require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'protected write during interrupted install')
                # Earlier steps may be complete, only the faulted block may be
                # partial, and no later block or unrelated byte may change.

                expected = bytearray(before.read_bytes())
                replacement = physical((update / 'boot-after.raw').read_bytes())
                index = next(i for i, step in enumerate(manifest['steps']) if step['offset'] == fault['offset'])
                for step in manifest['steps'][:index]:
                    at, length = step['offset'] // PAGE * RAW_PAGE, step['bytes'] // PAGE * RAW_PAGE
                    expected[at:at + length] = replacement[at:at + length]
                actual = nand.read_bytes()
                at, length = fault['offset'] // PAGE * RAW_PAGE, 64 * RAW_PAGE
                expected[at:at + length] = actual[at:at + length]
                require(actual == expected, 'failed writer touched another block or skipped ahead')
                shutil.copyfile(nand, installed)
                result.update(fault=fault, fault_fired=fired, stopped_at_failed_block=True, interrupted_nand_sha256=sha256(nand))
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value='clear;fail program 0-131071 times=always;fail erase 0-131071 times=always')
            else:
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'installer attempted a protected write')
                expected = bytearray(before.read_bytes())

                expected[:BOOT_SIZE // PAGE * RAW_PAGE] = physical((update / 'boot-after.raw').read_bytes())
                require(nand.read_bytes() == expected, 'installer changed other raw NAND bytes')
                shutil.copyfile(nand, installed)
                result['installed_nand_sha256'] = sha256(nand)
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value='clear;fail program 0-131071 times=always;fail erase 0-131071 times=always')
                qmp.cmd('cont')
                tftp_put(tftp, B_BOOT_FILE, recovery[0])
                start = len(console.data)
                result['restart_secondary'] = delivery(port, 'restart', update, directory / 'restart-secondary.json')
                console.until(b'Not backgrounding', args.seconds, start)
                boot = console.data[start:].decode(errors='replace')
                require('U-Boot 2026.10-xdj-xz' in boot and 'DHCP client bound' in boot and boot.count('sha256+ OK') == 3, 'unattended B/DHCP/FIT path failed')
                require(f"Filename '{B_BOOT_FILE}'" in boot, 'B did not request its own boot file')
                machine = wait_ssh(framework, void.parent, port, args.seconds)
                rc, line = answered(machine, 'cat /proc/cmdline')
                require(rc == 0 and names_source(line.split(), 'tftp'), 'automatic delivery source absent')
                start = len(console.data)
                result['restart_primary'] = delivery(port, 'restart', update, directory / 'restart-primary.json', mode='normal')
                console.until(b'Not backgrounding', args.seconds, start)
                boot = console.data[start:].decode(errors='replace')
                require(boot.count('U-Boot 2026.10-xdj-xz') == 1 and 'failure stops at the console' in boot and boot.count('sha256+ OK') == 3,
                        'the primary restart did not enter modern A and boot the TFTP FIT')
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'boot path attempted NAND write')
                filecmp.clear_cache()
                require(filecmp.cmp(nand, installed, shallow=False), 'installed NAND changed through warm boot cycle')
        resume = fault and fault.get('resume', False)
        # Cold start with no FIT served: modern A (copy 1, never written here) tries TFTP and
        # both (erased) slots, then stops at its console. Under a fault copy 2 may be partial.
        (tftp / B_BOOT_FILE).unlink(missing_ok=True)
        with guest(framework, args, nand, directory / 'boot-2', tftp, port if resume else None) as (console, qmp, void):
            require(any_loader(console, void, args.seconds + 90) == 'modern', 'cold start did not stop in modern A')
            qmp.cmd('stop')
            require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'cold boot attempted NAND write')
            filecmp.clear_cache()
            require(filecmp.cmp(nand, installed, shallow=False), 'cold boot changed interrupted NAND')
            if resume:
                qmp.cmd('cont')
                to_recovery(framework, args, console, void.parent, port, tftp, recovery)
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=allowed_guard)
                result['resume'] = delivery(port, 'install', update, directory / 'resume.json')
                qmp.cmd('stop')
                expected = bytearray(before.read_bytes())
                expected[:BOOT_SIZE // PAGE * RAW_PAGE] = physical((update / 'boot-after.raw').read_bytes())
                require(nand.read_bytes() == expected, 'resumed installer differs from complete expected NAND')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'resumed installer attempted protected write')
                shutil.copyfile(nand, installed)
        if resume:
            (tftp / B_BOOT_FILE).unlink(missing_ok=True)
            with guest(framework, args, nand, directory / 'boot-3', tftp) as (console, qmp, void):
                require(any_loader(console, void, args.seconds + 90) == 'modern', 'cold resumed start did not stop in modern A')
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'cold resumed boot attempted NAND write')
        filecmp.clear_cache()
        require(filecmp.cmp(nand, installed, shallow=False), 'fresh cold start changed installed NAND')
        result.update(status='passed', raw_byte_compare=True, cold_start_modern_primary=True,
                      nand_after_sha256=sha256(nand), protected_regions_unchanged=True)
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result



def representative(tests, firmware_from=0):
    """One power cut the writer resumes from and one refused write: the writer's own stop and
    resume, end to end. Which flash states a cut can leave is states.py's job (every state, on
    the host), and the writer's full fault matrix is the services project's own test."""
    cut = next(t for t in tests if t['kind'] == 'cut' and t['operation'] == 'program' and t.get('resume') and t['offset'] >= firmware_from)
    fail = next(t for t in tests if t['kind'] == 'fail' and t['operation'] == 'erase')
    return [cut, fail]

def fault_campaign(framework, args, info, recovery, out):
    """The writer under one power cut (resumed) and one refused write, on loader copy 2."""
    prerequisite = out / 'loader-install/result.json'
    if prerequisite.is_file():
        normal = json.loads(prerequisite.read_text())
    else:
        normal = needed(args, out, 'loader-install', lambda: run_case(framework, args, info, recovery, out, 'loader-install'))
    require(normal['status'] == 'passed', 'normal installation must pass before fault campaign')
    plans = normal['update_steps']
    tests = []
    for step in plans:
        offset, row = step['offset'], step['offset'] // PAGE
        for operation in ('erase', 'program'):
            tests.append(dict(kind='cut', operation=operation, offset=offset,
                              resume=operation == 'program' and step in (plans[0], plans[-1]),
                              rule=f'cut {operation} {row} keep={64 * RAW_PAGE // 2 if operation == "erase" else 64}'))
        if step['kind'] != 'fcb':
            last = min(row + 63, 0x200000 // PAGE + info['image']['nand_pages'] - 1)
            tests.append(dict(kind='cut', operation='last-program', offset=offset, rule=f'cut program {last} keep=64'))
    for step in (plans[0], plans[-1]):
        for operation in ('erase', 'program'):
            tests.append(dict(kind='fail', operation=operation, offset=step['offset'], rule=f"fail {operation} {step['offset'] // PAGE} keep=64"))
    tests = representative(tests)
    result = dict(case='loader-faults', status='failed', trials=[])
    for fault in tests:
        name = f"loader-{fault['kind']}-{fault['operation']}-{fault['offset']:06x}"
        trial = trial_once_more(run_case, framework, args, info, recovery, out, name, fault)
        result['trials'].append(trial)
        if trial['status'] != 'passed':
            break
    if len(result['trials']) == len(tests) and all(t['status'] == 'passed' for t in result['trials']):
        result['status'] = 'passed'
    return result


def trial_once_more(case, framework, args, info, recovery, out, name, fault):
    """One fault trial; repeated once in a fresh machine only if recovery's SSH stalled while
    the stock bootstrap was setting up its starting state (before any fault rule could fire
    or any NAND write). That rare recovery-image hang (2026-11-20 and -21) is not the subject
    of the trial; a stall at any later point still fails it. The first result is kept."""
    trial = recorded(out, name, lambda: case(framework, args, info, recovery, out, name, fault))
    stalled = (trial['status'] != 'passed' and 'recovery SSH unavailable' in trial.get('error', '')
               and 'in to_recovery' in trial.get('traceback', '') and not trial.get('fault_fired')
               and 'install' not in trial and 'installation' not in trial)
    if not stalled:
        return trial
    first = out / name
    first.rename(out / f'{name}.bootstrap-stall')
    again = recorded(out, name, lambda: case(framework, args, info, recovery, out, name, fault))
    again['repeated_after_bootstrap_stall'] = str(first.with_name(f'{name}.bootstrap-stall'))
    (out / name / 'result.json').write_text(json.dumps(again, indent=2) + '\n')
    return again


HANG_INIT = '/bin/sh'  # the recovery diagnostic tree's init; nobody types, so it never services WDOG1


def hang_package(args, package, directory):
    """Named fault input: the recovery kernel and root with the kernel project's
    recovery diagnostic tree, whose own line runs an idle console shell as init.
    Nothing services the watchdog."""
    return ensure(args.run.image('recovery-hang'), args.build)[0]


# What each slot case stores in kernel_b and kernel_a ('fit', 'corrupt', 'oversize'),
# and the source Linux must report (None: B must return to stock A).
# Each slot's content; `tftp` serves the FIT too. These cases restart into the second copy from
# the first, so which source boots, and which slots are read on the way, follow from the
# contract's recovery order (B, then A). auto-slot-recovery fills both: B boots, A is not read.
SLOT_LAYOUTS = {
    'auto-slot-b': dict(b='fit'),
    'auto-slot-b-bad-block': dict(b='fit', bad=True),
    'auto-slot-b-corrupt': dict(b='corrupt'),
    'auto-slot-b-oversize': dict(b='oversize'),
    'auto-tftp-first': dict(b='fit', tftp=True),
    'auto-slot-a': dict(a='fit'),
    'auto-slot-a-fallback': dict(b='corrupt', a='fit'),
    'auto-slot-b-fallback': dict(a='corrupt', b='fit'),
    'auto-slot-recovery': dict(a='fit', b='fit'),
}
SLOT_CASES = tuple(SLOT_LAYOUTS)
SLOT_BOOTS = tuple(c for c, layout in SLOT_LAYOUTS.items() if layout.get('tftp') or 'fit' in layout.values())


def slot_order(info, entry):
    """Kernel slots in the order the build's contract gives for an entry: 'plain' (the first copy,
    or the ROM's fallback) or 'recovery' (a restart that named the second copy)."""
    steps = info['contract']['boot'][{'plain': 'order', 'recovery': 'recovery_order'}[entry]]
    return [step['source'].removeprefix('nand-') for step in steps if step['source'].startswith('nand-')]


def expected_source(layout, order):
    if layout.get('tftp'):
        return 'tftp'
    return next((f'nand-{slot}' for slot in order if layout.get(slot) == 'fit'), None)


def slot_payload(package, content):
    """A slot's stored bytes for a named content; the source FIT is unchanged."""
    data = bytearray(package[0].read_bytes())
    if content == 'corrupt':
        part = package[1]['image']['components']['kernel']
        data[part['offset'] + part['bytes'] // 2] ^= 1
    if content == 'oversize':
        struct.pack_into('>I', data, 4, 0xa00000 + PAGE)  # FDT totalsize beyond the 10 MiB slot
    return bytes(data)


def slot_outcome(layout, slot, size):
    """The reader's console line for one slot's content."""
    content = layout.get(slot)
    name = slot.upper()
    if content in ('fit', 'corrupt'):
        return f'Slot {name}: FIT of {size} bytes read from kernel_{slot}'
    if content == 'oversize':
        return f'Slot {name}: no bootable FIT (-{errno.EFBIG})'
    return f'Slot {name}: no bootable FIT (-{errno.ENOENT})'


def any_network(framework, args, info, package, out, case):
    """The network boot depends on neither a factory record nor one jack. Both copies hold this
    build and the boot server offers recovery.

      auto-no-identity   The environment partition is erased: no factory address. The loader
                         says so, takes a random address (the machine's fuses hold none) and
                         still fetches and starts recovery.
      auto-other-jack    The cable is in the switch's port 5, not port 0: the loader finds the
                         link there and fetches recovery.
    """
    from .published import ENV
    from .release import chip
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / 'nand.img'
    result = dict(case=case, status='failed')
    try:
        chip(framework, args, info, package[0], nand)
        if case == 'auto-no-identity':
            with nand.open('r+b') as stream:
                stream.seek(ENV['offset'] // PAGE * RAW_PAGE)
                stream.write(b'\xff' * (ENV['size'] // PAGE * RAW_PAGE))
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        tftp_put(tftp, B_BOOT_FILE, package[0])
        other = case == 'auto-other-jack'
        with guest(framework, args, nand, directory / 'boot-1', tftp, link=not other) as (console, qmp, void):
            qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=LOCKED)
            if other:
                qmp.cmd('qom-set', path='/machine/rtl8309', property='link-5', value=True)
            console.until(b'Not backgrounding', args.seconds + 60)
            text = console.data.decode(errors='replace')
            if other:
                require('LAN hub: port 5 link up' in text and 'XZ_NETWORK_SKIPPED' not in text, 'the loader did not take the link on port 5')
                require('Boot: factory address read' in text, 'the chip\'s factory address was not read')
            else:
                require("Boot: no factory address, the processor's or a random one" in text, 'the loader did not say it has no factory address')
                # The machine's fuses hold no address, so the driver draws one and says so.
                require('using random MAC address' in text, 'the loader did not say it took a random address')
            require(names_source(text, 'tftp') and text.count('sha256+ OK') == 3 and 'XZ_NETWORK_BOOT_FAILED' not in text,
                    'the loader did not fetch and start recovery from the boot server')
            require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'the boot attempted a NAND write')
        result['status'] = 'passed'
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result


def network_failure(framework, args, info, package, out, case):
    """Unattended B: TFTP first, then kernel slot B; any failure returns to A."""
    from .nand import SLOTS, make_fixture
    from .rehearse import SECONDARY_BIT, readback, secondary_register, stock_prompt
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand, baseline = run.path / 'nand.img', run.path / 'baseline.img'
    result = dict(case=case, status='failed')
    try:
        make_fixture(framework, nand, args.boot_raw, args.build, info, package, 'secondary-cycle')
        layout = SLOT_LAYOUTS.get(case, {})
        for slot in ('a', 'b'):
            if slot in layout:
                # One bad block at the slot's first block makes the reader find the header in the next.
                bad = [SLOTS[slot][0]] if layout.get('bad') else []
                result[f'slot_{slot}_plan'] = put_payload(framework['nandpack'], nand, *SLOTS[slot], slot_payload(package, layout[slot]), bad)
                result[f'slot_{slot}_bad_blocks'] = bad
        shutil.copyfile(nand, baseline)
        tftp = None
        if case != 'auto-dhcp-missing':
            tftp = run.path / 'tftp'
            (tftp / 'xdj').mkdir(parents=True)
            if case == 'auto-tftp-missing':
                # A bootable FIT only under A's DHCP name: B must not fall back to it.
                tftp_put(tftp, DHCP_BOOT_FILE, package[0])
            if case == 'auto-fit-corrupt':
                payload = bytearray(package[0].read_bytes())
                part = package[1]['image']['components']['kernel']
                payload[part['offset'] + part['bytes'] // 2] ^= 1
                tftp_put(tftp, B_BOOT_FILE, bytes(payload))
            if case == 'auto-linux-hang':
                tftp_put(tftp, B_BOOT_FILE, hang_package(args, package, run.path))
            if case in ('auto-tftp-first', 'auto-server-missing'):
                tftp_put(tftp, B_BOOT_FILE, package[0])
        # No boot server on the network: the lease is given and the network's own file server
        # holds a bootable FIT under B's name, which a loader reading the lease's server field
        # would fetch. B takes its server only from a boot server's answer, and there is none.
        served = case != 'auto-server-missing'
        with guest(framework, args, nand, directory / 'boot-1', tftp, boot_host=served) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            initial = secondary_register(console)
            console.command(f'mw.l 20d8044 {initial | SECONDARY_BIT:x} 1')
            start = len(console.data)
            resets_before = qmp.cmd('qom-get', path='/machine', property='resets')
            console.send('reset')
            if case in SLOT_BOOTS:
                console.until(b'Not backgrounding', args.seconds, start)
            else:
                if case == 'auto-linux-hang':
                    # Read once the line is here, so at or after the watchdog's start: the
                    # period below is never read longer than it was.
                    console.until(b'Watchdog: WDOG1 started', args.seconds, start)
                    watched_from = qmp.cmd('qom-get', path='/machine', property='clock-ns') / 1e9
                stock_prompt(console, args.seconds, start)
            text = console.data[start:].decode(errors='replace')
            size = package[0].stat().st_size
            if case in SLOT_BOOTS:
                order = slot_order(info, 'recovery')
                source = expected_source(layout, order)
                result['slot_order'], result['source'] = order, source
                require('Starting kernel' in text and text.count('sha256+ OK') == 3, 'B did not verify and start the FIT')
                require(names_source(text, source), f'Linux command line does not name source {source}')
                tried = [] if source == 'tftp' else order[:order.index(source.removeprefix('nand-')) + 1]
                require(('XZ_NETWORK_BOOT_FAILED' in text) == bool(tried), 'the network step outcome differs')
                for slot in tried:
                    require(slot_outcome(layout, slot, size) in text, f'slot {slot.upper()} was not read as expected before the boot')
                for slot in order[len(tried):]:
                    require(f'Slot {slot.upper()}:' not in text, f'slot {slot.upper()} was read after {source} booted')
                if any(layout.get(slot) == 'corrupt' for slot in tried):
                    require('Bad Data Hash' in text, 'a corrupt slot FIT was not rejected by its hash')
                require('U-Boot 2009.08' not in text, 'stock A ran after the slot boot')
            elif case == 'auto-linux-hang':
                require('Watchdog: WDOG1 started' in text and 'Starting kernel' in text,
                        'B did not start WDOG1 and enter Linux')
                require(f'rdinit={HANG_INIT}' in text and 'XZ_NETWORK_BOOT_FAILED' not in text,
                        'the hung kernel did not run the fault init')
                require(text.count('U-Boot 2026.10-xdj-xz') == 1 and text.rfind('U-Boot 2009.08') > text.find(f'rdinit={HANG_INIT}'),
                        'hung Linux did not return through WDOG1 to stock A')
                # From the loader's start of the 60 s watchdog, which nothing kicks, to the reset
                # it makes, both on the machine's clock.
                fired = qmp.cmd('qom-get', path='/machine', property='reset-ns') / 1e9
                result['watchdog_seconds'] = round(fired - watched_from, 1)
                require(result['watchdog_seconds'] >= 55, f"the machine was reset {result['watchdog_seconds']} s after the watchdog's start, before its period")
            else:
                require('U-Boot 2026.10-xdj-xz' in text and 'XZ_NETWORK_BOOT_FAILED' in text,
                        'unattended network failure did not return through stock A')
                require('Starting kernel' not in text, 'failed network payload entered Linux')
                if case == 'auto-server-missing':
                    require('DHCP client bound to address' in text, 'B got no lease from the network')
                    require('TFTP from server' not in text and "`serverip' not set" in text,
                            'B asked a server for its file with no boot server on the network')
                require('XZ_SLOT_BOOT_FAILED' in text and 'XZ_PRIMARY_STOPPED' not in text,
                        'B did not try both slots, then restart the primary')
                for slot in slot_order(info, 'recovery'):
                    expected = slot_outcome(layout, slot, size)
                    require(expected in text, f'slot {slot.upper()} outcome differs: expected "{expected}"')
            # Stock A's reset into B, then B's failure reset or WDOG1's, back into A.
            result['machine_resets'] = qmp.cmd('qom-get', path='/machine', property='resets') - resets_before
            resets = 1 if case in SLOT_BOOTS else 2
            require(result['machine_resets'] == resets, f"expected {resets} machine resets, saw {result['machine_resets']}")
            if case in ('auto-fit-corrupt', 'auto-slot-b-corrupt'):
                require('Bad Data Hash' in text, 'corrupt FIT was not rejected by its hash')
            if case in SLOT_BOOTS:
                # Linux owns the console now: read SRC_GPR10 through the monitor.
                reply = qmp.cmd('human-monitor-command', **{'command-line': 'xp /1wx 0x20d8044'})
                require(not int(reply.split(':')[1].split()[0], 16) & SECONDARY_BIT, 'secondary selection was not consumed')
            else:
                require(not secondary_register(console) & SECONDARY_BIT, 'secondary selection was not consumed')
            result['warm'] = readback(qmp, nand, baseline)
        with guest(framework, args, nand, directory / 'boot-2') as (console, qmp, void):
            stock_prompt(console, args.seconds)
            result['cold'] = readback(qmp, nand, baseline)
        result['status'] = 'passed'
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result


SLOT_RUNNER = 'tests/emulator/slot.py'


def slot_delivery(port, operation, path, out, timeout=600, check=True, cut_console=None):
    """xs's real kernel-slot verbs against QEMU recovery, through its emulator runner."""
    argv = [str(XS.parent / 'python'), '-u', str(XS.parents[2] / SLOT_RUNNER), '--port', str(port), '--out', str(out), operation, str(path)]
    start = len(cut_console.data) if cut_console else 0
    return run_through(argv, out, timeout, f'slot {operation}',
                       lambda: cut_console and b'U-Boot(NAND) > ' in cut_console.data[start:], check)


def guard_rows(actions, start):
    """GPMI rule: program/erase trap everywhere except the actions' pages (absolute rows)."""
    rows = sorted(((start + a['offset']) // PAGE, (start + a['offset'] + a['bytes']) // PAGE - 1) for a in actions)
    excluded, cursor = [], 0
    for first, last in rows:
        if cursor < first:
            excluded.append((cursor, first - 1))
        cursor = last + 1
    excluded.append((cursor, 131071))
    return 'clear;' + ';'.join(f'fail {op} {a}-{b} times=always' for a, b in excluded for op in ('program', 'erase'))


LOCKED = 'clear;fail program 0-131071 times=always;fail erase 0-131071 times=always'


def slot_fixture(framework, args, info, package, nand):
    """Stock A primary, modern B secondary (installed), synthetic env, and both kernel slots
    as the unit's raw captures, so the install replaces real stock cells."""

    from .nand import SLOTS, make_fixture
    make_fixture(framework, nand, args.boot_raw, args.build, info, package, 'secondary-cycle')
    with nand.open('r+b') as stream:
        for slot in ('a', 'b'):
            start, size = SLOTS[slot]
            name = f'stock_kernel_{slot}'
            data = physical(args.run.captures[name].read_bytes())
            require(len(data) == size // PAGE * RAW_PAGE, f'{name} is not a whole slot')
            stream.seek(start // PAGE * RAW_PAGE)
            stream.write(data)


def slot_case(framework, args, info, recovery, out, case, fault=None):

    from .nand import SLOTS
    from .rehearse import stock_prompt
    from . import bootcopy, slot
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand, before, written = (run.path / n for n in ('nand.img', 'before.img', 'written.img'))
    which = 'a' if case == 'kernel-install-a' else 'b'
    start = SLOTS[which][0]
    raw_start, raw_size = start // PAGE * RAW_PAGE, SLOTS[which][1] // PAGE * RAW_PAGE
    result = dict(case=case, status='failed', checks=[])
    try:
        slot_fixture(framework, args, info, recovery, nand)
        shutil.copyfile(nand, before)
        port = free_port()
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        with guest(framework, args, nand, directory / 'boot-1', tftp, port) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            to_recovery(framework, args, console, void.parent, port, tftp, recovery)
            (tftp / B_BOOT_FILE).unlink()  # the slot boot below needs B's TFTP fetch to fail
            snapshot = directory / 'snapshot'
            delivery(port, 'capture', snapshot, directory / 'capture.json')
            loader = directory / 'loader'
            loader_manifest = bootcopy.install(framework, args.build, 2, snapshot, loader, 'emulator')
            require(not loader_manifest['steps'], 'fixture B is not the installed build')
            package = directory / 'install'
            manifest = slot.install(framework, args.build, which, args.package, snapshot, package)
            result['install_actions'] = manifest['actions']
            result['fit_bytes'] = manifest['fit']['bytes']
            guard = guard_rows(manifest['actions'], start)
            qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard + (';' + fault['rule'] if fault else ''))
            result['plan'] = slot_delivery(port, 'plan', package, directory / 'plan.json')
            result['install'] = slot_delivery(port, 'install', package, directory / 'install.json', check=not fault,
                                              cut_console=console if fault and fault['kind'] == 'cut' else None)
            qmp.cmd('stop')
            require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == (1 if fault and fault['kind'] == 'fail' else 0),
                    'protected NAND write attempted')
            after_slot = physical((package / f'kernel_{which}-after.raw').read_bytes())
            expected = bytearray(before.read_bytes())
            if fault:
                require(result['install']['returncode'] != 0, 'injected fault was ignored')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-' + fault['kind']) == 1, 'fault did not fire exactly once')
                index = next(i for i, a in enumerate(manifest['actions']) if a['offset'] == fault['offset'])
                for a in manifest['actions'][:index]:
                    at, n = a['offset'] // PAGE * RAW_PAGE, a['bytes'] // PAGE * RAW_PAGE
                    expected[raw_start + at:raw_start + at + n] = after_slot[at:at + n]
                actual = nand.read_bytes()
                at = raw_start + fault['offset'] // PAGE * RAW_PAGE
                expected[at:at + 64 * RAW_PAGE] = actual[at:at + 64 * RAW_PAGE]
                require(actual == expected, 'failed slot writer touched another block or skipped ahead')
                result.update(fault=fault, stopped_at_failed_block=True)
            else:
                expected[raw_start:raw_start + raw_size] = after_slot
                require(nand.read_bytes() == expected, f'slot install changed bytes outside kernel_{which} or differs from after')
            shutil.copyfile(nand, written)
            qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=LOCKED)
            if not fault:
                qmp.cmd('cont')
                at = len(console.data)
                result['restart_secondary'] = delivery(port, 'restart', loader, directory / 'restart-secondary.json')
                console.until(b'Not backgrounding', args.seconds, at)
                text = console.data[at:].decode(errors='replace')
                size = (args.package / 'boot.itb').stat().st_size
                # The other slot holds the stock uImage: no FIT there.
                expected = [f'Slot {which.upper()}: FIT of {size} bytes read from kernel_{which}']
                if which == 'a':
                    expected.append(f'Slot B: no bootable FIT (-{errno.ENOENT})')
                require('XZ_NETWORK_BOOT_FAILED' in text and all(e in text for e in expected) and
                        text.count('sha256+ OK') == 3, 'B did not boot the installed slot')
                machine = wait_ssh(framework, void.parent, port, args.seconds)
                rc, line = answered(machine, 'cat /proc/cmdline')
                require(rc == 0 and names_source(line.split(), f'nand-{which}'), f'Linux does not report slot {which.upper()} as its source')
                # Restore: the same writer back to the stock capture, bound to a fresh capture.
                snapshot2 = directory / 'snapshot-installed'
                delivery(port, 'capture', snapshot2, directory / 'capture-installed.json')
                restore = directory / 'restore'
                slot.restore(framework, args.build, which, args.run.captures[f'stock_kernel_{which}'], snapshot2, restore, 'emulator')
                r = json.loads((restore / 'manifest.json').read_text())
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard_rows(r['actions'], start))
                result['restore'] = slot_delivery(port, 'restore', restore, directory / 'restore.json')
                result['checks'].append('restore wrote the stock capture back; its corrected cells are recorded, not gated')
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'restore attempted a protected write')
                filecmp.clear_cache()
                require(filecmp.cmp(nand, before, shallow=False), 'restore did not return the complete NAND to the fixture')
                shutil.copyfile(nand, written)
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=LOCKED)
        resume = fault and fault.get('resume')
        with guest(framework, args, nand, directory / 'boot-2', tftp if resume else None, port if resume else None) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            qmp.cmd('stop')
            filecmp.clear_cache()
            require(filecmp.cmp(nand, written, shallow=False), 'cold stock boot changed NAND')
            if resume:
                qmp.cmd('cont')
                to_recovery(framework, args, console, void.parent, port, tftp, recovery)
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard)
                result['resume'] = slot_delivery(port, 'install', package, directory / 'resume.json')
                qmp.cmd('stop')
                expected = bytearray(before.read_bytes())
                expected[raw_start:raw_start + raw_size] = physical((package / f'kernel_{which}-after.raw').read_bytes())
                require(nand.read_bytes() == expected, 'resumed slot install differs from the complete expected NAND')
        result.update(status='passed', nand_after_sha256=sha256(nand))
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result


def slot_faults(framework, args, info, recovery, out):
    prerequisite = out / 'kernel-install/result.json'
    normal = (json.loads(prerequisite.read_text()) if prerequisite.is_file() else
              needed(args, out, 'kernel-install', lambda: slot_case(framework, args, info, recovery, out, 'kernel-install')))
    require(normal['status'] == 'passed', 'normal slot installation must pass before its faults')
    plans, fit_bytes = normal['install_actions'], normal['fit_bytes']
    from .nand import SLOTS
    start = SLOTS['b'][0]
    # Program cuts need programmed pages: the FIT's blocks. Blocks past it are erase-only.
    programmed = [a for a in plans if a['offset'] < fit_bytes]
    last_page = (fit_bytes - 1) // PAGE  # within the slot
    chosen = [programmed[0], programmed[len(programmed) // 2], programmed[-1]]
    tests = []
    for step in chosen:
        row = (start + step['offset']) // PAGE
        for operation in ('erase', 'program'):
            tests.append(dict(kind='cut', operation=operation, offset=step['offset'], resume=operation == 'program' and step is not chosen[1],
                              rule=f'cut {operation} {row} keep={64 * RAW_PAGE // 2 if operation == "erase" else 64}'))
        last = start // PAGE + min(step['offset'] // PAGE + 63, last_page)
        tests.append(dict(kind='cut', operation='last-program', offset=step['offset'], rule=f'cut program {last} keep=64'))
    if plans[-1] is not programmed[-1]:  # an erase-only block that clears the stock remnant
        row = (start + plans[-1]['offset']) // PAGE
        tests.append(dict(kind='cut', operation='erase', offset=plans[-1]['offset'], rule=f'cut erase {row} keep={64 * RAW_PAGE // 2}'))
    for step in (programmed[0], programmed[-1]):
        row = (start + step['offset']) // PAGE
        for operation in ('erase', 'program'):
            tests.append(dict(kind='fail', operation=operation, offset=step['offset'], rule=f'fail {operation} {row} keep=64'))
    tests = representative(tests)
    result = dict(case='kernel-faults', status='failed', trials=[])
    for fault in tests:
        trial = trial_once_more(slot_case, framework, args, info, recovery, out, f"kernel-{fault['kind']}-{fault['operation']}-{fault['offset']:06x}", fault)
        result['trials'].append(trial)
        if trial['status'] != 'passed':
            break
    if len(result['trials']) == len(tests) and all(t['status'] == 'passed' for t in result['trials']):
        result['status'] = 'passed'
    return result


def primary_stop(framework, args, info, package, out, case):
    """Modern U-Boot in both loader copies (a modern loader A): entered as primary at a power-on,
    with no TFTP file and both kernel slots empty, it tries everything once and then stays at
    its console. A restart would only enter the same image again."""
    from .emulator import PROMPT
    from .nand import make_fixture
    from .rehearse import readback
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand, baseline = run.path / 'nand.img', run.path / 'baseline.img'
    result = dict(case=case, status='failed')
    try:
        # 'tftp-cycle' gives the all-modern fixture with both slots erased; add the identity record.
        make_fixture(framework, nand, args.boot_raw, args.build, info, package, 'tftp-cycle')
        values = b'bootdelay=-1\0bootcmd=echo STOCK_PRIMARY\0baudrate=115200\0ethaddr=02:00:00:00:00:01\0\0'
        env = values.ljust(0x20000 - 4, b'\0')
        put_payload(framework['nandpack'], nand, 0x400000, 0x100000, struct.pack('<I', zlib.crc32(env)) + env)
        shutil.copyfile(nand, baseline)
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)  # DHCP answers; xdj/boot.itb is absent
        with guest(framework, args, nand, directory / 'boot-1', tftp) as (console, qmp, void):
            console.prompt = PROMPT
            console.until(b'XZ_PRIMARY_STOPPED', args.seconds)
            console.until(PROMPT, 15)
            text = console.data.decode(errors='replace')
            require('U-Boot 2009.08' not in text and text.count('U-Boot 2026.10-xdj-xz') == 1, 'a loader other than one modern primary ran')
            require('failure stops at the console' in text, 'B did not see a primary entry')
            require('XZ_NETWORK_BOOT_FAILED' in text and 'Slot B: no bootable FIT' in text and 'Slot A: no bootable FIT' in text
                    and 'XZ_SLOT_BOOT_FAILED' in text, 'B did not try TFTP and both slots before stopping')
            at = [text.index(f'Slot {slot.upper()}: no bootable FIT') for slot in slot_order(info, 'plain')]
            require(at == sorted(at), "the slots were not tried in the contract's plain order")
            result['slot_order'] = slot_order(info, 'plain')
            resets = qmp.cmd('qom-get', path='/machine', property='resets')
            reply = console.command('printenv xz_entry')
            require('xz_entry=primary' in reply, 'entry not recorded as primary')
            machine_wait(5)
            require(qmp.cmd('qom-get', path='/machine', property='resets') == resets and
                    console.data.decode(errors='replace').count('U-Boot 2026.10-xdj-xz') == 1, 'the stopped primary restarted')
            result['cold'] = readback(qmp, nand, baseline)
        result['status'] = 'passed'
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result


# Loader A (boot copy 1) through xs's declared-bytes writer: nand-boot packages go
# through the loader runner (tests/emulator/bootloader.py), kernel slots through slot.py.


def any_loader(console, void, seconds, start=0):
    """After a cold start: stock A's prompt, or modern U-Boot entered as primary that has
    tried everything and stopped. The ROM must never be left in its downloader."""
    from .emulator import PROMPT
    from .rehearse import STOCK_PROMPT, downloader_seen
    guard = Guard(seconds)
    while not guard.passed():
        require(not downloader_seen(void), 'ROM entered its USB downloader: no loader copy was startable')
        text = console.data[start:]
        if STOCK_PROMPT in text:
            console.prompt = STOCK_PROMPT
            return 'stock'
        if b'XZ_PRIMARY_STOPPED' in text and PROMPT in text[text.index(b'XZ_PRIMARY_STOPPED'):]:
            console.prompt = PROMPT
            return 'modern'
        time.sleep(.2)
    raise TimeoutError('no loader reached its prompt after the cold start')


def apply_steps(image, steps, sources, count):
    """The raw NAND after the first `count` steps of a boot package, each a whole block taken
    from its source image (physical layout, boot partition only)."""
    state = bytearray(image)
    for step in steps[:count]:
        at = step['offset'] // PAGE * RAW_PAGE
        state[at:at + 64 * RAW_PAGE] = sources[step['source']][at:at + 64 * RAW_PAGE]
    return state


def package_sources(package):
    """A boot package's step sources, physical layout."""

    names = dict(after='boot-after.raw', redirect='boot-redirect.raw')
    return {name: physical((package / file).read_bytes()) for name, file in names.items() if (package / file).is_file()}


def copy_case(framework, args, info, recovery, out, case, fault=None):
    """Modern U-Boot into loader copy 1 over stock A, with modern B in copy 2. A cold start then
    enters modern A as primary and boots the TFTP FIT; a restore puts stock A back and a cold
    start reaches stock A. Under a fault, every cold start must reach some loader; after a cut the
    same install package finishes the write and the restore package made before it puts back every byte."""
    from .rehearse import stock_prompt
    from . import bootcopy
    from .slot import forward_state
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand, before, written = (run.path / n for n in ('nand.img', 'before.img', 'written.img'))
    result = dict(case=case, status='failed', checks=[])
    try:
        slot_fixture(framework, args, info, recovery, nand)
        shutil.copyfile(nand, before)
        port = free_port()
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        with guest(framework, args, nand, directory / 'boot-1', tftp, port) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            to_recovery(framework, args, console, void.parent, port, tftp, recovery)
            (tftp / B_BOOT_FILE).unlink()  # a cold start after a fault must find no FIT and stop
            snapshot = directory / 'snapshot'
            delivery(port, 'capture', snapshot, directory / 'capture.json')
            package = directory / 'install'
            manifest = bootcopy.install(framework, args.build, 1, snapshot, package, 'emulator')
            steps = manifest['steps']
            result['steps'] = steps
            guard = guard_rows(steps, 0)
            if fault and fault.get('resume'):
                # As in the cut-over: made before the write, against the state the install leaves.
                back = directory / 'restore'
                back_steps = bootcopy.restore(framework, args.build, 1, snapshot / 'boot.raw',
                                              forward_state(snapshot, package, 'boot', directory / 'after'), back, 'emulator')['steps']
                # The check before the write: its files are its manifest's, and the flash still holds what it puts back.
                result['restore_plan'] = delivery(port, 'plan', back, directory / 'plan-restore.json', timeout=600)
                require(result['restore_plan']['installed'] and result['restore_plan']['done'] == len(back_steps) > 0, 'the restore package does not put back what the flash holds before the write')
            qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard + (';' + fault['rule'] if fault else ''))
            result['plan'] = delivery(port, 'plan', package, directory / 'plan.json', timeout=600)
            result['install'] = delivery(port, 'install', package, directory / 'install.json', timeout=600, check=not fault,
                                              cut_console=console if fault and fault['kind'] == 'cut' else None)
            qmp.cmd('stop')
            sources = package_sources(package)
            after_physical = sources['after']
            original = before.read_bytes()
            if fault:
                require(result['install']['returncode'] != 0, 'injected fault was ignored')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-' + fault['kind']) == 1, 'fault did not fire exactly once')
                expected = apply_steps(original, steps, sources, fault['step'])
                actual = nand.read_bytes()
                at = steps[fault['step']]['offset'] // PAGE * RAW_PAGE
                expected[at:at + 64 * RAW_PAGE] = actual[at:at + 64 * RAW_PAGE]
                require(actual == bytes(expected), 'failed boot writer touched another block or skipped ahead')
                result.update(fault=fault, stopped_at_failed_step=True)
            else:
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'protected NAND write attempted')
                expected = bytearray(original)
                expected[:BOOT_SIZE // PAGE * RAW_PAGE] = after_physical
                require(nand.read_bytes() == bytes(expected), 'loader A install changed bytes outside the boot partition or differs from after')
            shutil.copyfile(nand, written)
        # Cold start on whatever the writer left: modern A must start, or under a fault some loader.
        if not fault:
            tftp_put(tftp, B_BOOT_FILE, recovery[0])
        with guest(framework, args, nand, directory / 'boot-2', tftp, port) as (console, qmp, void):
            qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=LOCKED)
            if fault:
                result['cold_loader'] = any_loader(console, void, args.seconds + 90)
                qmp.cmd('stop')
                filecmp.clear_cache()
                require(filecmp.cmp(nand, written, shallow=False), 'cold start changed the interrupted NAND')
            else:
                console.until(b'Not backgrounding', args.seconds + 30)
                text = console.data.decode(errors='replace')
                require('U-Boot 2009.08' not in text and text.count('U-Boot 2026.10-xdj-xz') == 1, 'modern A did not start as primary')
                require('failure stops at the console' in text and names_source(text, 'tftp') and text.count('sha256+ OK') == 3,
                        'modern A did not boot the TFTP FIT as primary')
                wait_ssh(framework, void.parent, port, args.seconds)
                snapshot2 = directory / 'snapshot-installed'
                delivery(port, 'capture', snapshot2, directory / 'capture-installed.json')
                restore = directory / 'restore'
                r = bootcopy.restore(framework, args.build, 1, snapshot / 'boot.raw', snapshot2, restore, 'emulator')
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard_rows(r['steps'], 0))
                result['restore'] = delivery(port, 'restore', restore, directory / 'restore.json', timeout=600)
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'restore attempted a protected write')
                filecmp.clear_cache()
                require(filecmp.cmp(nand, before, shallow=False), 'restore did not return the complete NAND to the fixture')
                shutil.copyfile(nand, written)
        if not fault or fault.get('resume'):
            with guest(framework, args, nand, directory / 'boot-3', tftp if fault else None, port if fault else None) as (console, qmp, void):
                if fault:
                    loader = any_loader(console, void, args.seconds + 90)
                    result['resume_loader'] = loader
                    # Resume from recovery through whichever loader came up: stock A selects copy 2;
                    # modern U-Boot (copy 2 through a redirected FCB, or the new copy 1) fetches it.
                    to_recovery(framework, args, console, void.parent, port, tftp, recovery)
                    qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard)
                    result['resume'] = delivery(port, 'install', package, directory / 'resume.json', timeout=600)
                    qmp.cmd('stop')
                    expected = bytearray(before.read_bytes())
                    expected[:BOOT_SIZE // PAGE * RAW_PAGE] = after_physical
                    require(nand.read_bytes() == bytes(expected), 'resumed loader A install differs from the complete expected NAND')
                    require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'resumed install attempted a protected write')
                    result['checks'].append('the same install package finished the cut write')
                    # The way back, from the same recovery with no restart in between.
                    qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=guard_rows(back_steps, 0))
                    qmp.cmd('cont')
                    result['restore'] = delivery(port, 'restore', back, directory / 'restore.json', timeout=600)
                    qmp.cmd('stop')
                    require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'restore attempted a protected write')
                    filecmp.clear_cache()
                    require(filecmp.cmp(nand, before, shallow=False), 'the restore after a cut write did not return the complete NAND to the start')
                    result['checks'].append('the restore package made before the write put back the complete NAND byte for byte')
                else:
                    stock_prompt(console, args.seconds)
                    qmp.cmd('stop')
                    filecmp.clear_cache()
                    require(filecmp.cmp(nand, written, shallow=False), 'cold stock boot changed the restored NAND')
        result.update(status='passed', nand_after_sha256=sha256(nand))
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result


def copy_faults(framework, args, info, recovery, out):
    """The writer under one power cut in copy 1's firmware (finished, then restored) and one refused write."""
    prerequisite = out / 'loader-a-install/result.json'
    normal = (json.loads(prerequisite.read_text()) if prerequisite.is_file() else
              needed(args, out, 'loader-a-install', lambda: copy_case(framework, args, info, recovery, out, 'loader-a-install')))
    require(normal['status'] == 'passed', 'normal loader A installation must pass before its faults')
    steps = normal['steps']
    # xs's writer erases a block once per step, then programs only that step's non-blank pages,
    # in page order. FCB blocks are written twice (redirect, then final): each erase and program
    # of a block is counted, so a cut aimed at the second write skips the first's operations.
    sources = package_sources(out / 'loader-a-install/install')

    def programmed(step):
        first, data = step['offset'] // PAGE, sources[step['source']]
        return [p for p in range(first, first + 64) if data[p * RAW_PAGE:(p + 1) * RAW_PAGE] != b'\xff' * RAW_PAGE]

    def earlier(index, page):
        same = [s for s in steps[:index] if s['offset'] == steps[index]['offset']]
        return len(same), sum(1 for s in same if page in programmed(s))

    tests = []
    for index, step in enumerate(steps):
        row = step['offset'] // PAGE
        erases, _ = earlier(index, None)
        tests.append(dict(kind='cut', operation='erase', step=index, offset=step['offset'], resume=False,
                          rule=f'cut erase {row} skip={erases} keep={64 * RAW_PAGE // 2}'))
        pages = programmed(step)
        for operation, chosen in (('program', pages[:1]), ('last-program', pages[-1:] if len(pages) > 1 else [])):
            for page in chosen:
                _, programs = earlier(index, page)
                tests.append(dict(kind='cut', operation=operation, step=index, offset=step['offset'], resume=operation == 'program',
                                  rule=f'cut program {page} skip={programs} keep=64'))
    for index in (0, len(steps) - 1):
        step = steps[index]
        row = step['offset'] // PAGE
        erases, _ = earlier(index, None)
        tests.append(dict(kind='fail', operation='erase', step=index, offset=step['offset'], rule=f'fail erase {row} skip={erases} keep=64'))
        pages = programmed(step)
        if pages:
            _, programs = earlier(index, pages[0])
            tests.append(dict(kind='fail', operation='program', step=index, offset=step['offset'],
                              rule=f'fail program {pages[0]} skip={programs} keep=64'))
    tests = representative(tests, firmware_from=0x100000)
    result = dict(case='loader-a-faults', status='failed', trials=[])
    for fault in tests:
        name = f"loader-a-{fault['kind']}-{fault['operation']}-{fault['step']:02d}-{fault['offset']:06x}"
        trial = trial_once_more(copy_case, framework, args, info, recovery, out, name, fault)
        result['trials'].append(trial)
        if trial['status'] != 'passed':
            break
    if len(result['trials']) == len(tests) and all(t['status'] == 'passed' for t in result['trials']):
        result['status'] = 'passed'
    return result



# Interrupted loader writes: every state on the host (states.py), one boot per kind of state.

def host_snapshot(nand, directory):
    """What `xs bootloader capture` reads from a chip, taken from the chip file itself."""
    from .nand import driver_view
    from .published import ENV
    from .slot import digest
    raw = nand.read_bytes()
    boot = driver_view(raw[:BOOT_SIZE // PAGE * RAW_PAGE])
    at = ENV['offset'] // PAGE * RAW_PAGE
    env = driver_view(raw[at:at + ENV['size'] // PAGE * RAW_PAGE])
    directory.mkdir(parents=True)
    (directory / 'boot.raw').write_bytes(boot)
    (directory / 'env.raw').write_bytes(env)
    (directory / 'capture.json').write_text(json.dumps(dict(
        layout='mainline GPMI raw data then OOB per page', repeated_reads_equal=True,
        boot_sha256=digest(boot), env_sha256=digest(env)), indent=2) + '\n')
    return directory


STATE_CASES = {'loader-states': 2, 'loader-a-states': 1}


def copy_states(framework, args, info, package, out, case):
    """Every state a cut can leave while writing one loader copy starts a complete loader.
    loader-a-states: this build into copy 1 over stock A (modern B in copy 2). loader-states:
    this build into copy 2 over the previous loader B (this build in copy 1)."""
    from . import bootcopy, states
    from .bootcopy import fcb_counts
    from .nand import COPY_PAGES
    copy = STATE_CASES[case]
    directory = out / case
    directory.mkdir()
    run = RunDir()
    nand = run.path / 'nand.img'
    result = dict(case=case, status='failed', copy=copy)
    try:
        if copy == 1:
            slot_fixture(framework, args, info, package, nand)
            names = {1: 'stock', 2: 'modern'}
        else:
            unit_fixture(framework, args, info, nand)
            names = {1: 'modern', 2: 'modern'}
        size = BOOT_SIZE // PAGE * RAW_PAGE
        before = nand.read_bytes()[:size]
        snapshot = host_snapshot(nand, directory / 'snapshot')
        manifest = bootcopy.install(framework, args.build, copy, snapshot, directory / 'install', 'emulator')
        steps, sources = manifest['steps'], package_sources(directory / 'install')
        require(steps, 'the fixture already holds this build: nothing to write')
        # The loaders a state may start: each copy as it was, and the copy as written.
        model = states.Model(framework['nandpack'], {})
        known = {}
        for image, which in ((before, 'before'), (sources['after'], 'after')):
            for number, pages in zip((1, 2), fcb_counts(image)):
                header, body = model.firmware(image, COPY_PAGES[number - 1], pages)
                require(header and body, f'copy {number} {which} the write is not a readable loader')
                known[body] = names[number] if which == 'before' or number != copy else 'modern'
        classes, failures, total = states.check(framework['nandpack'], before, steps, sources, known)
        result.update(steps=len(steps), states=total,
                      classes=[{k: v for k, v in c.items() if k != 'image'} for c in classes], failures=failures[:20])
        if failures:
            raise ValueError(f"{len(failures)} of {total} interrupted states start no loader: first {failures[0]['state']} ({failures[0]['kind']})")
        # The model against the captured ROM: boot one state of each kind, NAND locked.
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)  # DHCP answers; no file, so a modern loader stops at its console
        original = nand.read_bytes()
        for number, entry in enumerate(classes):
            nand.write_bytes(entry['image'] + original[size:])
            with guest(framework, args, nand, directory / f'boot-{number + 1}', tftp) as (console, qmp, void):
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=LOCKED)
                reached = any_loader(console, void, args.seconds + 90)
            require(reached == entry['starts'], f"state {entry['example']} ({entry['kind']}): the ROM started {reached}, the model says {entry['starts']}")
            result['classes'][number]['booted'] = reached
        result['status'] = 'passed'
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else
              f": {result.get('states')} states, {len(result.get('classes', []))} kinds booted"), flush=True)
    return result
