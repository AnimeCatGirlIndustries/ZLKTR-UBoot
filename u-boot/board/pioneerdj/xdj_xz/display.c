// SPDX-License-Identifier: GPL-2.0+
/* Main LCD: the board tree (imx6q-xdj-xz.dts) and xz-linux xz/docs/kernel/spec (the backlight). */
#ifdef XZ_DISPLAY_HOST_TEST
#include "display_host.h"
#else
#include <bootm.h>
#include <dm.h>
#include <pwm.h>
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
#include <linux/delay.h>
#include <linux/errno.h>
#include <linux/iopoll.h>
#include "ipu_regs.h"
#endif

#include "stage.h"

void xz_linux_watchdog_start(void);

#define XZ_BACKLIGHT_GPIO IMX_GPIO_NR(5, 19)
#define XZ_PWM_PERIOD_NS 20000
/* PWM1 drives the IS31BL3555's APWM pin (LCD_xPWM, service manual MAIN 2/15), which trims
 * the LED current down by its duty: full current at no duty, none at 100 %. The board tree's
 * levels fall with the duty, level n = (248 - n) / 248; its default level is 89, a duty of
 * 64 %, stock's luminance setting 3 (PWMSAR 282 of 440 under stock). Linux writes the same
 * duty at its default level, so nothing moves at the hand-over.
 */
#define XZ_BACKLIGHT_LEVELS 248
#define XZ_BACKLIGHT_DEFAULT 89
#define XZ_PWM_DUTY_NS (XZ_PWM_PERIOD_NS * (XZ_BACKLIGHT_LEVELS - XZ_BACKLIGHT_DEFAULT) / XZ_BACKLIGHT_LEVELS)

static bool backlight_owned;
static bool pwm_clocked;
static bool display_ready;

static const iomux_v3_cfg_t backlight_pads[] = {
	MX6_PAD_GPIO_9__PWM1_OUT | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_CSI0_MCLK__GPIO5_IO19 | MUX_PAD_CTRL(0x1b0b0),
};

static const struct fb_videomode xz_mode = {
	.name = "XDJ-XZ-LVDS",
	.refresh = 62, /* 30 MHz / 928 / 525 = 61.576 Hz */
	.xres = 800,
	.yres = 480,
	.pixclock = 33333,
	.left_margin = 40,
	.right_margin = 40,
	.upper_margin = 29,
	.lower_margin = 13,
	.hsync_len = 48,
	.vsync_len = 3,
	.sync = FB_SYNC_EXT,
	.vmode = FB_VMODE_NONINTERLACED,
};

void xz_display_early_init(void)
{
	/* Upstream's glitch-avoiding switch also handles the reset MMDC_CH1
	 * parent. Do this before serial/NAND use the temporarily gated parents.
	 */
	select_ldb_di_clock_source(MXC_PLL5_CLK, MXC_PLL5_CLK);
}

/* IPUv3's board hook selects the fixed panel, without enabling its backlight. */
int ipu_displays_init(void)
{
	return ipuv3_fb_init(&xz_mode, 0, IPU_PIX_FMT_RGB666);
}

static int xz_display_clocks(void)
{
	struct mxc_ccm_reg *ccm = (struct mxc_ccm_reg *)CCM_BASE_ADDR;
	struct iomuxc *iomux = (struct iomuxc *)IOMUXC_BASE_ADDR;
	u32 value;
	int ret;

	/* 24 MHz * 35 / 4 = 210 MHz; the LDB's /7 gives 30 MHz.
	 * MISC2[31:30] is the additional video divider (Linux clk-imx6q.c).
	 */
	writel(BM_ANADIG_PLL_VIDEO_ENABLE | BM_ANADIG_PLL_VIDEO_POWERDOWN |
	       BM_ANADIG_PLL_VIDEO_BYPASS | BM_ANADIG_PLL_VIDEO_DIV_SELECT |
	       BM_ANADIG_PLL_VIDEO_POST_DIV_SELECT, &ccm->analog_pll_video_clr);
	writel(BF_ANADIG_PLL_VIDEO_DIV_SELECT(35), &ccm->analog_pll_video_set);
	writel(0, &ccm->analog_pll_video_num);
	writel(1, &ccm->analog_pll_video_denom);
	clrbits_le32(&ccm->pmu_misc2, 3U << 30);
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
	/* Channel 0, IPU1 DI0, 18-bit SPWG, VSYNC active low: stock GPR2=0x201. */
	writel(IOMUXC_GPR2_DI0_VS_POLARITY_ACTIVE_LOW |
	       IOMUXC_GPR2_LVDS_CH0_MODE_ENABLED_DI0, &iomux->gpr[2]);
	clrbits_le32(&iomux->gpr[3], IOMUXC_GPR3_LVDS0_MUX_CTL_MASK);
	return 0;
}

static void xz_backlight_off(void)
{
	if (pwm_clocked)
		pwm_disable(0);
	if (backlight_owned)
		gpio_set_value(XZ_BACKLIGHT_GPIO, 0);
	display_ready = false;
}

int xz_display_init(void)
{
	struct mxc_ccm_reg *ccm = (struct mxc_ccm_reg *)CCM_BASE_ADDR;
	struct udevice *video;
	int ret;

	imx_iomux_v3_setup_multiple_pads(backlight_pads, ARRAY_SIZE(backlight_pads));
	ret = gpio_request(XZ_BACKLIGHT_GPIO, "XZ backlight enable");
	if (ret)
		goto failed;
	backlight_owned = true;
	ret = gpio_direction_output(XZ_BACKLIGHT_GPIO, 0);
	if (ret)
		goto failed;
	setbits_le32(&ccm->CCGR4, MXC_CCM_CCGR4_PWM1_MASK);
	pwm_clocked = true;
	xz_backlight_off();
	ret = pwm_init(0, 0, 0);
	if (ret)
		goto failed;
	ret = pwm_config(0, XZ_PWM_DUTY_NS, XZ_PWM_PERIOD_NS);
	if (ret)
		goto failed;
	ret = xz_display_clocks();
	if (ret)
		goto failed;
	ret = uclass_first_device_err(UCLASS_VIDEO, &video);
	if (ret)
		goto failed;
	/* An absent MMIO device may return zero and make ordinary polling look
	 * successful. Require programmed timing and scanout before lighting it.
	 */
	if (readl(DI_BS_CLKGEN0(0)) != 16 || readl(DI_SCR_CONF(0)) != 524 ||
	    !(readl(IDMAC_CHA_EN(23)) & BIT(23))) {
		ret = -ENODEV;
		goto failed;
	}
	/* Solid magenta test frame: RGB565 R=31, G=0, B=31. No text overlay. */
	ret = video_fill(video, 0xf81f);
	if (ret)
		goto failed;
	ret = video_sync(video, true);
	if (ret)
		goto failed;
	ret = pwm_enable(0);
	if (ret)
		goto failed;
	/* BL_EN (the IS31BL3555's EN/PWM pin), after valid pixels are ready, with stock's
	 * pulse: high 2 ms, low 50 ms, then high. From a cold start a single rising edge
	 * lights the panel very bright and then settles (seen on the unit, 2026-12-06, on the
	 * magenta frame of build 902229b8): the driver starts on its soft-start current before
	 * the APWM trim takes hold. The low of 50 ms exceeds the driver's longest PWM off-time
	 * (32,750 switching cycles, about 33 ms), so it shuts down and starts again trimmed.
	 * The kernel's single edge is a re-enable of a driver that has run, not a cold start.
	 */
	ret = gpio_set_value(XZ_BACKLIGHT_GPIO, 1);
	if (ret)
		goto failed;
	mdelay(2);
	ret = gpio_set_value(XZ_BACKLIGHT_GPIO, 0);
	if (ret)
		goto failed;
	mdelay(50);
	ret = gpio_set_value(XZ_BACKLIGHT_GPIO, 1);
	if (ret)
		goto failed;
	display_ready = true;
	xz_stage_mark(XZ_STAGE_MAGENTA);
	puts("Display: XDJ-XZ 800x480 magenta RGB565, LVDS0 30 MHz, backlight on\n");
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
