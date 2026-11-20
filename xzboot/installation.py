"""Linux MTD install, named warm selection, unattended B/TFTP and stock cold return."""
import filecmp
import json
import os
import shutil
import signal
import struct
import subprocess
import time
import traceback
import tomllib
from pathlib import Path
import zlib

from xzii_services.image.nand import BOOT_SIZE, PAGE, RAW_PAGE

from .contract import ROOT, require, sha256
from .emulator import B_BOOT_FILE, DHCP_BOOT_FILE, free_port, guest, tftp_put
from .fit import XS, load_spec, verify_package
from .loader import prepare
from .nand import put_payload


def legacy_bootstrap(package, directory):
    """Test-only stock-A entry into our recovery kernel; modern U-Boot is FIT-only.

    The physical controller is already in recovery through kexec. This envelope
    lets a fresh all-stock emulator reach that starting state without loading a
    Pioneer kernel or bypassing ROM. The shared packager still owns its encoding.
    """
    spec = Path(package[1]['inputs']['spec'])
    bootstrap_spec = directory / 'stock-bootstrap.toml'
    text = spec.read_text().replace('format = "fit"', 'format = "legacy"')
    for record in tomllib.loads(spec.read_text())['inputs'].values():
        text = text.replace(json.dumps(record['path']), json.dumps(str((spec.parent / record['path']).resolve())))
    bootstrap_spec.write_text(text)
    output = directory / 'stock-bootstrap'
    packed = subprocess.run([str(XS), 'package', str(bootstrap_spec), '--out', str(output)], capture_output=True, text=True)
    (directory / 'stock-bootstrap-package.log').write_text(packed.stdout + packed.stderr)
    require(packed.returncode == 0, 'stock test bootstrap packaging failed')
    return output


def delivery(port, operation, path, out, mode='secondary', timeout=240, check=True, cut_console=None):
    runner = XS.parents[2] / 'tests/emulator/bootloader.py'
    argv = [str(XS.parent / 'python'), str(runner), '--port', str(port), '--out', str(out), '--mode', mode, operation, str(path)]
    start = len(cut_console.data) if cut_console else 0
    process = subprocess.Popen(argv, cwd=XS.parents[2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    deadline = time.monotonic() + timeout
    try:
        while process.poll() is None:
            # A model power cut has already killed Linux. Stop the host client
            # after ROM returns to stock; waiting for a dead TCP flow adds no proof.
            if cut_console and b'U-Boot(NAND) > ' in cut_console.data[start:]:
                os.killpg(process.pid, signal.SIGTERM)
                break
            require(time.monotonic() < deadline, 'loader delivery host timeout')
            time.sleep(.1)
        stdout, stderr = process.communicate(timeout=5)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(5)
    out.with_suffix('.log').write_text(stdout + stderr)
    if not check:
        return dict(returncode=process.returncode)
    require(process.returncode == 0, f'loader {operation} failed: see {out.with_suffix(".log")}')
    return json.loads(out.read_text())


def wait_ssh(framework, run, port, seconds):
    machine = framework['monitor'].Machine(str(run), port)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if machine.ssh('true')[0] == 0:
            return machine
        time.sleep(1)
    raise TimeoutError('recovery SSH unavailable')


def bootstrap_recovery(framework, args, console, run, port, legacy):
    """From the stock prompt, use its actual DHCP/legacy bootm implementation."""
    console.command('setenv autoload yes')
    console.command('setenv netretry no')
    transfer = console.command('dhcp 10800000', args.seconds)
    require(f"Bytes transferred = {(legacy / 'boot.img').stat().st_size}" in transfer, 'stock legacy transfer failed')
    manifest = json.loads((legacy / 'manifest.json').read_text())
    console.command('setenv bootargs ' + manifest['bootargs'])
    start = len(console.data)
    console.send('bootm 10800000')
    console.until(b'Not backgrounding', args.seconds, start)
    machine = wait_ssh(framework, run, port, args.seconds)
    rc, command_line = machine.ssh('cat /proc/cmdline')
    require(rc == 0 and 'xzii.image=' + manifest['image_id'] in command_line.split(), 'stock loader booted another recovery')
    return machine


def run_case(framework, args, info, recovery, out, case, fault=None):
    from .rehearse import stock_prompt
    from .utility import verify as verify_utility
    directory = out / case
    directory.mkdir()
    run = framework['rundir'].RunDir(root=ROOT)
    nand, before, installed = (run.path / name for name in ('nand.img', 'before.img', 'installed.img'))
    result = dict(case=case, status='failed', checks=[], kernel_delivery='stock legacy TFTP -> Linux MTD -> secondary ROM -> automatic FIT TFTP')
    try:
        source = args.boot_raw.read_bytes()
        require(len(source) == BOOT_SIZE // PAGE * RAW_PAGE, 'stock boot snapshot length differs')
        with nand.open('wb') as stream:
            stream.write(source)
            blank = b'\xff' * (0x100000 // PAGE * RAW_PAGE)
            for _ in range(253):
                stream.write(blank)
        values = b'bootdelay=-1\0bootcmd=echo STOCK_PRIMARY\0baudrate=115200\0ethaddr=02:00:00:00:00:01\0serial_num=EMULATOR0001\0\0'
        env = values.ljust(0x20000 - 4, b'\0')
        put_payload(framework['nandpack'], nand, 0x400000, 0x100000, struct.pack('<I', zlib.crc32(env)) + env)
        shutil.copyfile(nand, before)
        legacy = legacy_bootstrap(recovery, directory)
        port = free_port()
        tftp = run.path / 'tftp'
        (tftp / 'xdj').mkdir(parents=True)
        tftp_put(tftp, DHCP_BOOT_FILE, legacy / 'boot.img')
        _, utility_inputs = load_spec(ROOT / 'specs/utility-emulator.toml')
        utility = verify_package(ROOT / 'build/packages/utility-emulator', args.build, utility_inputs)
        with guest(framework, args, nand, directory / 'boot-1', tftp, port) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            bootstrap_recovery(framework, args, console, void.parent, port, legacy)
            snapshot = directory / 'snapshot'
            delivery(port, 'capture', snapshot, directory / 'capture.json')
            update = directory / 'update'
            manifest = prepare(framework, args.build, snapshot, update, 'emulator', args.xzii)
            result['update_actions'] = manifest['actions']
            result['update_manifest_sha256'] = sha256(update / 'manifest.json')
            # Allow only the declared erase blocks; all other NAND still traps
            # program/erase. The fixture is never rewritten after Linux starts.
            rows = sorted((step['offset'] // PAGE, (step['offset'] + step['bytes']) // PAGE - 1) for step in manifest['actions'])
            excluded, cursor = [], 0
            for first, last in rows:
                if cursor < first:
                    excluded.append((cursor, first - 1))
                cursor = last + 1
            excluded.append((cursor, 131071))
            allowed_guard = 'clear;' + ';'.join(f'fail {op} {first}-{last} times=always' for first, last in excluded for op in ('program', 'erase'))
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
                from xzii_services.image.nand import physical
                expected = bytearray(before.read_bytes())
                replacement = physical((update / 'boot-after.raw').read_bytes())
                index = next(i for i, step in enumerate(manifest['actions']) if step['offset'] == fault['offset'])
                for step in manifest['actions'][:index]:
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
                from xzii_services.image.nand import physical
                expected[:BOOT_SIZE // PAGE * RAW_PAGE] = physical((update / 'boot-after.raw').read_bytes())
                require(nand.read_bytes() == expected, 'installer changed other raw NAND bytes')
                shutil.copyfile(nand, installed)
                result['installed_nand_sha256'] = sha256(nand)
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value='clear;fail program 0-131071 times=always;fail erase 0-131071 times=always')
                qmp.cmd('cont')
                tftp_put(tftp, B_BOOT_FILE, utility[0])  # A's legacy name stays served
                start = len(console.data)
                result['restart_secondary'] = delivery(port, 'restart', update, directory / 'restart-secondary.json')
                console.until(b'deck: ready', args.seconds, start)
                boot = console.data[start:].decode(errors='replace')
                require('U-Boot 2026.10-xdj-xz-dev' in boot and 'DHCP client bound' in boot and boot.count('sha256+ OK') == 3, 'unattended B/DHCP/FIT path failed')
                require(f"Filename '{B_BOOT_FILE}'" in boot, 'B did not request its own boot file')
                result['utility'] = verify_utility(framework, void.parent, directory / 'boot-1', port, utility, args.seconds, console, qmp)
                machine = wait_ssh(framework, void.parent, port, args.seconds)
                rc, line = machine.ssh('cat /proc/cmdline')
                require(rc == 0 and 'xzii.source=tftp' in line.split(), 'automatic delivery source absent')
                result_path = directory / 'return-recovery.json'
                handoff = subprocess.run([str(XS.parent / 'python'), str(XS.parents[2] / 'tests/emulator/load.py'), '--port', str(port), '--out', str(result_path),
                                          '--stop-deck', str(recovery[0])], cwd=XS.parents[2], capture_output=True, text=True, timeout=args.seconds + 120)
                (directory / 'return-recovery.log').write_text(handoff.stdout + handoff.stderr)
                require(handoff.returncode == 0, 'utility return to recovery failed')
                start = len(console.data)
                result['restart_primary'] = delivery(port, 'restart', update, directory / 'restart-primary.json', mode='normal')
                stock_prompt(console, args.seconds, start)
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'boot path attempted NAND write')
                filecmp.clear_cache()
                require(filecmp.cmp(nand, installed, shallow=False), 'installed NAND changed through warm boot cycle')
        resume = fault and fault.get('resume', False)
        with guest(framework, args, nand, directory / 'boot-2', tftp if resume else None, port if resume else None) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            qmp.cmd('stop')
            require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'cold stock boot attempted NAND write')
            filecmp.clear_cache()
            require(filecmp.cmp(nand, installed, shallow=False), 'cold stock boot changed interrupted NAND')
            if resume:
                qmp.cmd('cont')
                bootstrap_recovery(framework, args, console, void.parent, port, legacy)
                qmp.cmd('qom-set', path='/machine/gpmi', property='fault', value=allowed_guard)
                result['resume'] = delivery(port, 'install', update, directory / 'resume.json')
                qmp.cmd('stop')
                expected = bytearray(before.read_bytes())
                expected[:BOOT_SIZE // PAGE * RAW_PAGE] = physical((update / 'boot-after.raw').read_bytes())
                require(nand.read_bytes() == expected, 'resumed installer differs from complete expected NAND')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'resumed installer attempted protected write')
                shutil.copyfile(nand, installed)
        if resume:
            with guest(framework, args, nand, directory / 'boot-3') as (console, qmp, void):
                stock_prompt(console, args.seconds)
                qmp.cmd('stop')
                require(qmp.cmd('qom-get', path='/machine/gpmi', property='fault-fired-fail') == 0, 'cold resumed boot attempted NAND write')
        filecmp.clear_cache()
        require(filecmp.cmp(nand, installed, shallow=False), 'fresh cold start changed installed NAND')
        result.update(status='passed', raw_byte_compare=True, cold_return_to_stock=True,
                      nand_after_sha256=sha256(nand), protected_regions_unchanged=True)
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['traceback'] = traceback.format_exc()
    finally:
        run.close(True)
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(f"{result['status'].upper()}: {case}" + (f": {result['error']}" if 'error' in result else ''), flush=True)
    return result


def fault_campaign(framework, args, info, recovery, out):
    """Every changed block: torn erase/program; program-end and explicit I/O failures."""
    prerequisite = out / 'loader-install/result.json'
    if prerequisite.is_file():
        normal = json.loads(prerequisite.read_text())
    else:
        normal = run_case(framework, args, info, recovery, out, 'loader-install')
    require(normal['status'] == 'passed', 'normal installation must pass before fault campaign')
    plans = normal['update_actions']
    tests = []
    for step in plans:
        offset, row = step['offset'], step['offset'] // PAGE
        for operation in ('erase', 'program'):
            tests.append(dict(kind='cut', operation=operation, offset=offset,
                              resume=operation == 'program' and step in (plans[0], plans[-1]),
                              rule=f'cut {operation} {row} keep={64 * RAW_PAGE // 2 if operation == "erase" else 64}'))
        if not step['metadata']:
            last = min(row + 63, 0x200000 // PAGE + info['image']['nand_pages'] - 1)
            tests.append(dict(kind='cut', operation='last-program', offset=offset, rule=f'cut program {last} keep=64'))
    for step in (plans[0], plans[-1]):
        for operation in ('erase', 'program'):
            tests.append(dict(kind='fail', operation=operation, offset=step['offset'], rule=f"fail {operation} {step['offset'] // PAGE} keep=64"))
    result = dict(case='loader-faults', status='failed', trials=[])
    for fault in tests:
        name = f"loader-{fault['kind']}-{fault['operation']}-{fault['offset']:06x}"
        trial = run_case(framework, args, info, recovery, out, name, fault)
        result['trials'].append(trial)
        if trial['status'] != 'passed':
            break
    if len(result['trials']) == len(tests) and all(t['status'] == 'passed' for t in result['trials']):
        result['status'] = 'passed'
    return result


HANG_INIT = '/bin/sh'  # the packager's diagnostic init; nobody types, so it never services WDOG1


def hang_package(args, package, directory):
    """Named fault input: the suite's own kernel, tree and root, with an idle
    console shell as init. Nothing services the watchdog."""
    import tomllib
    from .fit import package as build_package
    source = Path(package[1]['inputs']['spec'])
    spec = tomllib.loads(source.read_text())
    require('rdinit=/init' in spec['bootargs'].split(), 'fault spec needs rdinit=/init')
    spec['bootargs'] = spec['bootargs'].replace('rdinit=/init', f'rdinit={HANG_INIT}')
    # The packager admits that init only for the diagnostic profile: dev, no
    # recovery flag. Kernel, tree and root bytes are unchanged.
    spec['profile'] = 'diagnostic'
    spec['bootargs'] = ' '.join(w for w in spec['bootargs'].split() if w != 'recovery') + ' dev'
    text = ''.join(f'{key} = {json.dumps(spec[key])}\n' for key in ('schema', 'format', 'profile', 'target', 'kernel_release', 'bootargs'))
    text += f'provenance = {json.dumps("auto-linux-hang fault: " + spec["provenance"])}\n'
    for name, record in spec['inputs'].items():
        path = (source.parent / record['path']).resolve()
        text += f'\n[inputs.{name}]\npath = {json.dumps(str(path))}\nsha256 = "{record["sha256"]}"\n'
    faulty = directory / 'auto-linux-hang.toml'
    faulty.write_text(text)
    result = build_package(faulty, args.build, directory / 'auto-linux-hang')
    return directory / 'auto-linux-hang' / result['image']['file']


def network_failure(framework, args, info, package, out, case):
    """Unattended B returns to A on absent DHCP/file, a corrupt FIT or a hung kernel."""
    from .nand import make_fixture
    from .rehearse import SECONDARY_BIT, readback, secondary_register, stock_prompt
    directory = out / case
    directory.mkdir()
    run = framework['rundir'].RunDir(root=ROOT)
    nand, baseline = run.path / 'nand.img', run.path / 'baseline.img'
    result = dict(case=case, status='failed')
    try:
        make_fixture(framework, nand, args.boot_raw, args.build, info, package, 'secondary-cycle')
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
        with guest(framework, args, nand, directory / 'boot-1', tftp) as (console, qmp, void):
            stock_prompt(console, args.seconds)
            initial = secondary_register(console)
            console.command(f'mw.l 20d8044 {initial | SECONDARY_BIT:x} 1')
            start = len(console.data)
            resets_before = qmp.cmd('qom-get', path='/machine', property='resets')
            reset_at = time.monotonic()
            console.send('reset')
            stock_prompt(console, args.seconds, start)
            text = console.data[start:].decode(errors='replace')
            if case == 'auto-linux-hang':
                require('Watchdog: WDOG1 started' in text and 'Starting kernel' in text,
                        'B did not start WDOG1 and enter Linux')
                require(f'rdinit={HANG_INIT}' in text and 'XZ_NETWORK_BOOT_FAILED' not in text,
                        'the hung kernel did not run the fault init')
                require(text.count('U-Boot 2026.10-xdj-xz-dev') == 1 and text.rfind('U-Boot 2009.08') > text.find(f'rdinit={HANG_INIT}'),
                        'hung Linux did not return through WDOG1 to stock A')
                result['seconds_to_stock_prompt'] = round(time.monotonic() - reset_at, 1)
                require(result['seconds_to_stock_prompt'] >= 55, 'stock A returned before the watchdog period')
            else:
                require('U-Boot 2026.10-xdj-xz-dev' in text and 'XZ_NETWORK_BOOT_FAILED' in text,
                        'unattended network failure did not return through stock A')
                require('Starting kernel' not in text, 'failed network payload entered Linux')
            # Stock A's reset into B, then B's failure reset or WDOG1's, back into A.
            result['machine_resets'] = qmp.cmd('qom-get', path='/machine', property='resets') - resets_before
            require(result['machine_resets'] == 2, f"expected 2 machine resets, saw {result['machine_resets']}")
            if case == 'auto-fit-corrupt':
                require('Bad Data Hash' in text, 'corrupt FIT was not rejected by its hash')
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
