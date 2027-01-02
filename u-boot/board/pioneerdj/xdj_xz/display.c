// SPDX-License-Identifier: GPL-2.0+
/* Main LCD: the board tree (imx6q-xdj-xz.dts) and xz-linux xz/docs/kernel/spec (the backlight). */
#ifdef XZ_DISPLAY_HOST_TEST
#include "display_host.h"
#else
#include <bootm.h>
#include <dm.h>
#include <backlight.h>
#include <fdtdec.h>
#include <panel.h>
#include <dm/ofnode.h>
#include <linux/kernel.h>
#include <linux/math64.h>
#include <time.h>
#include <video.h>
#include <asm/gpio.h>
#include <asm/io.h>
#include <asm/arch/clock.h>
#include <asm/arch/crm_regs.h>
#include <asm/arch/imx-regs.h>
#include <asm/arch/mx6-pins.h>
#include <asm/arch/sys_proto.h>
#include <asm/mach-imx/iomux-v3.h>
#include <asm/mach-imx/video.h>
#include <linux/errno.h>
#include <linux/iopoll.h>
#include "ipu_regs.h"
#endif

#include "stage.h"
#include "start.h"

void xz_linux_watchdog_start(void);

/* Everything about the panel and its backlight is the board tree's (imx6q-xdj-xz.dts, the
 * kernel project's, imported whole): the panel node's panel-timing gives the mode and the pixel
 * clock; its backlight link gives U-Boot's pwm-backlight driver the PWM (PWM1, period), the
 * levels (falling: the PWM is the IS31BL3555's current trim), the default level, the enable
 * line, the pins. Linux
 * reads the same nodes, so it takes the running frame and backlight over unchanged.
 */
#define XZ_LDB_SERIAL 7			/* LVDS: seven bits a pixel clock */
#define XZ_PLL5_POST_DIV 4		/* PLL5 / 4 feeds the LDB (POST_DIV_SELECT 0, MISC2 0) */
#define XZ_PLL5_REF_HZ 24000000

#define XZ_MAGENTA 0xf81f	/* RGB565 31, 0, 31: the release's kernel first */
#define XZ_AMBER   0xfd20	/* RGB565 31, 41, 0: recovery's first */

static struct fb_videomode xz_mode;
static u32 xz_timing_flags;	/* the panel-timing's DISPLAY_FLAGS_* */
static struct udevice *xz_panel;
static ofnode xz_panel_node;
static u32 xz_settled_frames;
static bool display_ready;
static bool xz_lit;	/* the backlight's enable has been asked for */

void xz_display_early_init(void)
{
	/* Upstream's glitch-avoiding switch also handles the reset MMDC_CH1
	 * parent. Do this before serial/NAND use the temporarily gated parents.
	 */
	select_ldb_di_clock_source(MXC_PLL5_CLK, MXC_PLL5_CLK);
}

/* The mode from the tree's panel-timing, decoded once, before the clocks that need it. */
static int xz_panel_mode(void)
{
	struct display_timing t;
	ofnode panel = ofnode_by_compatible(ofnode_null(), "panel-lvds");
	int ret;

	if (xz_mode.pixclock)
		return 0;
	if (!ofnode_valid(panel))
		return -ENODEV;
	xz_panel_node = panel;
	ret = ofnode_decode_panel_timing(panel, &t);
	if (ret)
		return ret;
	if (!t.pixelclock.typ || !t.hactive.typ || !t.vactive.typ)
		return -EINVAL;
	xz_mode = (struct fb_videomode){
		.name = ofnode_get_name(panel),
		.xres = t.hactive.typ,
		.yres = t.vactive.typ,
		.pixclock = (u32)(1000000000000ULL / t.pixelclock.typ),
		.left_margin = t.hback_porch.typ,
		.right_margin = t.hfront_porch.typ,
		.upper_margin = t.vback_porch.typ,
		.lower_margin = t.vfront_porch.typ,
		.hsync_len = t.hsync_len.typ,
		.vsync_len = t.vsync_len.typ,
		.sync = FB_SYNC_EXT,
		.vmode = FB_VMODE_NONINTERLACED,
	};
	xz_timing_flags = t.flags;
	xz_mode.refresh = t.pixelclock.typ /
		((t.hactive.typ + t.hback_porch.typ + t.hfront_porch.typ + t.hsync_len.typ) *
		 (t.vactive.typ + t.vback_porch.typ + t.vfront_porch.typ + t.vsync_len.typ));
	return 0;
}

/* IPUv3's board hook: the tree's mode. */
int ipu_displays_init(void)
{
	int ret = xz_panel_mode();

	return ret ? ret : ipuv3_fb_init(&xz_mode, 0, IPU_PIX_FMT_RGB666);
}

/* PLL5 made from the tree's pixel clock: the LDB's serial clock is seven pixel clocks, PLL5 runs
 * at four times that, an integer multiple of the 24 MHz reference (27 to 54). A panel whose clock
 * this cannot make exactly is refused, not approximated.
 */
static int xz_display_clocks(void)
{
	struct mxc_ccm_reg *ccm = (struct mxc_ccm_reg *)CCM_BASE_ADDR;
	struct iomuxc *iomux = (struct iomuxc *)IOMUXC_BASE_ADDR;
	u64 pll = 1000000000000ULL / xz_mode.pixclock * XZ_LDB_SERIAL * XZ_PLL5_POST_DIV;
	u32 div, value;
	int ret;

	/* pixclock is in whole picoseconds: round the frequency back to the tree's Hz. */
	pll = DIV_ROUND_CLOSEST_ULL(pll, XZ_PLL5_REF_HZ) * XZ_PLL5_REF_HZ;
	div = pll / XZ_PLL5_REF_HZ;
	if (div < 27 || div > 54)
		return -ERANGE;
	writel(BM_ANADIG_PLL_VIDEO_ENABLE | BM_ANADIG_PLL_VIDEO_POWERDOWN |
	       BM_ANADIG_PLL_VIDEO_BYPASS | BM_ANADIG_PLL_VIDEO_DIV_SELECT |
	       BM_ANADIG_PLL_VIDEO_POST_DIV_SELECT, &ccm->analog_pll_video_clr);
	writel(BF_ANADIG_PLL_VIDEO_DIV_SELECT(div), &ccm->analog_pll_video_set);
	writel(0, &ccm->analog_pll_video_num);
	writel(1, &ccm->analog_pll_video_denom);
	clrbits_le32(&ccm->pmu_misc2, 3U << 30);	/* MISC2[31:30]: no further divider */
	ret = readl_poll_timeout(&ccm->analog_pll_video, value,
				value & BM_ANADIG_PLL_VIDEO_LOCK, 10000);
	if (ret)
		return ret;
	writel(BM_ANADIG_PLL_VIDEO_ENABLE, &ccm->analog_pll_video_set);

	enable_ipu_clock();
	setbits_le32(&ccm->CCGR3, MXC_CCM_CCGR3_LDB_DI0_MASK);
	setbits_le32(&ccm->cscmr2, MXC_CCM_CSCMR2_LDB_DI0_IPU_DIV);
	clrsetbits_le32(&ccm->chsccdr, MXC_CCM_CHSCCDR_IPU1_DI0_CLK_SEL_MASK,
		CHSCCDR_CLK_SEL_LDB_DI0 << MXC_CCM_CHSCCDR_IPU1_DI0_CLK_SEL_OFFSET);
	/* LVDS channel 0 from IPU1 DI0 (the tree's ldb lvds-channel@0, 18 bits), VSYNC's
	 * polarity from the panel-timing.
	 */
	writel(((xz_timing_flags & DISPLAY_FLAGS_VSYNC_LOW) ? IOMUXC_GPR2_DI0_VS_POLARITY_ACTIVE_LOW : 0) |
	       IOMUXC_GPR2_LVDS_CH0_MODE_ENABLED_DI0, &iomux->gpr[2]);
	clrbits_le32(&iomux->gpr[3], IOMUXC_GPR3_LVDS0_MUX_CTL_MASK);
	return 0;
}

/* The panel is lit only once it has been driven with whole frames of the picture: after the
 * picture is in memory, IPU1's end of frame for channel 23 (IPU_INT_STAT_1 bit 23, cleared by
 * writing it) marks the start of the next frame; then N more ends of frame are N complete frames
 * scanned out. N is the panel node's backlight-after-frames. Each wait has a deadline of three
 * frame periods of the tree's mode; a display that does not scan is not lit.
 */
static int xz_settle_frames(void)
{
	u32 n = ofnode_read_u32_default(xz_panel_node, "backlight-after-frames", 0);
	u32 htotal = xz_mode.xres + xz_mode.left_margin + xz_mode.right_margin + xz_mode.hsync_len;
	u32 vtotal = xz_mode.yres + xz_mode.upper_margin + xz_mode.lower_margin + xz_mode.vsync_len;
	ulong frame_us = (ulong)((u64)htotal * vtotal * xz_mode.pixclock / 1000000);
	u32 *stat = (u32 *)IPU_INT_STAT(1);
	ulong start;
	u32 i;

	if (!n)
		return 0;
	writel(BIT(23), stat);
	for (i = 0; i <= n; i++) {	/* the first end of frame starts a whole frame */
		start = timer_get_us();
		while (!(readl(stat) & BIT(23)))
			if (timer_get_us() - start > 3 * frame_us)
				return -ETIMEDOUT;
		writel(BIT(23), stat);
	}
	xz_settled_frames = n;
	return 0;
}

/* A backlight that was never lit has its enable line low since its probe and is left so:
 * turning off one that is not on would first run the driver's enable.
 */
static void xz_backlight_off(void)
{
	if (xz_panel && xz_lit)
		panel_set_backlight(xz_panel, BACKLIGHT_OFF);
	xz_lit = false;
	display_ready = false;
}

int xz_display_init(void)
{
	struct mxc_ccm_reg *ccm = (struct mxc_ccm_reg *)CCM_BASE_ADDR;
	struct udevice *video;
	int ret;

	ret = xz_panel_mode();
	if (ret)
		goto failed;
	/* No clock framework in this loader: PWM1's gate, which the tree's clocks name. */
	setbits_le32(&ccm->CCGR4, MXC_CCM_CCGR4_PWM1_MASK);
	/* The panel, and through its backlight link the backlight: probing it applies the
	 * backlight's pins and holds its enable line low, the PWM stopped.
	 */
	ret = uclass_first_device_err(UCLASS_PANEL, &xz_panel);
	if (ret)
		goto failed;
	ret = xz_display_clocks();
	if (ret)
		goto failed;
	ret = uclass_first_device_err(UCLASS_VIDEO, &video);
	if (ret)
		goto failed;
	/* An absent MMIO device may return zero and make ordinary polling look
	 * successful. Require the tree's timing programmed and scanout running before
	 * lighting it: DI0's clock divider 1.0 (the LDB gives the pixel clock) and its
	 * vertical total.
	 */
	if (readl(DI_BS_CLKGEN0(0)) != 16 ||
	    readl(DI_SCR_CONF(0)) != xz_mode.yres + xz_mode.upper_margin + xz_mode.lower_margin + xz_mode.vsync_len - 1 ||
	    !(readl(IDMAC_CHA_EN(23)) & BIT(23))) {
		ret = -ENODEV;
		goto failed;
	}
	/* One solid colour, no text: which kernel this start asks for. */
	ret = video_fill(video, xz_recovery_first() ? XZ_AMBER : XZ_MAGENTA);
	if (ret)
		goto failed;
	ret = video_sync(video, true);
	if (ret)
		goto failed;
	ret = xz_settle_frames();
	if (ret)
		goto failed;
	/* Whole frames of the picture shown: the backlight by its own node, the PWM trim at the
	 * default level first, the node's post-pwm-on-delay-ms, then the enable. This is the only
	 * place the loader lights it: the IPUv3 probe above does not
	 * (CONFIG_VIDEO_IPUV3_PANEL_BACKLIGHT is off; on, it lit the panel before the picture).
	 */
	xz_lit = true;	/* from here the enable line may be high, also if the call fails */
	ret = panel_enable_backlight(xz_panel);
	if (ret)
		goto failed;
	display_ready = true;
	xz_stage_mark(XZ_STAGE_MAGENTA);
	printf("Display: %ux%u %s RGB565 from the tree's %s, LVDS0 %u kHz, backlight on after %u whole frames\n",
	       xz_mode.xres, xz_mode.yres, xz_recovery_first() ? "amber" : "magenta", xz_mode.name, (u32)(1000000000ULL / xz_mode.pixclock), xz_settled_frames);
	return 0;

failed:
	xz_backlight_off();
	printf("Display: initialization failed (%d); backlight off\n", ret);
	return 0; /* A display fault must not prevent console or Linux recovery. */
}

/* Linux takes the running frame over: IPU1, DI0, LDB, PWM1 and the backlight
 * enable stay on through the jump (VIDEO_IPUV3_HANDOFF skips upstream's IPU
 * shutdown), and ft_board_setup completes the tree's simple-framebuffer node.
 * After a display fault the panel was already left off.
 */

/* bootm_final, after arch_preboot_os: the last board hook before cache cleanup
 * and the kernel jump.
 */
/* True only after the frame is drawn and the backlight is on; a probed video
 * device alone is not a working panel.
 */
bool xz_display_active(void)
{
	return display_ready;
}

void board_quiesce_devices(void)
{
	xz_stage_mark(XZ_STAGE_IPU_RUNNING);
	xz_stage_mark(XZ_STAGE_KERNEL_JUMP);
}

void board_prep_linux(struct bootm_headers *images)
{
	(void)images;
	if (display_ready)
		puts("Display: frame handed over to Linux, backlight on\n");
	xz_stage_mark(XZ_STAGE_HANDOVER);
	/* Last before the jump: a kernel that hangs returns through WDOG1 to A. */
	xz_linux_watchdog_start();
}
