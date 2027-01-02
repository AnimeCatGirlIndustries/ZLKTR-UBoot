"""Run the board's real C policy with API doubles, plus isolated driver helpers.

These tests check ordering, error handling and calculations. They do not model
IPU scanout, PWM waveforms, electrical timings or pixels on the physical panel.
"""
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/host"


def function(path, signature):
    source = (ROOT / "u-boot" / path).read_text()
    match = re.search(r"^" + re.escape(signature) + r"\([^;]*?\n\{\n.*?^\}\n",
                      source, re.M | re.S)
    if not match:
        raise AssertionError(f"Cannot locate C function: {path}: {signature}")
    return match[0]


def tree_panel_timing():
    """The imported board tree's panel-timing, as -D flags for the display policy test."""
    import re
    text = (ROOT / "u-boot/arch/arm/dts/imx6q-xdj-xz.dts").read_text()
    block = re.search(r"panel-timing\s*\{([^}]*)\}", text)[1]
    value = dict((k, int(v, 0)) for k, v in re.findall(r"([\w-]+)\s*=\s*<([^>]+)>;", block))
    names = dict(CLOCK="clock-frequency", HACTIVE="hactive", VACTIVE="vactive", HBP="hback-porch",
                 HFP="hfront-porch", HSYNC="hsync-len", VBP="vback-porch", VFP="vfront-porch",
                 VSYNC="vsync-len", VSYNC_ACTIVE="vsync-active")
    return [f"-DXZ_TREE_{k}={value[v]}" for k, v in names.items()]


def run_c(name, source, flags=()):
    OUT.mkdir(parents=True, exist_ok=True)
    binary = OUT / name
    subprocess.run([os.environ.get("HOSTCC", "clang"), "-std=c11", "-O2",
                    "-Wall", "-Wextra", "-Werror", "-I", str(ROOT / "tests"), *flags,
                    str(source), "-o", str(binary)], check=True)
    result = subprocess.run([str(binary)], text=True, capture_output=True, timeout=5)
    (OUT / (name + ".log")).write_text(result.stdout + result.stderr)
    result.check_returncode()
    return result.stdout


class Display(unittest.TestCase):
    def test_board_sequence_and_failures(self):
        self.assertIn("success and 13 injected failures",
                      run_c("display-policy-test", ROOT / "tests/display_host.c", tree_panel_timing()))

    def test_start_word_and_copy_are_read_once(self):
        """What a restart left in SRC_GPR10: the copy and the word are taken and cleared, the kernel's bits 0 and 1 stay."""
        board = (ROOT / "u-boot/board/pioneerdj/xdj_xz/xdj_xz.c").read_text()
        source = '''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint32_t u32;
#define __section(name)
#define IMX6_SRC_GPR10_PERSIST_SECONDARY_BOOT (1u << 30)
struct src { u32 gpr10; };
static struct src test_src;
#define SRC_BASE_ADDR (&test_src)
#define readl(a) (*(a))
#define clrbits_le32(a, b) (*(a) &= ~(b))
typedef int iomux_v3_cfg_t;
static const int uart_pads[1];
#define ARRAY_SIZE(a) 1
static void xz_display_early_init(void) {}
static void imx_iomux_v3_setup_multiple_pads(const int *p, int n) { (void)p; (void)n; }
#include "../../u-boot/board/pioneerdj/xdj_xz/start.h"
''' + "static int xz_secondary;\nstatic u32 xz_word;\n" + "".join(re.search(r"^" + re.escape(name) + r"\(void\)\n\{\n.*?^\}\n", board, re.M | re.S)[0]
            for name in ("bool xz_entered_secondary", "u32 xz_start_word", "int board_early_init_f")) + '''
int main(void)
{
    for (u32 word = 0; word < 8; word++)
        for (u32 second = 0; second < 2; second++)
            for (u32 kept = 0; kept < 4; kept++) {
                test_src.gpr10 = second << 30 | word << 2 | kept;
                assert(board_early_init_f() == 0);
                assert(xz_start_word() == word && xz_entered_secondary() == second && test_src.gpr10 == kept);
            }
    return 0;
}
'''
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / "start-word-test.c"
        path.write_text(source)
        run_c("start-word-test", path)

    def test_linux_is_told_source_copy_and_word_and_a_tree_that_names_one_is_refused(self):
        source = '''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
struct bd_info;
#define puts(s) ((void)0)
#define printf(...) ((void)0)
#define XZ_BUILD_ID "0"
static const char *source, *args;
static char given[4096];
static u32 word;
static bool second;
static const char *env_get(const char *name) { (void)name; return source; }
static u32 xz_start_word(void) { return word; }
static bool xz_entered_secondary(void) { return second; }
static int xz_stage_fdt(void *b) { (void)b; return 0; }
static bool xz_display_active(void) { return false; }
static int fdt_simplefb_enable_and_mem_rsv(void *b) { (void)b; return 0; }
static int fdt_path_offset(const void *b, const char *p) { (void)b; (void)p; return 0; }
static const void *fdt_getprop(const void *b, int n, const char *p, int *len)
{ (void)b; (void)n; (void)p; *len = (int)strlen(args) + 1; return args; }
static int fdt_setprop_string(void *b, int n, const char *p, const char *v)
{ (void)b; (void)n; if (!strcmp(p, "bootargs")) strcpy(given, v); return 0; }
#include "../../u-boot/board/pioneerdj/xdj_xz/start.h"
''' + function("board/pioneerdj/xdj_xz/boot.c", "static const char *xz_start_name") + function("board/pioneerdj/xdj_xz/boot.c", "int ft_board_setup") + '''
static int start(const char *from, const char *line, bool copy_2, u32 left)
{
    source = from; args = line; second = copy_2; word = left; given[0] = 0;
    return ft_board_setup(NULL, NULL);
}
int main(void)
{
    static const char *const words[8] = {"", "", " zlktr.start=maintenance", " zlktr.start=update", " zlktr.start=failed", "", "", ""};
    static const char *const named[] = {"a zlktr.source=tftp", "a zlktr.copy=1", "zlktr.start=update a"};
    char want[256];
    for (u32 left = 0; left < 8; left++)
        for (int copy = 1; copy <= 2; copy++) {
            snprintf(want, sizeof(want), "console=x zlktr.source=nand-b zlktr.copy=%d%s", copy, words[left]);
            assert(start("nand-b", "console=x", copy == 2, left) == 0 && !strcmp(given, want));
        }
    for (unsigned i = 0; i < sizeof(named) / sizeof(*named); i++)
        assert(start("nand-a", named[i], false, 0) == -EINVAL && !given[0]);
    /* A start typed at the console names no source of its own, and its line is left alone. */
    assert(start(NULL, named[1], false, 0) == 0 && !given[0]);
    return 0;
}
'''
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / "linux-line-test.c"
        path.write_text(source)
        run_c("linux-line-test", path, ("-Wno-sign-compare", "-Wno-unused-parameter"))

    def test_magenta_frame_pixels_and_bounds(self):
        source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint16_t u16;
typedef uint32_t u32;
struct udevice { int unused; };
struct video_priv { int bpix; void *fb; int fb_size, xsize, ysize; };
static u16 pixels[800 * 480 + 2];
static struct video_priv priv = {4, pixels + 1, 800 * 480 * 2, 800, 480};
static struct udevice display;
static int damage_calls, sync_calls;
#define VIDEO_BPP16 4
#define VIDEO_BPP32 5
#define CONFIG_VIDEO_BPP16 1
#define CONFIG_VIDEO_BPP32 0
#define CONFIG_IS_ENABLED(name) CONFIG_##name
#define fallthrough __attribute__((fallthrough))
static struct video_priv *dev_get_uclass_priv(struct udevice *dev)
{ assert(dev == &display); return &priv; }
static void video_damage(struct udevice *dev, int x, int y, int width, int height)
{ assert(dev == &display && x == 0 && y == 0 && width == 800 && height == 480); damage_calls++; }
static int video_sync(struct udevice *dev, bool force)
{ assert(dev == &display && !force); sync_calls++; return 0; }
'''
        source += function("drivers/video/video-uclass.c", "int video_fill")
        source += r'''
int main(void)
{
    pixels[0] = pixels[800 * 480 + 1] = 0xbeef;
    assert(video_fill(&display, 0xf81f) == 0);
    for (unsigned i = 1; i <= 800 * 480; i++) assert(pixels[i] == 0xf81f);
    assert(pixels[0] == 0xbeef && pixels[800 * 480 + 1] == 0xbeef);
    assert(damage_calls == 1 && sync_calls == 1);
    puts("PASS: 384000 magenta RGB565 pixels; bounds, damage and sync");
    return 0;
}
'''
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / "display-pixels-test.c"
        path.write_text(source)
        self.assertIn("384000 magenta RGB565 pixels", run_c("display-pixels-test", path))

    def test_live_pwm_clock_scanout_address_and_reset_timeout(self):
        # Compile the function bodies from the actual drivers. Only the hardware
        # APIs and the minimum surrounding types are doubled. No copied algorithm.
        source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
typedef uint32_t u32;
static unsigned long perclk;
#define CONFIG_MX6 1
#define MXC_IPG_PERCLK 1
#define do_div(n, base) ((n) /= (base))
static unsigned long mxc_get_clock(int clock) { assert(clock == MXC_IPG_PERCLK); return perclk; }
struct fb_info {
    void *par;
    struct { unsigned xres, yres, xoffset, yoffset; } var;
    struct { unsigned long smem_start; unsigned line_length; } fix;
};
struct mxcfb_info { int cur_ipu_buf, cur_ipu_alpha_buf, alpha_chan_en, ipu_ch; };
#define debug(...) ((void)0)
#define IPU_INPUT_BUFFER 0
static int channel_error, channel_calls;
static int bpp_to_pixfmt(struct fb_info *fbi) { (void)fbi; return 16; }
static int ipu_init_channel_buffer(int channel, int type, int format,
        unsigned width, unsigned height, unsigned stride,
        unsigned long first, unsigned long second, unsigned u, unsigned v)
{
    assert(channel == 23 && type == 0 && format == 16);
    assert(width == 800 && height == 480 && stride == 1600);
    /* Video-uclass renders into the first frame at plat->base. */
    assert(first == 0x4f800000 && second == 0 && u == 0 && v == 0);
    channel_calls++;
    return channel_error;
}
static u32 src;
static unsigned reset_reads, delays;
static bool stuck;
#define SRC_BASE_ADDR (&src)
#define SW_IPU_RST 8
#define IPU_SW_RST_TOUT_USEC 10000
static u32 __raw_readl(u32 *reg)
{
    assert(reg == &src);
    if (++reset_reads == 4 && !stuck) src &= ~SW_IPU_RST;
    return src;
}
static void __raw_writel(u32 value, u32 *reg) { *reg = value; }
static void udelay(unsigned us) { assert(us == 1); delays++; }
'''
        source += function("drivers/pwm/pwm-imx.c", "int pwm_imx_get_parms")
        source += function("drivers/video/imx/mxc_ipuv3_fb.c", "static int setup_disp_channel2")
        source += function("drivers/video/imx/ipu_common.c", "static int ipu_reset")
        source += r'''
int main(void)
{
    unsigned long period, duty, prescale;
    /* Captured Linux PERCLK=22MHz; U-Boot can enter with 66MHz. */
    perclk = 22000000;
    assert(pwm_imx_get_parms(20000, 12822, &period, &duty, &prescale) == 0);
    assert(period == 438 && duty == 282 && prescale == 1);
    perclk = 66000000;
    assert(pwm_imx_get_parms(20000, 12822, &period, &duty, &prescale) == 0);
    assert(period == 1318 && duty == 846 && prescale == 1);
    struct mxcfb_info info = { .ipu_ch = 23 };
    struct fb_info fb = { .par = &info, .var = {800, 480, 9, 9}, .fix = {0x4f800000, 1600} };
    assert(setup_disp_channel2(&fb) == 0 && channel_calls == 1);
    assert(info.cur_ipu_buf == 0 && fb.var.xoffset == 0 && fb.var.yoffset == 0);
    channel_error = -EIO;
    assert(setup_disp_channel2(&fb) == -EIO && channel_calls == 2);
    src = 0; reset_reads = delays = 0; stuck = false;
    assert(ipu_reset() == 0 && delays < 4);
    src = 0; reset_reads = delays = 0; stuck = true;
    assert(ipu_reset() == -ETIMEDOUT && delays <= 10001);
    puts("PASS: live PWM clock; single scanout buffer; reset success and timeout");
    return 0;
}
'''
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / "display-driver-test.c"
        path.write_text(source)
        self.assertIn("PASS: live PWM clock", run_c("display-driver-test", path))


class Backlight(unittest.TestCase):
    """U-Boot's pwm-backlight on a tree of one falling pair of levels, as the board's: the duty it
    asks for, and every level between, at each size the PWM's 16-bit counter allows."""
    def test_the_duty_is_the_tree_s_at_every_resolution(self):
        source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint32_t u32; typedef uint64_t u64; typedef int64_t s64; typedef unsigned int uint;
#define EINVAL 22
#define ENOENT 2
#define ENOMEM 12
#define ENOSYS 38
#define GPIOD_IS_OUT 0
#define UCLASS_REGULATOR 0
#define UCLASS_PWM 1
#define log_debug(...) ((void)0)
#define log_ret(r) (r)
#define log_msg_ret(m, r) (r)
#define max(a, b) ((a) > (b) ? (a) : (b))
#define div_u64(a, b) ((u64)(a) / (u32)(b))
#define div_s64(a, b) ((s64)(a) / (int32_t)(b))
struct udevice { void *priv; };
struct gpio_desc { int line; };
struct ofnode_phandle_args { int node; int args_count; u32 args[4]; };
static u32 period, levels, chosen, asked_period, asked_duty;
static void *dev_get_priv(struct udevice *dev) { return dev->priv; }
#define uclass_get_device_by_phandle(...) (-ENOENT)
#define gpio_request_by_name(...) 0
#define uclass_get_device_by_ofnode(...) 0
static int dev_read_phandle_with_args(struct udevice *d, const char *a, const char *b, int c, int i,
                                      struct ofnode_phandle_args *args)
{
    (void)d; (void)a; (void)b; (void)c; (void)i;
    args->args_count = 3; args->args[0] = 0; args->args[1] = period; args->args[2] = 0;
    return 0;
}
static u32 dev_read_u32_default(struct udevice *d, const char *name, u32 other)
{
    (void)d;
    return name[0] == 'd' ? chosen : name[0] == 'n' ? levels : other;
}
static const void *dev_read_prop(struct udevice *d, const char *n, int *len)
{
    (void)d; *len = 8; return n;
}
static int dev_read_u32_array(struct udevice *d, const char *n, u32 *out, int count)
{
    (void)d; (void)n; assert(count == 2); out[0] = levels; out[1] = 0; return 0;
}
static int pwm_set_config(struct udevice *p, uint channel, uint period_ns, uint duty_ns)
{
    (void)p; assert(channel == 0); asked_period = period_ns; asked_duty = duty_ns; return 0;
}
static int pwm_set_invert(struct udevice *p, uint c, bool i) { (void)p; (void)c; (void)i; return 0; }
'''
        text = (ROOT / "u-boot/drivers/video/pwm_backlight.c").read_text()
        source += re.search(r"^struct pwm_backlight_priv \{\n.*?^\};\n", text, re.M | re.S)[0]
        source += function("drivers/video/pwm_backlight.c", "static int set_pwm")
        source += function("drivers/video/pwm_backlight.c", "static int pwm_backlight_of_to_plat")
        source += r'''
int main(void)
{
    static const u32 trees[][3] = { /* ns, levels, default */
        {20000, 248, 89}, {20000, 1320, 474}, {50000, 3300, 1184}, {992900, 65531, 23517} };
    for (unsigned t = 0; t < 4; t++) {
        struct pwm_backlight_priv priv = {0};
        struct udevice dev = { &priv };
        period = trees[t][0]; levels = trees[t][1]; chosen = trees[t][2];
        assert(pwm_backlight_of_to_plat(&dev) == 0);
        assert(priv.num_levels == (int)levels + 1 && priv.max_level == levels);
        for (u32 i = 0; i <= levels; i++) assert(priv.levels[i] == levels - i);
        for (u32 i = 0; i <= levels; i++) {
            priv.cur_level = priv.levels[i];
            assert(set_pwm(&priv) == 0 && asked_period == period);
            assert(asked_duty == (u64)period * (levels - i) / levels);
        }
        priv.cur_level = priv.default_level;
        assert(set_pwm(&priv) == 0);
        assert(asked_duty / (period / 1000) >= 640 && asked_duty / (period / 1000) <= 642);
        free(priv.levels);
    }
    puts("PASS: each level's duty in four trees");
    return 0;
}
'''
        path = OUT / "backlight_host.c"
        OUT.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        self.assertIn("four trees", run_c("backlight-test", path, ["-Wno-sign-compare"]))

    def test_the_machine_s_check_takes_period_and_sample_from_the_compiled_node(self):
        from xzboot.diagnostic import backlight_pwm
        node = "pwms = <0x66 0x00 {:#x} 0x00>; brightness-levels = <{}>; num-interpolated-steps = <{}>; default-brightness-level = <{}>;"
        for period, levels, steps, level, want in ((50000, "0xce4 0x00", "0xce4", "0x4a0", (3298, 2115)),
                                                   (20000, "248 0", "248", "89", (1318, 846)),
                                                   (992900, "65531 0", "65531", "23517", (65529, 42013)),
                                                   (50000, "0 100 200", "10", "10", (3298, 1650))):
            self.assertEqual(backlight_pwm(node.format(period, levels, steps, level)), want)
