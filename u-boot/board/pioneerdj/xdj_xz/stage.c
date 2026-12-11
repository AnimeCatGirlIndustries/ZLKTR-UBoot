// SPDX-License-Identifier: GPL-2.0+
/* Loader stage records handed to Linux as /bootstage in its device tree.
 *
 * Each stage@N node has "name", "mark" (U-Boot timer_get_us(), microseconds
 * since U-Boot's timer started, not since ROM reset) and "snvs-lp-srtc"
 * (raw SNVS LPSRTCMR, LPSRTCLR: a 32 kHz counter that keeps running across the
 * jump, so Linux can place these records on its own clock). The node's
 * "snvs-lpcr" says whether that counter was enabled (LPCR bit 0, SRTC_ENV).
 * A record never reached keeps mark 0 and counter 0.
 *
 * ft_board_setup creates every node with fixed-size values; later stages are
 * written in place, so they cannot run out of tree space after the fixups.
 */
#include <time.h>
#include <asm/io.h>
#include <asm/arch/imx-regs.h>
#include <linux/libfdt.h>
#include "stage.h"

#define SNVS_LPCR	0x38
#define SNVS_LPCR_SRTC_ENV	0x1
#define SNVS_LPSRTCMR	0x50
#define SNVS_LPSRTCLR	0x54
#define SNVS_LPSRTCMR_MASK 0x7fff

static const char *const stage_names[XZ_STAGE_COUNT] = {
	[XZ_STAGE_MAGENTA] = "magenta visible",
	[XZ_STAGE_HANDOVER] = "handover",
	[XZ_STAGE_IPU_RUNNING] = "ipu running",
	[XZ_STAGE_KERNEL_JUMP] = "kernel jump",
	[XZ_STAGE_LINK_UP] = "lan link up",
	[XZ_STAGE_DHCP_DONE] = "dhcp done",
	[XZ_STAGE_TFTP_DONE] = "tftp done",
};

static struct {
	fdt32_t mark;
	fdt32_t srtc[2];
} stages[XZ_STAGE_COUNT];
static void *stage_blob;
static bool srtc_enabled_here;

/* board_init: start the SNVS LP SRTC if it is stopped, so the records share a
 * running 32 kHz count with Linux. Volatile SoC state only; no storage write.
 */
void xz_stage_init(void)
{
	void *lpcr = (void *)SNVS_BASE_ADDR + SNVS_LPCR;

	if (!(readl(lpcr) & SNVS_LPCR_SRTC_ENV)) {
		setbits_le32(lpcr, SNVS_LPCR_SRTC_ENV);
		srtc_enabled_here = true;
	}
}

static void snvs_srtc(fdt32_t *cells)
{
	void *snvs = (void *)SNVS_BASE_ADDR;
	u32 high, low;
	int tries;

	/* The two halves are not latched together; take two equal reads. */
	for (tries = 0; tries < 8; tries++) {
		high = readl(snvs + SNVS_LPSRTCMR) & SNVS_LPSRTCMR_MASK;
		low = readl(snvs + SNVS_LPSRTCLR);
		if (high == (readl(snvs + SNVS_LPSRTCMR) & SNVS_LPSRTCMR_MASK) &&
		    low == readl(snvs + SNVS_LPSRTCLR))
			break;
	}
	cells[0] = cpu_to_fdt32(high);
	cells[1] = cpu_to_fdt32(low);
}

static int stage_node(void *blob, int stage)
{
	char path[32];

	snprintf(path, sizeof(path), "/bootstage/stage@%d", stage);
	return fdt_path_offset(blob, path);
}

void xz_stage_mark(enum xz_stage stage)
{
	int node;

	stages[stage].mark = cpu_to_fdt32((u32)timer_get_us());
	snvs_srtc(stages[stage].srtc);
	if (!stage_blob)
		return;
	node = stage_node(stage_blob, stage);
	if (node < 0 ||
	    fdt_setprop_inplace(stage_blob, node, "mark", &stages[stage].mark, sizeof(stages[stage].mark)) ||
	    fdt_setprop_inplace(stage_blob, node, "snvs-lp-srtc", stages[stage].srtc, sizeof(stages[stage].srtc)))
		printf("Bootstage: cannot record %s\n", stage_names[stage]);
}

int xz_stage_fdt(void *blob)
{
	char name[16];
	int root, node, stage, ret;

	root = fdt_add_subnode(blob, 0, "bootstage");
	if (root < 0)
		return root;
	ret = fdt_setprop_u32(blob, root, "snvs-lpcr", readl((void *)SNVS_BASE_ADDR + SNVS_LPCR)) ?:
	      fdt_setprop_u32(blob, root, "snvs-srtc-enabled-by-loader", srtc_enabled_here);
	for (stage = 0; !ret && stage < XZ_STAGE_COUNT; stage++) {
		snprintf(name, sizeof(name), "stage@%d", stage);
		node = fdt_add_subnode(blob, root, name);
		if (node < 0)
			return node;
		ret = fdt_setprop_string(blob, node, "name", stage_names[stage]) ?:
		      fdt_setprop(blob, node, "mark", &stages[stage].mark, sizeof(stages[stage].mark)) ?:
		      fdt_setprop(blob, node, "snvs-lp-srtc", stages[stage].srtc, sizeof(stages[stage].srtc));
	}
	if (!ret)
		stage_blob = blob;
	return ret;
}
