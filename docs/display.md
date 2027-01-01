# Main-screen bring-up

The loader brings the main screen up in `board_late_init()`, before a kernel is loaded: the
panel's mode, its clocks and the backlight from the board tree, a solid magenta frame, and the
backlight lit by the board alone once a whole frame of it has been scanned, its trim running
200 ms before its enable. Every kernel variant takes the running display over (simpledrm
holding the tree's simple-framebuffer clocks, then imx-drm). Seen on the unit: the hand-over
held in recovery and release (2026-12-06). Up to build 0c45dcf8 the panel was lit before the
picture and showed white at a cold start (below). Build 0f33bab8 lights it after the picture
and came up clean on the unit at two power-ons and a wake from standby (2027-01-01).
Jog displays use separate controllers and are outside this change.

## Source and sequence

The sources are the kernel's
[board-values.md](../../xz-linux/xz/docs/kernel/notes/board-values.md),
[XZ device tree](../../xz-linux/arch/arm/boot/dts/nxp/imx/imx6q-xdj-xz.dts), and the imported
[vendor board file](../vendor/linux-display-reference/arch/arm/mach-mx6/board-mx6q_sabresd.c).
[display-source-map.json](../reference/display-source-map.json) records their
hashes. The board values distinguish captures from stock-source findings and
remaining Linux assumptions; they do not establish that this U-Boot port works
on the panel.

Every value below is the board tree's (the kernel project's, imported whole), read when the
loader starts; the board code holds no copy. Linux reads the same nodes.

| Setting | From the tree | Today's value |
|---|---|---|
| Mode | the panel node's `panel-timing` (`panel-lvds`), decoded by `ofnode_decode_panel_timing` | 800×480, 30 MHz, porches 40/40 and 29/13, sync 48 and 3: 928×525, 61.6 Hz |
| VSYNC polarity | `panel-timing` `vsync-active` | active low (GPR2 `0x201`) |
| Video clock | `clock-frequency`: PLL5 = 7 × 4 × the pixel clock, an integer multiple of 24 MHz, or the panel is refused | PLL5 840 MHz (×35), / 4, LDB / 7 → 30 MHz |
| Path | `ldb` `lvds-channel@0` | IPU1 DI0 → LVDS0, 18 bits |
| Backlight | the panel's `backlight` link to the `pwm-backlight` node, through U-Boot's `simple-panel` and `pwm_backlight` drivers: `pwms` (PWM1, 50,000 ns: 20 kHz), `brightness-levels` with `num-interpolated-steps`, `default-brightness-level`, `enable-gpios`, its pin group | 3,300 levels, one for each count of the PWM's 66 MHz clock in a period (the PWM is the IS31BL3555's current trim: the light falls as the duty rises), default 1184 = duty 64 %: period register 3298, sample 2115. 20 kHz is the lowest the LED driver's sheet allows; the owner chose it on the unit on 2027-01-01 ([below](#the-backlights-frequency)) |
| When the backlight comes on | once, from the board's code and nowhere else (the IPUv3 probe's own lighting is configured off: `CONFIG_VIDEO_IPUV3_PANEL_BACKLIGHT`). The panel node's `backlight-after-frames`: after the picture is in memory, the next end of frame (IPU1, channel 23) starts a whole frame, then that many complete frames are scanned (each wait with a deadline of three frame periods; a display that does not scan stays dark). Then the backlight node: the PWM trim at the default level, the node's `post-pwm-on-delay-ms`, then `BL_EN` | 1 whole frame (the board tree's count), PWM1 to 64 %, 200 ms (the loader's own, in its companion tree, measured, below), `BL_EN`. From the signal's start to the light: the fill, one to two frames, 200 ms |
| Framebuffer | | RGB565, 800×480×2 bytes; video-uclass reservation near the top of RAM |

U-Boot's `pwm_backlight` gained, as Linux's driver has them, `num-interpolated-steps`, the
duty as a level over the table's largest level (so a falling table works; the product in 64 bits), and
`post-pwm-on-delay-ms` with Linux's default of none (this board's loader tree gives 200). Its i.MX PWM driver takes the clock rate from `mxc_get_clock` when
there is no clock framework, as its legacy path does. PWM1's clock gate is set by the board,
since this loader has no clock framework.

### White at a cold start: what lit the panel, and the 200 ms

Up to build 0c45dcf8 the panel was not lit where this document said. U-Boot's IPUv3 driver
lights panel 0 at the end of its own probe, as scanout starts and before anything is drawn
(`mxc_ipuv3_fb.c`, whenever a panel driver is configured). Since the display came from the
tree through U-Boot's panel driver (64f296b9, 2026-12-06) that call ran first: the PWM, the
node's delay, `BL_EN`, over a cleared frame on a panel whose signal had just begun. The board's
own lighting after `backlight-after-frames` came second, on a backlight already on. So the
frame count never decided when the light came on, with one frame or with ten, and every trial
below measured the time from the start of the signal (and of the trim) to the light.

What the owner saw on the unit from a cold start, watching the loader's first frame. A restart
with the power kept was clean throughout.

| Date | Build | From the signal and the trim starting to `BL_EN` | Seen |
|---|---|---|---|
| 2026-12-06 | 902229b8 (the board's own code, one edge) | not known (before 64f296b9: the probe's order does not apply) | very bright with a line across, then settled |
| 2026-12-06 | 2d258634 (the board's own code; stock's pulse: high 2 ms, low 50 ms, high) | not known | no record |
| 2026-12-06 | 38d05757 | 10 ms | very bright with a line, then settled |
| 2026-12-06 | 97b8ea2f | 200 ms | clean |
| 2026-12-06 | 4a0a9170-ab, e62b23e5 | none (the frame count was believed to gate it) | recorded clean once (66e8b67f), and as very bright with a line (98cdb7e0): the two records disagree |
| 2026-12-06 | cf54e799 (an enable pulse timed from the part's switching clock) | about 52 ms | very bright with a line (2957a6e1) |
| 2026-12-06 | ec1fed2c (the trim held at no current from probe, `BL_EN`, then the trim set) | none | no record |
| 2026-12-06 | 58680191-ab | none | recorded clean warm and cold (8b632adf; carried unchanged in [status](status.md) when 97c90f7b-ab was written on 2026-12-11, with no observation of that date) |
| 2026-12-23 | 97c90f7b-ab | none | white for a frame or two, dark for a frame, then the magenta |
| 2026-12-24 | 0c45dcf8 (frame count ten) | none | a frame or two of white or garbage, then the magenta, at a cold start and at a wake from standby |
| 2027-01-01 | 0c45dcf8 | none | white at a start with the power off before it, hours before the write of 0f33bab8 |
| 2027-01-01 | 0f33bab8 (lit by the board alone, after one whole frame of the picture) | 200 ms, after the frame | clean to magenta at two power-ons and a wake from standby |

What the record supports: with no time or tens of milliseconds between the signal's start and
the light, a cold start shows a bright or white first frame or two; with 200 ms it was clean.
Two causes fit and the trials do not separate them: the panel needs that long on a valid signal
before it shows the picture, or the LED driver (IS31BL3555; PWM1 is its current trim, low
meaning full current, and it sits low from the backlight's probe until the PWM starts) needs
its trim running that long before `BL_EN`. Build 0f33bab8 gives both their time, the light only
after a whole frame of the picture and the trim 200 ms before the enable, and came up clean.

Wrong turns, on record so they are not taken again:

- 66e8b67f (2026-12-06) removed the 200 ms ("no fixed delay anywhere") on the belief that the
  frame count gated the light. It did not: the IPUv3 probe had already lit the panel.
- 496d2792 (2026-12-06) read the bright start as a kernel's clock clean-up seconds later (a
  kernel that bound no display driver stopped the IPU1, LDB and PWM1 clocks at 0.51 s). That
  fault was real and separate, and is closed: every kernel variant drives the display.
- fdb1e933 (2026-12-23) raised the loader's frame count from one to ten, reading the white as
  the panel needing more frames. Ten changed nothing, for the reason above; the count is the
  board tree's one again.

So two things are held by checks. `post-pwm-on-delay-ms = <200>` in the loader's companion
tree is a measured value: it is not shortened or removed without the owner watching a cold
start on the unit, and `xzboot check` refuses a build whose compiled backlight node carries
less. And `xzboot check` refuses a build whose configuration lets the IPUv3 probe light the
panel. The host display test requires the board to ask for the light once, after the frames,
and never to turn off a backlight it did not turn on (the driver's off path runs its enable
first, a pulse on a line held low since probe). Linux takes over a running backlight and does
not enable it from cold, so all of this is the loader's.

### The backlight's frequency

Three settings were run on the unit, the owner watching, on 2026-12-31 and 2027-01-01, by writing
PWM1's period and sample registers from Linux, at 36 %, full, 10 % and 1 %, in a fade up and
down, and halving from 1 % to dark. The brightness has one level for each count of the clock.

| Period | Frequency | Levels | |
|---|---|---|---|
| 20,000 ns | 50 kHz | 1,320 | the frequency up to build 64ac92ac, which had 248 levels |
| 50,000 ns | 20 kHz | 3,300 | **chosen**: the lower end of the LED driver's 20 kHz to 1 MHz |
| 992,900 ns | 1.007 kHz | 65,531 | below the driver's range |

At 20 kHz the owner saw a smooth fade, no flicker, no drops or wash-out, and heard no whine.
No lowest lit level was noted for any setting, and nothing was noted of the other two.

With 65,531 levels U-Boot's driver overflowed 32 bits and lit the panel at 3 % duty, near full
current. The product and the interpolation are in 64 bits since, and a host test
(`tests/test_display.py`) holds the duty at every resolution.

### Against the stock firmware

Based on analysis of the vendor's kernel source and the installed stock kernel, checked on
2026-12-24. The stock loader does not light the screen: its display path is compiled out. The
stock kernel lights it during its built-in driver start, in this order:

1. The backlight PWM starts at its driver's start: PWM1, 20,000 ns, 64 % duty: the duty
   this loader sets, at 50 kHz where it now runs at 20.
2. The LVDS bridge and the framebuffer start, and the vendor's logo is drawn.
3. Fourteen unrelated driver starts later, a hook the vendor placed by position ("for
   adjustment the timing to turn on LCD backlight") raises `BL_EN` with a pulse commented as the
   IS31BL3555's erratum: high, 2 ms, low, 50 ms, high. Nothing lowers the line afterwards.

So in stock the trim runs long before the enable, and the light comes after the picture is on
the panel; the wait between picture and light is a place in a list, not a stated time, and the
stock kernel prints no times, so no figure for it exists. The LED driver's datasheet
(preliminary) asks for the trim before the enable when trimming down, gives "several
milliseconds" from the trim to the current following it, 3 to 4 ms of LED detection at
power-up and then a soft start of no stated length, and a full shutdown after `BL_EN` is low
for about 33 ms, so stock's 50 ms low makes its second edge a restart with the trim already
running. It has no figure near 200 ms, and the erratum's own text is not held. No datasheet for
the panel module is held, so no "valid signal to backlight" time is known.

This loader against that:

| | Stock kernel | This loader |
|---|---|---|
| Trim before enable | yes, from the PWM driver's start | yes, 200 ms |
| Light after the picture | yes, after the logo and fourteen more driver starts | yes, after a whole frame of the magenta, and the 200 ms |
| The enable | the erratum pulse: 2 ms high, 50 ms low, high | one rising edge |

The order agrees. The difference is the enable itself: one edge here, the pulse there. One edge
200 ms after the trim was seen clean on this unit (2026-12-06), and one edge starts the driver
from off with the display running (the kernel's record). Stock's pulse was tried here only
while the panel was being lit before the picture (builds 2d258634 and cf54e799), so it has not
been tried in its right place. It is not needed: with one edge, build 0f33bab8 was clean at
two power-ons and a wake from standby, the owner watching (2027-01-01).

The upstream glitch-avoiding LDB parent switch runs in `board_early_init_f()`,
before UART/NAND setup, because it temporarily gates shared clock parents. The
late hook decodes the tree's panel timing, probes the panel (which probes the backlight,
holding its enable line low and the PWM stopped), sets the video PLL and LVDS routing
from the timing, and probes IPUv3. It checks the programmed DI divider,
vertical total and IDMAC channel enable before drawing. `video_fill()` fills the
800×480 framebuffer with RGB565 `0xf81f` (red 31, green 0, blue 31), and
`video_sync()` flushes it before the backlight comes on. This is the requested
solid magenta frame: no bitmap asset, file load or text overlay is needed.
Serial remains the interactive console.

The GPIO, video, fill/sync and PWM error paths return to normal boot with the
backlight disabled where the hardware APIs permit it. An absent IPU returning
zero cannot be treated as ready. PLL lock and IPU reset waits have deadlines;
the upstream early CCM parent-switch handshake still needs separate timeout
qualification. This is not a claim that every display-related wait is bounded.

## Driver adaptations

Four upstream driver files change, recorded in
[upstream-delta.json](../reference/upstream-delta.json):

- Legacy i.MX6 PWM derives timing from the live PERCLK rate. At the earlier
  stock Linux capture's 22 MHz it produces period register 438 and sample 282; at
  66 MHz it produces 1318 and 846. It does not change the shared timer clock.
- IPUv3 propagates software-reset failure and bounds the internal memory-reset
  wait instead of continuing or spinning indefinitely.
- IPUv3 shutdown waits at most 50 ms for frame end, then forces display off.
  The emulator exposed an indefinite wait here during the first Linux handoff;
  the stopped CPU was in `ipu_dp_dc_disable()` waiting for an absent interrupt.
- The framebuffer driver propagates setup failures and scans the same single
  buffer that the video uclass clears and draws. Previously buffer zero pointed
  one frame beyond that address, while this interface has no page-flip callback.

The test derives framebuffer and relocation addresses from `bdinfo`. Both must
remain above the Linux boot allocation window ending at `0x20000000`, with the
framebuffer inside the 1 GiB bank. Addresses depend on the current build.

## Linux takeover and evidence limits

B hands the lit frame to Linux. `CONFIG_VIDEO_IPUV3_HANDOFF` (a local upstream
change in `arch/arm/mach-imx/cpu.c`) skips upstream's IPUv3 shutdown in
`arch_preboot_os()`, and neither Linux hook turns PWM1 or the backlight enable
off. At the jump IPU1 scans DI0 through IDMAC 23 / DC 5, PLL5 gives 210 MHz
(LDB /7 = 30 MHz), CS2CDR selects PLL5, CHSCCDR selects ldb_di0, IOMUXC GPR2 is
0x201 and GPIO5_IO19 is high. After a display fault the panel was already off.

`ft_board_setup` calls upstream's `fdt_simplefb_enable_and_mem_rsv()`, active
only while B's video is: it completes the kernel tree's disabled
`/chosen/framebuffer` node (reg, 800×480, stride 1600, `r5g6b5`, status okay)
and adds a no-map `framebuffer` reservation over U-Boot's video memory. The
node's clocks (IPU1, IPU1_DI0, LDB_DI0, PWM1) are the kernel project's; its
simpledrm holds them until imx-drm binds, and its clock init, IPU probe and LDB
probe keep a running display (xz-linux 439d162 onward). The physical handover,
including any blink at the program's first mode set, is unverified.

[stage.c](../u-boot/board/pioneerdj/xdj_xz/stage.c) hands the loader's timeline
to Linux as `/bootstage`. Four records (`magenta visible`, `handover`,
`ipu running`, `kernel jump`) each carry U-Boot's microsecond timer and the raw
SNVS LP SRTC count. That 32 kHz counter keeps running across the jump, so the runtime can
place the records on its own clock, including zImage decompression. `board_init`
starts the counter when it is stopped (one volatile LPCR write); `snvs-lpcr` and
`snvs-srtc-enabled-by-loader` record its state. The emulator check reads them from
Linux; with no panel there, `magenta visible` stays empty.

`uv run xzboot check` compiles the actual board hook with hardware API doubles. It checks
frame preparation before illumination, the mode and the PLL divider from the imported tree's panel timing, the backlight on once after the flush, a panel left
lit through the jump after success and dark after each of 12 injected failures. The actual video-uclass fill function is also compiled
to check all 384,000 magenta pixels, untouched boundary sentinels and sync/damage
requests. Isolated functions from the actual driver sources are
also compiled to check live-clock PWM arithmetic, the scanout buffer address and
software-reset timeout. These are host tests, not a panel emulator.

B's complete IPU/LDB/PWM register sequence, with what it waits on and what it hands Linux, is in [display registers](display-registers.md). xz-emu models IPU1 (registers, resets, scan-out of channel 23 as the QEMU
display "ipu1"), IOMUXC GPR2/GPR3 and PWM1, and has no virtio display. The
rehearsal lets the machine decide. With the IPU model, every B prompt must log the
lit line, drive GPIO5_IO19 high, leave IPU1 scanning channel 23 (conf 0x660,
cha-en bit 23) with frames advancing, and give an 800x480 all-magenta screendump
of ipu1; each case records the IPU and PWM1 state (`display.ipu`, `display.pwm`).
Without the model, B must fail closed with GPIO5_IO19 low. The CCM values and
framebuffer/RAM bounds are checked either way. The utility suite's emulator tree
keeps the display path on, so B fills /chosen/framebuffer and the display case
follows the frame through simpledrm to imx-drm's takeover; the diagnostic and
recovery emulator trees have no framebuffer node and B reports no handover.

Read-only research on 2026-11-18 found the running Linux DRM mode and clock tree
consistent with 800×480, totals 928×525 and 30 MHz. The captured PWM1 parent was
66 MHz and its brightness policy is 200/248. These observations support the
timing selection and dynamic PWM arithmetic; they do not test this U-Boot's
scanout or backlight start. See [status](status.md).

Remaining display acceptance is a register/scanout/PWM model or physical test,
correct panel colors and timing, the enable waveform, first-frame latency and
Linux takeover. The observed magenta frame establishes visible loader output;
it does not establish successful utility startup or a boot-time improvement.
Solid magenta is sufficient for the requested first visible frame; it does not
distinguish a red/blue swap or reveal scanout edges.
