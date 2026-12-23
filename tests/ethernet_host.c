/* SPDX-License-Identifier: GPL-2.0+ */
#define XZ_ETHERNET_HOST_TEST
#include "../u-boot/board/pioneerdj/xdj_xz/ethernet.c"

static char link_env[8];
static int link_marks;

u32 test_gpio4[2], test_iomuxc[2];
static ulong now_ms;
static int gpio_writes[4], gpio_write_count, anatop_calls, enet_clk_calls, config_calls;

void setbits_le32(void *address, u32 bits)
{
	u32 *word = address;

	if (word == &test_gpio4[0] || word == &test_gpio4[1]) {
		assert(gpio_write_count < 4);
		gpio_writes[gpio_write_count++] = word == &test_gpio4[0] ? 'D' : 'G';
	}
	*word |= bits;
}

void imx_iomux_v3_setup_pad(iomux_v3_cfg_t pad) { assert((pad & 0xffffffff) == MX6_PAD_DISP0_DAT10__GPIO4_IO31); }
void imx_iomux_v3_setup_multiple_pads(const iomux_v3_cfg_t *pads, unsigned count) { assert(pads && count == 10); }
int enable_fec_anatop_clock(int index, int freq) { assert(index == 0 && freq == ENET_50MHZ); anatop_calls++; return 0; }
void enable_enet_clk(unsigned char enable) { assert(enable == 1); enet_clk_calls++; }
ulong get_timer(ulong base) { return now_ms - base; }
void mdelay(unsigned long ms) { now_ms += ms; }

/* Page semantics of the stock rtl8309n accessors: MDIO 8 register 31 bit 15
 * selects PHY pages (each PHY's own register 31 holds its page) or the MAC
 * page in its low byte. */
static struct hub {
	bool absent, readonly_ability;
	u16 select, phy_page[9], mac[18][9][32], phy[9][16][32];
	int link_after, link_port, status_reads, writes;	/* link_port: the port with the cable; its status reads are counted */
	char ops[128][24];
	int op_count;
} hub;

static void op(const char *kind, int phy, int reg, int value)
{
	if (hub.op_count == 128)
		return;	/* only the leading transactions are asserted */
	snprintf(hub.ops[hub.op_count++], sizeof(hub.ops[0]), "%s %d %d %04x", kind, phy, reg, value & 0xffff);
}

static u16 *cell(int phy, int reg)
{
	if (hub.select & HUB_PAGE_PHY)
		return &hub.phy[phy][hub.phy_page[phy] & 0xf][reg];
	assert((hub.select & 0xff) < 18);
	return &hub.mac[hub.select & 0xff][phy][reg];
}

static int hub_mdio_read(struct mii_dev *bus, int phy, int devad, int reg)
{
	int value;

	assert(bus && devad == MDIO_DEVAD_NONE && phy >= 0 && phy <= 8 && reg >= 0 && reg < 32);
	if (hub.absent)
		return 0xffff;
	if (reg == HUB_PAGE_REG)
		value = phy == HUB_CTRL_PHY ? hub.select : hub.phy_page[phy];
	else
		value = *cell(phy, reg);
	if ((hub.select & HUB_PAGE_PHY) && phy == hub.link_port && reg == MII_BMSR &&
	    (hub.phy_page[phy] & 0xff) == 0 && ++hub.status_reads >= hub.link_after && hub.link_after)
		value |= BMSR_LSTATUS;
	op("R", phy, reg, value);
	return value;
}

static int hub_mdio_write(struct mii_dev *bus, int phy, int devad, int reg, u16 value)
{
	assert(bus && devad == MDIO_DEVAD_NONE && phy >= 0 && phy <= 8 && reg >= 0 && reg < 32);
	op("W", phy, reg, value);
	hub.writes++;
	if (hub.absent)
		return 0;
	if (reg == HUB_PAGE_REG) {
		if (phy == HUB_CTRL_PHY)
			hub.select = value;
		else
			hub.phy_page[phy] = value;
	} else if (!(hub.readonly_ability && !(hub.select & HUB_PAGE_PHY) &&
		     phy == HUB_ABILITY_PHY && reg == HUB_ABILITY_REG)) {
		*cell(phy, reg) = value;
	}
	return 0;
}

static int fixed_config(struct phy_device *phydev) { assert(phydev); config_calls++; return 0; }
static struct mii_dev bus = { hub_mdio_read, hub_mdio_write };
static struct phy_driver fixed = { fixed_config };
static struct phy_device phydev = { &bus, &fixed };

static void reset(void)
{
	link_env[0] = 0;
	link_marks = 0;
	memset(&hub, 0, sizeof(hub));
	hub.mac[HUB_MODE_PAGE][HUB_MODE_PHY][HUB_MODE_REG] = 0x00f4;
	hub.mac[HUB_ABILITY_PAGE][HUB_ABILITY_PHY][HUB_ABILITY_REG] = 0xab70;
	hub.select = 0x0000;
	now_ms = 0;
	config_calls = 0;
}

static bool has_op(const char *text)
{
	for (int i = 0; i < hub.op_count; i++)
		if (!strcmp(hub.ops[i], text))
			return true;
	return false;
}

/* The link result the boot command reads (xz_link), and the stage marks. */
int env_set(const char *name, const char *value)
{
	assert(!strcmp(name, "xz_link"));
	snprintf(link_env, sizeof(link_env), "%s", value);
	return 0;
}
void xz_stage_mark(enum xz_stage stage)
{
	assert(stage == XZ_STAGE_LINK_UP);
	link_marks++;
}

int main(void)
{
	struct udevice dev;

	xz_lanhub_release();
	assert(gpio_write_count == 2 && gpio_writes[0] == 'D' && gpio_writes[1] == 'G');
	assert(test_gpio4[0] == XZ_HUB_RESET && test_gpio4[1] == XZ_HUB_RESET);
	assert(board_interface_eth_init(&dev, PHY_INTERFACE_MODE_MII) == -EINVAL);
	assert(board_interface_eth_init(&dev, PHY_INTERFACE_MODE_RMII) == 0);
	assert(test_iomuxc[1] == (1U << 21) && anatop_calls == 1 && enet_clk_calls == 1);

	/* Present hub: two forced MAC-page fields, other bits kept, link on the third poll. */
	reset();
	hub.link_after = 3;
	assert(board_phy_config(&phydev) == 0 && config_calls == 1);
	assert(hub.mac[HUB_MODE_PAGE][HUB_MODE_PHY][HUB_MODE_REG] == 0x00f3);
	assert(hub.mac[HUB_ABILITY_PAGE][HUB_ABILITY_PHY][HUB_ABILITY_REG] == 0xab0f);
	/* The mode write follows rtl8309n_reg_set exactly. */
	int first = -1;
	for (int i = 0; i < hub.op_count; i++)
		if (!strcmp(hub.ops[i], "W 8 31 8000")) { first = i; break; }
	assert(first >= 0 && first + 6 <= hub.op_count);
	assert(!strcmp(hub.ops[first + 1], "R 3 31 0000"));
	assert(!strcmp(hub.ops[first + 2], "W 3 31 000a"));
	assert(!strcmp(hub.ops[first + 3], "R 8 31 8000"));
	assert(!strcmp(hub.ops[first + 4], "W 8 31 0011"));
	assert(!strcmp(hub.ops[first + 5], "W 3 16 00f3"));
	assert(has_op("W 8 16 ab0f") && has_op("W 8 31 7fff"));
	assert(hub.status_reads == 3 && now_ms == 2 * XZ_HUB_LINK_POLL_MS);
	assert(hub.select == HUB_PAGE_MAC_RETURN);
	assert(!strcmp(link_env, "up") && link_marks == 1);

	/* No MDIO peer (the emulator FEC): no writes, bounded probe, networking continues. */
	reset();
	hub.absent = true;
	assert(board_phy_config(&phydev) == 0 && config_calls == 1);
	assert(hub.writes == 0 && now_ms >= XZ_HUB_READY_MS && now_ms < XZ_HUB_READY_MS + 20);
	assert(link_env[0] == 0 && link_marks == 0);	/* unknown link: the network is still tried */

	/* No cable link: stock's 20 s bound, then xz_link=down: the boot command skips the network. */
	reset();
	assert(board_phy_config(&phydev) == 0 && config_calls == 1);
	assert(now_ms == XZ_HUB_LINK_MS && hub.status_reads == XZ_HUB_LINK_MS / XZ_HUB_LINK_POLL_MS + 1);
	assert(!strcmp(link_env, "down") && link_marks == 0);

	/* The cable in another jack: a link on any port is the link. */
	reset();
	hub.link_port = 5;
	hub.link_after = 2;
	assert(board_phy_config(&phydev) == 0 && config_calls == 1);
	assert(hub.status_reads == 2 && now_ms == XZ_HUB_LINK_POLL_MS);
	assert(!strcmp(link_env, "up") && link_marks == 1);

	/* A field that does not read back is reported; link wait and networking continue. */
	reset();
	hub.readonly_ability = true;
	hub.link_after = 1;
	assert(board_phy_config(&phydev) == 0 && config_calls == 1);
	assert(hub.mac[HUB_MODE_PAGE][HUB_MODE_PHY][HUB_MODE_REG] == 0x00f3);
	assert(hub.mac[HUB_ABILITY_PAGE][HUB_ABILITY_PHY][HUB_ABILITY_REG] == 0xab70);
	assert(hub.status_reads == 1 && now_ms == 0);

	puts("PASS: LAN hub release order, Ext0 forcing, link wait and 3 failure paths");
	return 0;
}
