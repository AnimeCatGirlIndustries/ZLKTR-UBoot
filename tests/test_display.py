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
