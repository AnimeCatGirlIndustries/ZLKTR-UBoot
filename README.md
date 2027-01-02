> [!WARNING]
> **Here be dragons.** ZLKTR replaces the software on a Pioneer DJ XDJ-XZ. Using it
> means building and flashing your own boot images, kernels and root filesystems, and
> writing to the unit's NAND flash. **You need to know what you are doing: a mistake can
> brick your controller.** Back up the stock flash before you touch it, and keep a way
> to restore it.
>
> This is **very much a work in progress**. Interfaces, formats and procedures change
> without notice, much is unfinished or unproven on hardware, and nothing here is
> supported by or affiliated with Pioneer DJ / AlphaTheta.

# ZLKTR-UBoot

A modern U-Boot (upstream v2026.10) for the Pioneer DJ XDJ-XZ, and the tooling that
builds it, packages it for the unit's NAND, and tests it in an emulator.

The loader boots one kind of image, a FIT holding a Linux kernel, its device tree and
(optionally) an initramfs. It first asks the network for the image by DHCP and TFTP.
If that fails it reads one of the two kernel slots in NAND. How that works is in
[docs/architecture.md](docs/architecture.md).

[Qualification](docs/status.md) separates the last recorded hardware observations
from emulator coverage. Run `uv run --locked python -m unittest discover -s tests`
for synthetic host tests from a fresh checkout. Full image verification requires
a loader build. ROM-reset trials require separately provisioned captures.

## Layout

| Path | What is there |
|---|---|
| [u-boot/](u-boot/) | Pinned upstream U-Boot with the board port in `board/pioneerdj/xdj_xz/` |
| [xzboot/](xzboot/) | The project command, `xzboot`: build, package, check and emulator tests |
| [runs/](runs/) | The run file: every input of a test run (images by store key, captures by hash, sibling projects) |
| [tests/](tests/) | Host tests for the image, memory, DDR, display and package rules |
| [reference/](reference/) | Evidence and provenance: `validation.json` holds the current test results |
| [docs/](docs/) | Design and procedure documents |
| [vendor/ddr/](vendor/ddr/) | The two files of the unit's open-source release that the DDR set-up is checked against |

The documents that matter most:

- [docs/architecture.md](docs/architecture.md): how the pieces fit, and the boot policy.
- [docs/toolchain.md](docs/toolchain.md): every command and flag, and the loader contract.
- [docs/nand-strategy.md](docs/nand-strategy.md): the NAND's layout and the rules for what it holds.
- [docs/testing.md](docs/testing.md): the emulator suites and what they prove.
- [docs/cutover.md](docs/cutover.md): writing the loader copies, the kernel slots and the system volume on the unit, and the way back.
- [docs/flash-tool.md](docs/flash-tool.md): the adopted design, with no code yet, of the unit's own tools, a release as a package, and an update from the Mac or a stick.
- [docs/status.md](docs/status.md): what is done and what is not.

## Build and test

You need Python 3.12 or later with [uv](https://docs.astral.sh/uv/), GNU make 4 or
later, Bash 4.2 or later, an ARM bare-metal GNU toolchain (`arm-none-eabi-`), a native
C compiler, pkg-config and the OpenSSL development files.
[docs/toolchain.md](docs/toolchain.md) lists the details and the sibling checkouts the
tests expect beside this one.

```sh
uv run xzboot bootstrap   # pinned GNU make, if the system's is too old
uv run xzboot build       # the loader, in build/xdj-xz, with manifest.json and contract.json
uv run xzboot check       # host tests, source provenance, image rules, document links
uv run xzboot test --image recovery   # one emulator suite, inputs from runs/default.toml
```

The suites and `publish` read the machine's build directory, which `ZLKTR_BUILD_DIR` names
and nothing defaults: run them through the umbrella's `tools/env`, or set it. Unnamed, it is
an error. The emulator suites need the emulator project with a QEMU build, a captured boot ROM
image of the SoC, and other private inputs that are not in this repository. Without
them a suite stops with an error.

## Related projects

| Repository | What it is |
|---|---|
| [ZLKTR-XZ](https://github.com/AnimeCatGirlIndustries/ZLKTR-XZ) | The primary ZLKTR runtime on the XDJ-XZ: the deck program, the supervisor (PID 1), and the root images they live in (the utility image, the recovery image with its flash tools, and the system volume for the root on flash) |
| [ZLKTR-Core](https://github.com/AnimeCatGirlIndustries/ZLKTR-Core) | The core library shared across targets: the data model and its codecs, real-time primitives, 9P with pairing and encryption, mDNS discovery, settings, the library's database |
| [ZLKTR-Linux](https://github.com/AnimeCatGirlIndustries/ZLKTR-Linux) | The Linux kernel for the XDJ-XZ, with its drivers: the microcontroller links, the audio card, the display |
| [ZLKTR-UBoot](https://github.com/AnimeCatGirlIndustries/ZLKTR-UBoot) | The U-Boot loader and boot tooling for the XDJ-XZ: network boot by TFTP and the NAND slots |
| [ZLKTR-Emulation](https://github.com/AnimeCatGirlIndustries/ZLKTR-Emulation) | QEMU, its extensions and tooling for emulating the XDJ-XZ, used to test without the hardware |
| [ZLKTR-Services](https://github.com/AnimeCatGirlIndustries/ZLKTR-Services) | Development tools for the project's resources: image packaging, the TFTP server, NAND writers |
