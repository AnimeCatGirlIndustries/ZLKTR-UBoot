# Toolchain and ownership

The project command is `uv run xzboot`. Python 3.12+ and uv are required.
xzboot imports nothing from another project: it owns the loader's NAND, FCB and memory
facts and publishes them (below). It runs the sibling `xs` executable for FIT packaging.
The pinned uv build backend installs the console entrypoint; `uv.lock` records the
project environment.

U-Boot needs GNU make 4+, Bash 4.2+, an ARM bare-metal GNU toolchain, a native C
compiler, pkg-config and OpenSSL development files. This checkout detects the
Homebrew Bash/OpenSSL locations on macOS. `BUILD_BASH` and `OPENSSL_PREFIX`
override those locations. `SOURCE_DATE_EPOCH` defaults to the pinned release
timestamp and is recorded in the build.

A fresh clone runs `uv run xzboot bootstrap` (GNU make 4+) before `build`; `xzboot check`
fetches the pinned U-Boot archive into `.tmp/downloads/` the first time. The siblings are
read as `../NAME`, as the ZLKTR workspace lays them out (each `uv sync`ed):
- `../zlktr-services`: `xs`, the FIT packager and the NAND writers' runners.
- `../xz-emu`: machine/bch.c for the NAND codec.
- `../xz-linux`: the board tree `import-tree` and `check` read.

The build store is the machine's build directory, which `ZLKTR_BUILD_DIR` names and nothing
defaults (the umbrella's `tools/env` sets it; unnamed, relative or absent is refused). It holds the kernel and
root stores, the published loaders, the tagged emulator builds and the chips the emulator cases keep (`chip/<key>/`, [testing.md](testing.md)); the run file names them as `$ZLKTR_BUILD_DIR/...`. The emulator cases also need
two captures of the unit under ignored `unit/captures/`: its boot ROM and a boot partition, each named
in the run file with its hash. They are copied in from the unit's records,
never committed; without them no suite runs.

| Command | Flags and purpose |
|---|---|
| `xzboot bootstrap` | Build hash-pinned GNU make 4.4.1 under `.tmp/tools/` if needed |
| `xzboot build` | `--build DIR` output; `--make PATH`; `--cross-compile PREFIX` (default arm-none-eabi-); `--hostcc CC` (default clang); `--jobs N`. Writes `contract.json` beside `manifest.json` |
| `xzboot publish` | `--build DIR`. Copies a verified build whose id is the committed `u-boot/` to the build store's `loader/<build_id>/`: manifest.json, contract.json, u-boot-dtb.imx, tools/mkimage, scripts/dtc/dtc, at the build directory's relative paths. Write-once and read-only; xs reads loaders from there |
| `xzboot import-tree` | `--source DTS`, default xz-linux's complete XZ board DTS; refresh the imported tree and provenance, then rebuild |
| `xzboot check` | `--build DIR`; host tests, vendor/upstream comparisons, full-tree import, image contracts and local documentation links |
| `xzboot package` | `--image NAME`, an image of the run file (default `diagnostic`); `--build DIR`; `--out DIR` (default `build/packages/<build id>/<kernel key>/<image>`) |
| `xzboot boot-package` | `--copy 1/2` (loader A/B); `--snapshot DIR` from `xs bootloader capture`; `--out DIR`; `--target hardware/emulator`; `--restore CAPTURE` puts a captured copy back instead of this build, with `--after FORWARD` made against the state the install package will leave, before it is written; the writer and restart tools' sha256 come from the manifest of the recovery root the run file's recovery image names. Declared-bytes nand-boot package for `xs bootloader plan/install/restore` |
| `xzboot slot-package` | `--slot a/b`; `--build DIR` (the loader whose contract the package records); `--snapshot DIR`; `--out DIR`; `--fit-package DIR` or `--restore CAPTURE --target T` (with `--after FORWARD`, as for boot-package). Declared-bytes nand-slot package for `xs kernel plan/install/restore` |
| `xzboot test` | Same `--image` and `--build`; packages first, then runs the ROM suite for the image's init program. `--case NAME` repeats to select cases |
| Run file | `--run FILE` (default [runs/default.toml](../runs/default.toml)) on `test`, `package`, `boot-package` and `slot-package`: names the emulator and services checkouts, the loader build (`--build` overrides it), each image by its store keys and every capture by path and sha256 ([runfile.py](../xzboot/runfile.py)). A missing input or a stale emulator is an error |
| Test limits/output | `--seconds N` per boot (5–300, default 90); `--out DIR` must be a new result directory |

`--build` defaults to `build/xdj-xz`. A changed board source requires a rebuild.
A package is admitted only against its recorded U-Boot build and the run file's current image.
Exit status 0 means success. A failure, a missing input among them, is another status.
The canonical packager is sibling `zlktr-services/.venv/bin/xs`; it owns spec/manifest validation, DTB bootargs and FIT construction.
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
| [nand.py](../xzboot/nand.py) | The NAND's layout and FCB rules, the physical-page fixtures and bounded slot placement |
| [emulator.py](../xzboot/emulator.py) | xz-emu start (`zlktr-emu boot`), the boot files served, the console, monitor, write guard and SSH of a machine, and one case's directory and record |
| [services.py](../xzboot/services.py) | The services' tools as programs: `xs` and the NAND writers' runner |
| [chip.py](../xzboot/chip.py) | The chip every case starts from, and the kept one with a system volume |
| [boot.py](../xzboot/boot.py) | What every boot is checked by: a machine from ROM reset, the loader's build and entry lines, copy 2, a restart, recovery reached |
| [codec.py](../xzboot/codec.py), [codec/nandpack.c](../xzboot/codec/nandpack.c) | The machine's BCH page codec as a host tool, compiled with xz-emu's machine/bch.c by path |
| [bootcopy.py](../xzboot/bootcopy.py) | ROM/BCH admission and snapshot-bound loader-copy packages (copy 1 or 2), step order |
| [slot.py](../xzboot/slot.py) | Snapshot-bound kernel-slot packages (slot A or B) |
| [runfile.py](../xzboot/runfile.py) | The run file: every input of a run, images generated from store keys |
| [suite.py](../xzboot/suite.py) | The suites: each image's cases, a run of them, its evidence |
| [diagnostic.py](../xzboot/diagnostic.py) | The loader at its prompt and the ROM's choices |
| [unattended.py](../xzboot/unattended.py) | The loader's boot by its own policy, in either copy |
| [writes.py](../xzboot/writes.py) | The writers end to end, one cut and one refused write each, and the interrupted states |
| [lost_connection.py](../xzboot/lost_connection.py) | A connection lost inside a step of a loader write |
| [states.py](../xzboot/states.py) | Every interrupted loader-write state, checked on the host by the boot ROM's rules |
| [rollout.py](../xzboot/rollout.py) | The rollout rehearsal: loader, slots, release boot, and the way back |
| [release.py](../xzboot/release.py) | A release image (no ramdisk) from TFTP and from a kernel slot |
| [recovery.py](../xzboot/recovery.py) | The loader's side of a recovery boot: the given kernel on its command line, the loader's boot records |
| [checks.py](../xzboot/checks.py) | Host validation and evidence |

The emulator project owns machine construction: every start is
`zlktr-emu boot --uart --halted` with the ROM, the NAND image, the write guard and,
for network cases, an isolated user-network TFTP tree on the board's own FEC
(`--tftp`, DHCP naming xdj/boot.img) and `--deck` for the deck stand-ins. The
process it starts becomes QEMU. Its QEMU must match
build/qemu/build.json there; the runner refuses a modified or mismatched build.
UART capture continues while SSH/QMP checks run, preserving the complete console.

## The loader contract

A build's id (`build_id`, and `/chosen/zlktr,u-boot-build`) is the first 8 hex digits of the git
tree object `u-boot/`'s working content would commit as, so it does not change when that
content is committed: the evidence names the committed bytes.

Each build writes `contract.json` (schema `xz-uboot.contract/1`), referenced from
`manifest.json` by path and sha256, for xs to read instead of restating the loader's
facts. [published.py](../xzboot/published.py) composes it from contract.py and nand.py
and refuses to write it unless the compiled loader agrees: the environment addresses and
boot command strings in `u-boot.bin`, `.config`, the board source's constants and the
compiled tree's partitions. `verify_build` recomposes it, so a stale file fails.

| Section | Contents |
|---|---|
| `boot` | `file` (`xdj/boot.itb`), `fit_config` (`conf-xz`), `ramdisk` (`optional`: the release suite boots a FIT with none), `order` (a list of `{source, …}` objects in the order the boot command tries them), `source_word`, `build_property`, `network` timeouts and ARP tries |
| `memory` | `ram` and each load region as `{addr, size}` in bytes; `bootm_size` |
| `nand` | page, raw page, OOB, erase, BCH; `boot` and `env` as `{label, offset, size}`; FCB and DBBT pages; both copies; fixed FCB words as `[{word, value}]`, the start word and the two count words |
| `slots` | `a`, `b` as `{label, offset, size}`: the offsets this loader compiles in, which xs compares with the image's tree |

The image (`u-boot-dtb.imx`) ends in its own length and hash, 48 bytes, little-endian: the SHA-256 of all before them,
the length of that as 32 bits, 4 zero bytes, and the name `XZLOADER`. Whether a copy on a chip is good is then read from
the copy alone. The ROM loads them with the rest, and nothing uses them there. Past them a copy is zeros up to the length the image's own table has the ROM read, as the ROM takes an erased page for a failed one. Loaders before 2027-01-02 have none.

Every nand-boot and nand-slot package, install or restore, records `contract: {build_id, sha256}` of the build it was made with (`--build`), so xs reads the layout from that published loader. FITs are made by
`xs package --loader BUILD`, which takes the addresses, configuration, mkimage and dtc from
this contract and records the build id and contract hash; `verify_package` checks them. Integers are JSON
numbers. A change of meaning bumps the schema.

Generated outputs have one home: build/xdj-xz, build/packages, build/checks and
build/test. Source provenance is under reference; private captures remain under
unit/. Downloaded source/build dependencies stay in .tmp.

