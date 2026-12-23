// SPDX-License-Identifier: GPL-2.0+
/* XZ RMII host link and RTL8309M LAN hub, following the stock XZ loader:
 * Pioneer GPL U-Boot 2009.08 built with CONFIG_PDJ=3 (CONFIG_PDJ_RMII_LANHUB;
 * its LANHUB strings are in captured loader A). Stock sources:
 * board mx6q_sabresd.c enet_board_init(), drivers/net/mxc_fec.c fec_init(),
 * rmii_lanhub_init() and setFecDuplexSpeed(), drivers/net/rtl8309n_asicdrv.c.
 *
 * Stock behavior reproduced here:
 *  - internal 50 MHz ENET reference out on GPIO_16 (GPR1 ENET_CLK_SEL);
 *  - hub reset GPIO4_IO31 released (board_init, before any network use);
 *  - hub external MAC port Ext0 (the SoC side) forced to RMII, 100 Mb/s full
 *    duplex, link up, no autonegotiation and no pause: two MAC-page writes;
 *  - before networking, wait for cable link: 5 s, from the unit's measured
 *    link time (stock waited 20 s, and only on its lanhub_host_port, 0; here
 *    any of the hub's eight ports ends the wait). Unlike stock, no link means
 *    no network step: the boot command goes straight to the kernel slots
 *    (xz_link=down).
 * Deliberate differences: the reset line is driven high before it becomes an
 * output (stock enabled the output first, briefly driving it low); host-port
 * autonegotiation is not restarted; the read-only port 6 (usblan_port_half=0)
 * report is omitted; the link status is read through the hub's PHY page
 * accessor rather than in the page state stock happened to leave.
 */
#ifdef XZ_ETHERNET_HOST_TEST
#include "ethernet_host.h"
#else
#include <env.h>
#include <miiphy.h>
#include <phy.h>
#include <time.h>
#include <asm/arch/clock.h>
#include <asm/arch/imx-regs.h>
#include <asm/arch/mx6-pins.h>
#include <asm/io.h>
#include <asm/mach-imx/iomux-v3.h>
#include <linux/delay.h>
#include <linux/errno.h>
#include <linux/mii.h>
#endif
#include "stage.h"

#define GPIO_DR			0x0
#define GPIO_GDIR		0x4
#define XZ_HUB_RESET		(1U << 31)	/* GPIO4_IO31, active low */

/* MDIO address 8, register 31 selects PHY pages (bit 15) or a MAC page (low byte). */
#define HUB_CTRL_PHY		8
#define HUB_PAGE_REG		31
#define HUB_PAGE_PHY		0x8000
#define HUB_PAGE_MASK		0x00ff
#define HUB_PAGE_PARKED		0x0a	/* unused PHY page, as rtl8309n_reg_set */
#define HUB_PAGE_MAC_RETURN	0x7fff	/* stock's ~0x8000 after a PHY-page access */
/* Ext0 interface mode: MDIO 3, register 16, MAC page 17, bits 2:0. */
#define HUB_MODE_PHY		3
#define HUB_MODE_REG		16
#define HUB_MODE_PAGE		17
#define HUB_MODE_MASK		0x0007
#define HUB_MODE_RMII		0x0003
/* Ext0 MAC ability: MDIO 8, register 16, MAC page 0, bits 7:0. */
#define HUB_ABILITY_PHY		8
#define HUB_ABILITY_REG		16
#define HUB_ABILITY_PAGE	0
#define HUB_ABILITY_MASK	0x00ff
/* nway off (bit 0), link up (1), full duplex (2), 100 Mb/s (3); pause bits 5/6 clear. */
#define HUB_ABILITY_FORCED	0x000f

#define XZ_HUB_PORTS		8	/* the RTL8309M's PHY ports, 0 to 7: a cable in any jack is a link */
#define XZ_HUB_READY_MS		200
#define XZ_HUB_LINK_MS		5000	/* measured: up 2.2 to 2.3 s after the loader starts (2026-12-10); stock waited 20 s */
#define XZ_HUB_LINK_POLL_MS	100

static const iomux_v3_cfg_t enet_pads[] = {
	MX6_PAD_GPIO_16__ENET_REF_CLK | MUX_PAD_CTRL(0x4001b098),
	MX6_PAD_ENET_MDC__ENET_MDC | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_MDIO__ENET_MDIO | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_TXD0__ENET_TX_DATA0 | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_TXD1__ENET_TX_DATA1 | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_TX_EN__ENET_TX_EN | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_RXD0__ENET_RX_DATA0 | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_RXD1__ENET_RX_DATA1 | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_CRS_DV__ENET_RX_EN | MUX_PAD_CTRL(0x1b0b0),
	MX6_PAD_ENET_RX_ER__ENET_RX_ER | MUX_PAD_CTRL(0x1b0b0),
};

static const iomux_v3_cfg_t hub_reset_pad =
	MX6_PAD_DISP0_DAT10__GPIO4_IO31 | MUX_PAD_CTRL(0x88);

void xz_lanhub_release(void)
{
	imx_iomux_v3_setup_pad(hub_reset_pad);
	setbits_le32((void *)(GPIO4_BASE_ADDR + GPIO_DR), XZ_HUB_RESET);
	setbits_le32((void *)(GPIO4_BASE_ADDR + GPIO_GDIR), XZ_HUB_RESET);
}

int board_interface_eth_init(struct udevice *dev, phy_interface_t interface)
{
	if (interface != PHY_INTERFACE_MODE_RMII)
		return -EINVAL;
	imx_iomux_v3_setup_multiple_pads(enet_pads, ARRAY_SIZE(enet_pads));
	/* GPIO16 receives the internal 50 MHz ENET reference. */
	setbits_le32((void *)(IOMUXC_BASE_ADDR + 4), 1 << 21);
	if (enable_fec_anatop_clock(0, ENET_50MHZ))
		return -EIO;
	enable_enet_clk(1);
	return 0;
}

static int hub_read(struct mii_dev *bus, int phy, int reg)
{
	return bus->read(bus, phy, MDIO_DEVAD_NONE, reg);
}

static int hub_write(struct mii_dev *bus, int phy, int reg, int value)
{
	return bus->write(bus, phy, MDIO_DEVAD_NONE, reg, value);
}

static int hub_select_mac_page(struct mii_dev *bus, int page)
{
	int select = hub_read(bus, HUB_CTRL_PHY, HUB_PAGE_REG);

	if (select < 0)
		return select;
	return hub_write(bus, HUB_CTRL_PHY, HUB_PAGE_REG,
			 (select & ~(HUB_PAGE_PHY | HUB_PAGE_MASK)) | page);
}

/* rtl8309n_reg_get */
static int hub_mac_get(struct mii_dev *bus, int phy, int reg, int page)
{
	int ret = hub_select_mac_page(bus, page);

	return ret ? ret : hub_read(bus, phy, reg);
}

/* rtl8309n_reg_set: PHY pages, park the target PHY page, MAC page, write. */
static int hub_mac_set(struct mii_dev *bus, int phy, int reg, int page, int value)
{
	int select, ret;

	ret = hub_write(bus, HUB_CTRL_PHY, HUB_PAGE_REG, HUB_PAGE_PHY);
	if (ret)
		return ret;
	select = hub_read(bus, phy, HUB_PAGE_REG);
	if (select < 0)
		return select;
	ret = hub_write(bus, phy, HUB_PAGE_REG, (select & ~HUB_PAGE_MASK) | HUB_PAGE_PARKED);
	if (!ret)
		ret = hub_select_mac_page(bus, page);
	return ret ? ret : hub_write(bus, phy, reg, value);
}

/* rtl8309n_phyReg_get: PHY page `page` of `phy`, then back to MAC pages. */
static int hub_phy_get(struct mii_dev *bus, int phy, int reg, int page)
{
	int select, value, ret;

	ret = hub_write(bus, HUB_CTRL_PHY, HUB_PAGE_REG, HUB_PAGE_PHY);
	if (ret)
		return ret;
	select = hub_read(bus, phy, HUB_PAGE_REG);
	if (select < 0)
		return select;
	ret = hub_write(bus, phy, HUB_PAGE_REG, (select & ~HUB_PAGE_MASK) | page);
	if (ret)
		return ret;
	value = hub_read(bus, phy, reg);
	ret = hub_write(bus, HUB_CTRL_PHY, HUB_PAGE_REG, HUB_PAGE_MAC_RETURN);
	return value < 0 ? value : ret ? ret : value;
}

static int hub_mac_force(struct mii_dev *bus, int phy, int reg, int page, int mask, int bits)
{
	int value = hub_mac_get(bus, phy, reg, page), ret;

	if (value < 0)
		return value;
	ret = hub_mac_set(bus, phy, reg, page, (value & ~mask) | bits);
	if (ret)
		return ret;
	value = hub_mac_get(bus, phy, reg, page);
	if (value < 0)
		return value;
	return (value & mask) == bits ? value : -EIO;
}

static bool hub_present(struct mii_dev *bus)
{
	ulong start = get_timer(0);
	int select;

	for (;;) {
		select = hub_read(bus, HUB_CTRL_PHY, HUB_PAGE_REG);
		if (select >= 0 && select != 0xffff)
			return true;
		if (get_timer(start) >= XZ_HUB_READY_MS)
			return false;
		mdelay(10);
	}
}

static void hub_wait_link(struct mii_dev *bus)
{
	ulong start = get_timer(0);
	int status, port;
	bool answered;

	for (;;) {
		answered = false;
		for (port = 0; port < XZ_HUB_PORTS; port++) {
			status = hub_phy_get(bus, port, MII_BMSR, 0);
			if (status < 0 || status == 0xffff)
				continue;
			answered = true;
			if (!(status & BMSR_LSTATUS))
				continue;
			printf("LAN hub: port %d link up after %lu ms\n", port, get_timer(start));
			xz_stage_mark(XZ_STAGE_LINK_UP);
			env_set("xz_link", "up");
			return;
		}
		if (!answered) {
			puts("LAN hub: no port's status available\n");
			return;
		}
		if (get_timer(start) >= XZ_HUB_LINK_MS) {
			printf("LAN hub: no link on any port after %d ms\n", XZ_HUB_LINK_MS);
			env_set("xz_link", "down");	/* the boot command skips the network */
			return;
		}
		mdelay(XZ_HUB_LINK_POLL_MS);
	}
}

/* Runs once, after the FEC registers its MDIO bus, for the fixed-link PHY.
 * Hub problems are reported, not fatal: networking is still attempted.
 */
int board_phy_config(struct phy_device *phydev)
{
	struct mii_dev *bus = phydev->bus;
	int mode, ability;

	if (bus && hub_present(bus)) {
		mode = hub_mac_force(bus, HUB_MODE_PHY, HUB_MODE_REG, HUB_MODE_PAGE,
				     HUB_MODE_MASK, HUB_MODE_RMII);
		ability = hub_mac_force(bus, HUB_ABILITY_PHY, HUB_ABILITY_REG,
					HUB_ABILITY_PAGE, HUB_ABILITY_MASK,
					HUB_ABILITY_FORCED);
		if (mode >= 0 && ability >= 0)
			printf("LAN hub: Ext0 RMII 100/full forced (mode %04x ability %04x)\n",
			       mode, ability);
		else
			printf("LAN hub: Ext0 configuration failed (mode %d ability %d)\n",
			       mode, ability);
		hub_wait_link(bus);
	} else {
		puts("LAN hub: no MDIO response; not configured\n");
	}
	return phydev->drv->config ? phydev->drv->config(phydev) : 0;
}
