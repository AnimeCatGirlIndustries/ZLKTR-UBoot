# Boot packages

The canonical Linux spec, identity and envelope implementation is
[xzii-services packaging](../../xzii-services/docs/packaging.md). `xzboot package`
invokes that service interface and adds admission against this exact U-Boot build
and its memory reservations. This port uses FIT for both NAND and TFTP; legacy
uImage remains an explicit `xs` option for booting our recovery kernel through
stock U-Boot/TFTP. The new loader disables legacy image support. Its `bootm`
command boots FIT; recovery kexec qualification also uses FIT.

```sh
uv run xzboot package --spec specs/recovery-hardware.toml
uv run xzboot test --spec specs/recovery-emulator.toml --xzii PATH_TO_XZII_CHECKOUT --seconds 180
uv run xzboot test --spec specs/utility-emulator.toml --seconds 180
uv run xzboot test
```

| Specs | Purpose |
|---|---|
| `recovery-hardware.toml`, `recovery-emulator.toml` | Minimal Linux 7.3.4 recovery kernel/root: supervisor, DHCP, key-only SSH, raw MTD, kexec and debugging; no deck, graphics/audio, USB storage or UBI |
| `recovery-legacy-hardware.toml`, `recovery-legacy-emulator.toml` | The kernel project's recovery-stock variant (ATAGs, appended tree) with the recovery root, in the explicit stock-U-Boot multi-image envelope; the emulator one is the installer test's stock-A bootstrap |
| `utility-hardware.toml`, `utility-emulator.toml` | Full deck application and supervisor, with development tools |
| `hardware.toml`, `emulator.toml` | Utility kernel with the kernel project's diagnostic trees (`rdinit=/bin/sh`) for ROM/NAND fault tests |
| `display-emulator.toml` | Utility kernel with the emulator display tree (IPU1, LDB, panel, /chosen/framebuffer) for the display handover suite |

Each spec pins standalone zImage, target DTB, initramfs and matching System.map by
SHA-256. Kernel and tree come from the kernel project's store by key (the key xzii's
kernel.lock names); roots are xzii builds copied under ignored build/inputs. Relative
paths are relative to the spec. Each spec's bootargs copy its tree's /chosen line
until the shared packager takes the line from the tree. The full xzii board description is retained;
recovery applies its device-enable policy in a separate DTS include. Packaging
refuses a wrong board/target, changed input bytes, ambiguous flags or unsafe
memory layout. Hardware and emulator payloads have different identities.

Build inputs in an isolated xzii checkout with `make app`, `make kernel
VARIANTS=recovery` under the `kernel-build` lease, and `make rootfs
VARIANTS=recovery`. `make package VARIANT=recovery TARGET=hardware FORMAT=fit`
resolves current build stamps into the same `xs` spec; `TARGET=emulator` changes
the DTB. Snapshot inputs and producer provenance before pinning a spec here.
A build from modified sources must retain its input stamps and source changes;
it is not a clean revision merely because the last commit is named.

The manifest records original input hashes separately from the packaged DTB,
which receives the complete bootargs and derived `xzii.image` identity. Changing
boot policy changes FIT bytes. `boot.txt` supplies the same arguments for a
U-Boot environment that overrides `/chosen/bootargs`; it is a command reference,
not an automatically executed script. The boot route supplies `xzii.source`.
TFTP publication alone does not start the image or execute `boot.txt`.

Stock recovery uses the same canonical packager:

```sh
../xzii-services/.venv/bin/xs package specs/recovery-legacy-hardware.toml --out build/packages/recovery-legacy-hardware
```

The legacy image downloads at `0x10800000` and its header copies/enters zImage
at `0x10008000`. The packager bounds decompression, self-relocation and initramfs
placement within the stock 7 MiB read contract. The built recovery kernel extends
DT bootargs with stock ATAG arguments; the captured netboot command retains the
packaged `recovery` flag and identity and uses `rdinit=/init`. The paired FIT uses
the addresses below. Current names, hashes and selection live in
[tftp-publication.json](../reference/tftp-publication.json).

The matched U-Boot build supplies mkimage and dtc. Services records all tool and
packager hashes, checks the FIT twice for byte equality, and validates every
component hash. The local manifest additionally pins the U-Boot build and this
adapter. Verification uses `xs image inspect` before the ROM suite.

| Memory | Contract |
|---|---|
| Unpacked kernel including BSS | 0x10008000 through 0x11ffffff |
| zImage | 0x12000000 |
| Linux DTB | 0x13000000, 1 MiB reserved for fixups |
| Initramfs | 0x14000000, ends before 0x16000000 |
| NAND scratch | 0x16000000, 256 KiB |
| Complete FIT | 0x18000000, ends below 0x20000000 |
| U-Boot/framebuffer | Reserved above the Linux allocation window; checked in each guest |

The three SHA-256 hashes detect corruption; signed-configuration enforcement is
not enabled. [Delivery](delivery.md) maps the handoffs and [NAND strategy](nand-strategy.md)
describes persistent installation. A recovery kexec boot exercises Linux and RAM
delivery; it does not install or qualify the secondary bootloader on hardware.
