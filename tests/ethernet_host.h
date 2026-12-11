/* SPDX-License-Identifier: GPL-2.0+ */
/* API doubles for compiling the actual XZ Ethernet board code on the host.
 * The MDIO peer is a register-page double of the stock rtl8309n accessors,
 * not an RTL8309M or electrical model.
 */
/* U-Boot does not warn about unused hook parameters; neither does this double. */
#pragma clang diagnostic ignored "-Wunused-parameter"
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint16_t u16;
typedef uint32_t u32;
typedef unsigned long ulong;
typedef uint64_t iomux_v3_cfg_t;
typedef enum { PHY_INTERFACE_MODE_MII, PHY_INTERFACE_MODE_RMII } phy_interface_t;
struct udevice { int unused; };
struct mii_dev {
	int (*read)(struct mii_dev *bus, int addr, int devad, int reg);
	int (*write)(struct mii_dev *bus, int addr, int devad, int reg, u16 val);
};
struct phy_device;
struct phy_driver { int (*config)(struct phy_device *); };
struct phy_device { struct mii_dev *bus; struct phy_driver *drv; };
extern u32 test_gpio4[2], test_iomuxc[2];
#define GPIO4_BASE_ADDR ((uintptr_t)test_gpio4)
#define IOMUXC_BASE_ADDR ((uintptr_t)test_iomuxc)
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
int env_set(const char *name, const char *value);
#define MUX_PAD_CTRL(x) ((uint64_t)(x) << 32)
#define MDIO_DEVAD_NONE (-1)
#define MII_BMSR 0x01
#define BMSR_LSTATUS 0x0004
#define ENET_50MHZ 1
enum {
	MX6_PAD_GPIO_16__ENET_REF_CLK = 1, MX6_PAD_ENET_MDC__ENET_MDC,
	MX6_PAD_ENET_MDIO__ENET_MDIO, MX6_PAD_ENET_TXD0__ENET_TX_DATA0,
	MX6_PAD_ENET_TXD1__ENET_TX_DATA1, MX6_PAD_ENET_TX_EN__ENET_TX_EN,
	MX6_PAD_ENET_RXD0__ENET_RX_DATA0, MX6_PAD_ENET_RXD1__ENET_RX_DATA1,
	MX6_PAD_ENET_CRS_DV__ENET_RX_EN, MX6_PAD_ENET_RX_ER__ENET_RX_ER,
	MX6_PAD_DISP0_DAT10__GPIO4_IO31,
};
void setbits_le32(void *address, u32 bits);
void imx_iomux_v3_setup_pad(iomux_v3_cfg_t pad);
void imx_iomux_v3_setup_multiple_pads(const iomux_v3_cfg_t *pads, unsigned count);
int enable_fec_anatop_clock(int index, int freq);
void enable_enet_clk(unsigned char enable);
ulong get_timer(ulong base);
void mdelay(unsigned long ms);
