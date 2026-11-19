/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef __XDJ_XZ_CONFIG_H
#define __XDJ_XZ_CONFIG_H

#include "mx6_common.h"

#define CFG_SYS_SDRAM_BASE MMDC0_ARB_BASE_ADDR
#define CFG_SYS_INIT_RAM_ADDR IRAM_BASE_ADDR
#define CFG_SYS_INIT_RAM_SIZE IRAM_SIZE
#define CFG_MXC_UART_BASE UART1_BASE
#define CFG_SYS_LDB_CLOCK 30000000

/* Linux payload locations match xzboot.contract and stay below relocation. */
#define CFG_EXTRA_ENV_SETTINGS \
	"stdin=serial\0stdout=serial\0stderr=serial\0" \
	"kernel_addr_r=0x12000000\0" \
	"fdt_addr_r=0x13000000\0" \
	"ramdisk_addr_r=0x14000000\0" \
	"bootm_size=0x10000000\0"

#endif
