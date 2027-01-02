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
   [the word a restart left](#the-word-a-restart-leaves), and clears both, so the next reset
   returns to copy 1 with no word (`xdj_xz.c`). It puts one solid colour on the panel, magenta,
   or amber when recovery is asked for ([display.md](display.md)), and brings up the
   Ethernet hub the way the stock software does (`ethernet.c`).
4. **Identity.** The U-Boot environment lives only in RAM. The board reads the factory
   environment region of NAND only to find a CRC-checked Ethernet address, and runs
   none of its saved commands. Booting does not depend on that record: with none the
   Ethernet driver takes the address in the processor's fuses, and with none there a random
   locally administered one, and the console says which. The random one is drawn from the
   loader's tick count, a few hundred to a thousand values, so two such units can draw the
   same. This unit has its record. The loader then sets the boot command below and counts
   down for one second.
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
   from a copy 1 it could not read) the order is A, then B. When the restart left a word for
   recovery, or named the second copy (the persistent secondary selection, with copy 1's
   header intact), that is the request for recovery, and the order is B, then A. The `xzslot` command reads a FIT
   from a slot (see [Kernel slots](#kernel-slots)). The first one that reads and verifies
   is booted.
3. **If every source fails**, the loader prints `XZ_SLOT_BOOT_FAILED`. Then:
   - if it was entered as the secondary copy, and copy 1's header reads back intact, it
     resets, so copy 1 runs;
   - otherwise it stops at its console (`XZ_PRIMARY_STOPPED`). A reset would only start
     the same copy again, without end: the ROM sets the secondary bit itself when it falls
     back from an unreadable copy 1.

Linux learns which source booted it from `zlktr.source=tftp`, `nand-a` or `nand-b`, which
the loader appends to the kernel command line, with the copy it is (`zlktr.copy=1` or `2`) and the
word, when there was one (`zlktr.start=`).

Both orders are in the one build, and its `contract.json` records them as `order` and
`recovery_order`. While copy 1's header is unusable the ROM enters copy 2 by its own
fallback, which is a plain start unless the restart left a word: naming the second copy
cannot then ask for recovery. Without a word it is reached only when slot A fails or from the network, and when every
source fails the loader stops at its console instead of restarting. Neither order counts failed boots: a kernel that boots and then panics is booted again on each reset. A boot
count is not implemented.

## The network step

The settings are part of the boot command and the build configuration:

- **Link.** The LAN switch's ports (all eight: a cable in any jack) get up to 5 s for a link;
  it comes up 1.9 to 2.4 s after the loader starts on the unit. With none the network step is
  skipped and the slots are read at once (`XZ_NETWORK_SKIPPED`). Port 6 is the board's own
  USB-LAN adapter, not a jack. Whether it reports a link with nothing plugged in is not
  measured; if it does, a start with no cable runs the DHCP wait instead.
- **DHCP** may take 10 seconds (it answers 1.1 to 1.4 s after the link on the unit).
  Requests are resent at most 4 seconds apart: U-Boot checks the window only when it
  resends, so without that cap its doubling backoff would overrun it. It supplies the
  address only.
- **The boot server** is the station that answers the loader's DHCP broadcast with a
  reply that gives no address and names a server (proxyDHCP,
  `CONFIG_SERVERIP_FROM_PROXYDHCP`). The loader names itself by the vendor class
  `zlktr.loader`, waits 100 ms past the first offer for that answer, and reads neither the
  server nor the file field of its lease, so the network's router need know nothing of the
  unit or of what serves it. With no such answer there is no server and the fetch ends at
  once. Services' `xs serve` gives the answer on the development host and serves the image
  `xs select` names.
- **The file name** is always `xdj/boot.itb`.
- **ARP** for the server gets five tries, one second apart. A single try missed short
  gaps on a real network.
- **TFTP** asks for 1468-byte blocks and a window of 16 blocks per acknowledgement (the
  3.9 MB recovery in 3.0 to 7.1 s on the unit). Each block may stall 2 seconds, ten times.
- There is no retry of the whole step: a failure goes straight to the kernel slots.

The end of each part is recorded in `/bootstage` ([display.md](display.md#what-linux-is-handed)).

## The FIT

Every image the loader boots is a FIT with one configuration, `conf-xz`, started by
`bootm 18000000#conf-xz` with hash checking on. Each component carries a SHA-256 hash.
A FIT holds a kernel and a device tree, and an initramfs unless the kernel mounts its
root from flash.

- **Where things load** is set once, as `MEMORY` in
  [xzboot/published.py](../xzboot/published.py), and checked against the compiled
  loader at each build.
- **Only a FIT** is accepted: legacy images are not built in, and `bootm` is the FIT command too.
- **The kernel command line** comes from the image's device tree (`/chosen/bootargs`).
  The loader clears its own `bootargs` so nothing overrides it, and appends only
  `zlktr.source`, `zlktr.copy` and, after a restart that left a word, `zlktr.start`. It refuses a
  tree that names one of them itself.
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

## Naming the second copy

The ROM's selector is SRC_GPR10 bit 30, at 0x020d8044. It survives a warm restart and clears
at power-on. U-Boot clears it in early board initialization, after the ROM has finished
loading, so the next restart is copy 1's again. `xs bootloader restart --mode secondary` sets
it from recovery by the kernel's named restart. A crash before U-Boot has cleared the bit
keeps copy 2 selected across warm restarts.

## The word a restart leaves

A restart can say how the next start is to go, as one number in bits 4:2 of the same register. The
kernel writes it ([its spec](../../xz-linux/xz/docs/kernel/spec/README.md), "The restart words"); the
loader takes it where it takes bit 30, before anything of its own can hang, and clears both, so a
watchdog's reset repeats nothing. Bits 0 and 1 are the kernel's, and the loader leaves them.

| Bits 4:2 | Word | The loader |
|---|---|---|
| 0, 1 | none (a power-on), `normal` | as it starts without one |
| 2 | `maintenance` | amber; slot B, then A; `zlktr.start=maintenance` |
| 3 | `update` | the same; `zlktr.start=update` |
| 4 | `failed`: the deck's program would not stay up | the same; `zlktr.start=failed` |
| 5 to 7 | no word | as with none |

The network still comes before the slots, as at every start. The word goes with either copy; a restart
that names copy 2 and leaves no word is for recovery too, and amber. A word is a hint: a start that
loses it is a plain one.

## The compiled settings that hold this

| Setting | Purpose |
|---|---|
| `ENV_IS_NOWHERE`; `CMD_SAVEENV`, flash BBT and `BOOTCOUNT_LIMIT` off | No automatic environment, BBT or counter writes |
| `BOOTDELAY=-1` | The compiled default; the board always sets `bootdelay=1` with its boot command |
| `NET_RETRY_COUNT=5`, `ARP_TIMEOUT=1000` | The ARP tries (also scales TFTP's default count, which the boot command overrides) |
| `BOOTM_LINUX` on; the other `bootm` systems and `CMD_ELF` off | Only our Linux boot path is built |
| `OF_BOARD_SETUP` | Adds `zlktr.source`, `zlktr.copy` and `zlktr.start` after the FIT is verified |
| `SYSRESET_WATCHDOG`, `IMX_WATCHDOG`; `WATCHDOG_AUTOSTART` off | WDOG1 is the reset, and is idle until the jump to Linux. Once started it cannot be stopped: the kernel or supervisor must service it, and a kernel started by kexec inherits it |

U-Boot's NAND write and erase commands still exist at its prompt: this is not hardware write
protection.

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

Every emulator test starts a fresh machine through ZLKTR-Emulation's `zlktr-emu boot`.
The machine:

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
- Nothing counts failed boots, so a kernel that keeps panicking is not taken off the
  boot order automatically.

[status.md](status.md) keeps the current list.
