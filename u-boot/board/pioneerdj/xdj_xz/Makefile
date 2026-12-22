# SPDX-License-Identifier: GPL-2.0+
obj-y := xdj_xz.o display.o ethernet.o boot.o stage.o
ccflags-y += -I$(srctree)/drivers/video/imx
# xzboot build passes XZ_BUILD_ID (the u-boot/ git tree, "-dirty" if changed); "unknown" otherwise.
CFLAGS_boot.o += -DXZ_BUILD_ID=\"$(or $(XZ_BUILD_ID),unknown)\"
