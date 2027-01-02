# Complete board device tree

The loader's board description is the kernel project's XDJ-XZ tree
(`../xz-linux/arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts`), imported whole by
[tree.py](../xzboot/tree.py): every definition and pin assignment is kept and only comments
are removed. The source's path, both hashes and the coverage are in
[device-tree.json](../reference/device-tree.json); `xzboot check` fails when the kernel's
tree has moved on, so the loader never runs a tree the kernel has corrected.

```sh
uv run xzboot import-tree
uv run xzboot build
uv run xzboot check
```

The import covers 30 SoC overrides, 18 pin groups, 205 pad assignments and the kernel's
7 partitions (boot, bb1, env, kernel_a, kernel_b, ubi, bbt), which must tile the chip and
leave the loader regions as read from the unit
([hardware-audit.json](../reference/hardware-audit.json)). The [companion DTSI](../u-boot/arch/arm/dts/imx6q-xdj-xz-u-boot.dtsi)
holds the only U-Boot differences: UART before relocation, IPU1 only, the ramoops
reservation, the reboot watchdog, and no Linux bootargs in the control tree (the package's
own tree supplies them).

`xzboot check` decodes the compiled U-Boot DTB and compares every pin cell with the
imported assignments and every partition with the captured layout.

## What the loader takes from the tree

A described node is not a driver. This is what the compiled loader does with each part of
the tree, checked against its configuration (`build/xdj-xz*/.config`):

| Part of the tree | In the loader |
|---|---|
| `iomuxc` `pinctrl-0` = `hoggrp` (the parked and spare pads at the board's pulls) | **Applied.** `CONFIG_PINCTRL_FULL`: the pin controller's default state is selected after its probe (`drivers/core/device.c`), which every boot does early for UART1 |
| Every other group's GPIO-mode pins: the lines beside the microcontrollers' buses (`ERP_REQ`, `ERP_CONT`, `ERP_WRITE`, `PNL_REQ`, `PNL_CONT` in `ecspi4grp`), the SPI chip selects, `USBAHUB_xRST`, and the audio links' eight pads at rest (`audmuxrestgrp`) | **Applied** in `board_init` from the compiled tree's cells ([xdj_xz.c](../u-boot/board/pioneerdj/xdj_xz/xdj_xz.c), `xz_tree_gpio_pads`). Without it they keep the SoC's reset setting (a 100k pull-up) through the ROM and the loader, and `ERP_CONT` and `PNL_CONT` read asserted. Function pads (SPI) are left to the drivers that use them. The audio pads are off the links before this (the next row): here they get their mux again and their pad control, with the output driver off on the six that only receive |
| `audmuxgrp`, the audio links' eight pads | **Taken off the links** by the loader's first code, the plugin the ROM runs before it loads the rest ([plugin.S](../u-boot/board/pioneerdj/xdj_xz/plugin.S)). A restart with no ordered stop (a panic, the watchdog) keeps the pads' functions and puts the audio mux back to its defaults (both read on the unit at the kernel's probe of the mux; the values and the date are in the kernel project's audio spec, "The links through a restart"). By the reference manual those defaults drive the mixer DSP's clocks and deck 1's data while the outputs' mute is open. The kernel puts the pads back once its routes are written. Left: the ROM's own time before the plugin. Case `audio-pads`, which counts the plugin's write of each pad and `board_init`'s |
| `uart1grp`, `enetgrp` | Applied when those devices probe |
| `backlightgrp` | **Applied** when the `backlight` node's driver probes; the board code sets neither pad |
| `gpmi_nandgrp`, the LAN switch reset pad | Not used: the board code sets these pads itself ([xdj_xz.c](../u-boot/board/pioneerdj/xdj_xz/xdj_xz.c), [ethernet.c](../u-boot/board/pioneerdj/xdj_xz/ethernet.c)), to the same values the tree has (checked 2026-12-05) |
| GPIO hogs (`usb-a-hub-rst` gpio3_31, `lan-switch-rst` gpio4_31, both output-high) | **Applied**: `CONFIG_GPIO_HOG`, when the loader probes gpio3 and gpio4. The board code also drives `LANHUB_xRST` high before the switch's set-up |
| PMIC and its rails | Not used: no I2C, `DM_PMIC` or `DM_REGULATOR`. The loader runs on whatever the PMIC holds. After a warm or watchdog reset that is Linux's choice (VGEN1 to 4 and 6 off, which feed only test points); the loader was shown to boot by TFTP that way on the unit |
| `backlight` (`brightness-levels <3300 0>`, default 1184) | **Used**: U-Boot's `pwm_backlight` driver takes the period, the levels and the default from it ([display](display.md)) |
| Audio, microcontroller SPI, I2C peripherals, USB, USDHC, LEDs | Described for completeness. The loader has no SPI, I2C or audio code beyond putting the audio links' pads at rest, and drives no audio pin, link or microcontroller line |

## Board findings the loader follows

Each comes from the kernel project's tree commits, which cite the service manual's
schematics and the four microcontrollers' firmware reads (the kernel project, 2026-12-05).

| Finding (xz-linux commit) | What the loader does |
|---|---|
| The backlight PWM is the IS31BL3555's current trim (APWM): the light falls as the duty rises; stock's settings 5 to 0 are duties 0, 36, 64, 83, 92, 96 % (`7fae3aea0f9a`) | PWM1 at the board's default level 1184 of 3,300, a duty of (3300 - 1184) / 3300 = 64 %, stock's setting 3, at 20 kHz. A kernel with this tree writes the same period and duty at its default, so the hand-over changes nothing. Diagnostic boots require PWM1 at that duty |
| One rising edge on `BL_EN` starts the LED driver (`cfecc046ffe2`) | U-Boot's pwm-backlight from the tree's node, asked once by the board after whole frames of the picture (`backlight-after-frames`, 1): the trim, 200 ms (the loader's own `post-pwm-on-delay-ms`), then one edge on `BL_EN`. Why 200 ms: [display](display.md#when-the-light-comes-on) |
| The pads' pulls as the board has them: ECSPI1 spares, `ERP_REQ`, `ERP_WRITE`, `ERP_CONT`, `PNL_CONT` (an asserted input of a microcontroller under the old pull-up), `PNL_REQ`, the jogs' ready lines (`dcf51bbc73a4`) | Applied from `hoggrp` at every boot, from the loader on, instead of the old pulls |
| The LAN switch runs only while gpio4_31 is driven high (4.7k pull-down, `4084bb76d358`) | Driven high before the switch is set up |
| The first USB-A redriver is not fitted; nothing holds its reset (`449e6e562c05`) | The loader never drove it |
| The SoC's watchdog output and ONOFF end at test points; the SoC's reset is the PMIC's and the power controller's (`9fc1378030b2`) | A WDOG1 reset is a reset of the SoC alone: the PMIC and the power controller do not see it (below) |

## The power controller across a reset

From the controller's firmware read (xz-linux `xz/docs/mculink/spec/power-controller.md`):
it has no time-out on its link, so the loader's seconds of silence, network wait included,
never make it mute, reset or power down; it does not see a warm or watchdog reset; and once
it has released the analogue mute nothing the SoC sends closes it again, short of a power-down.
So a restart through the loader passes with the outputs as the last release left them, and
the loader cannot quiet them: it has no line to the mute. Restarts at the unit are made with
headphones off and the level down.

## How it is checked

Every diagnostic boot, from captured ROM reset on xz-emu (v20261205-12 and later, which models
all 590 IOMUXC registers with the reference manual's reset values), reads the pad registers
back at the loader's prompt and requires the value the compiled tree implies for each: the
whole of the groups the loader applies or sets in board code, and every GPIO-mode pin of the
others, as U-Boot's i.MX pin controller writes them (mux mode with SION, pad control, input
select): 352 registers, each written by the loader. It also requires the pin controller and
`hoggrp` probed, both hog lines driven high, and PWM1 at the default duty. The emulator does
not model what a pull does to a line; that is the board's, read by the kernel project's
`pads.py --check` on the running unit.
