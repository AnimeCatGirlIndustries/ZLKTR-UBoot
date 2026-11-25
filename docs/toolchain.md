# Toolchain and ownership

The project command is `uv run xzboot`. Python 3.12+ and uv are required.
The editable sibling `xzii-services` dependency owns shared payload and NAND contracts. The pinned uv build backend installs the
console entrypoint; `uv.lock` records the project environment.

U-Boot needs GNU make 4+, Bash 4.2+, an ARM bare-metal GNU toolchain, a native C
compiler, pkg-config and OpenSSL development files. This checkout detects the
Homebrew Bash/OpenSSL locations on macOS. `BUILD_BASH` and `OPENSSL_PREFIX`
override those locations. `SOURCE_DATE_EPOCH` defaults to the pinned release
timestamp and is recorded in the build.

A fresh clone runs `uv run xzboot bootstrap` (GNU make 4+) before `build`, and
expects three siblings beside it, read as `../NAME`. Link them in if the clone
lives elsewhere:
- `../xzii-services`: the editable dependency, and `xs`.
- `../xz-emu`: machine/bch.c for the NAND codec, plus the QEMU build and launcher.
- `../xzii`: unit/bench/unit-registers-04/bootrom.bin, the captured ROM.

The emulator cases also need the framework snapshot under `.tmp/` and, for the
unit-layout fixture, `unit/research/20261122-switchover-capture-1` (a copy of
`../xz-vault/unit/xz-1/flash/20261122-switchover-capture-1`). Both are ignored,
so copy them read-only.

| Command | Flags and purpose |
|---|---|
| `xzboot bootstrap` | Build hash-pinned GNU make 4.4.1 under `.tmp/tools/` if needed |
| `xzboot build` | `--build DIR` output; `--make PATH`; `--cross-compile PREFIX` (default arm-none-eabi-); `--hostcc CC` (default clang); `--jobs N` |
| `xzboot import-tree` | `--source DTS`, default xzii's complete XZ board DTS; refresh the imported tree and provenance, then rebuild |
| `xzboot check` | `--build DIR`; host tests, vendor/upstream comparisons, full-tree import, image contracts and local documentation links |
| `xzboot package` | `--spec TOML` (default specs/emulator.toml); `--build DIR`; `--out DIR` (default build/packages/spec-stem) |
| `xzboot boot-fit` | `--fit BOOT.ITB` (an emulator FIT), `--stick`, `--watch S`. Boots it by the unit's route (modern U-Boot as primary, its own DHCP/TFTP, no typed commands) and records the loader's fetch, kernel line, DHCP hostnames, WDOG1 resets, SSH and reads from inside in build/test/fit-<stamp>/result.json. Not suite evidence: a check of an image, for whoever packages it |
| `xzboot nand-image` | `--out IMG`, `--env NAME=VALUE` (repeat). An erased emulator NAND image (xz-emu raw page layout) with one environment sector at the start of the `env` partition, which is read from the compiled board tree. Made-up values only |
| `xzboot boot-package` | `--copy 1/2` (loader A/B); `--snapshot DIR` from `xs bootloader capture`; `--out DIR`; `--target hardware/emulator`; `--restore CAPTURE` puts a captured copy back instead of this build; `--xzii DIR` selects the current recovery tools. Declared-bytes nand-boot package for `xs bootloader plan/install/restore` |
| `xzboot slot-package` | `--slot a/b`; `--snapshot DIR`; `--out DIR`; `--fit-package DIR` or `--restore CAPTURE --target T`. Declared-bytes nand-slot package for `xs kernel plan/install/restore` |
| `xzboot test` | Same `--spec` and `--build`; packages first, then runs the ROM suite for the spec's explicit init program. `--case NAME` repeats to select cases |
| Test input overrides | `--xzii DIR` selects the xzii checkout or pinned snapshot supplying the NAND packer, recovery tools and deck cases (the BCH codec is xz-emu's machine/bch.c); `XZ_EMU` selects the emulator project. `--rom FILE`, `--boot-raw FILE` override private captures; missing captures or a stale emulator return blocked status 75 |
| Test limits/output | `--seconds N` per boot (5–300, default 90); `--lease-wait N` (0–600, default 30); `--out DIR` must be a new result directory |

`--build` defaults to `build/xdj-xz`. A changed board source requires a rebuild.
A package is admitted only against its recorded U-Boot build and current spec.
Exit status 0 means success, 1 failure, and 75 a blocked emulator/capture input.
The canonical packager is sibling `xzii-services/.venv/bin/xs`; it owns spec/manifest validation, DTB bootargs and FIT construction.
No xzboot command publishes a package or contacts the physical controller.

| Module | Responsibility |
|---|---|
| [cli.py](../xzboot/cli.py) | Public commands and flags |
| [build.py](../xzboot/build.py) | Native dependency discovery, U-Boot build and artifact manifest |
| [contract.py](../xzboot/contract.py) | Shared memory map, dual-IVT/plugin contract and build admission |
| [ddr.py](../xzboot/ddr.py) | Independent extraction of the 85 vendor DDR writes |
| [source.py](../xzboot/source.py) | Pinned upstream comparison and permitted board delta |
| [tree.py](../xzboot/tree.py) | Complete board import, coverage inventory and drift checks |
| [fit.py](../xzboot/fit.py) | Board build/memory admission; delegates packaging and payload verification to `xs` |
| [nand.py](../xzboot/nand.py) | Disposable physical-page fixtures and bounded slot placement; imports canonical NAND/FCB rules from services |
| [emulator.py](../xzboot/emulator.py) | xz-emu start (`xz-emu boot`), TFTP trees and their manifests, UART/QMP lifecycle; xzii framework pieces not yet moved |
| [rehearse.py](../xzboot/rehearse.py) | ROM/NAND/TFTP cases, cold starts and unchanged-media proof |
| [codec.py](../xzboot/codec.py), [codec/nandpack.c](../xzboot/codec/nandpack.c) | The machine's BCH page codec as a host tool (moved from xzii), compiled with xz-emu's machine/bch.c by path |
| [bootfit.py](../xzboot/bootfit.py) | `boot-fit`: an image through the unit's boot route in the emulator |
| [bootcopy.py](../xzboot/bootcopy.py) | ROM/BCH admission and snapshot-bound loader-copy packages (copy 1 or 2), step order |
| [slot.py](../xzboot/slot.py) | Snapshot-bound kernel-slot packages (slot A or B) |
| [installation.py](../xzboot/installation.py) | Production Linux MTD install, warm/cold handoff and interrupted-install campaign |
| [recovery.py](../xzboot/recovery.py) | Recovery FIT kexec and disconnected-media handoff checks |
| [utility.py](../xzboot/utility.py) | Normal supervisor/deck/SSH startup, using xzii's device, frame and display checks |
| [checks.py](../xzboot/checks.py) | Host validation and evidence |

The emulator project owns machine construction and leasing: every start is
`xz-emu boot --uart --halted` with the ROM, the NAND image, the write guard and,
for network cases, an isolated user-network TFTP tree on the board's own FEC
(`--tftp`, DHCP naming xdj/boot.img) and `--deck` for the deck stand-ins. The
process it starts becomes QEMU and holds the lease. Its QEMU must match
build/qemu/build.json there; the runner refuses a modified or mismatched build.
Private captures default to the sibling main xzii/unit directory.
UART capture continues while SSH/QMP checks run, preserving the complete console.

Generated outputs have one home: build/xdj-xz, build/packages, build/checks and
build/test. Source provenance is under reference; private captures remain under
unit or xzii/unit. Downloaded source/build dependencies stay in .tmp.

