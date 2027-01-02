# Board port

The port builds U-Boot v2026.10, pinned by [upstream.json](../reference/upstream.json).
[source.py](../xzboot/source.py) checks the archive and inventories the allowed
delta in [upstream-delta.json](../reference/upstream-delta.json).

The vendor's loader, which the DDR set-up is taken from and checked against, is
U-Boot 2009.08 from the package "Pioneer DJ XDJ-XZ GPL source 1.23"
([the vendor's page](https://www.pioneerdj.com/en/support/open-source-code-distribution/gpl-lgpl-source-code/)),
archive `pioneerdj_xdj_xz.tar.bz2`, 262,362,199 bytes, SHA-256
`65167c7ced90ee94becd631978b471d8741cba0e7830c6743e54badf4e3c7806`. Two of its files are kept here
unmodified, in [vendor/ddr/](../vendor/ddr/): `flash_header.S` and `mmdc_calibration.S` of
`board/freescale/mx6q_sabresd`.

| Area | Implementation |
|---|---|
| Board | xdj_xz_defconfig, TARGET_XDJ_XZ, board/pioneerdj/xdj_xz |
| CPU/RAM | i.MX6Q; one 1 GiB bank at 0x10000000; reject unexpected MMDC geometry |
| DDR | Embedded ROM plugin: 85 ordered vendor writes, five calibration attempts and fixed-value fallback |
| ROM interface | Upstream i.MX6 plugin ABI, revision-specific API selection, dual IVTs, cache/MMU teardown and explicit copy-status check |
| Console | UART1 on CSI0_DAT10/11, 115200 baud; serial remains the interactive console |
| NAND | Upstream GPMI/MXS with XZ pads, 66 MHz ENFC clock and upstream gate erratum sequence; BCH8/512 and marker swapping |
| Ethernet | Upstream FEC, XZ RMII pads/internal 50 MHz reference and fixed 100/full link; stock RTL8309M hub release, Ext0 forcing and a link wait on every port ([below](#the-stock-loaders-board-set-up)) |
| Device tree | Complete imported kernel board description plus a U-Boot companion DTSI |
| Linux | One FIT, delivered by NAND or TFTP; target Linux DTB from the package specification, bootargs from that DTB |
| Display | IPU1 DI0/LVDS0, 800×480 at 30 MHz; one RGB565 frame, magenta or, after a word for recovery, amber, PWM1 and one rising edge on GPIO5_IO19 ([display](display.md)) |
| Environment | RAM only; the unit's address from the CRC-checked factory record; no saved commands or automatic persistent BBT/boot counters |
| Restart selection | Early board init takes and clears SRC_GPR10[30] and the word in bits 4:2 after ROM loading, so a start of copy 2 returns to copy 1 at its next restart and a word counts for one start ([architecture](architecture.md#the-word-a-restart-leaves)) |

[Architecture](architecture.md) has the boot policy; [device tree](device-tree.md)
distinguishes full description coverage from enabled drivers.

## The stock loader's board set-up

The captured stock loader A is Pioneer's GPL U-Boot 2009.08 built with
`CONFIG_PDJ=3`: its binary contains the LAN-hub (`CONFIG_PDJ_RMII_LANHUB`)
strings and none of the `CONFIG_PDJ==2` USB-B hub code. The published GPL
`config.mk` says `CONFIG_PDJ=2`, so the binary, not that file, identifies the
XZ build. Every XZ-specific action of that build and its counterpart here:

| Stock action | Source | Here |
|---|---|---|
| ENET pads, GPR1 ENET_CLK_SEL, ENET PLL 50 MHz, ENET clock gate | `enet_board_init` | `board_interface_eth_init` |
| Release LAN hub reset GPIO4_IO31 at board init | `enet_board_init` | `xz_lanhub_release` from `board_init`; value before direction, avoiding stock's brief low drive |
| Force hub Ext0 (SoC port) to RMII: MDIO 3 reg 16, MAC page 17, bits 2:0 = 3 | `rmii_lanhub_init`, every `fec_init` | `board_phy_config`, once at FEC probe, with readback |
| Force Ext0 ability nway off, link up, 100/full, no pause: MDIO 8 reg 16, MAC page 0, low byte 0x0f | same | same |
| Wait up to 20 s for link on `lanhub_host_port` (0), after restarting its autonegotiation | `setFecDuplexSpeed` | Bounded 5 s wait for a link on any of the switch's eight ports, through the hub's PHY-page accessor; autonegotiation is not restarted |
| Report port 6 abilities (`usblan_port_half=0`, no write) | `set_usblan_port_half` | Omitted: read-only report |
| BOOTP up to 100 tries; 100 µs delay before each TFTP ACK | `CONFIG_NET_RETRY_COUNT`, `net/tftp.c` | 10 s DHCP, 2 s × 10 TFTP stall; no ACK delay |
| Debug red LED and all twelve key LEDs on | `setup_expio` | Not driven; the kernel's `gpio-leds` owns them in Linux |
| PFUZE100 VGEN5 (VDDHIGH_IN) 2.8 → 3.0 V after I2C bus recovery | `board_late_init` | Not set; the Linux DT allows 1.8–3.3 V and leaves the value |
| SNVS LPPGDR glitch value and LPSR clear, for later power-off | `board_init` | Not set |
| VDDSOC 1.2 V, VDDPU off, WDOG power-down disabled | generic `arch_cpu_init` | Upstream: VDDSOC 1.175 V, WDOG power-down disabled |
| DDR calibration report | `board_late_init` | Not printed; calibration runs in the plugin |

The USB-A hub is configured by the kernel, not by either loader.

## DDR source adaptation

[ddr.py](../xzboot/ddr.py) independently preprocesses the unmodified vendor table
with CONFIG_PDJ=3 and CONFIG_SD_PLUGINBOOT. The generated ddr-init.inc retains
repeated mode-register writes and their order.

The calibration instructions are checked against the vendor helper. The explicit
adaptations are:

- Local helper linkage and timeout constant; unused write leveling is not built.
- Stop after requesting watchdog reset if reset is delayed.
- Use i.MX6Q DQS pad addresses 0x020e05a8, 0x020e05b0, 0x020e0524 and 0x020e051c.
  The vendor helper's 0x4bc/0x4c0/0x4c4/0x4c8 offsets address i.MX6DL DQS pads,
  but display pads on Q. Preserve the XZ 0x38 drive setting and 0x7000 pull-up bits.
- Omit vendor debug writes to MMDC 0x440; the upstream wrapper owns ROM return.
- Propagate a failed ROM media-copy result after cache/MMU teardown rather than
  returning success and executing a partially loaded image.

The emulator executes the real plugin from NAND, but models calibration
completion. Electrical training, drive strength, cold starts and temperature
remain hardware acceptance items.

## Image contract

mkimage produces u-boot-dtb.imx with two IVTs. The first is at file offset zero;
the NAND firmware payload requires a 0x400-byte prefix. ROM initially loads
64 KiB into OCRAM at 0x00907000. The plugin requests the complete image in DDR
and returns the second IVT location.

[contract.py](../xzboot/contract.py) checks headers, pointers, plugin/main bytes,
the generated ELF entry, copy span, ROM page count and OCRAM/DDR bounds.
The initial load cannot overlap ROM page tables or stack. Image sizes and page
counts are derived from each build, never copied from the stock FCB.

The NAND fixture programs zero padding through the declared ROM extent so the
last page receives BCH parity. The captured ROM reports 0xf0 for a
successful copy and 0x33 for a failed one. The wrapper returns Boolean failure
when that copy fails; ROM downloader entry is observed for body-read failure.
Only header corruption has established automatic second-copy selection.

The ROM entry is derived from the built ELF. The [package memory contract](packaging.md)
defines kernel reservations, and every guest checks relocation and framebuffer
bounds. The [NAND layout](nand-strategy.md) defines physical placement. The .imx file is not itself an installable NAND image.

The complete board DT is the loader's control description. Linux receives its
own tree compiled for the selected kernel. The imported Linux bootargs are
removed from the U-Boot control tree; the package's own kernel tree supplies the command line.

