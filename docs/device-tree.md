# Complete board device tree

The loader's board description is the kernel project's XDJ-XZ tree
(`../xz-linux/arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts`), imported whole by
[tree.py](../xzboot/tree.py): every definition and pin assignment is kept and only comments
are removed. The source commit, both hashes and the coverage are in
[device-tree.json](../reference/device-tree.json); `xzboot check` fails when the kernel's
tree has moved on, so the loader never runs a tree the kernel has corrected.

```sh
uv run xzboot import-tree
uv run xzboot build && uv run xzboot build --slot-order ab --build build/xdj-xz-ab
uv run xzboot check
```

The import covers 30 SoC overrides, 17 pin groups, 197 pad assignments and the kernel's
7 partitions (boot, bb1, env, kernel_a, kernel_b, ubi, bbt), which must tile the chip and
leave the loader regions as captured. The [companion DTSI](../u-boot/arch/arm/dts/imx6q-xdj-xz-u-boot.dtsi)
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
| `iomuxc` `pinctrl-0` = `hoggrp` (the parked and spare pads at the board's pulls) | **Applied.** `CONFIG_PINCTRL_FULL`: the pin controller's default state is selected after its probe (`drivers/core/device.c`), which every boot does early for UART1. Every diagnostic boot requires `pinctrl@20e0000` and `hoggrp` probed (`dm tree`) |
| `uart1grp`, `enetgrp` | Applied when those devices probe |
| `backlightgrp`, `gpmi_nandgrp`, the LAN switch reset pad | Not used: the board code sets these pads itself ([display.c](../u-boot/board/pioneerdj/xdj_xz/display.c), [xdj_xz.c](../u-boot/board/pioneerdj/xdj_xz/xdj_xz.c), [ethernet.c](../u-boot/board/pioneerdj/xdj_xz/ethernet.c)), to the same values the tree has (checked 2026-12-05) |
| GPIO hogs (`usb-a-hub-rst`, `lan-switch-rst`) | Not applied: no `CONFIG_GPIO_HOG`. The loader drives `LANHUB_xRST` (gpio4_31) high itself, as the tree's hog does |
| PMIC and its rails | Not used: no I2C, `DM_PMIC` or `DM_REGULATOR`. The loader runs on whatever the PMIC holds. After a warm or watchdog reset that is Linux's choice (VGEN1 to 4 and 6 off, which feed only test points); the loader was shown to boot by TFTP that way on the unit |
| `backlight` (`brightness-levels <248 0>`, default 89) | Not used as a node (no `DM_PWM`); the board code writes the same duty, see below |
| Audio, microcontroller SPI, I2C peripherals, USB, USDHC, LEDs | Described for completeness. The loader has no SPI, I2C or audio code and drives no audio pin, link or microcontroller line |

## Board findings the loader follows

Each comes from the kernel project's tree commits, which cite the service manual's
schematics and the microcontrollers' firmware reads; the evidence is in
`../xz-vault/runs/xz-linux/` (the `20261205-dts-fill` renders and the four
`20261205-*-firmware-read` runs).

| Finding (xz-linux commit) | What the loader does |
|---|---|
| The backlight PWM is the IS31BL3555's current trim (APWM): the light falls as the duty rises; stock's settings 5 to 0 are duties 0, 36, 64, 83, 92, 96 % (`7fae3aea0f9a`) | PWM1 at the board's default level 89 of 248, a duty of (248 - 89) / 248 = 64 %, stock's setting 3. Linux writes the same duty at its default, so the hand-over changes nothing. Diagnostic boots require PWM1 at that duty |
| One rising edge on `BL_EN` starts the LED driver from off; stock's pulse is not needed (seen on the unit, `cfecc046ffe2`) | One rising edge after the frame is drawn; the 2 ms / 50 ms pulse is gone |
| The pads' pulls as the board has them: ECSPI1 spares, `ERP_REQ`, `ERP_WRITE`, `ERP_CONT`, `PNL_CONT` (an asserted input of a microcontroller under the old pull-up), `PNL_REQ`, the jogs' ready lines (`dcf51bbc73a4`) | Applied from `hoggrp` at every boot, from the loader on, instead of the old pulls |
| The LAN switch runs only while gpio4_31 is driven high (4.7k pull-down, `4084bb76d358`) | Driven high before the switch is set up, as before |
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

## Limits

xz-emu models the IOMUXC general-purpose registers only, so no test reads back the pad
values the loader writes; what is checked is that the pad group is applied and that the
compiled values are the tree's. A pad register model has been asked of the emulator project
(2026-12-05); when it lands, every boot compares the pads against the compiled tree.
