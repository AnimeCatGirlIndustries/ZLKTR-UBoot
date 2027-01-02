// SPDX-License-Identifier: GPL-2.0+
/* Network trial policy. Factory NAND supplies only the CRC-checked MAC;
 * DHCP supplies addresses and the server; B asks for its own file name.
 * No saved commands are imported.
 */
#include <command.h>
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
#include "start.h"

bool xz_display_active(void);
bool xz_entered_secondary(void);

#define XZ_ENV_START 0x400000
#define XZ_ENV_SIZE  0x100000
#define XZ_ENV_BLOCK 0x20000
/* The loader's own FIT name. An explicit name makes U-Boot ignore any file a
 * DHCP answer names, while still taking the address from the lease.
 */
#define XZ_BOOT_FILE "xdj/boot.itb"
/* The vendor class (DHCP option 60) this loader names itself by: a boot server of ours on
 * the network answers that class alone. */
#define XZ_BOOT_CLASS "zlktr.loader"

/* Kernel slots after the network, by how this copy was entered. A holds the kernel
 * the unit runs and B holds recovery. A restart that left a word for recovery
 * (start.h), or that names the second copy (the persistent secondary selection, with
 * the first copy's header intact), is the request for recovery: B, then A. Every other
 * entry, the first copy or the ROM's own fallback from a first copy it could not read,
 * is a plain start: A, then B.
 */
#define XZ_SLOT_STEP(s) "setenv xz_source nand-" s "; " \
	"if xzslot " s " 18000000; then bootm 18000000#conf-xz; fi; "
#define XZ_SLOTS_PLAIN    XZ_SLOT_STEP("a") XZ_SLOT_STEP("b")
#define XZ_SLOTS_RECOVERY XZ_SLOT_STEP("b") XZ_SLOT_STEP("a")

/* What Linux is given as zlktr.start, by the word's number; null for one that asks nothing. */
static const char *xz_start_name(void)
{
	switch (xz_start_word()) {
	case XZ_START_MAINTENANCE:
		return "maintenance";
	case XZ_START_UPDATE:
		return "update";
	case XZ_START_FAILED:
		return "failed";
	default:
		return NULL;
	}
}

static bool xz_recovery;

bool xz_recovery_first(void)
{
	return xz_recovery;
}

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

/* Loader A's copy: the ROM reads its IVT 0x400 bytes into the copy's first page.
 * The ROM sets the persistent-secondary bit when it falls back to copy 2 because
 * copy 1's header is unusable, not only after a named warm selection. Resetting
 * from such an entry would only fall back again, a loop. So restart the primary
 * only when its header reads back intact.
 */
#define XZ_COPY1_START 0x100000
#define XZ_IVT_OFFSET  0x400
#define XZ_IVT_TAG     0x402000d1

static bool xz_primary_startable(struct mtd_info *mtd, u8 *page)
{
	size_t done;
	int ret;

	if (mtd_block_isbad(mtd, XZ_COPY1_START))
		return false;
	ret = mtd_read(mtd, XZ_COPY1_START, mtd->writesize, &done, page);
	if ((ret && !mtd_is_bitflip(ret)) || done != mtd->writesize)
		return false;
	return get_unaligned_le32(page + XZ_IVT_OFFSET) == XZ_IVT_TAG;
}

void xz_boot_policy_init(void)
{
	struct mtd_info *mtd = get_nand_dev_by_index(0);
	u8 *block = NULL, mac[6];
	bool identity = false, restart;
	size_t done;
	loff_t off;
	int ret;

	/* Which loader this is, on the console: the id Linux is given in /chosen. */
	puts("Build: " XZ_BUILD_ID "\n");
	/* The unit's own Ethernet address, from the factory's record in the environment partition,
	 * when one reads. Booting does not depend on it: with none, the Ethernet driver takes the
	 * address in the processor's fuses, and with none there a random locally administered one
	 * (CONFIG_NET_RANDOM_ETHADDR), as on any U-Boot board.
	 */
	if (mtd && mtd->erasesize == XZ_ENV_BLOCK)
		block = malloc(XZ_ENV_BLOCK);
	for (off = XZ_ENV_START; block && !identity && off < XZ_ENV_START + XZ_ENV_SIZE; off += XZ_ENV_BLOCK) {
		if (mtd_block_isbad(mtd, off))
			continue;
		ret = mtd_read(mtd, off, XZ_ENV_BLOCK, &done, block);
		if ((ret && !mtd_is_bitflip(ret)) || done != XZ_ENV_BLOCK || xz_identity_mac(block, mac))
			continue;
		identity = !eth_env_set_enetaddr("ethaddr", mac);
	}
	env_set("bootdelay", "1");
	/* DHCP is given 10 s: measured on the unit, it answers 1.1 to 1.4 s after
	 * the link at cold and warm starts (2026-12-10, /bootstage). It resends at
	 * most 4 s apart: U-Boot checks the window only when it resends. The fetch
	 * asks for 1468-byte blocks (CONFIG_TFTP_BLOCKSIZE) and a window of 16 per
	 * acknowledgement (RFC 2348, 7440); a server that offers neither gets the
	 * plain transfer. Each block may stall 2 s, ten times.
	 */
	/* The address is the network's DHCP server's; the boot server is whoever on
	 * the network answers this loader's class with a reply that gives no address
	 * and names itself (CONFIG_SERVERIP_FROM_PROXYDHCP: a lease's own server
	 * field is not read). With no such answer by the lease's end, 100 ms after
	 * the first offer at the least, there is no server and the fetch ends at once.
	 */
	/* No link on any port of the switch (xz_link=down, set by the LAN hub's link
	 * wait) means no network step: straight to the slots. DHCP and the fetch
	 * are separate so that each one's end is recorded in /bootstage.
	 */
	env_set("bootcmd", "setenv verify yes; setenv autoload no; setenv netretry no; "
		"setenv bootpretryperiod 10000; setenv bootpretransmitperiodmax 4000; "
		"setenv tftptimeout 2000; setenv tftptimeoutcountmax 10; setenv tftpwindowsize 16; "
		"setenv bootargs; setenv xz_source tftp; setenv bootp_vci " XZ_BOOT_CLASS "; "
		"if test \"$xz_link\" = down; then echo XZ_NETWORK_SKIPPED: no link on the LAN switch; "
		"elif dhcp && xzmark dhcp && tftpboot 18000000 " XZ_BOOT_FILE " && xzmark tftp; "
		"then bootm 18000000#conf-xz; fi; "
		"echo XZ_NETWORK_BOOT_FAILED; "
		"run xz_slots; "
		"echo XZ_SLOT_BOOT_FAILED; setenv xz_source; "
		"if test $xz_entry = secondary; then reset; fi; "
		"echo XZ_PRIMARY_STOPPED");
	/* Entered as secondary with a startable primary (a named warm
	 * selection), failure restarts the primary loader. Entered as primary
	 * (a modern loader A), or by the ROM's fallback from a headerless
	 * copy 1, failure stays here: restarting would only enter this same
	 * image again.
	 */
	restart = xz_entered_secondary() && block && xz_primary_startable(mtd, block);
	env_set("xz_entry", restart ? "secondary" : "primary");
	xz_recovery = restart || xz_start_name();
	env_set("xz_slots", xz_recovery ? XZ_SLOTS_RECOVERY : XZ_SLOTS_PLAIN);
	printf("Start: copy %d, %s\n", xz_entered_secondary() ? 2 : 1, xz_start_name() ?: "no word");
	printf("Boot: %s; DHCP/TFTP, then kernel slots %s; failure %s\n",
	       identity ? "factory address read" : "no factory address, the processor's or a random one",
	       xz_recovery ? "b, a" : "a, b", restart ? "restarts primary" :
	       xz_entered_secondary() ? "stops at the console (primary header unusable)" : "stops at the console");
	free(block);
}

/* Kernel slots (the factory partitions kernel_a and kernel_b, 10 MiB each).
 * The reader stays inside one slot: bad blocks are skipped within it and
 * never borrowed from a neighbour. The first
 * good page must hold a FIT (FDT) header whose totalsize fits the slot's good
 * capacity; exactly that many bytes are read. bootm's hash checks are the
 * integrity test; uncorrectable ECC fails the read.
 */
#define XZ_SLOT_A_START 0x500000
#define XZ_SLOT_B_START 0xf00000
#define XZ_SLOT_SIZE    0xa00000
#define XZ_SLOT_MIN     0x1000

static int xz_slot_read(loff_t start, ulong addr)
{
	struct mtd_info *mtd = get_nand_dev_by_index(0);
	u8 *dest = (u8 *)addr;
	loff_t off, end = start + XZ_SLOT_SIZE;
	size_t total = 0, used = 0, capacity = 0, count, done;
	int ret;

	if (!mtd || mtd->erasesize != XZ_ENV_BLOCK)
		return -ENODEV;
	for (off = start; off < end; off += mtd->erasesize)
		if (!mtd_block_isbad(mtd, off))
			capacity += mtd->erasesize;
	for (off = start; off < end && (!total || used < total); off += mtd->erasesize) {
		if (mtd_block_isbad(mtd, off))
			continue;
		if (!total) {
			ret = mtd_read(mtd, off, mtd->writesize, &done, dest);
			if ((ret && !mtd_is_bitflip(ret)) || done != mtd->writesize)
				return -EIO;
			if (fdt_magic(dest) != FDT_MAGIC)
				return -ENOENT;
			total = fdt_totalsize(dest);
			if (total < XZ_SLOT_MIN || total > capacity)
				return -EFBIG;
		}
		count = min_t(size_t, mtd->erasesize, total - used);
		ret = mtd_read(mtd, off, count, &done, dest + used);
		if ((ret && !mtd_is_bitflip(ret)) || done != count)
			return -EIO;
		used += count;
	}
	if (!total)
		return -ENOENT;
	return used == total ? (int)total : -EIO;
}

static int do_xzslot(struct cmd_tbl *cmdtp, int flag, int argc, char *const argv[])
{
	loff_t start;
	ulong addr;
	int ret;

	if (argc != 3 || strlen(argv[1]) != 1 || (argv[1][0] != 'a' && argv[1][0] != 'b'))
		return CMD_RET_USAGE;
	start = argv[1][0] == 'a' ? XZ_SLOT_A_START : XZ_SLOT_B_START;
	addr = hextoul(argv[2], NULL);
	ret = xz_slot_read(start, addr);
	if (ret < 0) {
		printf("Slot %c: no bootable FIT (%d)\n", argv[1][0] - 32, ret);
		return CMD_RET_FAILURE;
	}
	printf("Slot %c: FIT of %d bytes read from kernel_%c\n", argv[1][0] - 32, ret, argv[1][0]);
	return CMD_RET_SUCCESS;
}

static int do_xzmark(struct cmd_tbl *cmdtp, int flag, int argc, char *const argv[])
{
	if (argc != 2)
		return CMD_RET_USAGE;
	if (!strcmp(argv[1], "dhcp"))
		xz_stage_mark(XZ_STAGE_DHCP_DONE);
	else if (!strcmp(argv[1], "tftp"))
		xz_stage_mark(XZ_STAGE_TFTP_DONE);
	else
		return CMD_RET_USAGE;
	return CMD_RET_SUCCESS;
}

U_BOOT_CMD(xzmark, 2, 0, do_xzmark, "record a network step's end in /bootstage",
	   "dhcp|tftp");

U_BOOT_CMD(xzslot, 3, 0, do_xzslot, "read the FIT in a kernel slot",
	   "a|b addr - bounded read of kernel_a (0x500000) or kernel_b (0xf00000), 10 MiB each, to addr");

int ft_board_setup(void *blob, struct bd_info *bd)
{
	const char *source = env_get("xz_source"), *word = xz_start_name(), *args;
	char line[2048];
	int chosen, len, ret;

	ret = xz_stage_fdt(blob);
	if (ret)
		printf("Bootstage: records not added (%d)\n", ret);
	/* The build beside U-Boot's own /chosen/u-boot,version, which names no build. */
	chosen = fdt_path_offset(blob, "/chosen");
	if (chosen >= 0 && fdt_setprop_string(blob, chosen, "zlktr,u-boot-build", XZ_BUILD_ID))
		puts("Build: /chosen/zlktr,u-boot-build not added\n");
	/* Upstream helper: completes the kernel tree's disabled simple-framebuffer
	 * node and reserves the frame. Only for a lit panel: video_is_active() is
	 * also true for a probed device whose scanout B refused to light.
	 */
	if (xz_display_active()) {
		ret = fdt_simplefb_enable_and_mem_rsv(blob);
		if (ret)
			printf("Display: no simple-framebuffer handover (%d)\n", ret);
	}
	if (!source || (strcmp(source, "tftp") && strcmp(source, "nand-a") && strcmp(source, "nand-b")))
		return 0;
	chosen = fdt_path_offset(blob, "/chosen");
	args = fdt_getprop(blob, chosen, "bootargs", &len);
	if (!args || len < 1 || len > sizeof(line) - 64 ||
	    strnlen(args, len) != len - 1 || strstr(args, "zlktr.source=") ||
	    strstr(args, "zlktr.copy=") || strstr(args, "zlktr.start="))
		return -EINVAL;
	snprintf(line, sizeof(line), "%s zlktr.source=%s zlktr.copy=%d%s%s", args, source,
		 xz_entered_secondary() ? 2 : 1, word ? " zlktr.start=" : "", word ?: "");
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
