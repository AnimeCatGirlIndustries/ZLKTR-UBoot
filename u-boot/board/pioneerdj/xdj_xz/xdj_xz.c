// SPDX-License-Identifier: GPL-2.0+
/* XDJ-XZ wiring from the Pioneer GPL 1.23 board and xzii's board DTS. */
#include <init.h>
#include <asm/arch/clock.h>
#include <asm/arch/crm_regs.h>
#include <asm/arch/imx-regs.h>
#include <asm/arch/mx6-pins.h>
#include <asm/arch/sys_proto.h>
#include <asm/global_data.h>
#include <asm/io.h>
#include <asm/mach-imx/iomux-v3.h>
#include <linux/errno.h>
#include <linux/sizes.h>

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

/* Whether the ROM entered this image as the secondary loader. Written before
 * relocation, so it lives in .data (copied by relocation), not .bss.
 */
static int xz_secondary __section(".data");

bool xz_entered_secondary(void)
{
	return xz_secondary;
}

int board_early_init_f(void)
{
	struct src *src = (struct src *)SRC_BASE_ADDR;

	/* ROM has finished loading this image. Consume the secondary selection so
	 * a subsequent restart tries the primary loader again; no NAND is written.
	 */
	xz_secondary = !!(readl(&src->gpr10) & IMX6_SRC_GPR10_PERSIST_SECONDARY_BOOT);
	clrbits_le32(&src->gpr10, IMX6_SRC_GPR10_PERSIST_SECONDARY_BOOT);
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

int board_init(void)
{
	struct mxc_ccm_reg *ccm = (struct mxc_ccm_reg *)CCM_BASE_ADDR;

	gd->bd->bi_boot_params = CFG_SYS_SDRAM_BASE + 0x100;
	xz_stage_init();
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
	puts("Board: Pioneer DJ XDJ-XZ (development)\n");
	return 0;
}
