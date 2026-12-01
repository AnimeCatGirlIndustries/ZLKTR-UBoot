# Delivery and persistence

Linux packaging has one spec and manifest, described in [packaging](packaging.md).
Loader-update packaging and controller delivery belong to
[services](../../xzii-services/docs/packaging.md). The current qualification is
indexed by [validation.json](../reference/validation.json); physical state and
authority are in [arming-readiness.json](../reference/arming-readiness.json).

| Mechanism | Stages | Code |
|---|---|---|
| ROM/NAND loader | Reset → FCB/DBBT → first IVT/plugin → DDR → ROM body copy → second IVT → U-Boot | board plugin.S/ddr-*.inc; upstream mx6_plugin.S; xzboot contract.py and nand.py |
| Loader B installation | Repeated capture → ROM/BCH admission → bound package → B erase/program/readback → FCB 3/2/1/0 → whole-region comparison | xzboot bootcopy.py and nand.py; services image/bootloader.py and delivery/bootloader.py; xzii recovery/mtd.zig |
| Secondary entry | RAM arm script → RESTART2 secondary → masked GPR10[30] → internal watchdog reset → ROM/B → early selector consumption | services delivery/bootloader.py; xzii recovery/reboot.zig and recovery DTS; U-Boot xdj_xz.c |
| Automatic TFTP | Factory environment CRC/MAC admission → DHCP server/file → FEC/TFTP at 0x18000000 → FIT hashes → Linux | board boot.c and ethernet.c; upstream networking and bootm; services TFTP server |
| NAND kernel | Read selected bounded slot → FIT hashes → Linux | rehearsal.py diagnostic tests; upstream NAND driver/commands; production slot installer/policy remains separate work |
| Recovery kexec | Admit Linux payload → storage preflight → hashed RAM staging → load/recheck/execute → changed boot ID/identity | services delivery/{kexec,quiesce}.py; xzboot recovery.py |

## Boot policy

The bootloader environment is RAM-only. The board reads the factory environment
region only to obtain a CRC-checked, valid unicast MAC. It imports no saved boot
commands. With valid identity, a one-second interruptible countdown starts
DHCP/TFTP. DHCP supplies the address and server; B asks for its own file,
`xdj/boot.itb`, while the router's answer keeps naming stock A's legacy
`xdj/boot.img`. Services serves each name from its own selection, so a FIT never
reaches A and the TFTP log names the requesting loader. DHCP may take 60 s (the
hub and the router's port after a warm restart), resending at most 4 s apart (U-Boot's
doubling backoff checks the window only when it resends, so it could otherwise take about
two minutes to give up); the TFTP server's address then gets
five ARP tries a second apart, since one try missed transient gaps on the unit's
wireless relay; transfers allow ten 2 s timeouts. The loader verifies the FIT's
kernel, DTB and initramfs, or kernel and DTB alone for a release that mounts its root
from flash (proven by the release suite), and uses its complete packaged command line,
adding `xzii.source=tftp`. If DHCP, the transfer or the FIT fails, it reads kernel slot B,
then kernel slot A (`xzslot b|a`, board boot.c); a build with `--slot-order ab` reads
A first, for when a release kernel is in A and recovery in B. The build's
`contract.json` records the order. Each read takes the FIT header and
exactly its `totalsize`, skipping bad blocks only inside that slot. The slot's FIT
is booted with the same hash checks, adding `xzii.source=nand-b` or `nand-a`. If
all fail, a loader entered as secondary resets to primary A, but only when copy
1's header (its IVT at 0x400 in the first page) reads back intact. One entered
as primary (modern U-Boot in loader A's copy) stops at its console
(`XZ_PRIMARY_STOPPED`), and so does one that the ROM started after rejecting
copy 1's header. The ROM sets the persistent-secondary bit on that fallback
too, so a reset would just fall back again, an endless loop (found by
`loader-a-faults`, a cut during copy 1's header erase).
Stock A reads only slot A (`kernel_bank=A`). Slot and loader-copy packages and
the switch-over sequence are in [kernel-slot-b.md](kernel-slot-b.md). Without valid identity it stays at the prompt.
The development build is intended for B trials; do not install it over stock A.

| Setting | Purpose |
|---|---|
| ENV_IS_NOWHERE | No persistent environment backend |
| BOOTDELAY=-1 | Manual default until factory identity is validated; board policy then sets RAM bootdelay=1 |
| FIT, FIT_VERBOSE, SHA256, SUPPORT_RAW_INITRD | One verified kernel/DTB(/initramfs) bundle |
| NET_RETRY_COUNT=5, ARP_TIMEOUT=1000 | Five ARP tries, 1 s apart, for the TFTP server (also scales TFTP's default count, which the boot command overrides) |
| LEGACY_IMAGE_FORMAT disabled | Modern U-Boot accepts FIT only; bootm is the FIT command too |
| BOOTM_LINUX enabled; BOOTM_ELF/PLAN9/RTEMS/VXWORKS and CMD_ELF disabled | Only our Linux boot path is built |
| CMD_DHCP, CMD_TFTPBOOT, FEC_MXC, PHY_FIXED | Real DHCP/TFTP over the XZ's fixed RMII host link |
| NET_RETRY_COUNT=1, ARP_TIMEOUT=1000 | Bounded retries; the boot command sets a 60 s DHCP period and a 2 s × 10 TFTP stall limit, after the hub's bounded 20 s link wait |
| OF_BOARD_SETUP | Add the delivery-source word after FIT verification |
| SYSRESET, SYSRESET_WATCHDOG, IMX_WATCHDOG; WATCHDOG_AUTOSTART disabled | Standard WDOG1 internal reset for failure return; the timer is idle during U-Boot operation |
| WDOG1 started at Linux preparation (60 s) | A hang after kernel entry resets to A. Once started it cannot be stopped: the kernel or supervisor must service it, and kexec targets inherit it |
| CMD_SAVEENV, ENV_IS_IN_NAND, flash BBT, BOOTCOUNT_LIMIT disabled | No automatic environment, BBT or counter writes |

Explicit upstream NAND write/erase commands still exist: this is not hardware
write protection. Boot tests independently trap writes in the model. Install
tests allow only manifest-declared erase blocks for the installation phase,
then restore the all-write guard against a frozen installed baseline.

## Warm selection and cold return

The ROM selector is SRC_GPR10[30], at 0x020d8044. It survives an internal warm
restart and clears on power-on. It is neither an environment variable nor a
kernel-bank selector. Modern U-Boot clears it in early board initialization,
after ROM finishes loading and before display setup.

`xs bootloader arm` prepares a script in RAM. The selector is applied only when
`xs bootloader restart` executes the named Linux restart. A power cycle before
that restart boots stock A. A power cycle afterwards also selects A, while B
and its FCB metadata stay installed. A crash before modern U-Boot consumes the
bit can keep B selected across warm restarts; this is not universal rollback.

[Secondary delivery](secondary-trial.md) defines the combined installation and
round-trip tests. Their stock endpoint is a loader prompt with a synthetic
manual environment. The controller's actual environment tries network before
NAND; reaching stock A does not prove stock application startup. The full raw
NAND comparison applies to the prepared/installed baseline, with no host restore.

## Local TFTP publication

The local server and catalog are owned by `../xzii-services`. A published name
identifies immutable bytes and its recorded check. `xs image add`, `xs image check`
and `xs select` publish and select the package; the server advertises the
selected boot file through its existing network interface; the loader's
`contract.json` (in its build) names that file, `xdj/boot.itb`.
Selection alone neither loads Linux nor writes NAND.

Modern U-Boot accepts FIT only, and the shared packager makes nothing else. The
stock-A legacy route (`xdj/boot.img`, a legacy multi-image) is retired: both loader
copies on the unit are modern. The installation cases reach recovery through a
modern loader's DHCP/TFTP of `xdj/boot.itb`. From stock A's prompt they select
copy 2 through SRC_GPR10; the loader-B cases start from the unit's state (modern
A, previous B). `auto-tftp-missing` still offers a bootable FIT under the router's
DHCP file name only, to show B asks for its own.
Hardware and emulator packages share kernel/root inputs but carry their own
explicit DTBs and identities. Physical switch/FEC behavior remains a separate
qualification from the model's native FEC delivery.
