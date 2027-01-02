# The loader's display

The loader lights the main screen in `board_late_init()`, before a kernel is loaded: the
panel's mode, its clocks and the backlight from the board tree, a frame of one solid colour, and the
backlight once a whole frame of it has been scanned. The colour says which kernel the start asks for
first: magenta the release's, amber recovery's ([the word a restart leaves](architecture.md#the-word-a-restart-leaves)). Every kernel variant takes the running
display over (simpledrm, then imx-drm). On the unit it comes up clean to magenta at power-on
and at a wake from standby, and the hand-over holds (2027-01-01, build 0f33bab8). The jogs'
displays are not the loader's.

## The settings

Every value is the board tree's (the kernel project's, imported whole; its grounds are in
[board-values.md](../../xz-linux/xz/docs/kernel/notes/board-values.md)), read when the loader
starts. The board code holds no copy, and Linux reads the same nodes.

| Setting | From the tree | Today's value |
|---|---|---|
| Mode | the panel node's `panel-timing` (`panel-lvds`), decoded by `ofnode_decode_panel_timing` | 800×480, 30 MHz, porches 40/40 and 29/13, sync 48 and 3: 928×525, 61.6 Hz |
| VSYNC polarity | `panel-timing` `vsync-active` | active low (GPR2 `0x201`) |
| Video clock | `clock-frequency`: PLL5 = 7 × 4 × the pixel clock, an integer multiple of 24 MHz, or the panel is refused | PLL5 840 MHz (×35), / 4, LDB / 7 → 30 MHz |
| Path | `ldb` `lvds-channel@0` | IPU1 DI0 → LVDS0, 18 bits |
| Backlight | the panel's `backlight` link to the `pwm-backlight` node, through U-Boot's `simple-panel` and `pwm_backlight` drivers: `pwms` (PWM1, 50,000 ns: 20 kHz), `brightness-levels` with `num-interpolated-steps`, `default-brightness-level`, `enable-gpios`, its pin group | 3,300 levels, one for each count of the PWM's 66 MHz clock in a period (the PWM is the IS31BL3555's current trim: the light falls as the duty rises), default 1184 = duty 64 %: period register 3298, sample 2115. 20 kHz is the lowest the LED driver's sheet allows; the owner chose it on the unit on 2027-01-01 ([below](#the-backlights-frequency)) |
| When the backlight comes on | once, from the board's code and nowhere else (the IPUv3 probe's own lighting is configured off: `CONFIG_VIDEO_IPUV3_PANEL_BACKLIGHT`). The panel node's `backlight-after-frames`: after the picture is in memory, the next end of frame (IPU1, channel 23) starts a whole frame, then that many complete frames are scanned (each wait with a deadline of three frame periods; a display that does not scan stays dark). Then the backlight node: the PWM trim at the default level, the node's `post-pwm-on-delay-ms`, then `BL_EN` | 1 whole frame (the board tree's count), PWM1 to 64 %, 200 ms (the loader's own, in its companion tree, measured, below), `BL_EN`. From the signal's start to the light: the fill, one to two frames, 200 ms |
| Framebuffer | | RGB565, 800×480×2 bytes; video-uclass reservation near the top of RAM |

U-Boot's `pwm_backlight` has, as Linux's driver does, `num-interpolated-steps`, the duty as a
level over the table's largest level (so a falling table works; the product in 64 bits, which a
host test holds at every resolution), and `post-pwm-on-delay-ms`. Its i.MX PWM driver takes the
clock rate from `mxc_get_clock`, and the board sets PWM1's clock gate: this loader has no clock
framework.

## When the light comes on

What the owner saw of the loader's first frame at a cold start, by the time from the panel's
signal and the PWM starting to `BL_EN`. A restart with the power kept was clean throughout.

| Date | Build | Time | Seen |
|---|---|---|---|
| 2026-12-06 | 902229b8 | not known | very bright with a line, then settled |
| 2026-12-06 | 38d05757 | 10 ms | the same |
| 2026-12-06 | 97b8ea2f | 200 ms | clean |
| 2026-12-06 | 4a0a9170-ab, e62b23e5 | none | the records disagree: clean once, and very bright with a line |
| 2026-12-06 | cf54e799 | about 52 ms | very bright with a line |
| 2026-12-06 | 58680191-ab | none | clean |
| 2026-12-23 | 97c90f7b-ab | none | white, dark for a frame, then the magenta |
| 2026-12-24, 2027-01-01 | 0c45dcf8 | none | white or garbage, then the magenta |
| 2027-01-01 | 0f33bab8 | 200 ms, after a whole frame | clean at two power-ons and a wake from standby |

Without the 200 ms most cold starts were bright or white and some are recorded as clean; with it
none was anything but clean. Two causes fit and were not separated: the panel needs that long on a valid signal, or the LED driver
(IS31BL3555, whose current the PWM sets) needs its trim running that long before `BL_EN`. So the
loader gives both their time: the light only after a whole frame of the picture, and the trim
200 ms before one rising edge on `BL_EN`. Three things hold it:

- `post-pwm-on-delay-ms = <200>` in the loader's companion tree is a measured value. It is not
  shortened or removed without the owner watching a cold start on the unit, and `xzboot check`
  refuses a build whose compiled backlight node carries less.
- U-Boot's IPUv3 driver would light the panel at the end of its own probe, before anything is
  drawn. `CONFIG_VIDEO_IPUV3_PANEL_BACKLIGHT` is off, and `xzboot check` refuses a build with it
  on.
- The host display test requires the board to ask for the light once, after the frames, and
  never to turn off a backlight it did not turn on: the driver's off path runs its enable first,
  a pulse on a line held low since probe.

### The backlight's frequency

Three settings were run on the unit, the owner watching (2026-12-31 and 2027-01-01), at 36 %,
full, 10 % and 1 %, in a fade up and down, and halving from 1 % to dark. The brightness has one
level for each count of the clock.

| Period | Frequency | Levels | |
|---|---|---|---|
| 20,000 ns | 50 kHz | 1,320 | |
| 50,000 ns | 20 kHz | 3,300 | **chosen**: the lower end of the LED driver's 20 kHz to 1 MHz |
| 992,900 ns | 1.007 kHz | 65,531 | below the driver's range |

At 20 kHz the owner saw a smooth fade, no flicker, no drops or wash-out, and heard no whine.
No lowest lit level was noted for any setting, and nothing was noted of the other two.

The 20 kHz lasts past the loader only under a kernel whose tree has it, as both slots' kernel
does ([status](status.md)).

## The sequence

`board_early_init_f()` switches the LDB clock's parent without a glitch, before UART and NAND
are set up, because the switch gates shared clock parents. The late hook decodes the tree's panel timing,
probes the panel (which probes the backlight, its enable held low and the PWM stopped), sets the
video PLL and LVDS routing from the timing, and probes IPUv3. It checks the programmed DI
divider, vertical total and IDMAC channel enable before drawing. `video_fill()` fills the
800×480 framebuffer with RGB565 `0xf81f`, and `video_sync()` flushes it before the light.

The GPIO, video, fill, sync and PWM error paths return to a normal boot with the backlight off.
An IPU that is absent and reads zero is not taken as ready. PLL lock and IPU reset waits have
deadlines; the upstream early parent switch has none.

The upstream files that change are listed in
[upstream-delta.json](../reference/upstream-delta.json). Beside the backlight's two: IPUv3
passes a software-reset failure on and bounds the memory-reset wait; its shutdown waits at most
50 ms for a frame's end; and the framebuffer driver scans the buffer the video uclass clears
and draws.

## What Linux is handed

`CONFIG_VIDEO_IPUV3_HANDOFF` (a local change in `arch/arm/mach-imx/cpu.c`) skips upstream's
IPUv3 shutdown, and no hook turns PWM1 or the backlight enable off. At the jump IPU1 scans DI0
through IDMAC 23 / DC 5, PLL5 gives 210 MHz (LDB /7 = 30 MHz), CS2CDR selects PLL5, CHSCCDR
selects ldb_di0, IOMUXC GPR2 is 0x201 and GPIO5_IO19 is high. After a display fault the panel is
off and nothing is handed over.

`ft_board_setup` calls upstream's `fdt_simplefb_enable_and_mem_rsv()`, active only while the
loader's video is: it completes the kernel tree's disabled `/chosen/framebuffer` node (reg,
800×480, stride 1600, `r5g6b5`, status okay) and reserves U-Boot's video memory. The node's
clocks are the kernel project's.

[stage.c](../u-boot/board/pioneerdj/xdj_xz/stage.c) hands the loader's timeline to Linux as
`/bootstage`: seven records (`magenta visible`, `handover`, `ipu running`, `kernel jump`,
`lan link up`, `dhcp done`, `tftp done`), each with U-Boot's microsecond timer and the raw SNVS
LP SRTC count. That 32 kHz counter keeps running across the jump, so the runtime can place the
records on its own clock. `board_init` starts the counter when it is stopped; `snvs-lpcr` and
`snvs-srtc-enabled-by-loader` record its state.

## What is checked

- **On the host**, `xzboot check` compiles the board hook against hardware doubles: the frame
  before the light, the mode and PLL divider from the tree's timing, the light once after the
  flush, the panel lit through the jump after success and dark after each of 12 injected
  failures. The video uclass's fill, the PWM arithmetic, the scanout address and the
  software-reset timeout are compiled from the driver sources and checked too.
- **In the emulator**, every loader prompt must log the lit line, drive GPIO5_IO19 high, leave
  IPU1 scanning channel 23 with frames advancing, give an 800x480 screendump all of the start's colour (magenta, or amber after a word for recovery), and
  run PWM1 at the period and sample computed from the compiled tree. The framebuffer and
  relocation addresses must lie above the Linux boot window ending at `0x20000000`.
- **Not checked**: the panel's own timing margins, and whether red and blue are swapped (the
  magenta frame does not tell them apart; an amber one would).
