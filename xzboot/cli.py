"""The command surface for building, packaging and testing the boot chain."""
import argparse
import os
import subprocess
from pathlib import Path

from .contract import ROOT


def parser():
    p = argparse.ArgumentParser(prog="xzboot", description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap", help="build pinned GNU make locally if needed")
    d = commands.add_parser("import-tree", help="refresh the complete board description from the kernel project")
    d.add_argument("--source", type=Path, default=ROOT.parent / "xz-linux/arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts")
    b = commands.add_parser("build", help="build the single XDJ-XZ U-Boot profile")
    b.add_argument("--make", help="GNU make >= 4 executable")
    b.add_argument("--cross-compile", default=os.environ.get("CROSS_COMPILE", "arm-none-eabi-"))
    b.add_argument("--hostcc", default=os.environ.get("HOSTCC", "clang"))
    b.add_argument("--jobs", type=int, default=min(os.cpu_count() or 2, 8))
    c = commands.add_parser("check", help="host tests, source provenance, build contract and documentation")
    loader = commands.add_parser("loader-package", help="validate/encode U-Boot and package loader B against a private xs NAND capture")
    loader.add_argument("--snapshot", type=Path, required=True)
    loader.add_argument("--out", type=Path, required=True)
    loader.add_argument("--target", choices=("hardware", "emulator"), required=True)
    loader.add_argument("--xzii", type=Path, default=ROOT.parent / "xzii")
    k = commands.add_parser("package", help="create a reproducible FIT from a TOML specification")
    k.add_argument("--out", type=Path, help="output directory; default build/packages/<spec stem>")
    t = commands.add_parser("test", help="package inputs and test from captured ROM through NAND/TFTP")
    from .rehearse import CASES
    t.add_argument("--case", dest="only", choices=CASES, action="append", help="repeat to select cases; default all")
    t.add_argument("--xzii", type=Path, default=ROOT.parent / "xzii", help="shared emulator framework checkout")
    t.add_argument("--rom", type=Path, help="96 KiB SoC ROM capture; default xzii unit/bench/unit-registers-04/bootrom.bin")
    t.add_argument("--boot-raw", type=Path, help="physical-page boot capture; default xzii unit/bench/nand-raw-01/mtd0.raw")
    t.add_argument("--out", type=Path, help="new results directory; default build/test/<timestamp>")
    t.add_argument("--seconds", type=int, default=90, help="per boot deadline (5..300 seconds)")
    t.add_argument("--lease-wait", type=int, default=30, help="seconds to wait for the shared emulator (0..600)")
    for sub in (b, c, k, t, loader):
        sub.add_argument("--build", type=Path, default=ROOT / "build/xdj-xz", help="U-Boot build directory")
    for sub in (k, t):
        sub.add_argument("--spec", type=Path, default=ROOT / "specs/emulator.toml", help="input/target/bootargs specification")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve())
    try:
        if args.command == "bootstrap":
            from .build import bootstrap
            bootstrap()
        elif args.command == "import-tree":
            from .tree import import_tree
            import_tree(args.source)
        elif args.command == "build":
            from .build import build
            build(args)
        elif args.command == "check":
            from .checks import check
            check(args.build)
        elif args.command == "loader-package":
            from .emulator import load_framework
            from .loader import prepare
            result = prepare(load_framework(args.xzii), args.build, args.snapshot, args.out, args.target, args.xzii)
            print(f"PACKAGED: {args.out}; {result['firmware_pages']} ROM pages; {len(result['actions'])} bounded erase blocks")
        else:
            from .fit import package
            directory = ROOT / "build/packages" / args.spec.stem
            package(args.spec, args.build, args.out if args.command == "package" and args.out else directory)
            if args.command == "test":
                from .rehearse import run
                args.package = directory
                return run(args)
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}")
        return 1
