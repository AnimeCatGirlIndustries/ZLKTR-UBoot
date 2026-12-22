# Architecture

How the loader boots the XDJ-XZ, how images and loader copies reach its NAND, and how
all of it is built and tested. Details live in the documents and specs linked from
each section; this page says how the pieces fit.

## The pieces

| Piece | Where | Role |
|---|---|---|
| Board port | [u-boot/board/pioneerdj/xdj_xz/](../u-boot/board/pioneerdj/xdj_xz/) | DDR set-up, board start, display, Ethernet hub, boot policy and the kernel-slot reader |
| Board device tree | [u-boot/arch/arm/dts/imx6q-xdj-xz.dts](../u-boot/arch/arm/dts/imx6q-xdj-xz.dts) | Imported whole from the kernel project; U-Boot's differences are in `imx6q-xdj-xz-u-boot.dtsi` ([device-tree.md](device-tree.md)) |
| `xzboot` | [xzboot/](../xzboot/) | Builds the loader, publishes its facts, makes NAND packages and runs the emulator suites ([toolchain.md](toolchain.md)) |
| Run file | [runs/default.toml](../runs/default.toml) | Every input of a test run: images by kernel and root store key, captures by SHA-256, the sibling projects |
| Packager and writers | ZLKTR-Services (`xs`) | Makes the FIT from a spec; writes NAND on the unit from a package |
| Kernels | ZLKTR-Linux | The kernels and device trees the run file names |
| Emulator | ZLKTR-Emulation (`xz-emu`) | A QEMU machine of the XDJ-XZ that starts from the SoC's captured boot ROM |

## From power-on to Linux

1. **The SoC's boot ROM** reads a control block (an FCB) from the start of NAND. It names
   two copies of the loader, at 1 MiB and 2 MiB. The ROM starts copy 1, or copy 2 if
   copy 1's header cannot be read, or copy 2 when the previous software set the
   "persistent secondary" bit before a warm reset. The NAND layout is in
   [nand-strategy.md](nand-strategy.md).
2. **A DDR plugin** inside the loader image sets up the memory. It is a port of the
   vendor's 85 DDR register writes ([port.md](port.md)).
3. **U-Boot starts.** Board code notes whether it was entered as the secondary copy and
   clears that bit, so the next reset returns to copy 1 (`xdj_xz.c`). It puts a solid
   magenta 800x480 frame on the panel ([display.md](display.md)) and brings up the
   Ethernet hub the way the stock software does (`ethernet.c`).
4. **Identity.** The U-Boot environment lives only in RAM. The board reads the factory
   environment region of NAND only to find a CRC-checked Ethernet address, and runs
   none of its saved commands. Without a valid address the loader stays at its prompt.
   With one, it sets the boot command below and counts down for one second.
5. **The boot command** tries the network, then the kernel slots, as described next.
6. **Before jumping to Linux** the board starts the SoC's watchdog with a 60-second
   timeout (`boot.c`). A kernel or early userspace that hangs resets the SoC; the reset
   goes back to loader copy 1.

## Boot order and fallback

The boot command is written out in full in `board/pioneerdj/xdj_xz/boot.c`. In order:

1. **Network.** DHCP, then TFTP of `xdj/boot.itb` (next section). If the FIT arrives and
   verifies, the loader boots it.
2. **The kernel slots, in the order of the entry.** Slot A holds the kernel the unit
   runs and slot B holds recovery. On a plain start (copy 1, or the ROM's own fallback
   from a copy 1 it could not read) the order is A, then B. When a restart named the
   second copy (the persistent secondary selection, with copy 1's header intact), that is
   the request for recovery, and the order is B, then A. The `xzslot` command reads a FIT
   from a slot (see [Kernel slots](#kernel-slots)). The first one that reads and verifies
   is booted.
3. **If every source fails**, the loader prints `XZ_SLOT_BOOT_FAILED`. Then:
   - if it was entered as the secondary copy, and copy 1's header reads back intact, it
     resets, so copy 1 runs;
   - otherwise it stops at its console (`XZ_PRIMARY_STOPPED`). A reset would only start
     the same copy again: the ROM sets the secondary bit itself when it falls back from
     an unreadable copy 1.

Linux learns which source booted it from `zlktr.source=tftp`, `nand-a` or `nand-b`, which
the loader appends to the kernel command line.

Both orders are in the one build, and its `contract.json` records them as `order` and
`recovery_order`. While copy 1's header is unusable the ROM enters copy 2 by its own
fallback, which is a plain start: recovery cannot then be asked for by the restart
selection. It is reached only when slot A fails or from the network, and when every
source fails the loader stops at its console instead of restarting. Neither order counts failed boots: a kernel that boots and then panics is booted again on each reset. A boot
count is not implemented.

## The network step

The settings are part of the boot command and the build configuration:

- **DHCP** may take 10 seconds (it answers 1.1 to 1.4 s after the link on the unit).
  Requests are resent at most 4 seconds apart: U-Boot checks the window only when it
  resends, so without that cap its doubling backoff would overrun it.
- **The boot server** is the station that answers the loader's DHCP broadcast with a
  reply that gives no address and names a server (proxyDHCP). The loader names itself
  by the vendor class `zlktr.loader`, waits 100 ms past the first offer for that
  answer, and reads neither the server nor the file field of its lease. With no such
  answer there is no server and the fetch ends at once.
- **The file name** is always `xdj/boot.itb`.
- **ARP** for the server gets five tries, one second apart. A single try missed short
  gaps on a real network, which made network boot fall back to slot B intermittently.
- **TFTP** allows ten timeouts of two seconds each.
- There is no retry of the whole step: a failure goes straight to the kernel slots.

The ARP and DHCP changes are on the unit since the cut-over (2026-12-06); the boot
server's answer is not on the unit yet: its loader (build 97c90f7b) reads its lease's server.

## The FIT

Every image the loader boots is a FIT with one configuration, `conf-xz`, started by
`bootm 18000000#conf-xz` with hash checking on. Each component carries a SHA-256 hash.
A FIT holds a kernel and a device tree, and an initramfs unless the kernel mounts its
root from flash. The FIT for a kernel that mounts its root from flash has been booted
in the emulator only.

- **Where things load** is set once, as `MEMORY` in
  [xzboot/published.py](../xzboot/published.py), and checked against the compiled
  loader at each build.
- **The kernel command line** comes from the image's device tree (`/chosen/bootargs`).
  The loader clears its own `bootargs` so nothing overrides it, and appends only
  `zlktr.source`.
- **The loader's build id** is placed in `/chosen/zlktr,u-boot-build`, and said on the console as `Build: ID` before the identity is read.
- **FITs are made by** ZLKTR-Services' `xs package --loader BUILD`, from a spec. It takes
  the addresses and the configuration name from the build's contract (below).
  [packaging.md](packaging.md) describes the format and the specs.

## Kernel slots

Two 10 MiB partitions hold FITs: `kernel_a` at 0x500000 and `kernel_b` at 0xf00000. The
slot reader (`xz_slot_read` in `boot.c`):

- reads only inside the slot, skipping bad blocks;
- requires a device-tree header at the slot's first good block;
- reads exactly the size that header declares, and refuses a size larger than the
  slot's good blocks.

A slot is written by a declared-bytes package: `xzboot slot-package` lists every erase
block it changes, with its before and after contents. ZLKTR-Services' `xs kernel` writes
it on the unit. Packages are bound to a fresh capture of the unit's flash and can
restore a captured slot byte for byte. The procedure and its records are in
[cutover](cutover.md).

## The loader copies and how they are written

The `boot` partition (3 MiB) holds four FCBs (pages 0, 64, 128, 192), four bad-block
tables, and the two loader copies. Changing a copy changes the FCBs too, because they
record each copy's length. `xzboot boot-package` makes a declared-bytes package for one
copy, from a capture of the unit's boot partition. ZLKTR-Services' `xs bootloader` writes
it, from the recovery system, with its own block writer. The write order
(`steps` in [xzboot/bootcopy.py](../xzboot/bootcopy.py)) keeps a startable copy at every
moment:

- **Copy 2:** its blocks, then the FCBs that change.
- **Copy 1:** first every FCB is rewritten to start firmware from copy 2. Then copy 1's
  blocks are written, then every FCB is made final. While copy 1 is being written, no
  valid FCB names it, so a power cut leaves the ROM starting copy 2.

Each package records the hashes of the writer and restart tools it expects, from the
recovery root's manifest. It also records the loader build whose contract describes the
layout. The emulator suites cut the power and fail the writes at every step, then check
that a startable loader remains and that the write can resume
([testing.md](testing.md)).

## The build

`xzboot build` configures and builds U-Boot into `build/xdj-xz` and records every input
and output in `manifest.json`. Its parts:

- **The build id** is the first 8 hex digits of the git tree that `u-boot/`'s current
  content would be committed as. It does not change when that content is committed, so
  test evidence names the bytes that are committed.
- **`contract.json`** is written beside the manifest. It holds the loader's facts for
  other projects to read: the boot file, the FIT configuration, the boot order, the
  network timeouts, the memory regions, the NAND geometry and FCB fields, and the env
  and slot ranges. The build refuses to write it unless the compiled loader agrees.
  [toolchain.md](toolchain.md#the-loader-contract) describes each field.
- **`xzboot publish`** copies a committed build, unchanged and read-only, to a loader
  store keyed by its build id. ZLKTR-Services reads loaders from there.
- **`xzboot check`** runs the host tests. It also compares the port against pinned
  upstream U-Boot, checks the compiled board tree and the image's ROM header, and
  checks the documents' links.

## The emulator boot path

Every emulator test starts a fresh machine through ZLKTR-Emulation's `zlktr-emu boot`,
which holds a shared lease on the emulator. The machine:

- starts at the reset vector of the SoC's captured boot ROM. Nothing else is
  preloaded, so the loader comes from the NAND image the way it does on the unit;
- has a NAND image built for each case from a captured boot partition, with this
  build's copies, FCBs and whatever the case needs in the slots or env;
- stops on any NAND program or erase that the case does not expect, through a write
  guard. Writer cases allow only the blocks their package declares;
- has an isolated network with a DHCP and TFTP server for cases that boot by network.

The suites ([testing.md](testing.md)) cover the boot order and every fallback, bad and
corrupted slots, the watchdog, the loader-copy and kernel-slot writers with their power
cuts and write failures, and booting the recovery, utility and release images. A suite's
pass is written to [reference/validation.json](../reference/validation.json) with the
hashes of everything it ran.

## What is not proven

- The emulator is not the hardware. The suites prove the loader's logic and the
  writers' ordering, not DDR margins, panel timing or the unit's network.
- Builds after the one installed on the unit (the ARP and DHCP changes, the A-first
  order, booting a FIT without an initramfs) are proven only in the emulator.
- Nothing counts failed boots, so a kernel that keeps panicking is not taken off the
  boot order automatically.

[status.md](status.md) keeps the current list.
