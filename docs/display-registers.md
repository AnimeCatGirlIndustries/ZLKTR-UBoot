# Loader B display: register sequence

Traced from source at xz-uboot ee18af66 (the display path is unchanged since); written for xz-emu's IPU1 model, which B and the kernel are the first clients of. Board file: u-boot/board/pioneerdj/xdj_xz/display.c.
Upstream driver: u-boot/drivers/video/imx/ (ipu_common.c, ipu_disp.c, ipu_clk_legacy.c,
mxc_ipuv3_fb.c). CONFIG_CLK is off, so the legacy IPU clock path (IPU_CLK_LEGACY) is the one built.
Values are computed for B's mode, assuming reset-0 registers that store what is written.

IPU1 control base = 0x02400000 + 0x00200000 = **0x02600000** (ipu_regs.h:52, imx-regs.h:127):
CM 0x02600000, STAT 0x02600200, IDMAC 0x02608000, DP 0x02618000, DI0 0x02640000,
DI1 0x02648000, DC 0x02658000, DMFC 0x02660000, CPMEM 0x02700000, DC_TMPL 0x02780000.

Mode: 800x480, pixclock 33333 ps (30 MHz), hfp/hbp 40/40, hsync 48, vfp 13, vbp 29, vsync 3,
h_total 928, v_total 525 (61.58 Hz), FB_SYNC_EXT. Output RGB666 (18-bit SPWG), DI0, LVDS0.

## 0. Board, before the video device (display.c)

Order in xz_display_init (display.c:116):
1. :63 (from board_early_init_f) select_ldb_di_clock_source(PLL5, PLL5): upstream mx6 clock.c,
   CS2CDR ldb_di0/1_sel -> 0 (PLL5), via its glitch-free MMDC_CH1 parent switch.
2. :122 pads: GPIO_9 -> PWM1_OUT 0x1b0b0, CSI0_MCLK -> GPIO5_IO19 0x1b0b0.
3. :123-127 GPIO5_IO19 requested, output low (GPIO5 DR bit 19 = 0, GDIR bit 19 = 1).
4. :130 CCGR4 |= PWM1 gate. :132 pwm_disable (PWMCR EN clear).
5. :133-136 pwm_init/pwm_config (drivers/pwm/pwm-imx.c): PWMCR = 0x01c20001 once enabled
   (CLKSRC ipg_high, DOZEEN|WAITEN|DBGEN), PWMPR 3298 (50 us at 66 MHz), PWMSAR 2115 (the tree's default level 1184 of 3300, a duty of 2116 / 3300, truncated; a kernel with the same tree writes the same).
6. xz_display_clocks :72-104:
   - :82 ANADIG PLL_VIDEO_CLR = ENABLE|POWERDOWN|BYPASS|DIV_SELECT|POST_DIV_SELECT
   - :85 PLL_VIDEO_SET = DIV_SELECT 35; :86 NUM = 0; :87 DENOM = 1; :88 PMU_MISC2 clear [31:30]
     (post /4 path) -> 24 MHz * 35 / 4 = 210 MHz
   - :89 **poll PLL_VIDEO LOCK (bit 31), 10 ms timeout**; failure -> display off
   - :93 PLL_VIDEO_SET = ENABLE
   - :95 enable_ipu_clock (mx6 clock.c:1349): CCGR3 |= 0x3 (IPU1 core)
   - :96 CCGR3 |= LDB_DI0 gate; :97 CSCMR2 |= LDB_DI0_IPU_DIV (/7 -> 30 MHz)
   - :98 CHSCCDR ipu1_di0_clk_sel = 3 (LDB_DI0)
   - :101 IOMUXC_GPR2 = 0x201 (LVDS ch0 enabled on DI0, DI0 VSYNC active low)
   - :103 IOMUXC_GPR3 clear LVDS0_MUX_CTL (LVDS0 from IPU1 DI0)
7. :142 uclass_first_device_err(UCLASS_VIDEO) -> the driver sequence below.

## 1. ipu_probe (ipu_common.c:245)

- :300 ipu_reset (:221-231): SRC_SCR 0x020D8000 RMW set bit 3 (SW_IPU_RST); **poll bit 3 self-clear,
  10000 x 1 us**; timeout -> probe fails -ETIMEDOUT.
- :305 pixel_clk[0] parent = ipu_clk (legacy :217-228): RMW DI0_GENERAL 0x02640000 clear bit 20;
  R DI0_BS_CLKGEN0 0x02640004 (any value tolerated). :306 same for DI1 (0x02648000/0x02648004).
- :309 ipu_clk enable: CCGR3 0x020C4074 |= 0xC.
- :317 W IPU_MEM_RST 0x026000DC = 0x807FFFFF; :318 **poll bit 31 self-clear, 10 ms**; timeout -> fail.
- ipu_init_dc_mappings (ipu_disp.c:721): 5 clears + 15 configs, each RMW of DC_MAP_CONF_VAL[n]
  (0x02658144+4n) then DC_MAP_CONF_PTR[n] (0x02658108+4n). Finals: PTR0 0x14830820,
  PTR1 0x2D4920E6, PTR2 0x000039AC; VAL0..7 0x0FFF07FF 0x05FC17FF 0x11FC0BFC 0x17FF0FFF
  0x04F807FF 0x0FF80AFC 0x0DFC05FC 0x000015FC. Map 1 (RGB666, used) = ptr entries 3/4/5,
  offsets 5/11/17, mask 0xFC.
- :327-330 W 0: INT_CTRL_5 0x0260004C, _6 0x02600050, _9 0x0260005C, _10 0x02600060.
- ipu_dmfc_init (ipu_disp.c:47): DMFC_IC_CTRL 0x0266001C = 0x2; WR_CHAN 0x02660004 = 0x90;
  WR_CHAN_DEF 0x02660008 = 0x202020F6; DP_CHAN 0x0266000C = 0x9694; DP_CHAN_DEF 0x02660010 = 0x2020F6F6.
- :336 IDMAC_CH_PRI_1 0x02608014 = 0x18800000 (23, 27, 28).
- :339 IPU_DISP_GEN 0x026000C4 = 0x00600000.
- :342 ipu_clk disable: CCGR3 &= ~0xC. (IDMAC_CONF is never written.)

## 2. mxcfb_probe (mxc_ipuv3_fb.c:467)

- :502 CCGR3 |= 0xC.
- :505 global alpha (ipu_disp.c:1215-1234): RMW DP_COM_CONF 0x02618000 clear 0x2; RMW
  DP_GRAPH_WIND_CTRL 0x02618004 [31:24] = 0x80; RMW DP_COM_CONF |= 0x4; RMW SRM_PRI2 0x026000A4 |= 0x8.
- :506 colour key: RMW DP_COM_CONF clear 0x8; RMW SRM_PRI2 |= 0x8.
- framebuffer allocated and zeroed (below); mxcfb_set_par: disable/uninit are no-ops (masks 0).

## 3. ipu_init_channel MEM_BG_SYNC (ipu_common.c:385): IDMAC 23, DP sync BG, DC ch 5, DI0

- :404 R IPU_CONF.
- ipu_dp_init (ipu_disp.c:398): R DP_COM_CONF; RMW clear CSC_DEF 0x300 (RGB->RGB, no coefficients);
  RMW SRM_PRI2 |= 0x8.
- ipu_dc_init(5, 0, 0) (:505): RMW DC_RL_CH5 halves (0x02658064+4*(evt/2)): NL (5,3), EOL (6,2),
  NEW_DATA (7,1), others 0 -> RL0 0x05030000, RL1 0, RL2 0x602, RL3 0, RL4 0x701.
  DC_WR_CH_CONF_5 0x0265805C = 0x2; DC_WR_CH_ADDR_5 0x02658060 = 0; DC_GEN 0x026580D4 = 0x84.
- :462 W IPU_CONF = read | 0x660 (DP_EN, DI0_EN, DC_EN, DMFC_EN).

## 4. DI0 clock (ipu_disp.c:795-832, legacy)

- No DI parent rate set (di_parent NULL); two udelay(10000).
- :821 pixel_clk[0] parent = ldb_clk (fixed 30,000,000 Hz, CFG_SYS_LDB_CLOCK): RMW DI0_GENERAL
  set bit 20 (DI_CLK_EXT) -> 0x00100000; R DI0_BS_CLKGEN0.
- set_rate (legacy :177-191): **DI0_BS_CLKGEN0 0x02640004 = 0x10** (div 16/16 = 1);
  DI0_BS_CLKGEN1 0x02640008 = 0x00010000. udelay(5000).

## 5. DI0 waveforms (ipu_init_sync_panel, ipu_disp.c:930-1177)

- DI0_DW_GEN_0 0x02640058 = 0 then RMW -> 0x300; DI0_DW_SET3_0 0x02640118 = 0x00020000.
- :939 R DI0_GENERAL (must still hold 0x00100000; it is written back at :1164).
- Counters (SW_GEN0_n 0x0264000C+4(n-1), SW_GEN1_n 0x02640030+4(n-1), then RMW STP_REP half):
  1 internal HSYNC: 0x1CF90000 / 0x10000000; 2 HSYNC: 0x1CF90001 / 0x30601000;
  3 VSYNC: 0x10620000 / 0x30062000; **DI0_SCR_CONF 0x02640170 = 524**;
  4 active lines: 0x00030103 / 0x08000000, STP_REP1 0x0264014C high = 480;
  5 active pixels: 0x000102C1 / 0x0A000000, STP_REP2 0x02640150 low = 800.
- counters 6-9 GEN0/GEN1 = 0; RMW STP_REP2 &= 0xFFFF; STP_REP3 0x02640154 = 0; STP_REP9 0x02640158 = 0.
- DC microcode (ipu_dc_write_tmpl): WROD map 1 wave 0 sync 5 at words 5/6/7:
  0x02780028 = 0x00010885, 0x0278002C = 0x380; 0x02780030 = 0x00010845, 0x02780034 = 0x380;
  0x02780038 = 0x00010805, 0x0278003C = 0x380.
- :1164 DI0_GENERAL = 0x00100000; :1166 DI0_SYNC_AS_GEN 0x02640054 = 0x4002;
  :1169 RMW DI0_POL 0x02640164 -> 0x10; :1177 DC_DISP_CONF2_0 0x026580E8 = 800.

## 6. CPMEM channel 23 and DMFC (ipu_init_channel_buffer, ipu_common.c:811)

- 64-byte memcpy to 0x027005C0..0x027005FF:
  word 0: d3 0x027005CC = 0xE0001800, d4 0x027005D0 = 0x00077C63 (FW 799, FH 479, BPP code 3 = 16 bpp);
  word 1: d0 0x027005E0 = fb_base >> 3 (EBA0), d1 = 0, d2 0x027005E8 = 0x00E3C000,
  d3 0x027005EC = 0xF2C18FC0, d4 0x027005F0 = 0x00082CA0 (NPB 15, PFS 7 interleaved RGB,
  SL 1599, WID 4/5/4/7, OFS 0/5/11/16 = RGB565).
- RMW DMFC_GENERAL1 0x02660014 clear bit 20.
- R IDMAC_CH_PRI_1 bit 23 set -> RMW CPMEM 0x027005E8 -> 0x20E3C000 (high priority).
- RMW IPU_CH_DB_MODE_SEL0 0x02600150 clear bit 23; W IPU_CUR_BUF_0 0x0260023C = 0x00800000.

## 7. Enable (ipu_enable_channel, ipu_common.c:865)

- **RMW IDMAC_CH_EN_1 0x02608004 |= 0x00800000** (channel 23 only).
- R DC_WR_CH_CONF_1 0x0265801C; if bit 2 is 0, W |= 0x4.
- RMW DC_WR_CH_CONF_5 |= 0x80 -> 0x82.
- pixel clock enable: RMW IPU_DISP_GEN |= 0x01000000 (DI0_COUNTER_RELEASE) -> 0x01600000.
- **Nothing sets IPU_CH_BUF0_RDY (0x02600268).** U-Boot has no select_buffer. Scan-out has to
  follow from IDMAC_CH_EN bit 23 + IPU_CONF + DI0 counter release, yet the real unit shows the frame.
  Model what the RM says happens with BUF0_RDY clear and CUR_BUF set; I have not proven it.

Then video_fill(0xf81f) + video_sync: RAM and cache only (solid RGB565 magenta). Then
display.c:160 pwm_enable (PWMCR EN), :164-172 GPIO5_IO19 high 2 ms, low 50 ms, high.
Stage "magenta visible" is marked at :176.

## What B depends on

(2) **Where B fails closed.** On a machine without an IPU model the probe still succeeds: SRC_SCR bit 3 and
MEM_RST bit 31 already read clear, and PLL5 LOCK reads set. The first refusal is display.c:148,
B's own gate: `DI0_BS_CLKGEN0 == 16 && DI0_SCR_CONF == 524 && IDMAC_CH_EN_1 bit 23`. A machine
whose IPU does not store these reads 0: B logs "Display: initialization failed (-19); backlight off"
and leaves GPIO5_IO19 low and the PWM disabled. The rehearsal (xzboot/rehearse.py inspect_board)
expects that dark path on a machine without xz-emu's IPU model and the lit path, with an all-magenta
ipu1 screendump, on one with it.

(3) **What B checks before calling the display up:** only the two self-clearing polls (SRC_SCR
bit 3, MEM_RST bit 31), PLL_VIDEO LOCK, and the gate at :148, which tests three stored values
(a device that merely stores writes passes it). No DC_STAT, INT_STAT or frame-end wait on the
init path. The read-modify-writes whose read-back matters: DI0_GENERAL (bit 20), STP_REP2 (800),
DC_MAP_CONF_*, DC_RL_CH5, DC_WR_CH_CONF_5, IPU_DISP_GEN, IPU_CONF, IDMAC_CH_EN_1, DP_COM_CONF,
DP_GRAPH_WIND_CTRL, SRM_PRI2, DMFC_GENERAL1, DB_MODE_SEL0, CPMEM 0x027005E8, DC_WR_CH_CONF_1 bit 2.

(4) **Framebuffer.** It is allocated by the video uclass at the top of RAM, 1 MiB aligned. The
size is reserved at bind as 1920*1080*4 = 0x7E9000, and the panel uses 800*480*2 = 0xBB800 of it.
On the unit it is **0x4F800000**: the kernel logs `reserved mem: 0x4f800000..0x4ffeffff (8128 KiB)
nomap ... framebuffer@4f800000`. In memory the format is RGB565, little-endian 16 bpp, stride 1600,
single buffer, zeroed by the driver, then filled with 0xF81F.
Handing it to Linux (board boot.c, ft_board_setup): only when B's display came up (xz_display_active),
upstream fdt_simplefb_enable_and_mem_rsv fills the kernel tree's disabled /chosen/framebuffer node
(reg = base and size, width 800, height 480, stride 1600, format "r5g6b5", status "okay"; its clocks
are the kernel tree's) and adds a no-map reserved-memory entry. VIDEO_IPUV3_HANDOFF
(arch/arm/mach-imx/cpu.c:255-262) skips ipuv3_fb_shutdown, so IPU1, DI0, LDB, PLL5, PWM1 and
GPIO5_IO19 keep running through the kernel jump. Without it, shutdown would wait up to 50 ms for
DP_SF_END (INT_STAT_15 bit 3), then clear PROG_TYPE, DI0_COUNTER_RELEASE, IDMAC_CH_EN 23, IPU_CONF
and CCGR3[3:2].

Not written anywhere on B's path: IDMAC_CONF, IC, DMFC_RD_CHAN, FS_PROC/DISP_FLOW, IDMAC_WM/LOCK/BNDM.
