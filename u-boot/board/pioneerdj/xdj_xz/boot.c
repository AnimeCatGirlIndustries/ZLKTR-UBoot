// SPDX-License-Identifier: GPL-2.0+
/* Network trial policy. Factory NAND supplies only the CRC-checked MAC;
 * DHCP supplies addresses and the server; B asks for its own file name.
 * No saved commands are imported.
 */
#include <dm.h>
#include <env.h>
#include <wdt.h>
#include <asm/arch/imx-regs.h>
#include <malloc.h>
#include <nand.h>
#include <net-common.h>
#include <fdt_support.h>
#include <asm/unaligned.h>
#include <linux/ctype.h>
#include <u-boot/crc.h>
#include <fdt_simplefb.h>
#include "stage.h"

bool xz_display_active(void);

#define XZ_ENV_START 0x400000
#define XZ_ENV_SIZE  0x100000
#define XZ_ENV_BLOCK 0x20000
/* B's own FIT name. The router's DHCP answer names stock loader A's legacy
 * file (xdj/boot.img); an explicit name makes U-Boot ignore the answer's file
 * while still taking the address and TFTP server from it.
 */
#define XZ_BOOT_FILE "xdj/boot.itb"

static int xz_identity_mac(const u8 *data, u8 *mac)
{
	const char *at = (const char *)data + 4;
	const char *end = (const char *)data + XZ_ENV_BLOCK;
	const char *found = NULL;
	size_t len;
	int i;

	if (get_unaligned_le32(data) != crc32(0, data + 4, XZ_ENV_BLOCK - 4))
		return -EINVAL;
	while (at < end && *at) {
		len = strnlen(at, end - at);
		if (len == end - at)
			return -EINVAL;
		if (len >= 8 && !strncmp(at, "ethaddr=", 8)) {
			if (found || len != 25)
				return -EINVAL;
			found = at + 8;
		}
		at += len + 1;
	}
	if (at == end || !found)
		return -EINVAL;
	for (i = 0; i < 17; i++)
		if (i % 3 == 2 ? found[i] != ':' : !isxdigit(found[i]))
			return -EINVAL;
	string_to_enetaddr(found, mac);
	return is_valid_ethaddr(mac) ? 0 : -EINVAL;
}

void xz_boot_policy_init(void)
{
	struct mtd_info *mtd = get_nand_dev_by_index(0);
	u8 *block, mac[6];
	size_t done;
	loff_t off;
	int ret;

	if (!mtd || mtd->erasesize != XZ_ENV_BLOCK)
		return;
	block = malloc(XZ_ENV_BLOCK);
	if (!block)
		return;
	for (off = XZ_ENV_START; off < XZ_ENV_START + XZ_ENV_SIZE; off += XZ_ENV_BLOCK) {
		if (mtd_block_isbad(mtd, off))
			continue;
		ret = mtd_read(mtd, off, XZ_ENV_BLOCK, &done, block);
		if ((ret && !mtd_is_bitflip(ret)) || done != XZ_ENV_BLOCK || xz_identity_mac(block, mac))
			continue;
		if (eth_env_set_enetaddr("ethaddr", mac))
			break;
		env_set("bootdelay", "1");
		/* Bounded, but long enough for the hub and the router's port to
		 * come up after a warm restart: 60 s DHCP, 20 s TFTP stall.
		 */
		env_set("bootcmd", "setenv verify yes; setenv autoload yes; setenv netretry no; "
			"setenv bootpretryperiod 60000; "
			"setenv tftptimeout 2000; setenv tftptimeoutcountmax 10; "
			"setenv bootargs; setenv xz_source tftp; "
			"if dhcp 18000000 " XZ_BOOT_FILE "; then bootm 18000000#conf-xz; fi; "
			"echo XZ_NETWORK_BOOT_FAILED; reset");
		puts("Boot: factory identity verified; DHCP/TFTP trial; failure restarts primary\n");
		free(block);
		return;
	}
	free(block);
	puts("Boot: no valid factory identity; manual console\n");
}

int ft_board_setup(void *blob, struct bd_info *bd)
{
	const char *source = env_get("xz_source"), *args;
	char line[2048];
	int chosen, len, ret;

	ret = xz_stage_fdt(blob);
	if (ret)
		printf("Bootstage: records not added (%d)\n", ret);
	/* Upstream helper: completes the kernel tree's disabled simple-framebuffer
	 * node and reserves the frame. Only for a lit panel: video_is_active() is
	 * also true for a probed device whose scanout B refused to light.
	 */
	if (xz_display_active()) {
		ret = fdt_simplefb_enable_and_mem_rsv(blob);
		if (ret)
			printf("Display: no simple-framebuffer handover (%d)\n", ret);
	}
	if (!source || strcmp(source, "tftp"))
		return 0;
	chosen = fdt_path_offset(blob, "/chosen");
	args = fdt_getprop(blob, chosen, "bootargs", &len);
	if (!args || len < 1 || len > sizeof(line) - 32 ||
	    strnlen(args, len) != len - 1 || strstr(args, "xzii.source="))
		return -EINVAL;
	snprintf(line, sizeof(line), "%s xzii.source=tftp", args);
	return fdt_setprop_string(blob, chosen, "bootargs", line);
}

/* Linux's imx2_wdt keeps a running watchdog alive only from its probe; nothing
 * arms one during kernel start. Start WDOG1 just before the jump so a kernel or
 * early userspace hang resets the SoC. Selection was consumed early, so the
 * reset boots loader A. i.MX WDE cannot be cleared once set.
 */
#define XZ_LINUX_WATCHDOG_MS 60000

void xz_linux_watchdog_start(void)
{
	struct udevice *dev;
	int ret = -ENODEV;

	for (uclass_first_device(UCLASS_WDT, &dev); dev; uclass_next_device(&dev)) {
		if (dev_read_addr(dev) != WDOG1_BASE_ADDR)
			continue;
		ret = wdt_start(dev, XZ_LINUX_WATCHDOG_MS, 0);
		break;
	}
	if (ret)
		printf("Watchdog: WDOG1 not started for Linux (%d)\n", ret);
	else
		printf("Watchdog: WDOG1 started; Linux must service it within %d s\n",
		       XZ_LINUX_WATCHDOG_MS / 1000);
}
