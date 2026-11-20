# Complete board device tree

The U-Boot board description contains the complete xzii XDJ-XZ board DTS, imported
by [tree.py](../xzboot/tree.py). The import preserves every definition, directive
and pin assignment; it removes comments that describe xzii's Linux build workflow.
Source/destination hashes and coverage are in
[device-tree.json](../reference/device-tree.json).

```sh
uv run xzboot import-tree
uv run xzboot build
uv run xzboot check
uv run xzboot test
```

The imported tree covers **22 SoC overrides, 17 pin groups, 197 pad assignments and
all 14 NAND partitions**. It includes display/backlight, GPIO LEDs, audio/SSI/AUDMUX,
SDMA, all four panel/jog/mixer SPI buses, FEC/RMII, NAND, I2C peripherals/PMIC,
touchscreen, USB hubs/controllers, UART and USDHC.

The [companion DTSI](../u-boot/arch/arm/dts/imx6q-xdj-xz-u-boot.dtsi) is the home for
U-Boot differences: UART/pins available before relocation, IPU selection and
removal of Linux bootargs from the control tree. The kernel project's tree for the
package supplies the complete Linux command line. Hardware pin descriptions are not maintained in a second
handwritten minimal tree.

The SoC base includes come from the pinned U-Boot tree. Import admission checks
the complete board data against xzii; building checks compatibility with those
includes. The kernel receives the distinct, hash-pinned Linux DTB from the
package spec, compiled against its own kernel sources.

`xzboot check` also decodes the actual U-Boot DTB, compares every pin cell with
the imported assignments, and compares every partition name/offset/size with
the captured controller layout. It checks early UART availability and removal
of inherited bootargs. The report lives at build/checks/device-tree.json.

| Device coverage | U-Boot use |
|---|---|
| UART, GPIO/pinctrl, FEC fixed RMII link | Enabled drivers; prompt and real modeled FEC/TFTP exercised |
| NAND partitions and pads | Complete description present; GPMI initialization still uses upstream non-DT MXS path and board setup |
| IPU/LVDS/PWM/backlight | Board display sequence uses mapped values; hardware scanout unqualified |
| Audio, microcontroller SPI, I2C peripheral functions, USB, USDHC | Described for completeness; not claimed as operational U-Boot delivery/features |

A complete tree is not evidence that every driver is enabled. New device support
must use its node, have a stated boot/delivery purpose and pass appropriate tests.

