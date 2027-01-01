"""The command surface for building, packaging and testing the boot chain."""
import argparse
import os
import tomllib
import subprocess
from pathlib import Path

from .contract import ROOT
from .runfile import DEFAULT, Run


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
    pub = commands.add_parser("publish", help="copy a committed build to the loader store (write-once): manifest, contract, ROM image, mkimage, dtc")
    c = commands.add_parser("check", help="host tests, source provenance, build contract and documentation")
    slot = commands.add_parser("slot-package", help="declared-bytes package for a kernel slot: install a FIT or restore a capture")
    slot.add_argument("--slot", choices=("a", "b"), required=True)
    slot.add_argument("--snapshot", type=Path, required=True, help="xs bootloader capture directory (kernel_a.raw, kernel_b.raw, capture.json)")
    slot.add_argument("--out", type=Path, required=True)
    what = slot.add_mutually_exclusive_group(required=True)
    what.add_argument("--fit-package", type=Path, help="a FIT package directory (manifest.json, boot.itb)")
    what.add_argument("--restore", type=Path, help="a whole-slot raw capture to put back")
    slot.add_argument("--target", choices=("hardware", "emulator"), help="required with --restore")
    slot.add_argument("--after", type=Path, metavar="FORWARD", help="with --restore: the install package about to be written from the same "
                      "snapshot; the restore is made against the state it will leave, before it is written")
    boot = commands.add_parser("boot-package", help="declared-bytes package for one loader copy: install this build or restore a capture")
    boot.add_argument("--copy", type=int, choices=(1, 2), required=True, help="1: loader A (0x100000), 2: loader B (0x200000)")
    boot.add_argument("--snapshot", type=Path, required=True, help="xs bootloader capture directory (boot.raw, env.raw, capture.json)")
    boot.add_argument("--out", type=Path, required=True)
    boot.add_argument("--target", choices=("hardware", "emulator"), required=True)
    boot.add_argument("--restore", type=Path, help="a whole boot-partition raw capture whose copy to put back; default installs this build")
    boot.add_argument("--after", type=Path, metavar="FORWARD", help="with --restore: the install package about to be written from the same "
                      "snapshot; the restore is made against the state it will leave, before it is written")
    k = commands.add_parser("package", help="create a reproducible FIT from a TOML specification")
    k.add_argument("--out", type=Path, help="output directory; default build/packages/<build id>/<kernel key>/<spec stem>")
    t = commands.add_parser("test", help="package inputs and test from captured ROM through NAND/TFTP")
    from .rehearse import CASES
    t.add_argument("--case", dest="only", choices=CASES, action="append", help="repeat to select cases; default all")
    t.add_argument("--out", type=Path, help="new results directory; default build/test/<timestamp>")
    t.add_argument("--seconds", type=int, default=90, help="per boot deadline, in seconds of the machine's clock (5..300)")
    t.add_argument("--lease-wait", type=int, default=30, help="seconds to wait for the shared emulator (0..600)")
    for sub in (b, c, pub):
        sub.add_argument("--build", type=Path, default=ROOT / "build/xdj-xz", help="U-Boot build directory")
    # Commands that use captures, sibling projects or images take them from a run file.
    for sub in (k, t, boot, slot):
        sub.add_argument("--run", type=Path, default=DEFAULT, help="the run file naming every input (default runs/default.toml)")
        sub.add_argument("--build", type=Path, help="U-Boot build directory; default the run file's")
    for sub in (k, t):
        sub.add_argument("--image", default="diagnostic", help="the run file's image to package or test (default diagnostic)")
        sub.add_argument("--spec", type=Path, help="a spec file instead of a run-file image")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve())
    try:
        if hasattr(args, "run"):
            # Before any module that starts the emulator or services is imported.
            args.run = Run(args.run)
            args.run.environment()
            args.build = args.build or args.run.build
            if hasattr(args, "image"):
                args.spec = args.spec or args.run.image(args.image)
            from . import bootcopy
            bootcopy.RECOVERY.update({target: args.run.image(name) for target, name in
                                      (("emulator", "recovery"), ("hardware", "recovery-hardware")) if name in args.run.images})
        if args.command == "bootstrap":
            from .build import bootstrap
            bootstrap()
        elif args.command == "import-tree":
            from .tree import import_tree
            import_tree(args.source)
        elif args.command == "publish":
            from .published import publish
            print(f"PUBLISHED: {publish(args.build)}")
        elif args.command == "build":
            from .build import build
            build(args)
        elif args.command == "check":
            from .checks import check
            check(args.build)
        elif args.command == "boot-package":
            from . import bootcopy, codec
            codec.build()
            if args.restore:
                snapshot = args.snapshot
                if args.after:
                    from .slot import forward_state
                    snapshot = forward_state(args.snapshot, args.after, "boot", args.out.with_name(args.out.name + ".after-state"))
                result = bootcopy.restore(args.build, args.copy, args.restore, snapshot, args.out, args.target)
            else:
                if args.after:
                    raise ValueError("--after goes with --restore")
                result = bootcopy.install(args.build, args.copy, args.snapshot, args.out, args.target)
            print(f"PACKAGED: {args.out}; {result['operation']} loader copy {args.copy}; {len(result['steps'])} block steps")
        elif args.command == "slot-package":
            from . import codec, slot
            codec.build()
            if args.fit_package:
                if args.after:
                    raise ValueError("--after goes with --restore")
                result = slot.install(args.build, args.slot, args.fit_package, args.snapshot, args.out)
            else:
                if not args.target:
                    raise ValueError("--restore needs --target")
                snapshot = args.snapshot
                if args.after:
                    snapshot = slot.forward_state(args.snapshot, args.after, f"kernel_{args.slot}", args.out.with_name(args.out.name + ".after-state"))
                result = slot.restore(args.build, args.slot, args.restore, snapshot, args.out, args.target)
            print(f"PACKAGED: {args.out}; {result['operation']} {result['partition']['name']}; {len(result['actions'])} erase blocks to write")
        elif args.command == "test" and tomllib.loads(args.spec.read_text()).get("profile") == "release":
            from .release import run
            return run(args)
        else:
            from .fit import package, package_dir
            directory = package_dir(args.build, args.spec)
            package(args.spec, args.build, args.out if args.command == "package" and args.out else directory)
            if args.command == "test":
                from .rehearse import run
                args.package = directory
                return run(args)
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}")
        return 1
