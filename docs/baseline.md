# Starting point — 2026-11-18

This records the import baseline and earlier source/capture evidence. The later
read-only controller audit, including the changed saved boot command, is in
[hardware-audit.json](../reference/hardware-audit.json) and [nand-strategy.md](nand-strategy.md).

## Source identity

The imported source is `xzii/sdk/XDJ-XZ/pioneerdj_xdj_xz/BUILD/u-boot-2009.08`,
from the vendor's GPL 1.23 package. Its bytes were compared with the original
`pioneerdj_xdj_xz.tar.bz2`; the full identity is in
[vendor-import.json](../reference/vendor-import.json).

The dormant `.gitsaved` directory identifies Freescale base commit
`27136f01709bf9189a97f048188337da00ac9781`. Relative to it, the packaged worktree
has **55 changed tracked files and 25 additional source files**. That commit is
not the identity of the Pioneer tree; use the import manifest and checksums.
The [delta inventory](../reference/vendor-delta.json) lists those files.
The packaged `patches/` directory is retained too.

The vendor build is `make_boot make NAND 3RD`: target `mx6q_sabresd_config`, with
`-DCONFIG_PDJ=3 -DCONFIG_FSL_ENV_IN_NAND`. The scripts name GCC 4.6.2 from
Freescale's Linaro toolchain and an LTIB installation. They have not been run here.
See [make_boot](../vendor/bsp/make_boot) and [ltib_common.sh](../vendor/bsp/ltib_common.sh).

The [2026-11-13 audit](../reference/uboot-audit-2026-11-13.json) observed installed
U-Boot `2009.08-svn2804`, built on 1 June 2023, on the firmware-1.25 unit.
The public GPL 1.23 source has not been demonstrated to reproduce that binary.
Its eight recorded source hashes and `make_boot` hash still match this import.
The hardware observations are historical; this session did not access the unit.

## Board and boot contract

Paths in the table are relative to `vendor/u-boot-2009.08/` unless linked elsewhere.

| Area | Evidence and consequence |
|---|---|
| SoC / RAM | i.MX6 Quad, 1 GiB at `0x10000000`. `include/configs/mx6q_sabresd.h` and `board/freescale/mx6q_sabresd/flash_header.S` contain the XZ memory branch. Preserve board-specific geometry, electrical settings and calibration when porting. |
| ROM handoff | The installed image uses two i.MX image vector tables and a DDR initialization plugin. The ROM first runs code in internal RAM, then loads U-Boot at `0x17800000`. The modern port must deliberately choose and qualify its ROM/plugin or SPL format. [Existing ROM analysis](../../xzii/docs/components/emulator/reference/boot-rom.md). |
| NAND | Prior captures identify 256 MiB raw NAND, 2,048-byte pages, 64-byte OOB, 128 KiB erase blocks; BCH strength 8 per 512 bytes and bad-block-marker swapping. FCB/DBBT ROM metadata and the data/ECC layout both matter. [Existing NAND evidence](../../xzii/docs/components/emulator/reference/nand/unit.md). |
| Boot copies | The prior audit found identical 232,088-byte images at NAND offsets 1 MiB and 2 MiB, inside the 3 MiB `boot` partition. A larger modern image needs an explicit layout and bad-block allowance; these offsets are evidence, not an installation recipe. |
| Environment | 128 KiB record searched within the 1 MiB region starting at 4 MiB. `common/env_nand.c` implements the vendor search; `common/env_common.c:set_default_env()` calls `saveenv()` for this variant. A bad environment can therefore trigger a write during ordinary startup. |
| Kernel slots | Vendor defaults read 7 MiB from A at 5 MiB or B at 15 MiB, each a 10 MiB partition. This is the old image contract, not a size budget for the new xzii image. `common/env_common.c`. |
| Network | FEC RMII with Realtek RTL8309N switch initialization over MDIO. `board/freescale/mx6q_sabresd/mx6q_sabresd.c`, `drivers/net/mxc_fec.c`, `rtk_api.c`, `rtl8309n_asicdrv.c`, `mdcmdio.c`. Generic SABRE SD Ethernet settings are insufficient. |
| Console / recovery | UART1, 115200. The old configuration has no USB mass-storage boot or netconsole. Its `download_mode` command is a ROM recovery path, whose physical usability must be established separately. [Audit](../reference/uboot-audit-2026-11-13.json). |
| Countdown | Header value is 3, but the Pioneer NAND default is `bootdelay=0`; the prior environment audit also reported 0. Removing a three-second countdown is not an established saving. |

The NAND evidence also records a discrepancy between the FCB's 113-page firmware
length and 114 occupied pages. Resolve the image-format interpretation before
using those fields to generate an installer.

## Main-screen display

`include/configs/mx6q_sabresd.h` defines `CONFIG_SPLASH_SCREEN` only when
`CONFIG_PDJ` is absent; the LCD/IPU/PWM options sit underneath it. Thus the XZ
configuration excludes that display path. A fresh host-preprocessor check confirms
this in [resolved-vendor-config.json](../reference/resolved-vendor-config.json).
Simply enabling it would select the
reference board's **1024×768** LVDS mode and its backlight setup.

The XZ's values come from the selected vendor Linux sources and xzii's recorded
board measurements:

| Property | Baseline |
|---|---|
| Active image | 800×480 |
| Pixel clock | 30 MHz; totals 928×525, approximately 61.58 Hz |
| Horizontal | Sync 48, back porch 40, front porch 40 |
| Vertical | Sync 3, back porch 29, front porch 13 |
| Display route | IPU1 DI0 to LVDS channel 0, 18-bit output; recorded LDB mapping is SPWG |
| Memory format | Recorded stock scanout is RGB565; framebuffer format and 18-bit wire format are distinct |
| Backlight | PWM1, 20,000 ns period (50 kHz), enable GPIO5_19; vendor default brightness 159 of 248 |
| Startup sequence | Vendor code raises enable, waits 2 ms, lowers it, waits 50 ms, then raises it for the IS31BL3555 erratum |

Source: [ldb.c](../vendor/linux-display-reference/drivers/video/mxc/ldb.c),
[board code](../vendor/linux-display-reference/arch/arm/mach-mx6/board-mx6q_sabresd.c),
and [kernel project board measurements](../../xz-linux/xz/docs/kernel/notes/board-values.md).

The current [kernel project DTS](../../xz-linux/arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts) carries those timings,
assigns LDB DI0 to the video PLL, and specifies the PWM and enable GPIO. Its panel
uses `jeida-18` while its LDB node uses `spwg` with width 18: check the effective
18-bit mapping through the drivers and with a color pattern when porting.
It explicitly leaves the vendor enable pulse unimplemented. Seamless takeover
therefore needs a joint U-Boot/Linux clock, framebuffer and backlight contract.

The jog displays have their own microcontrollers; this first display milestone is
the main LCD.

## xzii handoff and delivery

The inspected xzii checkout was `9fcb75108c32cf6eeb5d0d5c5656ef62481ac3e1`,
with Linux gitlink `7595a62d45ee1a2297eafa5f2ef5d0a45142d84d`.
The inspected xzii-services checkout was `e6e3b8f6eee4b64b9d30c6dce285975b5d86cd5c`.
These are inspection snapshots, not new dependency pins.

Stock U-Boot's delivery format is a legacy multi-image: zImage with an
appended DTB, followed by a compressed root archive. The shared packager retains
that explicit option for our recovery kernel when stock TFTP entry is needed.

Modern U-Boot accepts FIT only and passes an explicit DTB. Kernel, DTB, root and
command line come from one identified spec. Packaging and delivery belong to
xzii-services; [packaging](packaging.md) describes this port's admission and
[delivery](delivery.md) maps the handoffs.

The services runbook reports a **304-second emulator** DHCP failure path when
no server or cable is available. This is a useful failure-path measurement to
revisit, not a hardware boot-time result. No current power-to-screen or
power-to-ready baseline has been measured in this workspace.
