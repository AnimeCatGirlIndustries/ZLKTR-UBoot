# Boot packages

The canonical Linux spec, identity and envelope implementation is
[zlktr-services packaging](../../zlktr-services/docs/packaging.md). `xzboot package`
invokes that service interface and adds admission against this exact U-Boot build
and its memory reservations. This port uses FIT for NAND, TFTP and kexec; the
packager makes nothing else, and specs carry no `format`. The new loader has no
legacy image support.

```sh
uv run xzboot package --image recovery-hardware
uv run xzboot test --image recovery --seconds 180
uv run xzboot test --image utility --seconds 180
uv run xzboot test
```

| Images of the run file | Purpose |
|---|---|
| `recovery`, `recovery-hardware` | The recovery system the NAND writers run from (its contents are ZLKTR-XZ's) |
| `utility`, `utility-hardware` | The utility image: the deck program and supervisor with development tools |
| `release`, `release-hardware` | The release kernel and device tree with no ramdisk; its root is on flash |
| `diagnostic`, `recovery-hang` | The kernel project's diagnostic trees (a console shell as init) for the loader's own cases and the watchdog fault |

The run file names each image by kernel store key, variant, device tree and root store
key; the spec `xs package` reads is generated from those and the stores' manifests
(`build/specs/`). Only `specs/stock-hardware.toml`, the factory kernel, is kept by hand.

Each spec pins the kernel, target DTB, matching System.map and any initramfs
by SHA-256. Relative inputs resolve from the spec. The kernel project supplies
the trees and kernel. ZLKTR-XZ supplies the roots. Use the run file's exact
keys with the corresponding store manifests. Preserve producer revisions
and hashes. Never substitute a local build with a matching filename.

The packager reads the command line from /chosen and adds the image identity.
Recovery uses a separate DTS include for its device policy. Hardware and
emulator payloads have different identities. Packaging rejects a wrong board,
target, input digest, ambiguous flags or unsafe memory layout.

The manifest records original input hashes separately from the packaged DTB,
which receives the complete bootargs and derived `zlktr.image` identity. Changing
boot policy changes FIT bytes. The loader clears `bootargs`, so the DTB's line is
the one Linux sees; the boot route adds `zlktr.source`. TFTP publication alone does
not start the image.

The FIT uses the addresses below. Each build publishes them, with the boot file,
FIT configuration, boot order and NAND geometry, in `build/xdj-xz/contract.json`
(see [toolchain](toolchain.md#the-loader-contract)); xs reads that file instead of
restating them.

The matched U-Boot build supplies mkimage and dtc. Services records all tool and
packager hashes, checks the FIT twice for byte equality, and validates every
component hash. The local manifest additionally pins the U-Boot build and this
adapter. Verification uses `xs image inspect` before the ROM suite.

The memory map's one home is `MEMORY` in [published.py](../xzboot/published.py),
written into each build's `contract.json` as `{addr, size}` regions: the unpacked
kernel, zImage, DTB (1 MiB for fixups), initramfs, NAND scratch and the whole FIT,
all inside `bootm_size`. U-Boot and its framebuffer sit above that window; each guest
checks it.

The three SHA-256 hashes detect corruption; signed-configuration enforcement is
not enabled. [Delivery](delivery.md) maps the handoffs and [NAND strategy](nand-strategy.md)
describes persistent installation. A recovery kexec boot exercises Linux and RAM
delivery; it does not install or qualify the secondary bootloader on hardware.
