/* SPDX-License-Identifier: GPL-2.0+ */
#define XZ_DISPLAY_HOST_TEST
#include "../u-boot/board/pioneerdj/xdj_xz/display.c"

struct mxc_ccm_reg test_ccm;
struct iomuxc test_iomux;
u32 test_ipu[3];
u32 test_ipu_eof;
static unsigned eof_clears, test_now;
#define TREE_FRAMES 2
static struct udevice test_video = { UCLASS_VIDEO }, test_panel = { UCLASS_PANEL };
enum fault {
	NONE, NO_PANEL_NODE, BAD_TIMING, PANEL_PROBE, PLL_LOCK,
	VIDEO_PROBE, ABSENT_IPU, WRONG_DIVIDER, WRONG_TIMING, STOPPED_DMA,
	FILL, SYNC, NO_FRAMES, BACKLIGHT_ENABLE, FAULT_COUNT
};
enum event { BACKLIGHT_ON = 1, BACKLIGHT_OFF_EVENT, FLUSH, WATCHDOG, STAGE_MAGENTA, STAGE_HANDOVER, STAGE_IPU, STAGE_JUMP };
static enum fault fault;
static int events[64], event_count;
static bool lit, asked, panel_probed, flushed, rendered, probed;

static void event(int e) { assert(event_count < 64); events[event_count++] = e; }
static int fail(enum fault at) { return fault == at ? -EIO : 0; }

/* The tree's panel-timing (test_display.py passes the imported tree's values). */
#define VTOTAL (XZ_TREE_VACTIVE + XZ_TREE_VBP + XZ_TREE_VFP + XZ_TREE_VSYNC)
/* PLL5 = 7 pixel clocks x 4, a multiple of 24 MHz: the divider the tree implies. */
#define TREE_PLL_DIV ((u32)(7ULL * XZ_TREE_CLOCK * 4 / 24000000))

u32 readl(const u32 *address)
{
	/* Channel 23's end of frame: set at each frame while the IPU scans, unless it stopped. */
	if (address == &test_ipu_eof)
		return fault == NO_FRAMES ? 0 : BIT(23);
	if (address == &test_ccm.analog_pll_video && fault != PLL_LOCK)
		return *address | BM_ANADIG_PLL_VIDEO_LOCK;
	return *address;
}

void writel(u32 value, u32 *address)
{
	if (address == &test_ipu_eof) {
		assert(value == BIT(23) && flushed && !lit);
		eof_clears++;
		return;
	}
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
	assert(!probed && !lit);
}

ofnode ofnode_null(void) { ofnode n = { 0 }; return n; }
ulong timer_get_us(void) { return test_now += 1000; }
u32 ofnode_read_u32_default(ofnode node, const char *name, u32 def)
{
	(void)def;
	assert(node.valid && !strcmp(name, "backlight-after-frames"));
	return TREE_FRAMES;
}

ofnode ofnode_by_compatible(ofnode from, const char *compatible)
{
	ofnode n = { fault != NO_PANEL_NODE };
	(void)from;
	assert(!strcmp(compatible, "panel-lvds"));
	return n;
}
bool ofnode_valid(ofnode node) { return node.valid; }
const char *ofnode_get_name(ofnode node) { (void)node; return "panel"; }
int ofnode_decode_panel_timing(ofnode node, struct display_timing *t)
{
	assert(node.valid);
	memset(t, 0, sizeof(*t));
	if (fault == BAD_TIMING)
		return -EINVAL;
	t->pixelclock.typ = XZ_TREE_CLOCK;
	t->hactive.typ = XZ_TREE_HACTIVE; t->vactive.typ = XZ_TREE_VACTIVE;
	t->hback_porch.typ = XZ_TREE_HBP; t->hfront_porch.typ = XZ_TREE_HFP; t->hsync_len.typ = XZ_TREE_HSYNC;
	t->vback_porch.typ = XZ_TREE_VBP; t->vfront_porch.typ = XZ_TREE_VFP; t->vsync_len.typ = XZ_TREE_VSYNC;
	t->flags = XZ_TREE_VSYNC_ACTIVE ? DISPLAY_FLAGS_VSYNC_HIGH : DISPLAY_FLAGS_VSYNC_LOW;
	return 0;
}

int ipuv3_fb_init(const struct fb_videomode *mode, int di, int format)
{
	assert(di == 0 && format == IPU_PIX_FMT_RGB666);
	assert(mode->xres == XZ_TREE_HACTIVE && mode->yres == XZ_TREE_VACTIVE);
	assert(mode->pixclock == (u32)(1000000000000ULL / XZ_TREE_CLOCK));
	assert(mode->left_margin == XZ_TREE_HBP && mode->right_margin == XZ_TREE_HFP && mode->hsync_len == XZ_TREE_HSYNC);
	assert(mode->upper_margin == XZ_TREE_VBP && mode->lower_margin == XZ_TREE_VFP && mode->vsync_len == XZ_TREE_VSYNC);
	assert(mode->sync == FB_SYNC_EXT && mode->vmode == FB_VMODE_NONINTERLACED);
	return 0;
}

void enable_ipu_clock(void) { assert(!lit); }

int uclass_first_device_err(int kind, struct udevice **dev)
{
	assert(!lit);
	if (kind == UCLASS_PANEL) {
		/* PWM1's gate is on before the backlight's PWM can be touched. */
		assert(test_ccm.CCGR4 & MXC_CCM_CCGR4_PWM1_MASK);
		panel_probed = !fail(PANEL_PROBE);
		*dev = &test_panel;
		return fail(PANEL_PROBE);
	}
	if (kind == UCLASS_VIDEO) {
		assert(panel_probed);
		assert((readl(&test_ccm.analog_pll_video) & 0x801b307f) == (0x80002000 | TREE_PLL_DIV));
		assert(test_ccm.analog_pll_video_num == 0 && test_ccm.analog_pll_video_denom == 1);
		assert((test_ccm.pmu_misc2 >> 30) == 0);
		assert((test_ccm.cscmr2 & BIT(10)) && (test_ccm.chsccdr & 7) == 3);
		assert(test_iomux.gpr[2] == (XZ_TREE_VSYNC_ACTIVE ? 0x001u : 0x201u) && !(test_iomux.gpr[3] & 0xc0));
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

/* U-Boot's simple-panel and pwm-backlight read the tree's backlight node; their own sequence
 * (PWM at the default level, then the enable line) is theirs, checked on the emulator. Here:
 * the backlight is asked for once, by the board alone, after the frame is flushed and its whole
 * frames scanned (the IPUv3 probe does not light it: xzboot check on the build's configuration),
 * and is turned off after a failure only when it had been asked for.
 */
int panel_enable_backlight(struct udevice *dev)
{
	/* Lit only after whole frames: the initial clear, the end of frame that starts a whole
	 * frame, then one per complete frame of the tree's count.
	 */
	assert(dev == &test_panel && flushed && !lit && !asked && eof_clears == 1 + 1 + TREE_FRAMES);
	asked = true;
	if (fail(BACKLIGHT_ENABLE)) return -EIO;
	lit = true;
	event(BACKLIGHT_ON);
	return 0;
}
int panel_set_backlight(struct udevice *dev, int percent)
{
	/* Never for a backlight whose enable was not asked for: the driver's off path would
	 * run its enable first, a pulse on a line held low since probe.
	 */
	assert(dev == &test_panel && percent == BACKLIGHT_OFF && asked);
	lit = false;
	event(BACKLIGHT_OFF_EVENT);
	return 0;
}

static bool recovery_first;
bool xz_recovery_first(void)
{
	return recovery_first;
}

int video_fill(struct udevice *dev, u32 colour)
{
	assert(dev == &test_video && !lit);
	assert(colour == (recovery_first ? 0xfd20 : 0xf81f));
	rendered = !fail(FILL);
	return fail(FILL);
}
int video_sync(struct udevice *dev, bool force)
{
	assert(dev == &test_video && rendered && force && !lit);
	flushed = !fail(SYNC);
	event(FLUSH);
	return fail(SYNC);
}

/* A working display stays lit from the magenta frame through the kernel jump;
 * after a fault it stays dark. Nothing may change the panel after init.
 */
static void assert_panel(void)
{
	if (fault == NONE)
		assert(display_ready && lit);
	else
		assert(!display_ready && !lit);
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

static void sequence(void)
{
	for (fault = NONE; fault < FAULT_COUNT; fault++) {
		memset(&test_ccm, 0, sizeof(test_ccm));
		memset(&test_iomux, 0, sizeof(test_iomux));
		test_ccm.analog_pll_video = 0x0019307f;
		test_ccm.pmu_misc2 = 0xc0000000;
		test_iomux.gpr[3] = 0xc0;
		test_ipu[0] = 16; test_ipu[1] = VTOTAL - 1; test_ipu[2] = BIT(23);
		memset(&xz_mode, 0, sizeof(xz_mode));
		xz_panel = NULL;
		display_ready = xz_lit = lit = asked = panel_probed = flushed = rendered = probed = false;
		eof_clears = 0;
		event_count = 0;
		xz_display_early_init();
		assert(xz_display_init() == 0); /* Every failure preserves boot. */
		assert(xz_display_active() == (fault == NONE)); /* Gates the simple-framebuffer handover. */
		if (fault == NONE) {
			const int tail[] = { FLUSH, BACKLIGHT_ON, STAGE_MAGENTA };
			assert(display_ready && lit);
			assert(event_count == (int)(sizeof(tail) / sizeof(tail[0])));
			assert(!memcmp(events, tail, sizeof(tail)));
		} else {
			assert(!display_ready && !lit);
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
}

int main(void)
{
	sequence();
	recovery_first = true; /* The same display, in recovery's colour. */
	sequence();
	printf("PASS: display policy; success and %d injected failures; lit Linux handover\n", FAULT_COUNT - 1);
	return 0;
}
