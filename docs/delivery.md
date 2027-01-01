# Delivery and persistence

Linux packaging has one spec and manifest, described in [packaging](packaging.md).
Loader-update packaging and controller delivery belong to
[services](../../zlktr-services/docs/packaging.md). The current qualification is
indexed by [validation.json](../reference/validation.json); the unit's state is in
[status](status.md), and how it got there, step by step, in [cutover](cutover.md).

| Mechanism | Stages | Code |
|---|---|---|
| ROM/NAND loader | Reset → FCB/DBBT → first IVT/plugin → DDR → ROM body copy → second IVT → U-Boot | board plugin.S/ddr-*.inc; upstream mx6_plugin.S; xzboot contract.py and nand.py |
| Loader B installation | Repeated capture → ROM/BCH admission → bound package → B erase/program/readback → FCB 3/2/1/0 → whole-region comparison | xzboot bootcopy.py and nand.py; services image/bootloader.py and delivery/bootloader.py; zlktr-xz recovery/mtd.zig |
| Secondary entry | RAM arm script → RESTART2 secondary → masked GPR10[30] → internal watchdog reset → ROM/B → early selector consumption | services delivery/bootloader.py; zlktr-xz recovery/reboot.zig and recovery DTS; U-Boot xdj_xz.c |
| Automatic TFTP | The unit's address from the factory record when one reads (else the processor's fuses, else random) → DHCP for the address, the boot server from the answer to the loader's class → FEC/TFTP of `xdj/boot.itb` at 0x18000000 → FIT hashes → Linux | board boot.c and ethernet.c; upstream networking and bootm; services TFTP server |
| NAND kernel | Read selected bounded slot → FIT hashes → Linux | rehearsal.py diagnostic tests; upstream NAND driver/commands; production slot installer/policy remains separate work |
| Recovery kexec | Admit Linux payload → storage preflight → hashed RAM staging → load/recheck/execute → changed boot ID/identity | services delivery/{kexec,quiesce}.py; xzboot recovery.py |

## Boot policy

The bootloader environment is RAM-only. The board reads the factory environment
region only to obtain a CRC-checked, valid unicast MAC, the unit's own address. It imports no saved boot
commands. Booting does not depend on that record: with none, the Ethernet driver takes the address in
the processor's fuses, and with none there a random locally administered one, and the console says which. The random one is drawn from the loader's tick count at that moment, a few hundred to a thousand values: two units without a record and without a fused address can draw the same. A unit with its record, as this one has, never uses it.
A one-second interruptible countdown always starts the boot command. The LAN switch's ports (all eight: a cable in any jack) are given up to 5 s for a link first (it comes up 2.2 to 2.4 s after the loader starts, measured on the unit with build 97c90f7b-ab on 2026-12-10, and 1.87 s with build 0c45dcf8 on 2026-12-24, both from `/bootstage`; with no cable the release started from kernel_a at 7.3 s, measured when only port 0 was read. Port 6 is the board's own USB-LAN adapter, not a jack; whether it reports link with nothing plugged in has not been measured, and if it does, a start with no cable runs the 10 s DHCP wait instead: not measured yet, and owed ([status](status.md))); with no link
(`xz_link=down`) the network step is skipped and the slots are read at once (`XZ_NETWORK_SKIPPED`).
Otherwise DHCP and then the TFTP fetch run as two steps, each one's end recorded in `/bootstage`
(with the link's: `lan link up`, `dhcp done`, `tftp done`). The network's DHCP server supplies the address only. The boot server is whichever station
answers the loader's own DHCP broadcast with a boot server's answer: the loader names itself
by the vendor class `zlktr.loader` (option 60), and a reply that gives no address and names
a server (proxyDHCP, `CONFIG_SERVERIP_FROM_PROXYDHCP`) sets the server; the lease's own
server and file fields are not read, so the network's router need know nothing of the unit
or of what serves it. Services' `xs serve` gives that answer on the development host. The
answer is taken from the broadcast until the lease is bound, and the loader waits 100 ms
past the first offer for it; with none there is no server, the fetch ends at once
(`serverip not set`) and the slots are read (the `auto-server-missing` case: a lease, a
bootable FIT on the network's own file server, and no boot server). B asks for its own file,
`xdj/boot.itb`; stock A asks its lease's server for the legacy `xdj/boot.img`. Services
serves each name from its own selection, so a FIT never reaches A and the TFTP log names
the requesting loader. DHCP is given 10 s (it answers 1.1 to 1.4 s after the link on the unit), resending at most 4 s apart (U-Boot checks the window only when it resends); the TFTP server's address then gets five ARP tries a second apart, since one try missed transient gaps on the unit's wireless relay; the fetch asks for 1468-byte blocks and a window of 16 blocks per acknowledgement (the 3.9 MB recovery in 3.0 to 7.1 s on the unit, against 28 s one block at a time), and each block may stall 2 s, ten times. The loader verifies the FIT's
kernel, DTB and initramfs, or kernel and DTB alone for a release that mounts its root
from flash (proven by the release suite), and uses its complete packaged command line,
adding `zlktr.source=tftp`. If DHCP, the transfer or the FIT fails, it reads the kernel
slots (`xzslot a|b`, board boot.c): A, then B on a plain start; B, then A when a restart
named the second copy, which is how recovery in B is asked for. The build's
`contract.json` records both orders. Each read takes the FIT header and
exactly its `totalsize`, skipping bad blocks only inside that slot. The slot's FIT
is booted with the same hash checks, adding `zlktr.source=nand-b` or `nand-a`. If
all fail, a loader entered as secondary resets to primary A, but only when copy
1's header (its IVT at 0x400 in the first page) reads back intact. One entered
as primary (modern U-Boot in loader A's copy) stops at its console
(`XZ_PRIMARY_STOPPED`), and so does one that the ROM started after rejecting
copy 1's header. The ROM sets the persistent-secondary bit on that fallback
too, so a reset would just fall back again, an endless loop (found by
`loader-a-faults`, a cut during copy 1's header erase).
The unit holds an A-first build in each copy ([status](status.md)),
the release in kernel_a and recovery in kernel_b; slot and loader-copy packages and their
restores are made and written as [cutover](cutover.md) records.

| Setting | Purpose |
|---|---|
| ENV_IS_NOWHERE | No persistent environment backend |
| BOOTDELAY=-1 | The compiled default; board policy always sets RAM bootdelay=1 with its boot command |
| FIT, FIT_VERBOSE, SHA256, SUPPORT_RAW_INITRD | One verified kernel/DTB(/initramfs) bundle |
| NET_RETRY_COUNT=5, ARP_TIMEOUT=1000 | Five ARP tries, 1 s apart, for the TFTP server (also scales TFTP's default count, which the boot command overrides) |
| LEGACY_IMAGE_FORMAT disabled | Modern U-Boot accepts FIT only; bootm is the FIT command too |
| BOOTM_LINUX enabled; BOOTM_ELF/PLAN9/RTEMS/VXWORKS and CMD_ELF disabled | Only our Linux boot path is built |
| CMD_DHCP, CMD_TFTPBOOT, FEC_MXC, PHY_FIXED | Real DHCP/TFTP over the XZ's fixed RMII host link |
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

The installation and round-trip cases of the recovery suite ([testing](testing.md)) exercise
this selection from captured ROM reset.

## Local TFTP publication

The local server and catalog are owned by `../zlktr-services`. A published name
identifies immutable bytes and its recorded check. `xs image add`, `xs image check`
and `xs select` publish and select the package; the server answers the loader's
DHCP broadcast as its boot server and serves the selected boot file; the loader's
`contract.json` (in its build) names that file, `xdj/boot.itb`.
Selection alone neither loads Linux nor writes NAND.

Modern U-Boot accepts FIT only, and the shared packager makes nothing else. The
stock-A legacy route (`xdj/boot.img`, a legacy multi-image) is retired: both loader
copies on the unit are modern. The installation cases reach recovery through a
modern loader's DHCP/TFTP of `xdj/boot.itb`. From stock A's prompt they select
copy 2 through SRC_GPR10; the loader-B cases start from the unit's state (modern
A, previous B). `auto-tftp-missing` still offers a bootable FIT under the DHCP
server's file name only, to show B asks for its own.
Hardware and emulator packages share kernel/root inputs but carry their own
explicit DTBs and identities. Physical switch/FEC behavior remains a separate
qualification from the model's native FEC delivery.
