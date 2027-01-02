/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef XZ_START_H
#define XZ_START_H

/* The word a restart leaves for the next start: a number in these bits of SRC_GPR10, which a
 * warm reset keeps and a power-on clears (the kernel project's spec, "The restart words"). Any
 * other number, a power-on's 0 and a plain restart's 1 ask for nothing.
 */
#define XZ_START_SHIFT 2
#define XZ_START_MASK  0x1c
#define XZ_START_MAINTENANCE 2
#define XZ_START_UPDATE      3
#define XZ_START_FAILED      4

u32 xz_start_word(void);
/* Whether this start tries recovery's kernel slot first: by the word, or by a restart that
 * named the second copy. Known once xz_boot_policy_init() has run.
 */
bool xz_recovery_first(void);

#endif
