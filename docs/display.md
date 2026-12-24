# Main-screen bring-up

The loader brings the main screen up in `board_late_init()`, before a kernel is loaded: the
panel's mode, its clocks and the backlight from the board tree, a solid magenta frame, the
backlight lit after ten whole frames of it (the loader's own count, in its companion tree).
Every kernel variant takes the running display over (simpledrm holding the tree's
simple-framebuffer clocks, then imx-drm). Seen on the unit: the hand-over held in recovery
and release (2026-12-06); with the backlight after one frame, white before the picture from
power-on (2026-12-23, below). Ten frames has not been seen on the unit.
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
| Backlight | the panel's `backlight` link to the `pwm-backlight` node, through U-Boot's `simple-panel` and `pwm_backlight` drivers: `pwms` (PWM1, 20,000 ns), `brightness-levels` with `num-interpolated-steps`, `default-brightness-level`, `enable-gpios`, its pin group | levels 248 down to 0 (the PWM is the IS31BL3555's current trim: the light falls as the duty rises), default 89 = duty 64 %, PWM1 846 of 1318 counts |
| When the backlight comes on | the panel node's `backlight-after-frames`: after the picture is in memory, the next end of frame (IPU1, channel 23) starts a whole frame, then that many complete frames are scanned (each wait with a deadline of three frame periods; a display that does not scan stays dark). Then the backlight node: the PWM trim at the default level, the node's `post-pwm-on-delay-ms`, then `BL_EN` | 1 whole frame (the board tree's count), PWM1 to 64 %, 200 ms, `BL_EN`. The 200 ms is the loader's own, in its companion tree, measured (below) |
| Framebuffer | | RGB565, 800×480×2 bytes; video-uclass reservation near the top of RAM |

U-Boot's `pwm_backlight` gained, as Linux's driver has them, `num-interpolated-steps`, the
duty as a level over the table's largest level (so a falling table works), and
`post-pwm-on-delay-ms` with Linux's default of none (this board's loader tree gives 200). Its i.MX PWM driver takes the clock rate from `mxc_get_clock` when
there is no clock framework, as its legacy path does. PWM1's clock gate is set by the board,
since this loader has no clock framework.

### The gap between the trim and the enable: measured, not to be shortened

The backlight's LED driver is an IS31BL3555; PWM1 is its current trim and `BL_EN` its enable.
From a cold power-up the part lights very bright for a frame or two when it is enabled soon
after the trim starts. A part that has already run (a restart with the power kept) re-enables
at the level. What was tried on the unit, the owner watching the loader's magenta frame:

| Date | Build | `BL_EN` after the trim starts | From a cold start |
|---|---|---|---|
| 2026-12-06 | 902229b8 | 0 ms | very bright with a line across, then settled |
| 2026-12-06 | 38d05757 | 10 ms | the same |
| 2026-12-06 | between 97b8ea2f and cf54e799 | one frame, and one whole frame | the same |
| 2026-12-06 | 97b8ea2f | 200 ms | clean |
| 2026-12-23 | 97c90f7b-ab | 0 ms, lit after 1 frame of the picture | white for a frame or two, dark for a frame, then the magenta; a restart with the power kept: no white |
| 2026-12-24 | 0c45dcf8 | 0 ms, lit after 10 frames of the picture | a frame or two of white or garbage, then the magenta, at a cold start and at a wake from standby; a restart with the power kept: clean |

Two wrong turns are on record so they are not taken again. On 2026-12-06 commit 496d2792
removed the 200 ms, reading the bright start as a kernel's clock clean-up seconds later (a
kernel that bound no display driver stopped the IPU1, LDB and PWM1 clocks at 0.51 s; that was
real, a separate fault, and is closed: every kernel variant drives the display). On 2026-12-23
the white at a cold start was read as the panel needing more frames of signal, and the count
went from one to ten; ten changed nothing, and the count is the board tree's one again. How
many frames of the picture precede the light does not matter to this; the time between the
trim and the enable does.

So `post-pwm-on-delay-ms = <200>` in the loader's companion tree is a measured value. It is
not shortened or removed without the owner watching a cold start on the unit, and
`xzboot check` refuses a build whose compiled backlight node carries less. It is the loader's
alone: Linux takes over a backlight that is running and does not enable it from cold.
Not yet seen on the unit: this build (the 200 ms after one whole frame of the picture).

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
