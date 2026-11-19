/*
 * (C) Copyright 2000-2004
 * Wolfgang Denk, DENX Software Engineering, wd@denx.de.
 *
 * (C) Copyright 2008-2012 Freescale Semiconductor, Inc.
 *
 * See file CREDITS for list of people who contributed to this
 * project.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License as
 * published by the Free Software Foundation; either version 2 of
 * the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 59 Temple Place, Suite 330, Boston,
 * MA 02111-1307 USA
 */

#ifdef CONFIG_ARCH_MMU
#include <asm/arch/mmu.h>
#endif

#include <common.h>
#include <malloc.h>

#include <asm/fec.h>

#include <command.h>
#include <net.h>
#include <miiphy.h>
#include <linux/types.h>
#include <asm/io.h>

#undef	ET_DEBUG
//#define MII_DEBUG
#undef	MII_DEBUG

/* Ethernet Transmit and Receive Buffers */
#define DBUF_LENGTH		1520
#define TX_BUF_CNT		2
#define PKT_MAXBUF_SIZE		1518
#define PKT_MINBUF_SIZE		64
#define PKT_MAXBLR_SIZE		1520
#define LAST_PKTBUFSRX		(PKTBUFSRX - 1)
#define BD_ENET_RX_W_E		(BD_ENET_RX_WRAP | BD_ENET_RX_EMPTY)
#define BD_ENET_TX_RDY_LST	(BD_ENET_TX_READY | BD_ENET_TX_LAST)

/* the defins of MII operation */
#define FEC_MII_ST      0x40000000
#define FEC_MII_OP_OFF  28
#define FEC_MII_OP_MASK 0x03
#define FEC_MII_OP_RD   0x02
#define FEC_MII_OP_WR   0x01
#define FEC_MII_PA_OFF  23
#define FEC_MII_PA_MASK 0xFF
#define FEC_MII_RA_OFF  18
#define FEC_MII_RA_MASK 0xFF
#define FEC_MII_TA      0x00020000
#define FEC_MII_DATA_OFF 0
#define FEC_MII_DATA_MASK 0x0000FFFF

#define FEC_MII_FRAME   (FEC_MII_ST | FEC_MII_TA)
#define FEC_MII_OP(x)   (((x) & FEC_MII_OP_MASK) << FEC_MII_OP_OFF)
#define FEC_MII_PA(pa)  (((pa) & FEC_MII_PA_MASK) << FEC_MII_PA_OFF)
#define FEC_MII_RA(ra)  (((ra) & FEC_MII_RA_MASK) << FEC_MII_RA_OFF)
#define FEC_MII_SET_DATA(v) (((v) & FEC_MII_DATA_MASK) << FEC_MII_DATA_OFF)
#define FEC_MII_GET_DATA(v) (((v) >> FEC_MII_DATA_OFF) & FEC_MII_DATA_MASK)
#define FEC_MII_READ(pa, ra) ((FEC_MII_FRAME | FEC_MII_OP(FEC_MII_OP_RD)) |\
					FEC_MII_PA(pa) | FEC_MII_RA(ra))
#define FEC_MII_WRITE(pa, ra, v) (FEC_MII_FRAME | FEC_MII_OP(FEC_MII_OP_WR)|\
			FEC_MII_PA(pa) | FEC_MII_RA(ra) | FEC_MII_SET_DATA(v))

#if defined(CONFIG_MX6Q) || defined(CONFIG_MX6DL)
extern int mx6_rgmii_rework(char *devname, int phy_addr);
#endif

#define PHY_MIPSCR_LINK_UP	(0x1 << 10)
#define PHY_MIPSCR_SPEED_MASK	(0x3 << 14)
#define PHY_MIPSCR_1000M	(0x2 << 14)
#define PHY_MIPSCR_100M		(0x1 << 14)
#define PHY_MIPSCR_FULL_DUPLEX	(0x1 << 13)

#ifndef CONFIG_SYS_CACHELINE_SIZE
#define CONFIG_SYS_CACHELINE_SIZE 32
#endif

#ifndef CONFIG_FEC_TIMEOUT
#define FEC_MII_TIMEOUT		50000
#else
#define FEC_MII_TIMEOUT		CONFIG_FEC_TIMEOUT
#endif

#ifndef CONFIG_FEC_TICKET
#define FEC_MII_TICK         	2
#else
#define FEC_MII_TICK         	CONFIG_FEC_TICKET
#endif

/* define phy ID */
#define PHY_OUID_MASK		0x1FFFFF8
#define PHY_OUID_GET(high_bits, low_bits) \
				((high_bits << 19) | (low_bits << 3))
#define PHY_ATHEROS_OUID_GET(valh, vall) \
				PHY_OUID_GET((valh & 0x3F), vall)
#define PHY_MICREL_OUID_GET(valh, vall) \
				PHY_OUID_GET((valh >> 10), vall)
#define PHY_AR8031_OUID         PHY_OUID_GET(0x34, 0x4D)
#define PHY_AR8033_OUID		PHY_OUID_GET(0x34, 0x4D)
#define PHY_KSZ9021_OUID	PHY_OUID_GET(0x5, 0x22)

/* Get phy ID */
static unsigned int fec_phy_ouid;
#define phy_is_ksz9021() (((fec_phy_ouid & PHY_OUID_MASK) == PHY_KSZ9021_OUID) \
			? 1 : 0)
#define phy_is_ar8031()	(((fec_phy_ouid & PHY_OUID_MASK) == PHY_AR8031_OUID) \
			? 1 : 0)
#define phy_is_ar8033()	(((fec_phy_ouid & PHY_OUID_MASK) == PHY_AR8033_OUID) \
			? 1 : 0)

DECLARE_GLOBAL_DATA_PTR;

#if defined(CONFIG_MII_GASKET)
/*
 * RMII mode to be configured via a gasket
 */
#define FEC_MIIGSK_CFGR_FRCONT (1 << 6)
#define FEC_MIIGSK_CFGR_LBMODE (1 << 4)
#define FEC_MIIGSK_CFGR_EMODE (1 << 3)
#define FEC_MIIGSK_CFGR_IF_MODE_MASK (3 << 0)
#define FEC_MIIGSK_CFGR_IF_MODE_MII (0 << 0)
#define FEC_MIIGSK_CFGR_IF_MODE_RMII (1 << 0)

#define FEC_MIIGSK_ENR_READY (1 << 2)
#define FEC_MIIGSK_ENR_EN (1 << 1)

static inline void fec_localhw_setup(volatile fec_t *fecp)
{
	/*
	 * Set up the MII gasket for RMII mode
	 */
	printf("FEC: enable RMII gasket\n");

	/* disable the gasket and wait */
	fecp->fec_miigsk_enr = 0;
	while (fecp->fec_miigsk_enr & FEC_MIIGSK_ENR_READY)
		udelay(1);

	/* configure the gasket for RMII, 50 MHz, no loopback, no echo */
	fecp->fec_miigsk_cfgr = FEC_MIIGSK_CFGR_IF_MODE_RMII;

	/* re-enable the gasket */
	fecp->fec_miigsk_enr = FEC_MIIGSK_ENR_EN;

	while (!(fecp->fec_miigsk_enr & FEC_MIIGSK_ENR_READY))
		udelay(1);
}
#else
static inline void fec_localhw_setup(volatile fec_t *fecp)
{
}
#endif

#if defined(CONFIG_CMD_NET) && defined(CONFIG_NET_MULTI)

struct fec_info_s fec_info[] = {
	{
	 0,			/* index */
	 CONFIG_FEC0_IOBASE,	/* iobase */
	 CONFIG_FEC0_PHY_ADDR,	/* phy_addr */
	 0,			/* dup_spd */
	 0,			/* phy_name */
	 0,			/* phyname_init */
	 0,			/* RX BD */
	 0,			/* TX BD */
	 0,			/* rx Index */
	 0,			/* tx Index */
	 0,			/* tx buffer */
#ifdef CONFIG_ARCH_MMU
	 { 0 },			/* rx buffer */
#endif
	 0,			/* initialized flag */
	 },
};

static int mxc_fec_mii_read(char *devname, unsigned char addr,
			    unsigned char reg, unsigned short *value);
static int mxc_fec_mii_write(char *devname, unsigned char addr,
			     unsigned char reg, unsigned short value);
int fec_send(struct eth_device *dev, volatile void *packet, int length);
int fec_recv(struct eth_device *dev);
int fec_init(struct eth_device *dev, bd_t *bd);
void fec_halt(struct eth_device *dev);
void fec_reset(struct eth_device *dev);

static void mxc_fec_mii_init(volatile fec_t *fecp)
{
#ifdef CONFIG_PDJ
	u32 clk = mxc_get_clock(MXC_IPG_CLK);
	u32 speed;
 #ifdef MII_DEBUG
	printf("%s() MDC CLK: %d\n", __FUNCTION__, CONFIG_FEC0_RMII_MDC_CLK);
	printf("%s() MXC_IPG_CLK: %d\n", __FUNCTION__, clk);
 #endif
	speed = ((clk + (CONFIG_FEC0_RMII_MDC_CLK - 1))/(CONFIG_FEC0_RMII_MDC_CLK * 2)) - 1;
 #ifdef MII_DEBUG
	printf("%s() speed: %d (0x%x)\n", __FUNCTION__, speed, speed);
 #endif
	fecp->mscr = (fecp->mscr & (~0x7E)) | (speed << 1);
 #ifdef MII_DEBUG
	printf("%s() ENET_MSCR: 0x%x\n", __FUNCTION__, fecp->mscr);
 #endif
#else
	u32 clk;
	clk = mxc_get_clock(MXC_IPG_CLK);

	fecp->mscr = (fecp->mscr & (~0x7E)) | (((clk + 499999) / 5000000) << 1);
#endif
}

#ifndef CONFIG_PDJ_RMII_LANHUB
static void mxc_fec_phy_powerup(char *devname, int phy_addr)
{
	unsigned short value = 0;
	mxc_fec_mii_read(devname, phy_addr, PHY_BMCR, &value);
	if (value & PHY_BMCR_POWD)
		mxc_fec_mii_write(devname, phy_addr, PHY_BMCR, (value & ~PHY_BMCR_POWD));
}
#endif

static void mxc_get_phy_ouid(char *devname, int phy_addr)
{
	unsigned short value1, value2;

	mxc_fec_mii_read(devname, phy_addr, PHY_PHYIDR1, &value1);
	mxc_fec_mii_read(devname, phy_addr, PHY_PHYIDR2, &value2);

	fec_phy_ouid = PHY_ATHEROS_OUID_GET(value2, value1);
	if (phy_is_ar8031())
		return;
	else if (phy_is_ar8033())
		return;

	fec_phy_ouid = PHY_MICREL_OUID_GET(value2, value1);
	if (phy_is_ksz9021())
		return;

	fec_phy_ouid = 0xFFFFFFFF;
}

#ifdef CONFIG_PDJ_RMII_LANHUB
int ___fec_mii_read(volatile fec_t *fecp, unsigned char addr,
				 unsigned char reg, unsigned short *value)
#else
static inline int __fec_mii_read(volatile fec_t *fecp, unsigned char addr,
				 unsigned char reg, unsigned short *value)
#endif
{
	int waiting = FEC_MII_TIMEOUT;
	if (fecp->eir & FEC_EIR_MII)
		fecp->eir = FEC_EIR_MII;

	fecp->mmfr = FEC_MII_READ(addr, reg);
	while (1) {
		if (fecp->eir & FEC_EIR_MII) {
			fecp->eir = FEC_EIR_MII;
			break;
		}
		if ((waiting--) <= 0)
			return -1;
		udelay(FEC_MII_TICK);
	}
	*value = FEC_MII_GET_DATA(fecp->mmfr);
	return 0;
}

#ifdef CONFIG_PDJ_RMII_LANHUB
int ___fec_mii_write(volatile fec_t *fecp, unsigned char addr,
				 unsigned char reg, unsigned short value)
#else
static inline int __fec_mii_write(volatile fec_t *fecp, unsigned char addr,
				  unsigned char reg, unsigned short value)
#endif
{
	int waiting = FEC_MII_TIMEOUT;
	if (fecp->eir & FEC_EIR_MII)
		fecp->eir = FEC_EIR_MII;

	fecp->mmfr = FEC_MII_WRITE(addr, reg, value);
	while (1) {
		if (fecp->eir & FEC_EIR_MII) {
			fecp->eir = FEC_EIR_MII;
			break;
		}
		if ((waiting--) <= 0)
			return -1;
		udelay(FEC_MII_TICK);
	}
	return 0;
}

#ifdef CONFIG_PDJ_RMII_LANHUB

#include "rtl8309n_types.h"
extern int32 rtl8309n_phyReg_set_(volatile fec_t *fecp, uint32 phyad, uint32 regad, uint32 npage, uint32 value);
extern int32 rtl8309n_phyReg_get_(volatile fec_t *fecp, uint32 phyad, uint32 regad, uint32 npage, uint32 *pvalue);

static inline int __fec_mii_read (
	volatile fec_t *fecp,
	unsigned char addr, unsigned char reg, unsigned short *value)
{
#if 1
	unsigned int tmp = 0;
	int ret = rtl8309n_phyReg_get_(fecp, addr, reg, 0, &tmp);
	*value = (unsigned short)tmp;
	return ret;
#else
	/* refer to rtl8309n_phyReg_get() */

	unsigned short regval = 0;
	int ret = 0;

	/* choose PHY page through phy 8 reg31 bit 15 = 1 */
	ret = ___fec_mii_write(fecp, 8, 31, 0x8000);
	if (ret < 0) return ret;

	/* set phy page number */
	ret = ___fec_mii_read(fecp, addr, 31, &regval);
	if (ret < 0) return ret;
	regval &= ~0xff;
//	regval |= npage;	/* npage need to be 0 */
	ret = ___fec_mii_write(fecp, addr, 31, regval);
	if (ret < 0) return ret;

	/* read phy register */
	ret = ___fec_mii_read(fecp, addr, reg, value);
	if (ret < 0) return ret;

	/* switch back to mac register */
	ret = ___fec_mii_write(fecp, 8, 31, 0x7fff);
	if (ret < 0) return ret;

	return 0;
#endif
}

static inline int __fec_mii_write (
	volatile fec_t *fecp,
	unsigned char addr, unsigned char reg, unsigned short value)
{
#if 1
	return rtl8309n_phyReg_set_(fecp, addr, reg, 0, value);
#else
	/* refer to rtl8309n_phyReg_set() */

	unsigned short regval = 0;
	int ret = 0;

	/* choose PHY page through phy 8 reg31 bit 15 = 1 */
	ret = ___fec_mii_write(fecp, 8, 31, 0x8000);
	if (ret < 0) return ret;

	/* set phy page number */
	ret = ___fec_mii_read(fecp, addr, 31, &regval);
	if (ret < 0) return ret;
	regval &= ~0xff;
//	regval |= npage;	/* npage need to be 0 */
	ret = ___fec_mii_write(fecp, addr, 31, regval);
	if (ret < 0) return ret;

	/* write phy register */
	ret = ___fec_mii_write(fecp, addr, reg, value);
	if (ret < 0) return ret;

	/* switch back to mac register */
	ret = ___fec_mii_write(fecp, 8, 31, 0x7fff);
	if (ret < 0) return ret;

	return 0;
#endif
}
#endif /* CONFIG_PDJ_RMII_LANHUB */

static int mxc_fec_mii_read(char *devname, unsigned char addr,
			    unsigned char reg, unsigned short *value)
{
	struct eth_device *dev = eth_get_dev_by_name(devname);
	struct fec_info_s *info;
	volatile fec_t *fecp;

	if (!dev)
		return -1;
	info = dev->priv;
	fecp = (fec_t *) (info->iobase);

#ifdef CONFIG_CMD_MII_RESET
	fec_reset(dev);
	mxc_fec_mii_init(fecp);
#endif

	return __fec_mii_read(fecp, addr, reg, value);
}

static int mxc_fec_mii_write(char *devname, unsigned char addr,
			     unsigned char reg, unsigned short value)
{
	struct eth_device *dev = eth_get_dev_by_name(devname);
	struct fec_info_s *info;
	volatile fec_t *fecp;
	if (!dev)
		return -1;
	info = dev->priv;
	fecp = (fec_t *) (info->iobase);

#ifdef CONFIG_CMD_MII_RESET
	fec_reset(dev);
	mxc_fec_mii_init(fecp);
#endif

	return __fec_mii_write(fecp, addr, reg, value);
}

#ifdef CONFIG_DISCOVER_PHY
static inline int __fec_mii_info(volatile fec_t *fecp, unsigned char addr)
{
	unsigned int id = 0;
	unsigned short val;
	if (__fec_mii_read(fecp, addr, PHY_PHYIDR2, &val) != 0)
		return -1;
	id = val;
	if (id == 0xFFFF)
		return -1;

	if (__fec_mii_read(fecp, addr, PHY_PHYIDR1, &val) != 0)
		return -1;

	if (val == 0xFFFF)
		return -1;

	id |= val << 16;

	printf("PHY identify @ 0x%x = 0x%08x\n", addr, id);
	return 0;
}

static int mxc_fec_mii_discover_phy(struct eth_device *dev)
{
	unsigned int addr;
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);
	for (addr = 0; addr < 0x20; addr++) {
		if (!__fec_mii_info(fecp, addr))
			return addr;
	}
	return -1;
}
#endif

static inline u16 getFecPhyStatus(volatile fec_t *fecp, unsigned char addr)
{
	unsigned short val;
	if (__fec_mii_read(fecp, addr, PHY_BMSR, &val) != 0)
		return 0;
	return val;
}

static void setFecDuplexSpeed(volatile fec_t *fecp, unsigned char addr,
			      int dup_spd)
{
	unsigned short val = 0;
	int ret, cnt;

	printf ("%s() addr:%d  dup_spd:0x%X\n", __func__, addr, dup_spd);

#ifdef CONFIG_MX28
	/* Dummy read with delay to get phy start working */
	do {
		__fec_mii_read(fecp, CONFIG_FEC0_PHY_ADDR, PHY_PHYIDR1, &val);
		udelay(10000);
 #ifdef MII_DEBUG
		printf("Dummy read on phy\n");
 #endif
	} while (val == 0 || val == 0xffff);
#endif

	ret = __fec_mii_read(fecp, addr, PHY_BMCR, &val);
	switch (dup_spd >> 16) {
	case HALF:
		printf ("%s() HALF\n", __func__);
		val &= (~PHY_BMCR_DPLX);
		break;
	case FULL:
		printf ("%s() FULL\n", __func__);
		val |= PHY_BMCR_DPLX;
		break;
	default:
		printf ("%s() default\n", __func__);
		val |= PHY_BMCR_AUTON | PHY_BMCR_RST_NEG;
	}

	ret |= __fec_mii_write(fecp, addr, PHY_BMCR, val);

	if (!ret && (val & PHY_BMCR_AUTON)) {
		ret = 0;
		while (ret++ < 100) {
			if (__fec_mii_read(fecp, addr, PHY_BMSR, &val))
				break;
			if (!(val & PHY_BMSR_AUTN_ABLE))
				break;
			if (val & PHY_BMSR_AUTN_COMP)
				break;
		};
	}

	/* wait the cable link */
	for (cnt = 0; cnt < 200; cnt++) {
		val = 0;
		ret = __fec_mii_read(fecp, addr, PHY_BMSR, &val);
		if (val & PHY_BMSR_LS)
			break;
		udelay(100*1000);
	}

	if (ret) {
		/* set default mode to 100M full duplex */
		dup_spd = _100BASET | (FULL << 16);
	} else {
		if (val & PHY_BMSR_LS) {
			printf("FEC: Link is Up %x\n", val);
		} else {
			printf("FEC: Link is down %x\n", val);
		}

		/* for Atheros PHY */
		if (phy_is_ar8031() || phy_is_ar8033()) {
			ret = __fec_mii_read(fecp, addr, PHY_MIPSCR, &val);
			if (ret)
				dup_spd = _100BASET | (FULL << 16);
			else {
				if ((val & PHY_MIPSCR_SPEED_MASK) == PHY_MIPSCR_1000M)
					dup_spd = _1000BASET;
				else if ((val & PHY_MIPSCR_SPEED_MASK) == PHY_MIPSCR_100M)
					dup_spd = _100BASET;
				else
					dup_spd = _10BASET;

				if (val & PHY_MIPSCR_FULL_DUPLEX)
					dup_spd |= (FULL << 16);
				else
					dup_spd |= (HALF << 16);
			}
		} else if (phy_is_ksz9021()) { /* for Micrel phy */
			ret = __fec_mii_read(fecp, addr, 0x1f, &val);
			if (ret)
				dup_spd = _100BASET | (FULL << 16);
			else {
				if (val & (1 << 6))
					dup_spd = _1000BASET;
				else if (val & (1 << 5))
					dup_spd = _100BASET;
				else
					dup_spd = _10BASET;
				if (val & (1 << 3))
					dup_spd |= (FULL << 16);
				else
					dup_spd |= (HALF << 16);
			}
		} else { /* for SMSC and other unknow phys */
			ret = __fec_mii_read(fecp, addr, PHY_BMSR, &val);
			if (ret)
				dup_spd = _100BASET | (FULL << 16);
			else {
				if (val & (PHY_BMSR_100TXF | PHY_BMSR_100TXH | PHY_BMSR_100T4))
					dup_spd = _100BASET;
				else
					dup_spd = _10BASET;
				if (val & (PHY_BMSR_100TXF | PHY_BMSR_10TF))
					dup_spd |= (FULL << 16);
				else
					dup_spd |= (HALF << 16);
			}
		}
	}

	if ((dup_spd >> 16) == FULL) {
		/* Set maximum frame length */
#ifdef CONFIG_RMII
		fecp->rcr = FEC_RCR_MAX_FL(PKT_MAXBUF_SIZE) | FEC_RCR_RMII_MODE;
#else
		fecp->rcr = FEC_RCR_MAX_FL(PKT_MAXBUF_SIZE) | FEC_RCR_MII_MODE;
#endif
		fecp->tcr = FEC_TCR_FDEN;
	} else {
		/* Half duplex mode */
#ifdef CONFIG_RMII
		fecp->rcr = FEC_RCR_MAX_FL(PKT_MAXBUF_SIZE) |
			FEC_RCR_RMII_MODE | FEC_RCR_DRT;
#else
		fecp->rcr = FEC_RCR_MAX_FL(PKT_MAXBUF_SIZE) |
			FEC_RCR_MII_MODE | FEC_RCR_DRT;
#endif
		fecp->tcr &= ~FEC_TCR_FDEN;
	}

#if defined(CONFIG_MX6Q) || defined(CONFIG_MX6DL)
	if ((dup_spd & 0xFFFF) == _1000BASET) {
		fecp->ecr |= (0x1 << 5);
	} else if ((dup_spd & 0xFFFF) == _100BASET) {
		fecp->ecr &= ~(0x1 << 5);
	} else {
		fecp->ecr &= ~(0x1 << 5);
		fecp->rcr |= (0x1 << 9);
	}
#endif

#ifdef ET_DEBUG
	if ((dup_spd & 0xFFFF) == _1000BASET)
		printf("1000Mbps\n");
	else if ((dup_spd & 0xFFFF) == _100BASET)
		printf("100Mbps\n");
	else
		printf("10Mbps\n");
#endif
}

#ifdef CONFIG_MX28
static void swap_packet(void *packet, int length)
{
	int i;
	unsigned int *buf = packet;

	for (i = 0; i < (length + 3) / 4; i++, buf++)
		*buf = __swab32(*buf);
}
#endif

extern int fec_get_mac_addr(unsigned char *mac);
static int fec_get_hwaddr(struct eth_device *dev, unsigned char *mac)
{
#ifdef CONFIG_GET_FEC_MAC_ADDR_FROM_IIM
	fec_get_mac_addr(mac);

	return 0;
#else
	return -1;
#endif
}

static int fec_set_hwaddr(struct eth_device *dev)
{
	uchar *mac = dev->enetaddr;
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *)(info->iobase);

	writel(0, &fecp->iaur);
	writel(0, &fecp->ialr);
	writel(0, &fecp->gaur);
	writel(0, &fecp->galr);

	/*
	 * Set physical address
	 */
	writel((mac[0] << 24) + (mac[1] << 16) + (mac[2] << 8) + mac[3],
			&fecp->palr);
	writel((mac[4] << 24) + (mac[5] << 16) + 0x8808, &fecp->paur);

	return 0;
}

#if 0	/* for debug */
void dbgFecRegs(struct eth_device *dev);
static int send_count = 1;
#endif

int fec_send(struct eth_device *dev, volatile void *packet, int length)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);
	int j, rc;
	u16 phyStatus = 0;

	__fec_mii_read(fecp, info->phy_addr, PHY_BMSR, &phyStatus);

	if (!(phyStatus & PHY_BMSR_LS)) {
		printf("FEC: Link is down %x\n", phyStatus);
		return -1;
	}

	/* section 16.9.23.3
	 * Wait for ready
	 */
	j = 0;
	while ((info->txbd[info->txIdx].cbd_sc & BD_ENET_TX_READY) &&
	       (j < FEC_MAX_TIMEOUT)) {
		udelay(FEC_TIMEOUT_TICKET);
		j++;
	}
	if (j >= FEC_MAX_TIMEOUT)
		printf("TX not ready\n");

#if 0	/* for debug */
	if (send_count <= 0)
		dbgFecRegs(dev);
#endif

#ifdef CONFIG_MX28
	swap_packet((void *)packet, length);
#endif

#ifdef CONFIG_ARCH_MMU
	memcpy(ioremap_nocache((ulong)info->txbd[info->txIdx].cbd_bufaddr,
			length),
			(void *)packet, length);
#else
	info->txbd[info->txIdx].cbd_bufaddr = (uint)packet;
#endif
	info->txbd[info->txIdx].cbd_datlen = length;
	info->txbd[info->txIdx].cbd_sc =
	    (info->txbd[info->txIdx].cbd_sc & BD_ENET_TX_WRAP) |
	    BD_ENET_TX_TC | BD_ENET_TX_RDY_LST;

	/* Activate transmit Buffer Descriptor polling */
	fecp->tdar = 0x01000000;	/* Descriptor polling active    */

	/* FEC fix for MCF5275, FEC unable to initial transmit data packet.
	 * A nop will ensure the descriptor polling active completed.
	 */
	__asm__("nop");

#ifdef CONFIG_SYS_UNIFY_CACHE
	icache_invalid();
#endif
	j = 0;

	while ((info->txbd[info->txIdx].cbd_sc & BD_ENET_TX_READY) &&
	       (j < FEC_MAX_TIMEOUT)) {
		udelay(FEC_TIMEOUT_TICKET);
		j++;
	}
	if (j >= FEC_MAX_TIMEOUT)
		printf("TX timeout packet at %p\n", packet);

#if 0	/* for debug */
	if (send_count <= 0) {
		dbgFecRegs(dev);
		send_count = 100;
	}
#endif

	fecp->eir &= fecp->eir;

#ifdef ET_DEBUG
	printf("%s[%d] %s: cycles: %d    status: %x  retry cnt: %d\n",
	       __FILE__, __LINE__, __func__, j,
	       info->txbd[info->txIdx].cbd_sc,
	       (info->txbd[info->txIdx].cbd_sc & 0x003C) >> 2);
#endif
	/* return only status bits */
	rc = (info->txbd[info->txIdx].cbd_sc & BD_ENET_TX_STATS);
	info->txIdx = (info->txIdx + 1) % TX_BUF_CNT;

	return rc;
}

int fec_recv(struct eth_device *dev)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);
	int length;

	for (;;) {
#ifdef CONFIG_SYS_UNIFY_CACHE
		icache_invalid();
#endif
		/* section 16.9.23.2 */
		if (info->rxbd[info->rxIdx].cbd_sc & BD_ENET_RX_EMPTY) {
			length = -1;
			break;	/* nothing received - leave for() loop */
		}

		length = info->rxbd[info->rxIdx].cbd_datlen;

		if (info->rxbd[info->rxIdx].cbd_sc & 0x003f) {
#ifdef ET_DEBUG
			printf("%s[%d] err: %x\n",
			       __func__, __LINE__,
			       info->rxbd[info->rxIdx].cbd_sc);
#endif
			fecp->eir &= fecp->eir;
		} else {
			length -= 4;
#ifdef CONFIG_MX28
			swap_packet((void *)NetRxPackets[info->rxIdx], length);
#endif
			/* Pass the packet up to the protocol layers. */
#ifdef CONFIG_ARCH_MMU
			memcpy((void *)NetRxPackets[info->rxIdx],
				ioremap_nocache((ulong)info->rxbd[info->rxIdx].cbd_bufaddr, 0),
				length);
#endif
			NetReceive(NetRxPackets[info->rxIdx], length);

			fecp->eir |= FEC_EIR_RXF;
		}

		/* Give the buffer back to the FEC. */
		info->rxbd[info->rxIdx].cbd_datlen = 0;

		/* wrap around buffer index when necessary */
		if (info->rxIdx == LAST_PKTBUFSRX) {
			info->rxbd[PKTBUFSRX - 1].cbd_sc = BD_ENET_RX_W_E;
			info->rxIdx = 0;
		} else {
			info->rxbd[info->rxIdx].cbd_sc = BD_ENET_RX_EMPTY;
			info->rxIdx++;
		}

		/* Try to fill Buffer Descriptors */
		fecp->rdar = 0x01000000; /* Descriptor polling active    */
	}

	return length;
}

#ifdef ET_DEBUG
void dbgFecRegs(struct eth_device *dev)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);

	printf("=====\n");
	printf("ievent       %x - %x\n", (int)&fecp->eir, fecp->eir);
	printf("imask        %x - %x\n", (int)&fecp->eimr, fecp->eimr);
	printf("r_des_active %x - %x\n", (int)&fecp->rdar, fecp->rdar);
	printf("x_des_active %x - %x\n", (int)&fecp->tdar, fecp->tdar);
	printf("ecntrl       %x - %x\n", (int)&fecp->ecr, fecp->ecr);
	printf("mii_mframe   %x - %x\n", (int)&fecp->mmfr, fecp->mmfr);
	printf("mii_speed    %x - %x\n", (int)&fecp->mscr, fecp->mscr);
	printf("mii_ctrlstat %x - %x\n", (int)&fecp->mibc, fecp->mibc);
	printf("r_cntrl      %x - %x\n", (int)&fecp->rcr, fecp->rcr);
	printf("x_cntrl      %x - %x\n", (int)&fecp->tcr, fecp->tcr);
	printf("padr_l       %x - %x\n", (int)&fecp->palr, fecp->palr);
	printf("padr_u       %x - %x\n", (int)&fecp->paur, fecp->paur);
	printf("op_pause     %x - %x\n", (int)&fecp->opd, fecp->opd);
	printf("iadr_u       %x - %x\n", (int)&fecp->iaur, fecp->iaur);
	printf("iadr_l       %x - %x\n", (int)&fecp->ialr, fecp->ialr);
	printf("gadr_u       %x - %x\n", (int)&fecp->gaur, fecp->gaur);
	printf("gadr_l       %x - %x\n", (int)&fecp->galr, fecp->galr);
	printf("x_wmrk       %x - %x\n", (int)&fecp->tfwr, fecp->tfwr);
	printf("r_bound      %x - %x\n", (int)&fecp->frbr, fecp->frbr);
	printf("r_fstart     %x - %x\n", (int)&fecp->frsr, fecp->frsr);
	printf("r_drng       %x - %x\n", (int)&fecp->erdsr, fecp->erdsr);
	printf("x_drng       %x - %x\n", (int)&fecp->etdsr, fecp->etdsr);
	printf("r_bufsz      %x - %x\n", (int)&fecp->emrbr, fecp->emrbr);

	printf("\n\n\n");
}
#endif

#ifndef ET_DEBUG
void dbgFecRegs(struct eth_device *dev)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);

	printf("=====\n");
	printf("ievent       %x - %x\n", (int)&fecp->eir, fecp->eir);
	printf("imask        %x - %x\n", (int)&fecp->eimr, fecp->eimr);
	printf("r_des_active %x - %x\n", (int)&fecp->rdar, fecp->rdar);
	printf("x_des_active %x - %x\n", (int)&fecp->tdar, fecp->tdar);
	printf("ecntrl       %x - %x\n", (int)&fecp->ecr, fecp->ecr);
	printf("mii_mframe   %x - %x\n", (int)&fecp->mmfr, fecp->mmfr);
	printf("mii_speed    %x - %x\n", (int)&fecp->mscr, fecp->mscr);
	printf("mii_ctrlstat %x - %x\n", (int)&fecp->mibc, fecp->mibc);
	printf("r_cntrl      %x - %x\n", (int)&fecp->rcr, fecp->rcr);
	printf("x_cntrl      %x - %x\n", (int)&fecp->tcr, fecp->tcr);
	printf("padr_l       %x - %x\n", (int)&fecp->palr, fecp->palr);
	printf("padr_u       %x - %x\n", (int)&fecp->paur, fecp->paur);
	printf("op_pause     %x - %x\n", (int)&fecp->opd, fecp->opd);
	printf("iadr_u       %x - %x\n", (int)&fecp->iaur, fecp->iaur);
	printf("iadr_l       %x - %x\n", (int)&fecp->ialr, fecp->ialr);
	printf("gadr_u       %x - %x\n", (int)&fecp->gaur, fecp->gaur);
	printf("gadr_l       %x - %x\n", (int)&fecp->galr, fecp->galr);
	printf("x_wmrk       %x - %x\n", (int)&fecp->tfwr, fecp->tfwr);
	printf("r_bound      %x - %x\n", (int)&fecp->frbr, fecp->frbr);
	printf("r_fstart     %x - %x\n", (int)&fecp->frsr, fecp->frsr);
	printf("r_drng       %x - %x\n", (int)&fecp->erdsr, fecp->erdsr);
	printf("x_drng       %x - %x\n", (int)&fecp->etdsr, fecp->etdsr);
	printf("r_bufsz      %x - %x\n", (int)&fecp->emrbr, fecp->emrbr);
#if 0
	printf("\n");
	printf("rmon_t_drop        %x - %x\n", (int)&fecp->rmon_t_drop,
	       fecp->rmon_t_drop);
	printf("rmon_t_packets     %x - %x\n", (int)&fecp->rmon_t_packets,
	       fecp->rmon_t_packets);
	printf("rmon_t_bc_pkt      %x - %x\n", (int)&fecp->rmon_t_bc_pkt,
	       fecp->rmon_t_bc_pkt);
	printf("rmon_t_mc_pkt      %x - %x\n", (int)&fecp->rmon_t_mc_pkt,
	       fecp->rmon_t_mc_pkt);
	printf("rmon_t_crc_align   %x - %x\n", (int)&fecp->rmon_t_crc_align,
	       fecp->rmon_t_crc_align);
	printf("rmon_t_undersize   %x - %x\n", (int)&fecp->rmon_t_undersize,
	       fecp->rmon_t_undersize);
	printf("rmon_t_oversize    %x - %x\n", (int)&fecp->rmon_t_oversize,
	       fecp->rmon_t_oversize);
	printf("rmon_t_frag        %x - %x\n", (int)&fecp->rmon_t_frag,
	       fecp->rmon_t_frag);
	printf("rmon_t_jab         %x - %x\n", (int)&fecp->rmon_t_jab,
	       fecp->rmon_t_jab);
	printf("rmon_t_col         %x - %x\n", (int)&fecp->rmon_t_col,
	       fecp->rmon_t_col);
	printf("rmon_t_p64         %x - %x\n", (int)&fecp->rmon_t_p64,
	       fecp->rmon_t_p64);
	printf("rmon_t_p65to127    %x - %x\n", (int)&fecp->rmon_t_p65to127,
	       fecp->rmon_t_p65to127);
	printf("rmon_t_p128to255   %x - %x\n", (int)&fecp->rmon_t_p128to255,
	       fecp->rmon_t_p128to255);
	printf("rmon_t_p256to511   %x - %x\n", (int)&fecp->rmon_t_p256to511,
	       fecp->rmon_t_p256to511);
	printf("rmon_t_p512to1023  %x - %x\n", (int)&fecp->rmon_t_p512to1023,
	       fecp->rmon_t_p512to1023);
	printf("rmon_t_p1024to2047 %x - %x\n", (int)&fecp->rmon_t_p1024to2047,
	       fecp->rmon_t_p1024to2047);
	printf("rmon_t_p_gte2048   %x - %x\n", (int)&fecp->rmon_t_p_gte2048,
	       fecp->rmon_t_p_gte2048);
	printf("rmon_t_octets      %x - %x\n", (int)&fecp->rmon_t_octets,
	       fecp->rmon_t_octets);

	printf("\n");
	printf("ieee_t_drop      %x - %x\n", (int)&fecp->ieee_t_drop,
	       fecp->ieee_t_drop);
	printf("ieee_t_frame_ok  %x - %x\n", (int)&fecp->ieee_t_frame_ok,
	       fecp->ieee_t_frame_ok);
	printf("ieee_t_1col      %x - %x\n", (int)&fecp->ieee_t_1col,
	       fecp->ieee_t_1col);
	printf("ieee_t_mcol      %x - %x\n", (int)&fecp->ieee_t_mcol,
	       fecp->ieee_t_mcol);
	printf("ieee_t_def       %x - %x\n", (int)&fecp->ieee_t_def,
	       fecp->ieee_t_def);
	printf("ieee_t_lcol      %x - %x\n", (int)&fecp->ieee_t_lcol,
	       fecp->ieee_t_lcol);
	printf("ieee_t_excol     %x - %x\n", (int)&fecp->ieee_t_excol,
	       fecp->ieee_t_excol);
	printf("ieee_t_macerr    %x - %x\n", (int)&fecp->ieee_t_macerr,
	       fecp->ieee_t_macerr);
	printf("ieee_t_cserr     %x - %x\n", (int)&fecp->ieee_t_cserr,
	       fecp->ieee_t_cserr);
	printf("ieee_t_sqe       %x - %x\n", (int)&fecp->ieee_t_sqe,
	       fecp->ieee_t_sqe);
	printf("ieee_t_fdxfc     %x - %x\n", (int)&fecp->ieee_t_fdxfc,
	       fecp->ieee_t_fdxfc);
	printf("ieee_t_octets_ok %x - %x\n", (int)&fecp->ieee_t_octets_ok,
	       fecp->ieee_t_octets_ok);
	printf("\n");
	printf("rmon_r_drop        %x - %x\n", (int)&fecp->rmon_r_drop,
	       fecp->rmon_r_drop);
	printf("rmon_r_packets     %x - %x\n", (int)&fecp->rmon_r_packets,
	       fecp->rmon_r_packets);
	printf("rmon_r_bc_pkt      %x - %x\n", (int)&fecp->rmon_r_bc_pkt,
	       fecp->rmon_r_bc_pkt);
	printf("rmon_r_mc_pkt      %x - %x\n", (int)&fecp->rmon_r_mc_pkt,
	       fecp->rmon_r_mc_pkt);
	printf("rmon_r_crc_align   %x - %x\n", (int)&fecp->rmon_r_crc_align,
	       fecp->rmon_r_crc_align);
	printf("rmon_r_undersize   %x - %x\n", (int)&fecp->rmon_r_undersize,
	       fecp->rmon_r_undersize);
	printf("rmon_r_oversize    %x - %x\n", (int)&fecp->rmon_r_oversize,
	       fecp->rmon_r_oversize);
	printf("rmon_r_frag        %x - %x\n", (int)&fecp->rmon_r_frag,
	       fecp->rmon_r_frag);
	printf("rmon_r_jab         %x - %x\n", (int)&fecp->rmon_r_jab,
	       fecp->rmon_r_jab);
	printf("rmon_r_p64         %x - %x\n", (int)&fecp->rmon_r_p64,
	       fecp->rmon_r_p64);
	printf("rmon_r_p65to127    %x - %x\n", (int)&fecp->rmon_r_p65to127,
	       fecp->rmon_r_p65to127);
	printf("rmon_r_p128to255   %x - %x\n", (int)&fecp->rmon_r_p128to255,
	       fecp->rmon_r_p128to255);
	printf("rmon_r_p256to511   %x - %x\n", (int)&fecp->rmon_r_p256to511,
	       fecp->rmon_r_p256to511);
	printf("rmon_r_p512to1023  %x - %x\n", (int)&fecp->rmon_r_p512to1023,
	       fecp->rmon_r_p512to1023);
	printf("rmon_r_p1024to2047 %x - %x\n", (int)&fecp->rmon_r_p1024to2047,
	       fecp->rmon_r_p1024to2047);
	printf("rmon_r_p_gte2048   %x - %x\n", (int)&fecp->rmon_r_p_gte2048,
	       fecp->rmon_r_p_gte2048);
	printf("rmon_r_octets      %x - %x\n", (int)&fecp->rmon_r_octets,
	       fecp->rmon_r_octets);

	printf("\n");
	printf("ieee_r_drop      %x - %x\n", (int)&fecp->ieee_r_drop,
	       fecp->ieee_r_drop);
	printf("ieee_r_frame_ok  %x - %x\n", (int)&fecp->ieee_r_frame_ok,
	       fecp->ieee_r_frame_ok);
	printf("ieee_r_crc       %x - %x\n", (int)&fecp->ieee_r_crc,
	       fecp->ieee_r_crc);
	printf("ieee_r_align     %x - %x\n", (int)&fecp->ieee_r_align,
	       fecp->ieee_r_align);
	printf("ieee_r_macerr    %x - %x\n", (int)&fecp->ieee_r_macerr,
	       fecp->ieee_r_macerr);
	printf("ieee_r_fdxfc     %x - %x\n", (int)&fecp->ieee_r_fdxfc,
	       fecp->ieee_r_fdxfc);
	printf("ieee_r_octets_ok %x - %x\n", (int)&fecp->ieee_r_octets_ok,
	       fecp->ieee_r_octets_ok);
#endif
	printf("\n\n\n");
}
#endif

static void fec_mii_phy_init(struct eth_device *dev)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);

	fec_reset(dev);
	fec_localhw_setup(fecp);
#if defined (CONFIG_CMD_MII) || defined (CONFIG_MII) || \
	defined (CONFIG_DISCOVER_PHY)
	mxc_fec_mii_init(fecp);
 #ifndef CONFIG_PDJ_RMII_LANHUB
	mxc_fec_phy_powerup(dev->name, info->phy_addr);
 #endif
#endif
}

#ifdef CONFIG_PDJ_RMII_LANHUB

#include "rtl8309n_asicdrv.h"
extern int32 rtl8309n_port_macForceLinkExt0_set_(volatile fec_t *fecp, rtl8309n_mode_ext_t mode, rtl8309n_port_mac_ability_t *pPortAbility);
extern int32 rtl8309n_port_macForceLinkExt0_get_(volatile fec_t *fecp, rtl8309n_mode_ext_t *pMode, rtl8309n_port_mac_ability_t *pPortAbility);

#if 0
int rtl8309n_reg_get (
	volatile fec_t *fecp,
	unsigned char addr, unsigned char reg,
	unsigned char npage, unsigned short *value)
{
	unsigned short rdata = 0;
	int ret = 0;

	/* Switch to MAC page, configure PHY 8 Register 31 bit[15] */
	ret = ___fec_mii_read(fecp, 8, 31, &rdata);
	if (ret < 0) return ret;
	rdata &= ~((0x1 << 15) | 0xFF);
	rdata |= npage;
	ret = ___fec_mii_write(fecp, 8, 31, rdata);
	if (ret < 0) return ret;

	/* select phy and reg number, write data into register */
	ret = ___fec_mii_read(fecp, addr, reg, value);
	if (ret < 0) return ret;

	return 0;
}

int rtl8309n_reg_set (
	volatile fec_t *fecp,
	unsigned char addr, unsigned char reg,
	unsigned char npage, unsigned short value)
{
	unsigned short rdata = 0;
	int ret = 0;

	/* switch to phy register first */
	ret = ___fec_mii_write(fecp, 8, 31, 0x8000);
	if (ret < 0) return ret;

	/* write phy page to unavailable page */
	ret = ___fec_mii_read(fecp, addr, 31, &rdata);
	if (ret < 0) return ret;
	rdata &= ~0xFF;
	rdata |= 0xa;
	ret = ___fec_mii_write(fecp, addr, 31, rdata);
	if (ret < 0) return ret;

	/* switch to MAC page through configuring PHY 8 Register 31 bit[15] */
	ret = ___fec_mii_read(fecp, 8, 31, &rdata);
	if (ret < 0) return ret;
	rdata &= ~(0x1 << 15 | 0xFF);
	rdata |= npage;
	ret = ___fec_mii_write(fecp, 8, 31, rdata);
	if (ret < 0) return ret;

	/* write mac register value */
	ret = ___fec_mii_write(fecp, addr, reg, value);
	if (ret < 0) return ret;

	return 0;
}

typedef enum {
	RTL8309N_MODE_EXT_TMII_MAC = 0,
	RTL8309N_MODE_EXT_TMII_PHY,
	RTL8309N_MODE_EXT_MII_MAC,
	RTL8309N_MODE_EXT_MII_PHY,
	RTL8309N_MODE_EXT_RMII,
	RTL8309N_MODE_EXT_DISABLED,
	RTL8309N_MODE_EXT_END
} rtl8309n_mode_ext_t;

typedef struct {
	unsigned int speed;
	unsigned int duplex;
	unsigned int link;
	unsigned int nway;
	unsigned int txpause;
	unsigned int rxpause;
	unsigned int media;
} rtl8309n_port_mac_ability_t;

enum RTL8309N_ENABLE_STATUS {
	RTL8309N_DISABLED = 0,
	RTL8309N_ENABLED,
	RTL8309N_ENABLE_END
};

enum RTL8309N_PORT_LINKSTATUS {
	RTL8309N_PORT_LINK_DOWN = 0,
	RTL8309N_PORT_LINK_UP,
	RTL8309N_PORT_LINK_END
};

enum RTL8309N_PORT_SPEEDSTATUS {
	RTL8309N_PORT_SPEED_10M = 0,
	RTL8309N_PORT_SPEED_20M,
	RTL8309N_PORT_SPEED_100M,
	RTL8309N_PORT_SPEED_200M,
	RTL8309N_PORT_SPEED_END
};

enum RTL8309N_PORT_DUPLEX_MODE {
	RTL8309N_PORT_HALF_DUPLEX = 0,
	RTL8309N_PORT_FULL_DUPLEX,
	RTL8309N_PORT_DUPLEX_END
};

int rtl8309n_port_macForceLinkExt0_get (
	volatile fec_t *fecp,
	rtl8309n_mode_ext_t *pMode, rtl8309n_port_mac_ability_t *pPortAbility)
{
	unsigned short regVal = 0, tmp = 0;
	int hitTmii = 0;
	int ret = 0;

	if (!pMode || !pPortAbility)
		return -1;

	/* get MAC mode */
	ret = rtl8309n_reg_get (fecp, 3, 16, 17, &regVal);
	if (ret < 0) return ret;

	switch (regVal & 0x7) {
	case (0x0 << 2) | 0x0:
	case (0x1 << 2) | 0x0:
		*pMode = RTL8309N_MODE_EXT_DISABLED;
		printf ("LANHUB MAC mode: 0x%04x EXT_DIABLED\n", regVal);
		break;

	case (0x0 << 2) | 0x1:
		*pMode = RTL8309N_MODE_EXT_MII_MAC;
		printf ("LANHUB MAC mode: 0x%04x EXT_MII_MAC\n", regVal);
		break;

	case (0x1 << 2) | 0x1:
		*pMode = RTL8309N_MODE_EXT_MII_PHY;
		printf ("LANHUB MAC mode: 0x%04x EXT_MII_PHY\n", regVal);
		break;

	case (0x0 << 2) | 0x2:
		*pMode = RTL8309N_MODE_EXT_TMII_MAC;
		hitTmii = 1;
		printf ("LANHUB MAC mode: 0x%04x EXT_TMII_MAC\n", regVal);
		break;

	case (0x1 << 2) | 0x2:
		*pMode = RTL8309N_MODE_EXT_TMII_PHY;
		hitTmii = 1;
		printf ("LANHUB MAC mode: 0x%04x EXT_TMII_PHY\n", regVal);
		break;

	case (0x0 << 2) | 0x3:
	case (0x1 << 2) | 0x3:
		*pMode = RTL8309N_MODE_EXT_RMII;
		printf ("LANHUB MAC mode: 0x%04x EXT_RMII\n", regVal);
		break;

	default:
		printf ("LANHUB MAC mode: 0x%04x ERROR\n", regVal);
		return -1;
		break;
	}

	/* get MAC ability */
	ret = rtl8309n_reg_get (fecp, 8, 16, 0, &regVal);
	if (ret < 0) return ret;

	printf ("LANHUB MAC ablility: 0x%04x\n", regVal);

	tmp = regVal & 0x1;
	pPortAbility->nway = tmp ? RTL8309N_DISABLED : RTL8309N_ENABLED;
	printf ("LANHUB MAC ablility: NWAY_%s\n", tmp ? "DISABLED" : "ENABLED");

	tmp = (regVal >> 1) & 0x1;
	pPortAbility->link = tmp ? RTL8309N_PORT_LINK_UP : RTL8309N_PORT_LINK_DOWN;
	printf ("LANHUB MAC ablility: PORT_LINK_%s\n", tmp ? "UP" : "DOWN");

	tmp = (regVal >> 5) & 0x1;
	pPortAbility->txpause = tmp ? RTL8309N_ENABLED : RTL8309N_DISABLED;
	printf ("LANHUB MAC ablility: TXPAUSE_%s\n", tmp ? "ENABLED" : "DISABLED");

	tmp = (regVal >> 6) & 0x1;
	pPortAbility->rxpause = tmp ? RTL8309N_ENABLED : RTL8309N_DISABLED;
	printf ("LANHUB MAC ablility: RXPAUSE_%s\n", tmp ? "ENABLED" : "DISABLED");

	tmp = (regVal >> 3) & 0x1;
	switch (tmp) {
	case 0:
		pPortAbility->speed = hitTmii ? RTL8309N_PORT_SPEED_20M : RTL8309N_PORT_SPEED_10M;
		printf ("LANHUB MAC ablility: SPEED_%s\n", hitTmii ? "20M" : "10M");
		break;

	case 1:
		pPortAbility->speed = hitTmii ? RTL8309N_PORT_SPEED_200M : RTL8309N_PORT_SPEED_100M;
		printf ("LANHUB MAC ablility: SPEED_%s\n", hitTmii ? "200M" : "100M");
		break;

	default:
		printf ("LANHUB MAC ablility: SPEED ERROR\n");
		return -1;
	}

	tmp = (regVal >> 2) & 0x1;
	pPortAbility->duplex = tmp ? RTL8309N_PORT_FULL_DUPLEX : RTL8309N_PORT_HALF_DUPLEX;
	printf ("LANHUB MAC ablility: DUPLEX_%s\n", tmp ? "FULL" : "HALF");

	return 0;
}

int rtl8309n_port_macForceLinkExt0_set (
	volatile fec_t *fecp,
	rtl8309n_mode_ext_t mode, rtl8309n_port_mac_ability_t *pPortAbility)
{
	unsigned short regVal = 0;
	int ret = 0;

	if (!pPortAbility)
		return -1;

	ret = rtl8309n_reg_get (fecp, 3, 16, 17, &regVal);
	if (ret < 0) return ret;

	printf ("rtl8309n_reg_get (3, 16, 17, regVal:0x%04x)\n", regVal);

	/* set MAC mode */
	switch (mode) {
	case RTL8309N_MODE_EXT_TMII_MAC:
		regVal &= ~0x7;
		regVal |= (0 << 2) | 0x2;
		break;

	case RTL8309N_MODE_EXT_TMII_PHY:
		regVal &= ~0x7;
		regVal |= (1 << 2) | 0x2;
		break;

	case RTL8309N_MODE_EXT_MII_MAC:
		regVal &= ~0x7;
		regVal |= (0 << 2) | 0x1;
		break;

	case RTL8309N_MODE_EXT_MII_PHY:
		regVal &= ~0x7;
		regVal |= (1 << 2) | 0x1;
		break;

	case RTL8309N_MODE_EXT_RMII:
		regVal &= ~0x7;
		regVal |=  0x3;
		break;

	case RTL8309N_MODE_EXT_DISABLED:
		regVal &= ~0x3;
		regVal |=  0x0;
		break;

	default:
		return -1;
	}

	ret = rtl8309n_reg_set (fecp, 3, 16, 17, regVal);
	if (ret < 0) return ret;
	printf ("rtl8309n_reg_set (3, 16, 17, regVal:0x%04x)\n", regVal);

	/* set MAC ability */
	ret = rtl8309n_reg_get (fecp, 8, 16, 0, &regVal);
	if (ret < 0) return ret;
	printf ("rtl8309n_reg_get (8, 16, 0, regVal:0x%04x)\n", regVal);

	regVal &= ~0xFF;
	regVal |= (RTL8309N_ENABLED == pPortAbility->nway) ? 0 : 1;
	regVal |= (RTL8309N_PORT_LINK_UP == pPortAbility->link) ? (1 << 1) : (0 << 1);
	regVal |= (RTL8309N_ENABLED == pPortAbility->txpause) ? (1 << 5) : (0 << 5);
	regVal |= (RTL8309N_ENABLED == pPortAbility->rxpause) ? (1 << 6) : (0 << 6);

	/* speed */
	switch (pPortAbility->speed) {
	case RTL8309N_PORT_SPEED_10M:
	case RTL8309N_PORT_SPEED_20M:
		regVal |= 0x0 << 3;
		break;

	case RTL8309N_PORT_SPEED_100M:
	case RTL8309N_PORT_SPEED_200M:
		regVal |= 0x1 << 3;
		break;

	default:
		return -1;
	}

	/* duplex */
	switch (pPortAbility->duplex) {
	case RTL8309N_PORT_HALF_DUPLEX:
		regVal |= 0x0 << 2;
		break;

	case RTL8309N_PORT_FULL_DUPLEX:
		regVal |= 0x1 << 2;
		break;

	default:
		return -1;
	}

	ret = rtl8309n_reg_set (fecp, 8, 16, 0, regVal);
	if (ret < 0) return ret;
	printf ("rtl8309n_reg_set (8, 16, 0, regVal:0x%04x)\n", regVal);

	return 0;
}
#endif // 0

/* initialize RTL8309M-CG */
static int rmii_lanhub_init (struct eth_device *dev)
{
	struct fec_info_s *info;
	volatile fec_t *fecp;

	rtl8309n_mode_ext_t mode;
	rtl8309n_port_mac_ability_t portAbility;
	int ret;

	if (!dev)
		return -1;

	info = dev->priv;
	fecp = (fec_t *) (info->iobase);

	mode	= RTL8309N_MODE_EXT_RMII;
	portAbility.speed	= RTL8309N_PORT_SPEED_100M;
	portAbility.duplex	= RTL8309N_PORT_FULL_DUPLEX;
	portAbility.link	= RTL8309N_PORT_LINK_UP;
	portAbility.nway	= RTL8309N_DISABLED;
	portAbility.txpause	= RTL8309N_DISABLED;
	portAbility.rxpause	= RTL8309N_DISABLED;
//	portAbility.media	= 0;

	ret = rtl8309n_port_macForceLinkExt0_set_(fecp, mode, &portAbility);
	if (ret < 0) return ret;

	ret = rtl8309n_port_macForceLinkExt0_get_(fecp, &mode, &portAbility);
	if (ret < 0) return ret;

	return 0;
}

#if 0
#define RTK_PHY_ID_MAX (7)

typedef enum {
	PHY_REG_CONTROL			= 0,
	PHY_REG_STATUS,
	PHY_REG_IDENTIFIER_1,
	PHY_REG_IDENTIFIER_2,
	PHY_REG_AN_ADVERTISEMENT,
	PHY_REG_AN_LINKPARTNER,
	PHY_REG_1000_BASET_CONTROL	= 9,
	PHY_REG_1000_BASET_STATUS,
	PHY_REG_END			= 32
} rtk_port_phy_reg_t;

int rtk_port_phyReg_set (
	volatile fec_t *fecp,
	unsigned char phy, rtk_port_phy_reg_t reg, unsigned short regData)
{
	/* refer to rtl8309n_phyReg_set() */

	if (phy > RTK_PHY_ID_MAX)
		return -1;

	return __fec_mii_write (fecp, phy, reg, regData);
}

int rtk_port_phyReg_get (
	volatile fec_t *fecp,
	unsigned char phy, rtk_port_phy_reg_t reg, unsigned short *pData) 
{
	/* refer to rtl8309n_phyReg_get() */

	if (phy > RTK_PHY_ID_MAX)
		return -1;

	return __fec_mii_read (fecp, phy, reg, pData);
}

typedef struct {
	unsigned int AutoNegotiation;	/* PHY register 0.12 setting for auto-negotiation process */
	unsigned int Half_10;		/* PHY register 4.5 setting for 10BASE-TX half duplex capable */
	unsigned int Full_10;		/* PHY register 4.6 setting for 10BASE-TX full duplex capable */
	unsigned int Half_100;		/* PHY register 4.7 setting for 100BASE-TX half duplex capable */
	unsigned int Full_100;		/* PHY register 4.8 setting for 100BASE-TX full duplex capable */
	unsigned int Full_1000;		/* PHY register 9.9 setting for 1000BASE-T full duplex capable */
	unsigned int FC;		/* PHY register 4.10 setting for flow control capability */
	unsigned int AsyFC;		/* PHY register 4.11 setting for asymmetric flow control capability */
} rtk_port_phy_ability_t;

int rtk_port_phyForceModeAbility_get (
	volatile fec_t *fecp,
	unsigned char port, rtk_port_phy_ability_t *pAbility)
{
	unsigned short phyData0, phyData4;
	int retVal;

	if (!pAbility)
		return -1;

	/* Control register setting and restart auto */
	retVal = rtk_port_phyReg_get (fecp, port, PHY_REG_CONTROL, &phyData0);
	if (retVal < 0)
		return retVal;

	printf ("LANHUB PORT: %d  PHY_REG_CONTROL: 0x%04x\n", port, phyData0);

	/* Auto-Negotiation control register setting */
	retVal = rtk_port_phyReg_get (fecp, port, PHY_REG_AN_ADVERTISEMENT, &phyData4);
	if (retVal < 0)
		return retVal;

	printf ("LANHUB PORT: %d  PHY_REG_AN_ADVERTISEMENT: 0x%04x\n", port, phyData4);

//	if (phyData0 & (1<<12))
//		return -1;

	if (phyData4 & (1<<11))
		pAbility->AsyFC = 1;
	else
		pAbility->AsyFC = 0;

	if (phyData4 & (1<<10))
		pAbility->FC = 1;
	else
		pAbility->FC = 0;

	pAbility->Full_100 = 0;
	pAbility->Half_100 = 0;
	pAbility->Full_10 = 0;
	pAbility->Half_10 = 0;
	pAbility->Full_1000 = 0;

	if (phyData0 & (1<<8) && phyData0 & (1<<13))
		pAbility->Full_100 = 1;

	if (!(phyData0 & (1<<8)) && phyData0 & (1<<13))
		pAbility->Half_100 = 1;

	if (phyData0 & (1<<8) && !(phyData0 & (1<<13)))
		pAbility->Full_10 = 1;

	if (!(phyData0 & (1<<8)) && !(phyData0 & (1<<13)))
		pAbility->Half_10 = 1;

	if (phyData0 & (1<<12))
		pAbility->AutoNegotiation = 1;
	else
		pAbility->AutoNegotiation = 0;

	printf ("LANHUB PORT: %d  AutoNegotiation: %d\n", port, pAbility->AutoNegotiation);
	printf ("LANHUB PORT: %d  Half_10: %d\n", port, pAbility->Half_10);
	printf ("LANHUB PORT: %d  Full_10: %d\n", port, pAbility->Full_10);
	printf ("LANHUB PORT: %d  Half_100: %d\n", port, pAbility->Half_100);
	printf ("LANHUB PORT: %d  Full_100: %d\n", port, pAbility->Full_100);
	printf ("LANHUB PORT: %d  Full_1000: %d\n", port, pAbility->Full_1000);
	printf ("LANHUB PORT: %d  FC: %d\n", port, pAbility->FC);
	printf ("LANHUB PORT: %d  AsyFC: %d\n", port, pAbility->AsyFC);

	return 0;
}

int rtk_port_phyForceModeAbility_set (
	volatile fec_t *fecp,
	unsigned char port, rtk_port_phy_ability_t *pAbility)
{
	unsigned short phyData;
	unsigned short phyEnMsk0 = 0, phyEnMsk4 = 0;
	int retVal;

	if (!pAbility)
		return -1;

	/* for PHY force mode setup */
	pAbility->AutoNegotiation = 0;

	if (1 == pAbility->Half_10) {
		/* Speed selection in reg 0.13 */
		/* 1= 100Mpbs */
		/* 0= 10Mpbs */
		phyEnMsk0 = phyEnMsk0 & (~(1<<13));

		/* Half duplex mode in reg 0.8 */
		phyEnMsk0 = phyEnMsk0 & (~(1<<8));
	}

	if (1 == pAbility->Full_10) {
		/* Speed selection in reg 0.13 */
		/* 1= 100Mpbs */
		/* 0= 10Mpbs */
		phyEnMsk0 = phyEnMsk0 & (~(1<<13));

		/* Full duplex mode in reg 0.8 */
		phyEnMsk0 = phyEnMsk0 | (1<<8);
	}

	if (1 == pAbility->Half_100) {
		/* Speed selection in reg 0.13 */
		/* 1= 100Mpbs */
		/* 0= 10Mpbs */
		phyEnMsk0 = phyEnMsk0 | (1<<13);

		/* Half duplex mode in reg 0.8 */
		phyEnMsk0 = phyEnMsk0 & (~(1<<8));
	}

	if (1 == pAbility->Full_100) {
		/* Speed selection in reg 0.13 */
		/* 1= 100Mpbs */
		/* 0= 10Mpbs */
		phyEnMsk0 = phyEnMsk0 | (1<<13);

		/* Full duplex mode in reg 0.8 */
		phyEnMsk0 = phyEnMsk0 | (1<<8);
	}

	if (1 == pAbility->AsyFC) {
		/* Asymetric flow control in reg 4.11 */
		phyEnMsk4 = phyEnMsk4 | (1<<11);
	}
	if (1 == pAbility->FC) {
		/* Flow control in reg 4.10 */
		phyEnMsk4 = phyEnMsk4 | (1<<10);
	}

	/* Auto-Negotiation control register setting */
	retVal = rtk_port_phyReg_get (fecp, port, PHY_REG_AN_ADVERTISEMENT, &phyData);
	if (retVal < 0)
		return retVal;

	phyData = (phyData & (~0x0DE0)) | phyEnMsk4;
	retVal = rtk_port_phyReg_set (fecp, port, PHY_REG_AN_ADVERTISEMENT, phyData);
	if (retVal < 0)
		return retVal;

	/* Control register setting */
	retVal = rtk_port_phyReg_get (fecp, port, PHY_REG_CONTROL, &phyData);
	if (retVal < 0)
		return retVal;

	phyData = (phyData & (~0x3100)) | phyEnMsk0;
	retVal = rtk_port_phyReg_set (fecp, port, PHY_REG_CONTROL, phyData);
	if (retVal < 0)
		return retVal;

	return 0;
}
#endif // 0

#include "rtk_api.h"
extern rtk_api_ret_t rtk_port_phyForceModeAbility_set_(volatile fec_t *fecp, rtk_port_t port, rtk_port_phy_ability_t *pAbility);
extern rtk_api_ret_t rtk_port_phyForceModeAbility_get_(volatile fec_t *fecp, rtk_port_t port, rtk_port_phy_ability_t *pAbility);

static int set_usblan_port_half (struct eth_device *dev)
{
	struct fec_info_s *info;
	volatile fec_t *fecp;

	char *ctmp;
	int do_set;

	unsigned char port;
	rtk_port_phy_ability_t phyAbility;
	int ret;

	if (!dev)
		return -1;

	info = dev->priv;
	fecp = (fec_t *) (info->iobase);

	port	= 6;

	ctmp = getenv ("usblan_port_half");
	do_set = (int)(ctmp[0] - 0x30);

	if (do_set) {
		phyAbility.AutoNegotiation = 0;
		phyAbility.Half_10	= 0;
		phyAbility.Full_10	= 0;
		phyAbility.Half_100	= 1;
		phyAbility.Full_100	= 0;
		phyAbility.Full_1000	= 0;
		phyAbility.FC		= 1;	/* TODO: */
		phyAbility.AsyFC	= 1;	/* TODO: */

		ret = rtk_port_phyForceModeAbility_set_(fecp, port, &phyAbility);
		if (ret < 0) return ret;
	}

	ret = rtk_port_phyForceModeAbility_get_(fecp, port, &phyAbility);
	if (ret < 0) return ret;

	return 0;
}

static int get_lanhub_host_port (void)
{
	char *ctmp = getenv ("lanhub_host_port");
	int port = (int)(ctmp[0] - 0x30);
//	printf ("%s() ctmp:[%s]  port:%d\n", __func__, ctmp, port);
	return (port > 7) ? 0 : port;
}

#if 0
#define PHY_ADDR_MAX	8

static int discover_connected_lanhub_port (struct eth_device *dev)
{
	struct fec_info_s *info;
	volatile fec_t *fecp;

	unsigned short cr, sr;
	int addr, ret, cnt, cnt2;

	if (!dev)
		return -1;
	info = dev->priv;
	fecp = (fec_t *) (info->iobase);

 #if 0 // TODO: usb-lan HALF?
	for (addr = 0; addr < PHY_ADDR_MAX; ++addr) {
		cr = 0;
		ret = __fec_mii_read(fecp, addr, PHY_BMCR, &cr);
		if (ret < 0) return ret;

		switch (dup_spd >> 16) {
		case HALF:
			printf ("%s() addr:%d  HALF\n", __func__, addr);
			cr &= (~PHY_BMCR_DPLX);
			break;
		case FULL:
			printf ("%s() addr:%d  FULL\n", __func__, addr);
			cr |= PHY_BMCR_DPLX;
			break;
		default:
			printf ("%s() addr:%d  default\n", __func__, addr);
			cr |= PHY_BMCR_AUTON | PHY_BMCR_RST_NEG;
		}
		ret |= __fec_mii_write(fecp, addr, PHY_BMCR, cr);
	}
 #endif

	for (addr = 0; addr < PHY_ADDR_MAX; ++addr) {
		cr = 0;
		ret = __fec_mii_read(fecp, addr, PHY_BMCR, &cr);
		if (!ret && (cr & PHY_BMCR_AUTON)) {
			cnt2 = 0;
			do {
				sr = 0;
				ret = __fec_mii_read(fecp, addr, PHY_BMSR, &sr);
				if (ret < 0) return ret;

				if (!(sr & PHY_BMSR_AUTN_ABLE))
					break;
				if (sr & PHY_BMSR_AUTN_COMP)
					break;
			} while (++cnt2 < 100);
			printf ("FEC: addr:%d  Autn Done %x\n", addr, sr);
		}
	}

	/* wait the cable link */
	for (cnt = 0; cnt < 100; ++cnt) {
		for (addr = 0; addr < PHY_ADDR_MAX; ++addr) {
			sr = 0;
			ret = __fec_mii_read(fecp, addr, PHY_BMSR, &sr);
			if (sr & PHY_BMSR_LS) {
				printf ("FEC: addr:%d  Link is Up %x\n", addr, sr);
				return addr;
			}
			printf ("FEC: addr:%d  Link is down %x\n", addr, sr);
		}
		udelay (100*1000);	/* 100ms */
	}

	if (cnt >= 100) addr = -1;

	return addr;
}
#endif
#endif /* CONFIG_PDJ_RMII_LANHUB */

int fec_init(struct eth_device *dev, bd_t *bd)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *) (info->iobase);
	int i;
	u8 *ea = NULL;

	fec_mii_phy_init(dev);

#ifdef CONFIG_PDJ_RMII_LANHUB
	/* initialize RTL8309M-CG */
	rmii_lanhub_init (dev);

	set_usblan_port_half (dev);

	info->phy_addr = get_lanhub_host_port();
//	info->phy_addr = discover_connected_lanhub_port (dev);
	printf ("%s() phy_addr:0x%x\n", __func__, info->phy_addr);
#endif /* CONFIG_PDJ_RMII_LANHUB */

#if defined(CONFIG_CMD_MII) || defined(CONFIG_MII) || defined(CONFIG_DISCOVER_PHY)
 #ifdef CONFIG_DISCOVER_PHY
	if (info->phy_addr < 0 || info->phy_addr > 0x1F)
		info->phy_addr = mxc_fec_mii_discover_phy(dev);
 #endif
 #if defined(CONFIG_MX6Q) || defined(CONFIG_MX6DL)
  #ifndef CONFIG_PDJ
	mx6_rgmii_rework(dev->name, info->phy_addr);
  #endif
 #endif
	mxc_get_phy_ouid(dev->name, info->phy_addr);
	setFecDuplexSpeed(fecp, (uchar)info->phy_addr, info->dup_spd);
#else
 #ifndef CONFIG_DISCOVER_PHY
	setFecDuplexSpeed(fecp, (uchar)info->phy_addr,
				(FECDUPLEX << 16) | FECSPEED);
 #endif /* ifndef CONFIG_SYS_DISCOVER_PHY */
#endif /* CONFIG_CMD_MII || CONFIG_MII */

	/* We use strictly polling mode only */
	fecp->eimr = 0;

	/* Clear any pending interrupt */
	fecp->eir = 0xffffffff;

	/* Set station address   */
	ea = dev->enetaddr;
	fecp->palr = (ea[0] << 24) | (ea[1] << 16) | (ea[2] << 8) | (ea[3]);
	fecp->paur = (ea[4] << 24) | (ea[5] << 16);

	/* Clear unicast address hash table */
	fecp->iaur = 0;
	fecp->ialr = 0;

	/* Clear multicast address hash table */
	fecp->gaur = 0;
	fecp->galr = 0;

	/* Set maximum receive buffer size. */
	fecp->emrbr = PKT_MAXBLR_SIZE;

#if defined(CONFIG_MX6Q) || defined(CONFIG_MX6DL)
#ifdef CONFIG_PDJ
	/* enable RMII MODE */
	fecp->rcr &= ~(0x40);
	fecp->rcr |= 0x104;
#else
	/* enable RGMII MODE */
	fecp->rcr &= ~(0x100);
	fecp->rcr |= 0x44;
#endif
#endif
	/*
	 * Setup Buffers and Buffer Desriptors
	 */
	info->rxIdx = 0;
	info->txIdx = 0;

	/*
	 * Setup Receiver Buffer Descriptors (13.14.24.18)
	 * Settings:
	 *     Empty, Wrap
	 */
	for (i = 0; i < PKTBUFSRX; i++) {
		info->rxbd[i].cbd_sc = BD_ENET_RX_EMPTY;
		info->rxbd[i].cbd_datlen = 0;	/* Reset */
#ifdef CONFIG_ARCH_MMU
		info->rxbd[i].cbd_bufaddr =
			(uint)iomem_to_phys((ulong)info->rxbuf[i]);
#else
		info->rxbd[i].cbd_bufaddr = (uint)NetRxPackets[i];
#endif
	}
	info->rxbd[PKTBUFSRX - 1].cbd_sc |= BD_ENET_RX_WRAP;

	/*
	 * Setup Ethernet Transmitter Buffer Descriptors (13.14.24.19)
	 * Settings:
	 *    Last, Tx CRC
	 */
	for (i = 0; i < TX_BUF_CNT; i++) {
		info->txbd[i].cbd_sc = BD_ENET_TX_LAST | BD_ENET_TX_TC;
		info->txbd[i].cbd_datlen = 0;	/* Reset */
#ifdef CONFIG_ARCH_MMU
		info->txbd[i].cbd_bufaddr =
			(uint)iomem_to_phys((ulong)&info->txbuf[0]);
#else
		info->txbd[i].cbd_bufaddr = (uint)&info->txbuf[0];
#endif
	}
	info->txbd[TX_BUF_CNT - 1].cbd_sc |= BD_ENET_TX_WRAP;

	/* Set receive and transmit descriptor base */
#ifdef CONFIG_ARCH_MMU
	fecp->erdsr = (uint)iomem_to_phys((ulong)&info->rxbd[0]);
	fecp->etdsr = (uint)iomem_to_phys((ulong)&info->txbd[0]);
#else
	fecp->erdsr = (uint)(&info->rxbd[0]);
	fecp->etdsr = (uint)(&info->txbd[0]);
#endif

#if defined(CONFIG_MX6Q) || defined(CONFIG_MX6DL)
	/* Enable Swap to support little-endian device */
	fecp->ecr |= FEC_ECR_DBSWP;

	/* set ENET tx at store and forward mode */
	fecp->tfwr |= (0x1 << 8);
#endif

	/* Now enable the transmit and receive processing */
	fecp->ecr |= FEC_ECR_ETHER_EN;

	/* And last, try to fill Rx Buffer Descriptors */
	fecp->rdar = 0x01000000;	/* Descriptor polling active    */

	return 1;
}

void fec_reset(struct eth_device *dev)
{
	struct fec_info_s *info = dev->priv;
	volatile fec_t *fecp = (fec_t *)(info->iobase);
	int i;

	fecp->ecr = FEC_ECR_RESET;
	for (i = 0; (fecp->ecr & FEC_ECR_RESET) && (i < FEC_RESET_DELAY); ++i)
		udelay(1);

	if (i == FEC_RESET_DELAY)
		printf("FEC_RESET_DELAY timeout\n");

}

void fec_halt(struct eth_device *dev)
{
	struct fec_info_s *info = dev->priv;

	fec_reset(dev);

	info->rxIdx = info->txIdx = 0;
	memset(info->rxbd, 0, PKTBUFSRX * sizeof(cbd_t));
	memset(info->txbd, 0, TX_BUF_CNT * sizeof(cbd_t));
	memset(info->txbuf, 0, DBUF_LENGTH);
}

int mxc_fec_initialize(bd_t *bis)
{
	struct eth_device *dev;
	int i;
	unsigned char ethaddr[6];

	for (i = 0; i < sizeof(fec_info) / sizeof(fec_info[0]); i++) {
#ifdef CONFIG_ARCH_MMU
		int j;
#endif
		dev =
		    (struct eth_device *)memalign(CONFIG_SYS_CACHELINE_SIZE,
						  sizeof *dev);
		if (dev == NULL)
			hang();

		memset(dev, 0, sizeof(*dev));

		sprintf(dev->name, "FEC%d", fec_info[i].index);
		dev->priv = &fec_info[i];
		dev->init = fec_init;
		dev->halt = fec_halt;
		dev->send = fec_send;
		dev->recv = fec_recv;
		dev->write_hwaddr = fec_set_hwaddr;

		/* setup Receive and Transmit buffer descriptor */
#ifdef CONFIG_ARCH_MMU
		fec_info[i].rxbd =
			(cbd_t *)ioremap_nocache(iomem_to_phys((ulong)memalign(CONFIG_SYS_CACHELINE_SIZE,
						(PKTBUFSRX * sizeof(cbd_t)))),
						CONFIG_SYS_CACHELINE_SIZE);
		fec_info[i].txbd =
			(cbd_t *)ioremap_nocache(iomem_to_phys((ulong)memalign(CONFIG_SYS_CACHELINE_SIZE,
						(TX_BUF_CNT * sizeof(cbd_t)))),
						CONFIG_SYS_CACHELINE_SIZE);
		fec_info[i].txbuf =
			(char *)ioremap_nocache(iomem_to_phys((ulong)memalign(CONFIG_SYS_CACHELINE_SIZE,
						DBUF_LENGTH)),
						CONFIG_SYS_CACHELINE_SIZE);
		for (j = 0; j < PKTBUFSRX; ++j) {
			fec_info[i].rxbuf[j] =
				(char *)ioremap_nocache(iomem_to_phys((ulong)memalign(PKTSIZE_ALIGN,
						PKTSIZE)),
						PKTSIZE_ALIGN);
		}
#else
		fec_info[i].rxbd =
			(cbd_t *)memalign(CONFIG_SYS_CACHELINE_SIZE,
						(PKTBUFSRX * sizeof(cbd_t)));
		fec_info[i].txbd =
		    (cbd_t *)memalign(CONFIG_SYS_CACHELINE_SIZE,
				       (TX_BUF_CNT * sizeof(cbd_t)));
		fec_info[i].txbuf =
		    (char *)memalign(CONFIG_SYS_CACHELINE_SIZE, DBUF_LENGTH);
#endif

#ifdef ET_DEBUG
		printf("%s: rxbd %x txbd %x ->%x\n", dev->name,
		       (int)fec_info[i].rxbd, (int)fec_info[i].txbd,
		       (int)fec_info[i].txbuf);
#endif

		fec_info[i].phy_name =
			(char *)memalign(CONFIG_SYS_CACHELINE_SIZE, 32);

		eth_register(dev);

#if defined(CONFIG_MII) || defined(CONFIG_CMD_MII)
		miiphy_register(dev->name, mxc_fec_mii_read,
						mxc_fec_mii_write);
#endif
		if (fec_get_hwaddr(dev, ethaddr) == 0) {
			printf("got MAC address from IIM: %pM\n", ethaddr);
			memcpy(dev->enetaddr, ethaddr, 6);
			fec_set_hwaddr(dev);
		}
	}

	return 1;
}

#endif				/* CONFIG_CMD_NET, FEC_ENET & NET_MULTI */
