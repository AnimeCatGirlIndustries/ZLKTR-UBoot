/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef __XDJ_XZ_STAGE_H
#define __XDJ_XZ_STAGE_H

enum xz_stage {
	XZ_STAGE_MAGENTA,	/* frame drawn and backlight enable pulse finished */
	XZ_STAGE_HANDOVER,	/* bootm OS_PREP: the lit frame is handed to Linux */
	XZ_STAGE_IPU_RUNNING,	/* bootm_final, after arch_preboot_os, IPUv3 still scanning */
	XZ_STAGE_KERNEL_JUMP,	/* last board hook before cache cleanup and the jump */
	XZ_STAGE_LINK_UP,	/* a port of the LAN switch reports link (unset: no link, or not seen) */
	XZ_STAGE_DHCP_DONE,	/* DHCP answered: address and TFTP server */
	XZ_STAGE_TFTP_DONE,	/* the FIT fetched by TFTP */
	XZ_STAGE_COUNT
};

void xz_stage_init(void);
void xz_stage_mark(enum xz_stage stage);
int xz_stage_fdt(void *blob);

#endif
