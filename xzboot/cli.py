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
    b.add_argument("--slot-order", default="ba", choices=("ba", "ab"),
                   help="kernel slots after the network: ba (B, then A; default) or ab (A first, for a release kernel in A)")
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
    bootfit = commands.add_parser("boot-fit", help="boot a packaged FIT in the emulator by the unit's route and record it",
                                  description="ROM reset, modern U-Boot as primary (the unit's layout), its own DHCP/TFTP of "
                                  "xdj/boot.itb, no typed commands. Writes build/test/fit-<stamp>/result.json with the loader's "
                                  "fetch, the kernel line, DHCP hostnames, WDOG1 resets, the SSH banner and, with the login's own "
                                  "key, reads from inside. Each machine takes the emulator lease itself.")
    bootfit.add_argument("--fit", type=Path, required=True, help="an emulator-target FIT (boot.itb)")
    bootfit.add_argument("--stick", action="store_true", help="plug a copy of the shared exFAT stick in at 1-1.1 after the kernel starts")
    bootfit.add_argument("--watch", type=int, default=90, help="seconds to watch after the kernel starts (default 90)")
    bootfit.add_argument("--lease-wait", type=int, default=600)
    bootfit.add_argument("--stage", action="append", default=[], type=Path, metavar="FILE",
                         help="copy FILE to the guest's /tmp over SSH and check its sha256 there (repeat)")
    bootfit.add_argument("--then", action="append", default=[], metavar="CMD",
                         help="run CMD in the guest over SSH after the standard reads (repeat; needs staged files intact)")
    bootfit.add_argument("--marker", metavar="REGEX", help="a console line to time from WDOG1's start (e.g. the root's first line)")
    bootfit.add_argument("--fec", action="store_true", help="read the FEC's receive registers and ring three times during the watch")
    bootfit.add_argument("--link-after", type=float, metavar="S", help="drop the switch port's link at the kernel's start and raise it S seconds later")
    bootfit.add_argument("--burst", type=int, default=0, metavar="N", help="at the watch's midpoint, N connects to the forwarded SSH port (frames toward the guest)")
    bootfit.add_argument("--burst-on", metavar="REGEX", help="send the --burst when a console line matches, instead of at the watch's midpoint")
    bootfit.add_argument("--fec-entries", type=int, default=16, metavar="N", help="receive-ring descriptors to dump with --fec (default 16)")
    bootfit.add_argument("--break", dest="breakpoint", type=lambda v: int(v, 0), metavar="ADDR",
                         help="stop at ADDR (hardware breakpoint) and record registers, 0x10000100 and IOMUXC")
    image = commands.add_parser("nand-image", help="an erased emulator NAND image with a U-Boot environment in the env partition",
                                description="Writes a whole erased chip in xz-emu's raw page layout (2048 data + 64 spare bytes "
                                "per page) with one environment sector (CRC-32 LE, then name=value strings) at the start of the "
                                "`env` partition, error-corrected with the machine's BCH code. The place is read from the compiled "
                                "board tree, the kernel project's partition table imported whole; if it ever lacks a single `env` "
                                "partition of whole 0x20000-byte sectors, nothing is written. No unit data: values are yours.")
    image.add_argument("--out", type=Path, required=True)
    image.add_argument("--env", action="append", default=[], metavar="NAME=VALUE", help="repeat; e.g. ethaddr=02:00:00:00:00:01")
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
    t.add_argument("--seconds", type=int, default=90, help="per boot deadline (5..300 seconds)")
    t.add_argument("--lease-wait", type=int, default=30, help="seconds to wait for the shared emulator (0..600)")
    for sub in (b, c, image, pub):
        sub.add_argument("--build", type=Path, default=ROOT / "build/xdj-xz", help="U-Boot build directory")
    # Commands that use captures, sibling projects or images take them from a run file.
    for sub in (k, t, boot, bootfit, slot):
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
            args.framework_dir = args.run.tools["framework"]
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
        elif args.command == "boot-fit":
            from .bootfit import boot_fit
            path, result = boot_fit(args.fit, args.run, args.build, stick=args.stick, watch=args.watch, lease_wait=args.lease_wait, breakpoint=args.breakpoint, stage=args.stage, then=args.then, marker=args.marker, fec=args.fec, fec_entries=args.fec_entries, burst=args.burst, link_after=args.link_after, burst_on=args.burst_on)
            inside = result.get("inside", {})
            print(f"BOOT-FIT {result['status']}: {path}; fetched={result.get('loader', {}).get('fetched')} "
                  f"ssh={'yes' if inside.get('rc') == 0 else 'no'} resets={result.get('resets_during_watch')} "
                  f"hostnames={result.get('dhcp_hostnames')}" + (f"; {result['error']}" if 'error' in result else ""))
            return 0 if result["status"] == "done" else 75 if result["status"] == "blocked" else 1
        elif args.command == "nand-image":
            from .nand import make_image
            result = make_image(args.build, args.out, args.env)
            print(f"IMAGE: {result['image']} ({result['bytes']} bytes); env sector at {result['env_offset']:#x}, crc32 {result['env_sector_crc32']}, "
                  f"{len(result['variables'])} variables")
        elif args.command == "boot-package":
            from .emulator import load_framework
            from . import bootcopy
            framework = load_framework(args.framework_dir)
            if args.restore:
                snapshot = args.snapshot
                if args.after:
                    from .slot import forward_state
                    snapshot = forward_state(args.snapshot, args.after, "boot", args.out.with_name(args.out.name + ".after-state"))
                result = bootcopy.restore(framework, args.build, args.copy, args.restore, snapshot, args.out, args.target)
            else:
                if args.after:
                    raise ValueError("--after goes with --restore")
                result = bootcopy.install(framework, args.build, args.copy, args.snapshot, args.out, args.target)
            print(f"PACKAGED: {args.out}; {result['operation']} loader copy {args.copy}; {len(result['steps'])} block steps")
        elif args.command == "slot-package":
            from .emulator import load_framework
            from . import slot
            framework = load_framework(args.framework_dir)
            if args.fit_package:
                if args.after:
                    raise ValueError("--after goes with --restore")
                result = slot.install(framework, args.build, args.slot, args.fit_package, args.snapshot, args.out)
            else:
                if not args.target:
                    raise ValueError("--restore needs --target")
                snapshot = args.snapshot
                if args.after:
                    snapshot = slot.forward_state(args.snapshot, args.after, f"kernel_{args.slot}", args.out.with_name(args.out.name + ".after-state"))
                result = slot.restore(framework, args.build, args.slot, args.restore, snapshot, args.out, args.target)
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
