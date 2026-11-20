# XDJ-XZ U-Boot

Modern U-Boot for the Pioneer DJ XDJ-XZ, using xzii's kernel and emulator.
The supported boot chain is **captured SoC ROM → NAND DDR plugin/U-Boot → FIT**.
The FIT is delivered through a NAND kernel slot or TFTP. All tests start from
the ROM reset vector. The recovery kernel has entered the controller by kexec
and stock legacy TFTP; loader B and its FCB metadata are installed with verified
raw readback. The first two physical secondary trials returned to stock UI.
After B gained the stock LAN-hub initialization, it fetched and booted the
recovery FIT on the controller ([readiness](reference/arming-readiness.json)).

```sh
uv run xzboot build
uv run xzboot check
uv run xzboot package
uv run xzboot test
```

`xzboot` is the only project command. uv installs its console entrypoint and
the editable sibling `xzii-services` dependency, which owns packaging contracts. Use `uv run xzboot --help`.
GNU make is an internal U-Boot dependency, not another project workflow.
Tests start every machine through the emulator project's `xz-emu boot` (sibling
`xz-emu`, or `XZ_EMU`), which must have a QEMU build; the validation report records
its commit and build record. `--xzii PATH` supplies xzii's NAND packer, recovery
tools and deck acceptance cases: a checkout, or for suites a pinned snapshot
(`git archive` of xzii's images, tools and tests plus a `.xzii-commit` file), so a
moving checkout cannot change a running suite. The BCH codec comes from xz-emu. Capture defaults
stay in the sibling xzii/unit directory.

| Home | Purpose |
|---|---|
| [xzboot](xzboot/) | Build, board admission around services packaging, ROM/NAND/TFTP tests and evidence |
| [specs](specs/) | Explicit input hashes, target and Linux boot arguments |
| [u-boot](u-boot/) | Pinned v2026.10 source and XZ board port |
| [tests](tests/) | Host tests for image/memory contracts, DDR, display and package admission |
| [toolchain](docs/toolchain.md) | Commands, flags, module ownership and dependencies |
| [packaging](docs/packaging.md) | The one FIT format and TOML specification |
| [delivery](docs/delivery.md) | Delivery stages, code locations, persistence and cold-start proof |
| [secondary trial](docs/secondary-trial.md) | Loader B installation, RAM arming, warm selection, TFTP and cold return |
| [device tree](docs/device-tree.md) | Complete xzii board import and U-Boot-specific policy |
| [port](docs/port.md) | ROM, DDR, memory and driver implementation |
| [testing](docs/testing.md) | Required cases and evidence boundaries |
| [status](docs/status.md) | Current capabilities, unresolved work and acceptance criteria |
| [NAND](docs/nand-strategy.md) | Partition layout, raw/OOB format, capacity and recovery constraints |
| [display](docs/display.md) | 800×480 magenta frame and Linux takeover |
| [boot components](docs/boot-components.md) | Embedded plugin, captured ROM and fixed offsets |
| [reference](reference/) | Current validation index, hardware capture facts and source provenance |
| [vendor](vendor/) | Immutable vendor GPL sources used to verify the port |

The [recovery specs](specs/recovery-hardware.toml) boot a minimal recovery environment;
its ROM/TFTP and FIT kexec checks use no deck application or mounted storage.
The default spec uses the utility kernel/root and matching System.map,
but deliberately selects an initramfs shell for the ROM/NAND fault tests. Normal
xzii startup is verified separately with `/init`. The input snapshot is shared;
the explicit boot arguments choose the test purpose.

For the Linux 7.3.4 utility application and supervisor, use the paired
[utility specs](specs/utility-hardware.toml):

```sh
uv run xzboot test --spec specs/utility-emulator.toml --seconds 180
uv run xzboot package --spec specs/utility-hardware.toml
```

[Packaging](docs/packaging.md) records the producer build and boot arguments;
[delivery](docs/delivery.md#local-tftp-publication) covers local catalog selection.

Current test evidence is indexed by [validation.json](reference/validation.json),
whose hashes identify the exact tested build and tooling.
The suite also exercises stock loader A → modern loader B → TFTP Linux → reboot
to stock A, with the entire prepared NAND unchanged. [Delivery](docs/delivery.md)
explains the volatile selector, persistent installation and crash boundary.
Old output under ignored `build/history/` is retained only as evidence, never as
operating instructions.
The dated [hardware audit](reference/hardware-audit.json) describes a read-only
capture, not a live claim about the controller.

Physical recovery FIT handoff through B is verified; utility startup, display
takeover and DDR electrical qualification remain separate work.
The environment stays in RAM; a valid factory MAC enables
bounded DHCP/TFTP autoboot. Installer tests allow only manifest-declared blocks
and guard all other writes; boot tests guard every program/erase operation.

