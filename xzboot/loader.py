"""Produce ROM-validated, BCH-encoded firmware for the canonical loader package."""
import json
from pathlib import Path

from xzii_services.image import bootloader, package

from .contract import ROOT, PAGE, require, sha256, verify_build
from .nand import RAW_PAGE, firmware_payload


def prepare(framework, build, snapshot, out, target, xzii):
    info = verify_build(ROOT, build)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    inputs = out / 'inputs'
    inputs.mkdir(exist_ok=True)
    firmware = firmware_payload(build, info)
    encoded = inputs / 'firmware.raw'
    encoded.write_bytes(b'\xff' * (len(firmware) // PAGE * RAW_PAGE))
    codec = framework['nandpack']
    codec.pack(str(encoded), 0, firmware)
    readback, counts = codec.unpack(str(encoded), 0, len(firmware))
    require(readback == firmware and counts['uncorrectable-blocks'] == counts['corrected-bits'] == 0, 'firmware BCH round trip failed')
    require(bootloader.firmware_pages(encoded.read_bytes()) == info['image']['nand_pages'], 'loader package ROM extent differs')
    record = json.loads((snapshot / 'capture.json').read_text())
    require(record['layout'] == 'mainline GPMI raw data then OOB per page' and record['repeated_reads_equal'], 'invalid NAND capture')
    for name in ('boot', 'env'):
        require(sha256(snapshot / f'{name}.raw') == record[f'{name}_sha256'], 'snapshot hash differs')
    sources = dict(boot_raw=snapshot / 'boot.raw', env_raw=snapshot / 'env.raw', firmware_raw=encoded)
    app = xzii / '.xzii-app.json'
    if app.is_file():  # a suite's snapshot: tools copied from a build checked current at copy time
        record = json.loads(app.read_text())
        require(all(sha256(xzii / 'build' / name) == digest for name, digest in record['tools'].items()), 'snapshot recovery tools changed')
    else:
        stamps = framework['stamps']
        require(not stamps.unfit(stamps.status(xzii, xzii / 'build'), ['app']), 'recovery tools need a current app build')
    sources.update(writer=xzii / 'build/app/sbin/mtd-block-write', reboot=xzii / 'build/app/sbin/recovery-reboot')
    text = f'schema = 2\nformat = "nand-loader"\ntarget = {json.dumps(target)}\nprovenance = {json.dumps("ROM image admitted against U-Boot build " + sha256(build / "manifest.json"))}\n'
    for name, source in sources.items():
        text += f'\n[inputs.{name}]\npath = {json.dumps(str(source.resolve()))}\nsha256 = "{sha256(source)}"\n'
    spec = inputs / 'spec.toml'
    spec.write_text(text)
    result = package.package(spec, out)
    result['uboot'] = dict(build_manifest_sha256=sha256(build / 'manifest.json'), image=info['image'])
    (out / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    return result
