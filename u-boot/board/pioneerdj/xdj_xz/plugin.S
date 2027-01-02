/* SPDX-License-Identifier: GPL-2.0+ */
/*
 * Copyright (C) 2012 Freescale Semiconductor, Inc.
 * XDJ-XZ vendor DDR sequence adapted to the upstream i.MX6 ROM plugin ABI.
 */
#include <config.h>
#include <asm/arch/mx6q-ddr.h>

#define XZ_DDR_CALIB_TIMEOUT 5

.section .text
/* mkimage enters the first byte of plugin.bin. Helpers precede the ROM tail. */
	b plugin_start

.macro DDR_WRITE address, value
	ldr r0, =\address
	ldr r1, =\value
	str r1, [r0]
.endm

/* The active 32-bit bus has four DQS pads, noncontiguous on i.MX6Q. The
 * vendor calibration helper used i.MX6DL offsets. Keep XZ's 34-ohm drive.
 */
.macro xz_sdqs_pull value
	DDR_WRITE MX6_IOM_DRAM_SDQS0, \value
	DDR_WRITE MX6_IOM_DRAM_SDQS1, \value
	DDR_WRITE MX6_IOM_DRAM_SDQS2, \value
	DDR_WRITE MX6_IOM_DRAM_SDQS3, \value
.endm

/* The audio links' pads off the links, before anything else this loader does. A restart with no
 * ordered stop (a panic, the watchdog) keeps the pads' functions and puts the audio mux back to
 * its defaults, which drive the mixer DSP's bit and word clocks and deck 1's data while the
 * outputs' mute is open. ALT5 is each pad's GPIO, which nothing of ours ever makes an output; the
 * next kernel puts the pads back once its routes are written. Mux registers of CSI0_DAT4 to 7 (AUD3, deck 1)
 * and KEY_COL0, ROW0, COL1, ROW1 (AUD5, deck 2).
 */
xz_audio_pads_rest:
	ldr r0, =0x020e0000
	mov r1, #5
	str r1, [r0, #0x268]
	str r1, [r0, #0x26c]
	str r1, [r0, #0x270]
	str r1, [r0, #0x274]
	str r1, [r0, #0x1f8]
	str r1, [r0, #0x1fc]
	str r1, [r0, #0x200]
	str r1, [r0, #0x204]
	bx lr

xz_ddr_init:
	push {r4, lr}
#include "ddr-init.inc"
	/* Retain the vendor's five attempts; write leveling was disabled on XZ. */
	mov r4, #0
1:
	bl mmdc_calibration
	add r4, r4, #1
	cmp r0, #0
	beq 3f
	cmp r4, #5
	blt 1b

	/* The vendor falls back to these characterized delay/gating values. */
	DDR_WRITE 0x021b083c, 0x43270338
	DDR_WRITE 0x021b0840, 0x03200314
	DDR_WRITE 0x021b0848, 0x4b434748
	DDR_WRITE 0x021b0850, 0x38444542
	DDR_WRITE 0x021b483c, 0x431a032f
	DDR_WRITE 0x021b4840, 0x03200263
	DDR_WRITE 0x021b4848, 0x4445404c
	DDR_WRITE 0x021b4850, 0x4935493a
3:
	DDR_WRITE 0x021b08b8, 0x00000800
	DDR_WRITE 0x021b48b8, 0x00000800
	pop {r4, pc}
	.ltorg

/* Active vendor calibration; adaptations are documented in docs/port.md. */
#include "ddr-calibration.inc"
	.ltorg

.macro imx6_ddr_setting
	bl xz_audio_pads_rest
	bl xz_ddr_init
.endm

/* The vendor plugin leaves the ROM's gates/QoS intact. Board and driver
 * initialization enable peripheral clocks after the ROM loads U-Boot.
 */
.macro imx6_clock_gating
.endm

.macro imx6_qos_setting
.endm

/* Must remain last: mkimage patches the second IVT and boot data at the end. */
#include <asm/arch/mx6_plugin.S>
