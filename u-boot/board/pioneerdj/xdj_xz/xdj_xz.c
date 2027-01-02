// SPDX-License-Identifier: GPL-2.0+
/* XDJ-XZ wiring from the Pioneer GPL 1.23 board and the archived deck project's board DTS. */
#include <init.h>
#include <dm/ofnode.h>
#include <asm/arch/clock.h>
#include <asm/arch/crm_regs.h>
#include <asm/arch/imx-regs.h>
#include <asm/arch/mx6-pins.h>
#include <asm/arch/sys_proto.h>
#include <asm/global_data.h>
#include <asm/io.h>
#include <asm/mach-imx/iomux-v3.h>
#include <linux/errno.h>
#include <linux/bitops.h>
#include <linux/sizes.h>
#include "start.h"

DECLARE_GLOBAL_DATA_PTR;

void xz_display_early_init(void);
int xz_display_init(void);
void xz_boot_policy_init(void);
void xz_lanhub_release(void);
void xz_stage_init(void);

int board_late_init(void)
{
	xz_boot_policy_init();
	return xz_display_init();
}

static const iomux_v3_cfg_t uart_pads[] = {
	MX6_PAD_CSI0_DAT10__UART1_TX_DATA | MUX_PAD_CTRL(0x1b0b1),
	MX6_PAD_CSI0_DAT11__UART1_RX_DATA | MUX_PAD_CTRL(0x1b0b1),
};

static const iomux_v3_cfg_t nand_pads[] = {
	MX6_PAD_NANDF_CLE__NAND_CLE | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_ALE__NAND_ALE | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_CS0__NAND_CE0_B | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_RB0__NAND_READY_B | MUX_PAD_CTRL(0xb000),
	MX6_PAD_NANDF_WP_B__NAND_WP_B | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D0__NAND_DATA00 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D1__NAND_DATA01 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D2__NAND_DATA02 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D3__NAND_DATA03 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D4__NAND_DATA04 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D5__NAND_DATA05 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D6__NAND_DATA06 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_NANDF_D7__NAND_DATA07 | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_SD4_CMD__NAND_RE_B | MUX_PAD_CTRL(0xb0b1),
	MX6_PAD_SD4_CLK__NAND_WE_B | MUX_PAD_CTRL(0xb0b1),
};

/* What the restart before this start left in SRC_GPR10: whether the ROM entered this image as
 * the secondary loader, and the word for this start (start.h). Written before relocation, so
 * they live in .data (copied by relocation), not .bss.
 */
static int xz_secondary __section(".data");
static u32 xz_word __section(".data");

bool xz_entered_secondary(void)
{
	return xz_secondary;
}

u32 xz_start_word(void)
{
	return xz_word;
}

int board_early_init_f(void)
{
	struct src *src = (struct src *)SRC_BASE_ADDR;

	/* ROM has finished loading this image. Consume the secondary selection and the
	 * word, so a subsequent restart, a watchdog's included, tries the primary loader
	 * again and repeats nothing; no NAND is written. The register's bits 0 and 1 are
	 * the kernel's and stay.
	 */
	u32 left = readl(&src->gpr10);

	xz_secondary = !!(left & IMX6_SRC_GPR10_PERSIST_SECONDARY_BOOT);
	xz_word = (left & XZ_START_MASK) >> XZ_START_SHIFT;
	clrbits_le32(&src->gpr10, IMX6_SRC_GPR10_PERSIST_SECONDARY_BOOT | XZ_START_MASK);
	/* Switch the LDB parent before the UART and NAND clocks are in use. */
	xz_display_early_init();
	imx_iomux_v3_setup_multiple_pads(uart_pads, ARRAY_SIZE(uart_pads));
	return 0;
}

int dram_init(void)
{
	/* The ROM plugin initializes DDR before entering U-Boot. */
	gd->ram_size = imx_ddr_size();
	if (gd->ram_size != SZ_1G)
		return -EINVAL;
	return 0;
}

/* Every pin the board tree puts in GPIO mode, at the tree's pad settings, from the loader on.
 * The pin controller applies only the groups of devices that probe (hoggrp, uart1, enet); the
 * GPIO lines beside the microcontrollers' buses and the chip selects sit in the SPI groups,
 * which no loader device claims, and would otherwise keep the SoC's reset settings (a 100k
 * pull-up) through the loader: ERP_CONT and PNL_CONT, high-active inputs of the power and
 * panel microcontrollers with no pull-down fitted, read asserted (xz-linux dcf51bbc73a4).
 * The values come from the compiled tree, the same cells Linux applies; the GPIO hogs
 * (CONFIG_GPIO_HOG) drive the lines the tree holds. Function pads (SPI) are left to the
 * drivers that use them. The audio links' pads have been inputs since the plugin (plugin.S);
 * the tree's group for them at rest gives them that mux again and their pad control, with the
 * output driver off on the six that only receive.
 */
static void xz_tree_gpio_pads(void)
{
	ofnode iomuxc = ofnode_by_compatible(ofnode_null(), "fsl,imx6q-iomuxc");
	ofnode board, group;
	const fdt32_t *cell;
	int len, i;

	if (!ofnode_valid(iomuxc))
		return;
	ofnode_for_each_subnode(board, iomuxc) {
		ofnode_for_each_subnode(group, board) {
			cell = ofnode_get_property(group, "fsl,pins", &len);
			if (!cell || len % (6 * sizeof(*cell)))
				continue;
			for (i = 0; i < len / (int)sizeof(*cell); i += 6) {
				u32 mux_reg = fdt32_to_cpu(cell[i]);
				u32 conf_reg = fdt32_to_cpu(cell[i + 1]);
				u32 input_reg = fdt32_to_cpu(cell[i + 2]);
				u32 mux = fdt32_to_cpu(cell[i + 3]);
				u32 input = fdt32_to_cpu(cell[i + 4]);
				u32 config = fdt32_to_cpu(cell[i + 5]);

				if ((mux & 7) != 5)	/* ALT5: GPIO on every i.MX6Q pad */
					continue;
				if (config & BIT(30))	/* SION */
					mux |= 0x10;
				writel(mux, IOMUXC_BASE_ADDR + mux_reg);
				if (input_reg)
					writel(input, IOMUXC_BASE_ADDR + input_reg);
				if (!(config & BIT(31)))	/* not "no pad control" */
					writel(config & ~BIT(30), IOMUXC_BASE_ADDR + conf_reg);
			}
		}
	}
}

int board_init(void)
{
	struct mxc_ccm_reg *ccm = (struct mxc_ccm_reg *)CCM_BASE_ADDR;

	gd->bd->bi_boot_params = CFG_SYS_SDRAM_BASE + 0x100;
	xz_stage_init();
	xz_tree_gpio_pads();
	/* Stock releases the LAN hub here, well before its first network use. */
	xz_lanhub_release();
	imx_iomux_v3_setup_multiple_pads(nand_pads, ARRAY_SIZE(nand_pads));
	/* Vendor 66 MHz ENFC clock, with upstream ERR007177 gate sequencing. */
	setup_gpmi_io_clk(MXC_CCM_CS2CDR_ENFC_CLK_PODF(0) |
			  MXC_CCM_CS2CDR_ENFC_CLK_PRED(5) |
			  MXC_CCM_CS2CDR_ENFC_CLK_SEL(3));
	setbits_le32(&ccm->CCGR0, MXC_CCM_CCGR0_APBHDMA_MASK);
	return 0;
}

int checkboard(void)
{
	puts("Board: Pioneer DJ XDJ-XZ\n");
	return 0;
}
