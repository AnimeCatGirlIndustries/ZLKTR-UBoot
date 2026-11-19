#!/bin/sh

# ltib script common functions

ltib=/home/iMX6/ltib

toolchain=/opt/freescale/usr/local/gcc-4.6.2-glibc-2.13-linaro-multilib-2011.12/fsl-linaro-toolchain
cross_compile=${toolchain}/bin/arm-fsl-linux-gnueabi-

set_toolchain() {
	export PATH=${toolchain}/bin:${PATH}
	export ARCH=arm
	export CROSS_COMPILE=arm-fsl-linux-gnueabi-
	export CC="ccache ${CROSS_COMPILE}gcc"
	export CXX="ccache ${CROSS_COMPILE}g++"
	export AR=${CROSS_COMPILE}ar
	export AS=${CROSS_COMPILE}as
	export LD=${CROSS_COMPILE}ld
}

set_ltib_path() {
	export PATH=/opt/freescale/ltib/usr/bin:${PATH}
}
