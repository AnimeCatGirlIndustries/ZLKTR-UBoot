/* SPDX-License-Identifier: GPL-2.0+ */
/* API doubles for testing the actual board policy; not an IPU/PWM model. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef uint32_t u32;
typedef uint64_t iomux_v3_cfg_t;
#include "../u-boot/arch/arm/include/asm/arch-mx6/crm_regs.h"
struct iomuxc { u32 gpr[4]; };
struct udevice { int kind; };
struct bootm_headers;
struct fb_videomode {
	const char *name;
	unsigned refresh, xres, yres, pixclock, left_margin, right_margin;
	unsigned upper_margin, lower_margin, hsync_len, vsync_len, sync, vmode;
};
extern struct mxc_ccm_reg test_ccm;
extern struct iomuxc test_iomux;
extern u32 test_ipu[3];
#define CCM_BASE_ADDR (&test_ccm)
#define IOMUXC_BASE_ADDR (&test_iomux)
#define BIT(n) (1U << (n))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define IMX_GPIO_NR(bank, line) (((bank) - 1) * 32 + (line))
#define MX6_PAD_GPIO_9__PWM1_OUT 1ULL
#define MX6_PAD_CSI0_MCLK__GPIO5_IO19 2ULL
#define MUX_PAD_CTRL(x) ((uint64_t)(x) << 32)
#define FB_SYNC_EXT 4
#define FB_VMODE_NONINTERLACED 0
#define IPU_PIX_FMT_RGB666 0x36364752
#define IOMUXC_GPR2_DI0_VS_POLARITY_ACTIVE_LOW 0x200
#define IOMUXC_GPR2_LVDS_CH0_MODE_ENABLED_DI0 1
#define IOMUXC_GPR3_LVDS0_MUX_CTL_MASK 0xc0
#define DI_BS_CLKGEN0(di) (&test_ipu[0])
#define DI_SCR_CONF(di) (&test_ipu[1])
#define IDMAC_CHA_EN(ch) (&test_ipu[2])
enum { MXC_PLL5_CLK, UCLASS_VIDEO };
u32 readl(const u32 *address);
void writel(u32 value, u32 *address);
#define clrbits_le32(a, b) writel(readl(a) & ~(b), a)
#define setbits_le32(a, b) writel(readl(a) | (b), a)
#define clrsetbits_le32(a, b, c) writel((readl(a) & ~(b)) | (c), a)
/* A missing lock simulates an expired deadline, not real clock behavior. */
#define readl_poll_timeout(a, v, condition, timeout) \
	((void)(timeout), (v) = readl(a), (condition) ? 0 : -ETIMEDOUT)
void select_ldb_di_clock_source(int, int);
int ipuv3_fb_init(const struct fb_videomode *, int, int);
void enable_ipu_clock(void);
void imx_iomux_v3_setup_multiple_pads(const iomux_v3_cfg_t *, unsigned);
int gpio_request(unsigned, const char *);
int gpio_direction_output(unsigned, int);
int gpio_set_value(unsigned, int);
int pwm_init(int, int, int);
int pwm_config(int, int, int);
int pwm_enable(int);
void pwm_disable(int);
int uclass_first_device_err(int, struct udevice **);
int video_fill(struct udevice *, u32);
int video_sync(struct udevice *, bool);
void mdelay(unsigned);
