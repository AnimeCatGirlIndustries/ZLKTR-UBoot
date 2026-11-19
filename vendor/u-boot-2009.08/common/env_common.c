/*
 * (C) Copyright 2000-2002
 * Wolfgang Denk, DENX Software Engineering, wd@denx.de.
 *
 * (C) Copyright 2001 Sysgo Real-Time Solutions, GmbH <www.elinos.com>
 * Andreas Heppel <aheppel@sysgo.de>
 *
 * Copyright (C) 2012 Freescale Semiconductor, Inc.
 *
 * See file CREDITS for list of people who contributed to this
 * project.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License as
 * published by the Free Software Foundation; either version 2 of
 * the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.	 See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 59 Temple Place, Suite 330, Boston,
 * MA 02111-1307 USA
 */

#include <common.h>
#include <command.h>
#include <environment.h>
#include <linux/stddef.h>
#include <malloc.h>

DECLARE_GLOBAL_DATA_PTR;

#ifdef CONFIG_AMIGAONEG3SE
	extern void enable_nvram(void);
	extern void disable_nvram(void);
#endif

#undef DEBUG_ENV
#ifdef DEBUG_ENV
#define DEBUGF(fmt,args...) printf(fmt ,##args)
#else
#define DEBUGF(fmt,args...)
#endif

extern env_t *env_ptr;

extern void env_relocate_spec (void);
extern uchar env_get_char_spec(int);

static uchar env_get_char_init (int index);

/************************************************************************
 * Default settings to be used when no valid environment is found
 */
#define XMK_STR(x)	#x
#define MK_STR(x)	XMK_STR(x)

#ifdef CONFIG_PDJ
uchar default_environment[] = {

	// default
	"loadaddr=0x10800000\0"
#if (CONFIG_PDJ >= 3)
	"bootfile=uImage_4ch\0"
#else
	"bootfile=uImage\0"
#endif
	"netdev=eth0\0"
	"ethprime=FEC0\0"
	"rd_loadaddr=(0x10800000 + 0x300000)\0"
	"uboot=u-boot.bin\0"
	"kernel=uImage\0"
	"ethact=FEC0\0"
	"baudrate=115200\0"
	"jtag=on\0"
	"ti_tsc=1\0"
	"joglcd=rt\0"
#if (CONFIG_PDJ >= 3)
	"lanhub_host_port=0\0"
	"dhcp_server=0\0"
	"usblan_port_half=0\0"
#endif
#if (CONFIG_PDJ == 2)
	"no_reset_usbbhub=1\0"
#endif

	// MTD
	"mtdids=gpmi-nand\0"
#if (CONFIG_PDJ >= 2) /* 2nd and after */
	"partition=3M(boot),1M(bb1),1M(env),10M(kernel_a),10M(kernel_b),30M(rootfs),10M(settings),8M(pdj),5M(bb2),30M(core),40M(gui),102M(quickboot),5M(bb2),1M(bbt),0x500000@0x0(block_boot),0x4400000@0x500000(block_linux),-@0x0(block_all)\0"
#else /* 1st and before */
	"partition=3M(boot),1M(bb1),1M(env),10M(kernel_a),10M(kernel_b),30M(rootfs),10M(data),8M(pioneer),5M(bb2),10M(core),40M(gui),122M(quickboot),5M(bb2),1M(bbt),0x500000@0x0(block_boot),0x4400000@0x500000(block_linux),-@0x0(block_all)\0"
#endif

	// For test
//	"mtdids=m25p80\0"
//	"partition=1m(boot),2m(kernel),-(user)\0"

#ifdef	CONFIG_ETHADDR
	"ethaddr="	MK_STR(CONFIG_ETHADDR)		"\0"
#endif

#if (CONFIG_PDJ >= 3)
	"bootargs_base=setenv bootargs console=ttymxc0,115200 fec_mac=${ethaddr} mtdparts=${mtdids}:${partition} consoleblank=0 ti_tsc=${ti_tsc} jtag=${jtag} isolcpus=3\0"
#endif
#if (CONFIG_PDJ == 2)
	"bootargs_base=setenv bootargs console=ttymxc0,115200 fec_mac=${ethaddr} mtdparts=${mtdids}:${partition} consoleblank=0 no_reset_usbbhub=${no_reset_usbbhub} jtag=${jtag}\0"
#endif

	"serverip=192.168.1.101\0"
	"ipaddr=192.168.1.103\0"
	"netmask=255.255.255.0\0"
	"nfsroot=/home/iMX6/ltib/rootfs\0"

	// quick boot
	"boot_type=normal\0"

	// update
	"update_status=success\0"
	"kernel_bank=A\0"
	"soft_version=00.00\0"

	// splash screen
	"splashimage=0x10000000\0"
	"splashpos=0,0\0"
	"lvds_num=1\0"

	// kernel(sd) + rootfs(sd)
	"mmcdev=/dev/mmcblk0p1\0"
	"bootargs_mmc=setenv bootargs ${bootargs} ip=none rootfstype=ext4 root=${mmcdev} rootwait video=mxcfb0\0"
	"bootcmd_mmc=run bootargs_base bootargs_mmc; mmc dev 2; mmc read ${loadaddr} 0x800 0x4000; bootm\0"

	// kenrel(nand) + rootfs(nand)
	"bootargs_nand=setenv bootargs ${bootargs} ip=none rootwait video=mxcfb0\0"
	"bootargs_nand_A=nand read ${loadaddr} 0x500000 0x700000\0"
	"bootargs_nand_B=nand read ${loadaddr} 0xF00000 0x700000\0"
	"bootcmd_nand=run bootargs_base bootargs_nand bootargs_nand_${kernel_bank}; bootm\0"

	// kernel(tftp) + rootfs(nfs)
	"bootargs_nfs=setenv bootargs ${bootargs} root=/dev/nfs ip=${ipaddr} nfsroot=${serverip}:${nfsroot},v3,tcp video=mxcfb0\0"
	"bootcmd_net=run bootargs_base bootargs_nfs; tftpboot ${loadaddr} ${bootfile}; bootm\0"

	// kernel(sd) + rootfs(nfs)
	"bootcmd_sdnet=run bootargs_base bootargs_nfs; mmc dev 2; mmc read ${loadaddr} 0x800 0x4000; bootm\0"

#if defined(CONFIG_FSL_ENV_IN_NAND)
	"bootdelay=0\0"

	"aplstart=on\0"

	// rootfs
	"rootfs=nand\0"

	// bootcmd
	"bootcmd=run bootcmd_nand\0"

#else /* CONFIG_FSL_ENV_IN_NAND */
	"bootdelay=1\0"

	"aplstart=off\0"

	// rootfs
	"rootfs=nfs\0"

	// bootcmd
	"bootcmd=run bootcmd_net\0"
#endif
	"\0"
};

#else /* CONFIG_PDJ */

uchar default_environment[] = {
#ifdef	CONFIG_BOOTARGS
	"bootargs="	CONFIG_BOOTARGS			"\0"
#endif
#ifdef	CONFIG_BOOTCOMMAND
	"bootcmd="	CONFIG_BOOTCOMMAND		"\0"
#endif
#ifdef	CONFIG_RAMBOOTCOMMAND
	"ramboot="	CONFIG_RAMBOOTCOMMAND		"\0"
#endif
#ifdef	CONFIG_NFSBOOTCOMMAND
	"nfsboot="	CONFIG_NFSBOOTCOMMAND		"\0"
#endif
#if defined(CONFIG_BOOTDELAY) && (CONFIG_BOOTDELAY >= 0)
	"bootdelay="	MK_STR(CONFIG_BOOTDELAY)	"\0"
#endif
#if defined(CONFIG_BAUDRATE) && (CONFIG_BAUDRATE >= 0)
	"baudrate="	MK_STR(CONFIG_BAUDRATE)		"\0"
#endif
#ifdef	CONFIG_LOADS_ECHO
	"loads_echo="	MK_STR(CONFIG_LOADS_ECHO)	"\0"
#endif
#ifdef	CONFIG_ETHADDR
	"ethaddr="	MK_STR(CONFIG_ETHADDR)		"\0"
#endif
#ifdef	CONFIG_ETH1ADDR
	"eth1addr="	MK_STR(CONFIG_ETH1ADDR)		"\0"
#endif
#ifdef	CONFIG_ETH2ADDR
	"eth2addr="	MK_STR(CONFIG_ETH2ADDR)		"\0"
#endif
#ifdef	CONFIG_ETH3ADDR
	"eth3addr="	MK_STR(CONFIG_ETH3ADDR)		"\0"
#endif
#ifdef	CONFIG_ETH4ADDR
	"eth4addr="	MK_STR(CONFIG_ETH4ADDR)		"\0"
#endif
#ifdef	CONFIG_ETH5ADDR
	"eth5addr="	MK_STR(CONFIG_ETH5ADDR)		"\0"
#endif
#ifdef	CONFIG_IPADDR
	"ipaddr="	MK_STR(CONFIG_IPADDR)		"\0"
#endif
#ifdef	CONFIG_SERVERIP
	"serverip="	MK_STR(CONFIG_SERVERIP)		"\0"
#endif
#ifdef	CONFIG_SYS_AUTOLOAD
	"autoload="	CONFIG_SYS_AUTOLOAD			"\0"
#endif
#ifdef	CONFIG_PREBOOT
	"preboot="	CONFIG_PREBOOT			"\0"
#endif
#ifdef	CONFIG_ROOTPATH
	"rootpath="	MK_STR(CONFIG_ROOTPATH)		"\0"
#endif
#ifdef	CONFIG_GATEWAYIP
	"gatewayip="	MK_STR(CONFIG_GATEWAYIP)	"\0"
#endif
#ifdef	CONFIG_NETMASK
	"netmask="	MK_STR(CONFIG_NETMASK)		"\0"
#endif
#ifdef	CONFIG_HOSTNAME
	"hostname="	MK_STR(CONFIG_HOSTNAME)		"\0"
#endif
#ifdef	CONFIG_BOOTFILE
	"bootfile="	MK_STR(CONFIG_BOOTFILE)		"\0"
#endif
#ifdef	CONFIG_LOADADDR
	"loadaddr="	MK_STR(CONFIG_LOADADDR)		"\0"
#endif
#ifdef CONFIG_RD_LOADADDR
	"rd_loadaddr="  MK_STR(CONFIG_RD_LOADADDR)	"\0"
#endif
#ifdef  CONFIG_CLOCKS_IN_MHZ
	"clocks_in_mhz=1\0"
#endif
#if defined(CONFIG_PCI_BOOTDELAY) && (CONFIG_PCI_BOOTDELAY > 0)
	"pcidelay="	MK_STR(CONFIG_PCI_BOOTDELAY)	"\0"
#endif
#ifdef  CONFIG_EXTRA_ENV_SETTINGS
	CONFIG_EXTRA_ENV_SETTINGS
#endif
	"\0"
};
#endif /* CONFIG_PDJ */

#if defined(CONFIG_ENV_IS_IN_NAND)		/* Environment is in Nand Flash */ \
	|| defined(CONFIG_ENV_IS_IN_SPI_FLASH) \
	|| defined(CONFIG_ENV_IS_IN_MMC)	\
	|| defined(CONFIG_ENV_IS_FLASH)
int default_environment_size = sizeof(default_environment);
#endif

void env_crc_update (void)
{
	env_ptr->crc = crc32(0, env_ptr->data, ENV_SIZE);
}

void env_crc_destroy(void)
{
	env_ptr->crc += 1;
}

static uchar env_get_char_init (int index)
{
	uchar c;

	/* if crc was bad, use the default environment */
	if (gd->env_valid)
	{
		c = env_get_char_spec(index);
	} else {
		c = default_environment[index];
	}

	return (c);
}

#ifdef CONFIG_AMIGAONEG3SE
uchar env_get_char_memory (int index)
{
	uchar retval;
	enable_nvram();
	if (gd->env_valid) {
		retval = ( *((uchar *)(gd->env_addr + index)) );
	} else {
		retval = ( default_environment[index] );
	}
	disable_nvram();
	return retval;
}
#else
uchar env_get_char_memory (int index)
{
	if (gd->env_valid) {
		return ( *((uchar *)(gd->env_addr + index)) );
	} else {
		return ( default_environment[index] );
	}
}
#endif

uchar env_get_char (int index)
{
	uchar c;

	/* if relocated to RAM */
	if (gd->flags & GD_FLG_RELOC)
		c = env_get_char_memory(index);
	else
		c = env_get_char_init(index);

	return (c);
}

uchar *env_get_addr (int index)
{
	if (gd->env_valid) {
		return ( ((uchar *)(gd->env_addr + index)) );
	} else {
		return (&default_environment[index]);
	}
}

void set_default_env(void)
{
	if (sizeof(default_environment) > ENV_SIZE) {
		puts ("*** Error - default environment is too large\n\n");
		return;
	}

	memset(env_ptr, 0, sizeof(env_t));
	memcpy(env_ptr->data, default_environment,
	       sizeof(default_environment));
#ifdef CONFIG_SYS_REDUNDAND_ENVIRONMENT
	env_ptr->flags = 0xFF;
#endif
	env_crc_update ();
	gd->env_valid = 1;
#ifdef CONFIG_PDJ
#ifndef CONFIG_ENV_IS_NOWHERE
	saveenv();
#endif
#endif
}

#ifdef CONFIG_PDJ
int do_env (cmd_tbl_t *cmdtp, int flag, int argc, char *argv[])
{
	if(argc < 2) {
		cmd_usage(cmdtp);
		return -1;
	}
	if (strcmp(argv[1], "init") == 0) {
		set_default_env();
		return 0;
	}
	cmd_usage(cmdtp);
	return -1;

}

U_BOOT_CMD(env, CONFIG_SYS_MAXARGS, 1, do_env,
	"Pioneer DJ env command",
	"init - initialize env (set default)"
);
#endif

void env_relocate (void)
{
	DEBUGF ("%s[%d] offset = 0x%lx\n", __FUNCTION__,__LINE__,
		gd->reloc_off);

#ifdef CONFIG_AMIGAONEG3SE
	enable_nvram();
#endif

#ifdef ENV_IS_EMBEDDED
	/*
	 * The environment buffer is embedded with the text segment,
	 * just relocate the environment pointer
	 */
	env_ptr = (env_t *)((ulong)env_ptr + gd->reloc_off);
	DEBUGF ("%s[%d] embedded ENV at %p\n", __FUNCTION__,__LINE__,env_ptr);
#else
	/*
	 * We must allocate a buffer for the environment
	 */
	env_ptr = (env_t *)malloc (CONFIG_ENV_SIZE);
	DEBUGF ("%s[%d] malloced ENV at %p\n", __FUNCTION__,__LINE__,env_ptr);
#endif

	if (gd->env_valid == 0) {
#if defined(CONFIG_GTH)	|| defined(CONFIG_ENV_IS_NOWHERE)	/* Environment not changable */
		puts ("Using default environment\n\n");
#else
		puts ("*** Warning - bad CRC, using default environment\n\n");
		show_boot_progress (-60);
#endif
		set_default_env();
	}
	else {
		env_relocate_spec ();
	}
	gd->env_addr = (ulong)&(env_ptr->data);

#ifdef CONFIG_AMIGAONEG3SE
	disable_nvram();
#endif
}

#ifdef CONFIG_AUTO_COMPLETE
int env_complete(char *var, int maxv, char *cmdv[], int bufsz, char *buf)
{
	int i, nxt, len, vallen, found;
	const char *lval, *rval;

	found = 0;
	cmdv[0] = NULL;

	len = strlen(var);
	/* now iterate over the variables and select those that match */
	for (i=0; env_get_char(i) != '\0'; i=nxt+1) {

		for (nxt=i; env_get_char(nxt) != '\0'; ++nxt)
			;

		lval = (char *)env_get_addr(i);
		rval = strchr(lval, '=');
		if (rval != NULL) {
			vallen = rval - lval;
			rval++;
		} else
			vallen = strlen(lval);

		if (len > 0 && (vallen < len || memcmp(lval, var, len) != 0))
			continue;

		if (found >= maxv - 2 || bufsz < vallen + 1) {
			cmdv[found++] = "...";
			break;
		}
		cmdv[found++] = buf;
		memcpy(buf, lval, vallen); buf += vallen; bufsz -= vallen;
		*buf++ = '\0'; bufsz--;
	}

	cmdv[found] = NULL;
	return found;
}
#endif
