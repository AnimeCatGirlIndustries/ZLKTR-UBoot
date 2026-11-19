0.Prepare
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Prepare Host PC Ubuntu release 14.04 LTS(Trusty Tahr)
Copy the following files to a working directory.
	pioneerdj_xdj_xz.tar.bz2.00			(PioneerDJ XDJ-XZ i.MX Source Code)
	pioneerdj_xdj_xz.tar.bz2.01
	L3.0.35_4.1.0_130816_source.tar.gz.00		(Freescale i.MX BSP ver4.1.0)
	L3.0.35_4.1.0_130816_source.tar.gz.01
	L3.0.35_4.1.0_130816_source.tar.gz.02
	L3.0.35_4.1.0_130816_source.tar.gz.03
	L3.0.35_4.1.0_130816_source.tar.gz.04
	L3.0.35_4.1.0_130816_source.tar.gz.05
	L3.0.35_4.1.0_docs.tar.gz			(Freescale i.MX BSP Document)
	L3.0.101_4.1.1_141016_source.tar.gz.00		(Freescale i.MX BSP ver4.1.1(for update patch))
	L3.0.101_4.1.1_141016_source.tar.gz.01
	IMX_MMCODEC_3.0.101_4.1.1_Bundle.tar.gz		(Freescale i.MX MultiMedia CODEC(for update patch))
	ltib_patch.tar.gz				(update patch)

1.BSP Setup(step1)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
cat L3.0.35_4.1.0_130816_source.tar.gz.00 L3.0.35_4.1.0_130816_source.tar.gz.01 L3.0.35_4.1.0_130816_source.tar.gz.02 L3.0.35_4.1.0_130816_source.tar.gz.03 L3.0.35_4.1.0_130816_source.tar.gz.04 L3.0.35_4.1.0_130816_source.tar.gz.05 > L3.0.35_4.1.0_130816_source.tar.gz

cat L3.0.101_4.1.1_141016_source.tar.gz.00 L3.0.101_4.1.1_141016_source.tar.gz.01 > L3.0.101_4.1.1_141016_source.tar.gz

cat pioneerdj_xdj_xz.tar.bz2.00 pioneerdj_xdj_xz.tar.bz2.01 > pioneerdj_xdj_xz.tar.bz2

tar jxf pioneerdj_xdj_xz.tar.bz2
cd pioneerdj_xdj_xz
export XDJ_XZ=`pwd`
./bsp_setup1

2.Ubuntu PC setup.
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Please setup by referring to the following document. 
	/home/iMX6/L3.0.35_4.1.0_130816_docs/doc/mx6/Setting_Up_LTIB_host.pdf

3.BSP Setup(step2)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
cd /home/iMX6/L3.0.35_4.1.0_130816_source
./install
	--------------------------------------------------------------------
	Where do you want to install LTIB ? (/home/iMX6/L3.0.35_4.1.0_130816_source)
	> /home/iMX6
	--------------------------------------------------------------------

cd $XDJ_XZ
./bsp_setup2

cd /home/iMX6/ltib
./ltib -m config
NOTE:
At first, it will take over ten minutes...

	--------------------------------------------------------------------
	Platform choice (Freescale iMX reference boards) --->
		<Exit>
	Do you wish to save your new configuration ?
		<Yes>
	--------------------------------------------------------------------
	Selection (imx25_3stack) --->
		imx6q

	Selection (use packages in preconfig (Min profile))   --->
		use packages in preconfig (Min profile)
		<Exit>

	Do you wish to save your new configuration ?
		<Yes>
	--------------------------------------------------------------------
	--- Toolchain selection
		Toolchain (ARM, gcc-4.6.2, multilib, neon optimized, gnueabi/eglibc2.13)  --->
		(-O2 -march=armv7-a -mfpu=vfpv3 -mfloat-abi=softfp)   --->
		(-O2 -march=armv7-a -mfpu=neon -mfloat-abi=softfp)
		<Ok>

	--- Choose your board for u-boot
		mx6q_sabresd
		<Exit>

	--- Choose your Kernel
		Linux 3.0.101-imx
		<Exit>

	--- Package selection
		Package list --->
			[ ] imx-test
			[*] imx-lib
			[ ] imx-vpu-lib
			[*] kobs-ng
			[*] gpu-viv-bin-mx6q
			--- alsa-lib
			[*] alsa-utils
			[*] bash
			[*] busybox
			      udev
			[*] 	Modify udev rules for non-raid system
			[*] 	include i.MX rules
			[*] DirectFB
			[*] i2c-tools
			[ ] iproute(2)
			[*] libiconv
			[*] module depencies
			[*] mtd-utils
			--- ncurses
			[*]		Install only a subset of terminal types
			[*] procps
			[*] Skelton base files
			[*] strace
			<Exit>

	--- Target System Configuration
		Options --->
			[*] start udevd
			[*] start syslogd/klogd
			[ ] start inetd
			<Exit>

	--- Target Image Generation
		Options --->
			[*] Keep temporary staging directory
			[*] remove the /usr/src/ directory
			[*] remove the /usr/include directory
			<Exit>

		<Exit>

	Do you wish to save your new configuration ?
		<Yes>
	--------------------------------------------------------------------
./ltib
NOTE:
It will take over an hour...

./ltib -m prep -p busybox
./ltib -m prep -p u-boot

4.BSP Setup(step3)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
cd $XDJ_XZ
./bsp_setup3

5.Compile u-boot
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
./make_boot clean
./make_boot make NAND 3RD

6.Compile linux-kernel
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
./make_linux clean
./make_linux make
./make_linux modules

7.make rootfs
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
./make_rootfs

8.Compile busybox
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
./make_busybox clean
./make_busybox make

9.Compile other tools
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
./make_tools

10.GCC SourceCode
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Please check the following URL and Download 'GCC 4.6.2'
GCC, the GNU Compiler Collection- GNU Project - Free Software Foundation (FSF)
https://gcc.gnu.org/
