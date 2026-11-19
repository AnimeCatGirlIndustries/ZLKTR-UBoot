"""Host validation, including source provenance and the current documentation."""
import json
import re
import subprocess
import sys
from pathlib import Path

from . import source, tree
from .contract import ROOT, require, sha256, verify_build
from .ddr import BOARD, rendered


def docs():
    files = [ROOT / "README.md", ROOT / "AGENTS.md", *sorted((ROOT / "docs").glob("*.md"))]
    for path in files:
        for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", path.read_text()):
            target = match[1].split("#")[0]
            if target and "://" not in target:
                require((path.parent / target).exists(), f"broken link: {path}: {target}")
    print(f"PASS: {len(files)} current documentation files; local links resolve")


def check(build):
    out = ROOT / "build/checks"; out.mkdir(parents=True, exist_ok=True)
    with (out / "host.log").open("w") as log:
        result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(ROOT / "tests"), "-v"],
                                cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    print((out / "host.log").read_text(), end="")
    require(result.returncode == 0, "host tests failed")
    source.check()
    tree.check()
    require((BOARD / "ddr-init.inc").read_text() == rendered(), "DDR table differs from vendor")
    info = verify_build(ROOT, build); info.pop("manifest")
    (out / "image-contract.json").write_text(json.dumps(info, indent=2) + "\n")
    (out / "device-tree.json").write_text(json.dumps(tree.check_compiled(build), indent=2) + "\n")
    subprocess.run(["shasum", "-a", "256", "--check", "--quiet", "reference/vendor-files.sha256"], cwd=ROOT, check=True)
    docs()
    report = dict(status="passed", build_manifest_sha256=sha256(build / "manifest.json"),
                  host_log_sha256=sha256(out / "host.log"),
                  device_tree_report_sha256=sha256(out / "device-tree.json"),
                  sources_sha256={str(p.relative_to(ROOT)): sha256(p) for p in
                                  sorted((ROOT / "xzboot").glob("*.py")) + sorted((ROOT / "tests").glob("*")) if p.is_file()})
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"PASS: ROM image, {info['image']['nand_pages']} NAND pages, vendor provenance")
