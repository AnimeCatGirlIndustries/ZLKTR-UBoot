/* SPDX-License-Identifier: GPL-2.0+ */
/* API doubles for testing the actual board policy; not an IPU/PWM model. The panel's timing
 * the doubles hand back is the imported tree's, passed in by test_display.py (XZ_TREE_*).
 */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef uint32_t u32;
typedef uint64_t u64;
#include "../u-boot/arch/arm/include/asm/arch-mx6/crm_regs.h"
struct iomuxc { u32 gpr[4]; };
struct udevice { int kind; };
struct bootm_headers;
struct fb_videomode {
	const char *name;
	u32 refresh, xres, yres, pixclock, left_margin, right_margin;
	u32 upper_margin, lower_margin, hsync_len, vsync_len, sync, vmode, flag;
};
struct timing_entry { u32 min, typ, max; };
struct display_timing {
	struct timing_entry pixelclock, hactive, hfront_porch, hback_porch, hsync_len;
	struct timing_entry vactive, vfront_porch, vback_porch, vsync_len;
	u32 flags;
	bool hdmi_monitor;
};
typedef struct { int valid; } ofnode;
enum { DISPLAY_FLAGS_VSYNC_LOW = 1 << 2, DISPLAY_FLAGS_VSYNC_HIGH = 1 << 3 };
extern struct mxc_ccm_reg test_ccm;
extern struct iomuxc test_iomux;
extern u32 test_ipu[3];
#define CCM_BASE_ADDR (&test_ccm)
#define IOMUXC_BASE_ADDR (&test_iomux)
#define BIT(n) (1U << (n))
#define DIV_ROUND_CLOSEST_ULL(x, d) (((x) + (d) / 2) / (d))
#define FB_SYNC_EXT 4
#define FB_VMODE_NONINTERLACED 0
#define IPU_PIX_FMT_RGB666 0x36364752
#define IOMUXC_GPR2_DI0_VS_POLARITY_ACTIVE_LOW 0x200
#define IOMUXC_GPR2_LVDS_CH0_MODE_ENABLED_DI0 1
#define IOMUXC_GPR3_LVDS0_MUX_CTL_MASK 0xc0
#define DI_BS_CLKGEN0(di) (&test_ipu[0])
#define DI_SCR_CONF(di) (&test_ipu[1])
#define IDMAC_CHA_EN(ch) (&test_ipu[2])
#define IPU_INT_STAT(n) (&test_ipu_eof)
extern u32 test_ipu_eof;
typedef unsigned long ulong;
ulong timer_get_us(void);
u32 ofnode_read_u32_default(ofnode, const char *, u32);
#define BACKLIGHT_OFF 0
enum { MXC_PLL5_CLK, UCLASS_VIDEO, UCLASS_PANEL };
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
ofnode ofnode_null(void);
ofnode ofnode_by_compatible(ofnode, const char *);
bool ofnode_valid(ofnode);
int ofnode_decode_panel_timing(ofnode, struct display_timing *);
const char *ofnode_get_name(ofnode);
int uclass_first_device_err(int, struct udevice **);
int panel_enable_backlight(struct udevice *);
int panel_set_backlight(struct udevice *, int);
int video_fill(struct udevice *, u32);
u32 xz_start_word(void);
bool xz_recovery_first(void);
int video_sync(struct udevice *, bool);
