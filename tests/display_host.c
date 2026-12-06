/* SPDX-License-Identifier: GPL-2.0+ */
#define XZ_DISPLAY_HOST_TEST
#include "../u-boot/board/pioneerdj/xdj_xz/display.c"

struct mxc_ccm_reg test_ccm;
struct iomuxc test_iomux;
u32 test_ipu[3];
static struct udevice test_video = { UCLASS_VIDEO };
enum fault {
	NONE, GPIO_REQUEST, GPIO_DIRECTION, PWM_INIT, PWM_CONFIG, PLL_LOCK,
	VIDEO_PROBE, ABSENT_IPU, WRONG_DIVIDER, WRONG_TIMING, STOPPED_DMA,
	FILL, SYNC, PWM_ENABLE, PULSE_HIGH1, PULSE_LOW,
	PULSE_HIGH2, FAULT_COUNT
};
enum event { GPIO_HIGH = 1, GPIO_LOW, DELAY2, DELAY50, FLUSH, PWM_ON, PWM_OFF, WATCHDOG, STAGE_MAGENTA, STAGE_HANDOVER, STAGE_IPU, STAGE_JUMP };
static enum fault fault;
static int events[64], event_count, gpio_level, pwm_on, pulse_calls;
static bool flushed, rendered, probed;

static void event(int e) { assert(event_count < 64); events[event_count++] = e; }
static int fail(enum fault at) { return fault == at ? -EIO : 0; }

u32 readl(const u32 *address)
{
	if (address == &test_ccm.analog_pll_video && fault != PLL_LOCK)
		return *address | BM_ANADIG_PLL_VIDEO_LOCK;
	return *address;
}

void writel(u32 value, u32 *address)
{
	if (address == &test_ccm.analog_pll_video_set)
		test_ccm.analog_pll_video |= value;
	else if (address == &test_ccm.analog_pll_video_clr)
		test_ccm.analog_pll_video &= ~value;
	else
		*address = value;
}

void select_ldb_di_clock_source(int first, int second)
{
	assert(first == MXC_PLL5_CLK && second == MXC_PLL5_CLK);
	assert(!probed && !pwm_on && !gpio_level);
}

int ipuv3_fb_init(const struct fb_videomode *mode, int di, int format)
{
	/* Independent captured XZ timing, from xzii board-values.md. */
	assert(di == 0 && format == IPU_PIX_FMT_RGB666);
	assert(mode->xres == 800 && mode->yres == 480 && mode->pixclock == 33333);
	assert(mode->hsync_len == 48 && mode->left_margin == 40 && mode->right_margin == 40);
	assert(mode->vsync_len == 3 && mode->upper_margin == 29 && mode->lower_margin == 13);
	assert(mode->sync == FB_SYNC_EXT && mode->vmode == FB_VMODE_NONINTERLACED);
	return 0;
}

void enable_ipu_clock(void) { assert(!gpio_level && !pwm_on); }
void imx_iomux_v3_setup_multiple_pads(const iomux_v3_cfg_t *pads, unsigned n)
{
	assert(n == 2 && (pads[0] >> 32) == 0x1b0b0 && (pads[1] >> 32) == 0x1b0b0);
}

int gpio_request(unsigned gpio, const char *name)
{
	assert(gpio == 147 && name);
	return fail(GPIO_REQUEST);
}

int gpio_direction_output(unsigned gpio, int level)
{
	assert(gpio == 147 && level == 0);
	gpio_level = level;
	return fail(GPIO_DIRECTION);
}

int gpio_set_value(unsigned gpio, int level)
{
	assert(gpio == 147);
	if (level) assert(flushed && pwm_on);
	if (pwm_on) {
		pulse_calls++;
		if ((fault == PULSE_HIGH1 && pulse_calls == 1) ||
		    (fault == PULSE_LOW && pulse_calls == 2) ||
		    (fault == PULSE_HIGH2 && pulse_calls == 3))
			return -EIO;
	}
	gpio_level = level;
	event(level ? GPIO_HIGH : GPIO_LOW);
	return 0;
}

int pwm_init(int id, int div, int invert)
{
	assert(id == 0 && div == 0 && invert == 0 && !pwm_on && !gpio_level);
	return fail(PWM_INIT);
}
int pwm_config(int id, int duty, int period)
{
	assert(id == 0 && period == 20000 && duty == 12822);
	assert(!gpio_level && !pwm_on);
	return fail(PWM_CONFIG);
}
int pwm_enable(int id)
{
	assert(id == 0 && flushed && !gpio_level);
	if (fail(PWM_ENABLE)) return -EIO;
	pwm_on = 1;
	event(PWM_ON);
	return 0;
}
void pwm_disable(int id)
{
	assert(id == 0 && (test_ccm.CCGR4 & MXC_CCM_CCGR4_PWM1_MASK));
	pwm_on = 0;
	event(PWM_OFF);
}

int uclass_first_device_err(int kind, struct udevice **dev)
{
	assert(!gpio_level && !pwm_on);
	if (kind == UCLASS_VIDEO) {
		assert((readl(&test_ccm.analog_pll_video) & 0x801b307f) == 0x80002023);
		assert(test_ccm.analog_pll_video_num == 0 && test_ccm.analog_pll_video_denom == 1);
		assert((test_ccm.pmu_misc2 >> 30) == 0);
		assert((test_ccm.cscmr2 & BIT(10)) && (test_ccm.chsccdr & 7) == 3);
		assert(test_iomux.gpr[2] == 0x201 && !(test_iomux.gpr[3] & 0xc0));
		assert(ipu_displays_init() == 0);
		probed = true;
		*dev = &test_video;
		if (fault == ABSENT_IPU) memset(test_ipu, 0, sizeof(test_ipu));
		if (fault == WRONG_DIVIDER) test_ipu[0] = 32;
		if (fault == WRONG_TIMING) test_ipu[1] = 500;
		if (fault == STOPPED_DMA) test_ipu[2] = 0;
		return fail(VIDEO_PROBE);
	}
	assert(!"unexpected device class");
	return -ENODEV;
}
int video_fill(struct udevice *dev, u32 colour)
{
	assert(dev == &test_video && !gpio_level && !pwm_on);
	assert(colour == 0xf81f);
	rendered = !fail(FILL);
	return fail(FILL);
}
int video_sync(struct udevice *dev, bool force)
{
	assert(dev == &test_video && rendered && force && !pwm_on && !gpio_level);
	flushed = !fail(SYNC);
	event(FLUSH);
	return fail(SYNC);
}
void mdelay(unsigned milliseconds)
{
	assert(pwm_on && flushed);
	assert((milliseconds == 2 && gpio_level) || (milliseconds == 50 && !gpio_level));
	event(milliseconds == 2 ? DELAY2 : DELAY50);
}

/* A working display stays lit from the magenta frame through the kernel jump;
 * after a fault it stays dark. Nothing may change the panel after init.
 */
static void assert_panel(void)
{
	if (fault == NONE)
		assert(display_ready && gpio_level && pwm_on);
	else
		assert(!display_ready && !gpio_level && !pwm_on);
}

void xz_stage_mark(enum xz_stage stage)
{
	assert_panel();
	event(STAGE_MAGENTA + stage);
}

void xz_linux_watchdog_start(void)
{
	assert_panel();
	event(WATCHDOG);
}

int main(void)
{
	for (fault = NONE; fault < FAULT_COUNT; fault++) {
		memset(&test_ccm, 0, sizeof(test_ccm));
		memset(&test_iomux, 0, sizeof(test_iomux));
		test_ccm.analog_pll_video = 0x0019307f;
		test_ccm.pmu_misc2 = 0xc0000000;
		test_iomux.gpr[3] = 0xc0;
		test_ipu[0] = 16; test_ipu[1] = 524; test_ipu[2] = BIT(23);
		backlight_owned = pwm_clocked = display_ready = false;
		flushed = rendered = probed = false;
		event_count = gpio_level = pwm_on = pulse_calls = 0;
		xz_display_early_init();
		assert(xz_display_init() == 0); /* Every failure preserves boot. */
		assert(xz_display_active() == (fault == NONE)); /* Gates the simple-framebuffer handover. */
		if (fault == NONE) {
			const int tail[] = { FLUSH, PWM_ON, GPIO_HIGH, DELAY2, GPIO_LOW, DELAY50, GPIO_HIGH, STAGE_MAGENTA };
			assert(display_ready && gpio_level && pwm_on);
			assert(event_count >= (int)ARRAY_SIZE(tail));
			assert(!memcmp(events + event_count - ARRAY_SIZE(tail), tail, sizeof(tail)));
		} else {
			assert(!display_ready && !gpio_level && !pwm_on);
			if (fault < PULSE_HIGH1) assert(pulse_calls == 0);
		}
		int before = event_count;
		board_prep_linux(NULL);
		assert_panel();
		assert(event_count == before + 2 && events[before] == STAGE_HANDOVER && events[before + 1] == WATCHDOG);
		before = event_count;
		board_quiesce_devices(); /* bootm_final: the frame is still Linux's to take. */
		assert_panel();
		assert(event_count == before + 2 && events[before] == STAGE_IPU && events[before + 1] == STAGE_JUMP);
	}
	printf("PASS: display policy; success and %d injected failures; lit Linux handover\n", FAULT_COUNT - 1);
	return 0;
}
