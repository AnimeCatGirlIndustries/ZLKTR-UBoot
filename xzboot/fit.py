"""Board memory/build admission around the canonical zlktr-services Linux packager."""
import json
import os
import subprocess
import tomllib
from pathlib import Path

from .contract import ROOT, FDT, FIT, INITRD, KERNEL, SCRATCH, check_ranges, require, sha256, verify_build
from .published import FIT_CONFIG

# XZ_SERVICES names another services checkout (a read-only clone of a branch under
# qualification); suites record its source hashes either way.
XS = Path(os.environ.get('XZ_SERVICES') or ROOT.parent / 'zlktr-services').resolve() / '.venv/bin/xs'
UNPACK_START, UNPACK_SIZE = 0x10008000, 0x1ff8000


def xs(*args):
    result = subprocess.run([str(XS), *map(str, args)], capture_output=True, text=True)
    require(result.returncode == 0, result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def load_spec(path, build):
    # The plan checks the kernel against this loader's contract (unpack room, ramdisk policy).
    inputs = xs('package', Path(path).resolve(), '--plan', '--loader', Path(build).resolve())
    return {name: Path(record['path']) for name, record in inputs['artifacts'].items()}, inputs


def load_regions(info, artifacts):
    return [('kernel including BSS', UNPACK_START, UNPACK_SIZE),
            ('kernel', KERNEL, artifacts['kernel'].stat().st_size), ('DTB', FDT, 0x100000),
            *([('initrd', INITRD, artifacts['initrd'].stat().st_size)] if 'initrd' in artifacts else []),
            ('NAND scratch', SCRATCH, 0x40000),
            ('U-Boot', info['entry'], info['binary_bytes'])]


def package(spec, build, out):
    spec, build, out = Path(spec).resolve(), Path(build).resolve(), Path(out).resolve()
    info = verify_build(ROOT, build)
    artifacts, inputs = load_spec(spec, build)
    check_ranges(load_regions(info, artifacts))
    for relative in ('tools/mkimage', 'scripts/dtc/dtc'):
        require(relative in info['manifest']['artifacts'], 'build lacks packaging tools')
    # xs reads this build's contract.json (addresses, configuration) and its mkimage and dtc.
    result = xs('package', spec, '--out', out, '--loader', build, '--epoch', info['manifest']['source_date_epoch'])
    check_ranges(load_regions(info, artifacts) + [('FIT', FIT, result['image']['bytes'])])
    result['uboot'] = dict(build_manifest_sha256=sha256(build / 'manifest.json'),
                          sources_sha256={str(p.relative_to(ROOT)): sha256(p) for p in (Path(__file__), ROOT / 'xzboot/contract.py')})
    (out / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    verify_package(out, build, inputs)
    print(f"PACKAGED: {out / result['image']['file']} ({result['image']['bytes']} bytes; {inputs['target']}; reproducible)", flush=True)
    return result


def package_dir(build, spec):
    """Where a spec's package lives: per loader build and per kernel, so a package made for one
    loader or kernel is never overwritten by, or mistaken for, another's."""
    build_id = json.loads((Path(build) / 'manifest.json').read_text())['build_id']
    kernel = tomllib.loads(Path(spec).read_text())['inputs']['kernel']['path']
    key = Path(kernel).parents[1].name[:12]                 # STORE/KEY/VARIANT/zImage
    return ROOT / 'build/packages' / build_id / key / Path(spec).stem


def ensure(spec, build):
    """(FIT path, manifest) of a spec's package for this build, packaging it if absent or stale."""
    directory = package_dir(build, spec)
    try:
        return verify_package(directory, build, load_spec(spec, build)[1])
    except (ValueError, OSError):
        package(spec, build, directory)
        return verify_package(directory, build, load_spec(spec, build)[1])


def verify_package(directory, build, inputs):
    manifest = json.loads((directory / 'manifest.json').read_text())
    admitted = xs('image', 'inspect', directory)
    require(manifest['inputs'] == inputs, 'package spec/inputs differ; repackage')
    require(manifest['uboot']['build_manifest_sha256'] == sha256(build / 'manifest.json'), 'package build differs; repackage')
    for name, expected in manifest['uboot']['sources_sha256'].items():
        require(sha256(ROOT / name) == expected, f'packaging adapter changed: {name}')
    packager = XS.parents[2] / 'src/zlktr_services/image'
    require({p.name: sha256(p) for p in packager.glob('*.py')} == manifest['packager_sha256'], 'canonical packager changed; repackage')
    require(admitted['bootargs'] == inputs['bootargs'] and admitted['target'] == inputs['target'], 'package boot policy differs')
    require(manifest['image']['load'] == FIT and manifest['image']['configuration'] == FIT_CONFIG, 'unexpected FIT contract')
    loader = json.loads((build / 'manifest.json').read_text())
    require(manifest.get('loader', {}).get('build_id') == loader['build_id'] and
            manifest['loader'].get('contract_sha256') == loader['contract']['sha256'], 'package made for another loader contract; repackage')
    # A release that mounts its root from flash has no initrd (the contract allows it).
    expected = ('kernel', 'dtb', 'initrd') if 'initrd' in inputs['artifacts'] else ('kernel', 'dtb')
    require(sorted(admitted['components']) == sorted(expected), f'FIT components differ: {sorted(admitted["components"])}')
    for name, address in (('kernel', KERNEL), ('dtb', FDT), ('initrd', INITRD)):
        if name in expected:
            require(admitted['components'][name]['load'] == address, f'wrong FIT load address: {name}')
    for name in expected:
        if name != 'dtb':
            require(admitted['components'][name]['sha256'] == inputs['artifacts'][name]['sha256'], f'input {name} differs')
    return directory / manifest['image']['file'], manifest
