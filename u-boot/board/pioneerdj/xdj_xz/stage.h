/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef __XDJ_XZ_STAGE_H
#define __XDJ_XZ_STAGE_H

enum xz_stage {
	XZ_STAGE_MAGENTA,	/* frame drawn and backlight enable pulse finished */
	XZ_STAGE_BACKLIGHT_OFF,	/* bootm OS_PREP, after PWM1 and enable are off */
	XZ_STAGE_IPU_STOPPED,	/* bootm_final, after arch_preboot_os stopped IPUv3 */
	XZ_STAGE_KERNEL_JUMP,	/* last board hook before cache cleanup and the jump */
	XZ_STAGE_COUNT
};

void xz_stage_init(void);
void xz_stage_mark(enum xz_stage stage);
int xz_stage_fdt(void *blob);

#endif
