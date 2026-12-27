"""The loader's side of a recovery boot: the image it was given runs, on its command line, with
the loader's /bootstage records. What recovery contains and does is its own project's test."""
import re
import time

from .contract import require
from .emulator import Guard, answered


def verify(framework, run, directory, port, package, seconds, console):
    machine = framework['monitor'].Machine(str(run), port)
    guard = Guard(seconds)
    while not guard.passed():
        rc, _ = machine.ssh('true')
        if rc == 0:
            break
        time.sleep(1)
    else:
        raise TimeoutError('recovery SSH did not become ready')
    rc, state = answered(machine, 'set -e; uname -r; cat /proc/cmdline')
    (directory / 'recovery-state.log').write_text(state)
    require(rc == 0 and state.splitlines()[0] == package[1]['inputs']['kernel_release'], 'the loader booted another kernel')
    require(all(w in state.split() for w in package[1]['bootargs'].split()), "Linux's command line is not the image's")
    stages = bootstage(machine, directory)
    log = console.data.decode(errors='replace')
    require(not re.search(r'Kernel panic|Oops:|BUG:', log), 'recovery kernel fault')
    return dict(bootstage=stages)



STAGES = ('magenta visible', 'handover', 'ipu running', 'kernel jump')


def bootstage(machine, directory):
    """B's /bootstage records as Linux sees them. The emulator has no panel, so
    the magenta record stays empty; the three handoff records must be ordered."""
    # hexdump, not od: the recovery root's BusyBox has no od applet.
    hexbytes = "hexdump -v -e '1/1 \"%02x \"'"
    rc, text = answered(machine, f'cd /proc/device-tree/bootstage && {hexbytes} snvs-lpcr && echo && '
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
