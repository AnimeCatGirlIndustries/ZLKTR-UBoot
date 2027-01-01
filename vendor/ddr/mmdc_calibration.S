#include <config.h>
#include <asm/arch/mx6.h>


/* macro */

.macro nop_wait_ms

	ldr r5 , =0x4CE78
50:
	nop
	sub r5 , r5 , #1
	cmp r5 , #0
	bne 50b
.endm

.macro reset_fifo

	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	ldr r1 , [r0,#0x83C]
/* Timeout Counter Reset*/
	mov r6 , #0
/* Reset FIFO . MPDGCTRL0[31] RST_RD_FIFO bit Assert*/
	orr r1 , r1 , #0x80000000
	str r1 , [r0,#0x83C]
/* poll to make sure the RST_RD_FIFO bit is clear */
1:
	/* timeout error check*/
	cmp r6 , r11
	beq 100f

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x83C]
	and r1 , r1 , #0x80000000
	cmp r1 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne 1b
	/* cmp ok -> end */
	b 200f
/* Timeout */
100:
	b soc_reset
/* End */
200:

.endm

.macro modify_dg_result

	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	/* MMDC1_MPDGCTRL0 set */

	/*MMDC1_MPDGHWST0 Read*/
	ldr r1 , [r0,#0x87C]
	/*Get HW_DG_UP0*/
	ldr r2 , =0x07FF0000
	and r1 , r1 , r2
	lsr r1 , r1 , #16
	/* HW_DG_UP0 - 0xc0*/
	sub r1 , r1 , #0xC0
	/* temporary register store(r3)*/
	mov r3 , r1

	/*MMDC1_MPDGHWST1 Read*/
	ldr r1 , [r0,#0x880]
	/*Get HW_DG_UP1*/
	ldr r2 , =0x07FF0000
	and r1 , r1 , r2
	lsr r1 , r1 , #16
	/* HW_DG_UP1 - 0xc0*/
	sub r1 , r1 , #0xC0
	/* temporary register store(r2)*/
	mov r2 , r1

	/* MMDC1_MPDGCTRL0 set*/
	and r4 , r3 , #0x7f		/*DG_DL_ABS_OFFSET0*/
	and r3 , r3 , #0x780	/*DG_HC_DEL0*/
	lsl r3 , r3 , #1
	add r3 , r3 , r4

	and r4 , r2 , #0x7f		/*DG_DL_ABS_OFFSET1*/
	and r2 , r2 , #0x780	/*DG_HC_DEL1*/
	lsl r2 , r2 , #1
	add r2 , r2 , r4
	lsl r2 , r2 , #16

	add r2 , r2 , r3

	ldr r1 , [r0,#0x83C]
	and r1 , r1 , #0xF0000000
	str r1 , [r0,#0x83C]

	ldr r1 , [r0,#0x83C]
	and r1 , r1 , #0xF0000000
	str r1 , [r0,#0x83C]

	ldr r1 , [r0,#0x83C]
	orr r1 , r2
	str r1 , [r0,#0x83C]

	/*MMDC1_MPDGHWST2 Read*/
	ldr r1 , [r0,#0x884]
	/*Get HW_DG_UP2*/
	ldr r2 , =0x07FF0000
	and r1 , r1 , r2
	lsr r1 , r1 , #16
	/* HW_DG_UP2 - 0xc0*/
	sub r1 , r1 , #0xC0
	/* temporary register store(r3)*/
	mov r3 , r1

	/*MMDC1_MPDGHWST3 Read*/
	ldr r1 , [r0,#0x888]
	/*Get HW_DG_UP3*/
	ldr r2 , =0x07FF0000
	and r1 , r1 , r2
	lsr r1 , r1 , #16
	/* HW_DG_UP3 - 0xc0*/
	sub r1 , r1 , #0xC0
	/* temporary register store(r2)*/
	mov r2 , r1

	/* MMDC1_MPDGCTRL1 set*/
	and r4 , r3 , #0x7f		/*DG_DL_ABS_OFFSET2*/
	and r3 , r3 , #0x780	/*DG_HC_DEL2*/
	lsl r3 , r3 , #1
	add r3 , r3 , r4

	and r4 , r2 , #0x7f		/*DG_DL_ABS_OFFSET3*/
	and r2 , r2 , #0x780	/*DG_HC_DEL3*/
	lsl r2 , r2 , #1
	add r2 , r2 , r4
	lsl r2 , r2 , #16

	add r2 , r2 , r3

	ldr r1 , [r0,#0x840]
	and r1 , r1 , #0xF0000000
	str r1 , [r0,#0x840]

	ldr r1 , [r0,#0x840]
	and r1 , r1 , #0xF0000000
	str r1 , [r0,#0x840]

	ldr r1 , [r0,#0x840]
	orr r1 , r2
	str r1 , [r0,#0x840]
.endm

/******************************************/
/* Reset Code */
soc_reset:
	ldr r0 , =WDOG1_BASE_ADDR
	mov r1 , #4
	strh r1 , [r0,#0] /* reset*/
/* end */
/******************************************/
/******************************************/
/* DDR calibration program */
.section .text
.global mmdc_calibration
.func mmdc_calibration
mmdc_calibration:
/* Push(Store) Register(r4-r11)*/
	stmfd sp!, {v1-v8}

/* error counter register(r8) Reset*/
	mov r8 , #0

/* timeout counter value set(r11)*/
	ldr r11 , =CONFIG_CALIB_TIMEOUT

/* set DQS pull up on */
	ldr r0 ,=IOMUXC_BASE_ADDR	/* Base Address Set*/
	ldr r1, =0x00007030			/* Set Value */
	str r1 , [r0,#0x4BC]		/* DQS0 */
	str r1 , [r0,#0x4C0]		/* DQS1 */
	str r1 , [r0,#0x4C4]		/* DQS2 */
	str r1 , [r0,#0x4C8]		/* DQS3 */

/* BackUp MDMISC register Data (R10)*/
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	ldr r10 , [r0,#0x018]		/* MMDC1_MDMISC */
/* set RALAT to max & set WALAT to max */
	ldr r2 ,=0x000301C0
	orr r1 ,r10 ,r2
	str r1 , [r0,#0x018]

/* disable auto refresh */
/* BackUp MDREF register Data (R9)*/
	ldr r9 , [r0,#0x020]		/* MMDC1_MDREF */
/* refresh disable*/
	ldr r1 , =0x0000C000
	str r1 , [r0,#0x020]

/* Timeout Counter Reset*/
	mov r6 , #0

/* issue Manual REF command & CON_REQ bit set*/
	ldr r1 , =0x00008020
	str r1 , [r0,#0x01C]

/* poll to make sure the con_ack bit(bit14) was asserted */
con_ack_loop:
	/* timeout error check*/
	cmp r6 , r11
	beq con_ack_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x01C]
	and r2 , r1 , #0x4000
	cmp r2 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	beq con_ack_loop
	/* cmp ok -> end */
	b con_ack_end
con_ack_timeout:
	b soc_reset
con_ack_end:

/* clear SDE_1 */
	ldr r1 , [r0,#0x000]
	bic r1 , r1 , #0x40000000
	str r1 , [r0,#0x000]

/*  Issue the Precharge-All command to the DDR device.CON_REQ bit remain set*/
	ldr r1 , =0x04008050
	str r1 , [r0,#0x01C]

/* Write the pre-defined value into MPPDCMPR1 */
	ldr r1 , =0x00FFFF00
	str r1 , [r0,#0x88C]

/* Timeout Counter Reset*/
	mov r6 , #0

/* Issue a write access to the external DDR device by setting the bit SW_DUMMY_WR (bit 0) */
	mov r1 , #0x001
	str r1 , [r0,#0x894]

/* poll to make sure the SW_DUMMY_WR bit(bit0) was de-asserted */
dmwrite_loop:
	/* timeout error check*/
	cmp r6 , r11
	beq dmwrite_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x894]
	and r1 , r1 , #1
	cmp r1 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne dmwrite_loop
	/* cmp ok -> end */
	b dmwrite_end
dmwrite_timeout:
	b soc_reset
dmwrite_end:

/* Set the RD_DL_ABS_OFFSET# bits to their default values (will be calibrated later in the read delay-line calibration)*/
	ldr r1 , =0x40404040
	str r1 , [r0,#0x848]

/* Force a measurment, for previous delay setup to effect */
	mov r1 , #0x800
	str r1 , [r0,#0x8B8]

// @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
// Read DQS Gating calibration
// @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@

/* Reset the read data FIFOs (two resets) */
/* read data FIFOs reset1 */
	reset_fifo
/* read data FIFOs reset2 */
	reset_fifo


/* MPDGCTRL0[DG_CMP_CYC] set */
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	ldr r1 , [r0,#0x83C]	/* MMDC1_MPDGCTRL0 */
	orr r1 , r1 , #0x40000000
	str r1 , [r0,#0x83C]	/* MMDC1_MPDGCTRL0 */

/* Timeout Counter Reset*/
	mov r6 , #0

/* Start the automatic read DQS gating calibration process.MPDGCTRL0[HW_DG_EN] set */
	orr r1 , r1 , #0x10000000
	str r1 , [r0,#0x83C]	/* MMDC1_MPDGCTRL0 */

/* Poll for completion */
dqs_gatecalib_loop:
	/* timeout error check*/
	cmp r6 , r11
	beq dqs_gatecalib_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x83C]	/* MMDC1_MPDGCTRL0 */
	and r1 , r1 , #0x10000000
	cmp r1 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne dqs_gatecalib_loop
	/* cmp ok -> end */
	b dqs_gatecalib_end
dqs_gatecalib_timeout:
	b soc_reset
dqs_gatecalib_end:

/* error check*/
	ldr r1 , [r0,#0x83C]	/* MMDC1_MPDGCTRL0 */
	and r1 , #0x1000
	cmp r1 , #0
	beq dqs_calib_end
	/* error found*/
	add r8 , r8 , #1
dqs_calib_end:

/* modify_dg_result */
	modify_dg_result

// @@@@@@@@@@@@@@@@@@@@@@@@@@@@
// Read delay calibration
// @@@@@@@@@@@@@@@@@@@@@@@@@@@@
/* Reset the read data FIFOs (two resets) */
/* read data FIFOs reset1 */
	reset_fifo
/* read data FIFOs reset2 */
	reset_fifo

/*  Issue the Precharge-All command to the DDR device.CON_REQ bit remain set*/
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	ldr r1 , =0x04008050
	str r1 , [r0,#0x01C]

/* Read delay-line calibration */
/* Timeout Counter Reset*/
	mov r6 , #0
/* Start the automatic read calibration process by asserting MPRDDLHWCTL[HW_RD_DL_EN] */
	mov r1 , #0x30
	str r1 , [r0,#0x860] /* MMDC1_MPRDDLHWCTL */

/*  poll for completion */
dqs_readcalib_loop:
	cmp r6 , r11
	beq dqs_readcalib_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x860] /* MMDC1_MPRDDLHWCTL */
	and r1 , r1 , #0x10
	cmp r1 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne dqs_readcalib_loop
	/* cmp ok -> end */
	b dqs_readcalib_end
dqs_readcalib_timeout:
	b soc_reset
dqs_readcalib_end:

/* error check*/
	ldr r1 , [r0,#0x860] /* MMDC1_MPRDDLHWCTL */
	and r1 , #0xF
	cmp r1 , #0
	beq readdl_calib_end
	/* error found*/
	add r8 , r8 , #1
readdl_calib_end:

// @@@@@@@@@@@@@@@@@@@@@@@@@@@@
// Write delay calibration
// @@@@@@@@@@@@@@@@@@@@@@@@@@@@
/* Reset the read data FIFOs (two resets) */
/* read data FIFOs reset1 */
	reset_fifo
/* read data FIFOs reset2 */
	reset_fifo

/*  Issue the Precharge-All command to the DDR device.CON_REQ bit remain set*/
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	ldr r1 , =0x04008050
	str r1 , [r0,#0x01C]

/* Set the WR_DL_ABS_OFFSET# bits to their default values */
	ldr r1 , =0x40404040
	str r1 , [r0,#0x850] /*MMDC1_MPWRDLCTL*/

/* Force a measurment, for previous delay setup to effect */
	mov r1 , #0x800
	str r1 , [r0,#0x8B8] /*MMDC1_MPMUR0*/

/* Write delay-line calibration */
/* Timeout Counter Reset*/
	mov r6 , #0
/* Start the automatic write calibration process by asserting MPWRDLHWCTL0[HW_WR_DL_EN] */
	mov r1 , #0x30
	str r1 , [r0,#0x864] /* MMDC1_MPWRDLHWCTL */

/*  poll for completion */
dqs_writecalib_loop:
	/* timeout error check*/
	cmp r6 , r11
	beq dqs_writecalib_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x864] /* MMDC1_MPWRDLHWCTL */
	and r1 , r1 , #0x10
	cmp r1 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne dqs_writecalib_loop
	/* cmp ok -> end */
	b dqs_writecalib_end
dqs_writecalib_timeout:
	b soc_reset
dqs_writecalib_end:

/* error check*/
	ldr r1 , [r0,#0x864] /* MMDC1_MPWRDLHWCTL */
	and r1 , #0xF
	cmp r1 , #0
	beq writedl_calib_end
	/* error found*/
	add r8 , r8 , #1
writedl_calib_end:

// @@@@@@@@@@@@@@@@@@@@@@@@@@@@
// Post Process
// @@@@@@@@@@@@@@@@@@@@@@@@@@@@
/* Reset the read data FIFOs (two resets) */
/* read data FIFOs reset1 */
	reset_fifo
/* read data FIFOs reset2 */
	reset_fifo

/* restore MDMISC value(RALAT,WALAT) (R10)*/
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	str r10 , [r0,#0x018]

/* set DQS pull up off */
	ldr r0 ,=IOMUXC_BASE_ADDR
	ldr r1, =0x00000030
	str r1 , [r0,#0x4BC]		/* DQS0 */
	str r1 , [r0,#0x4C0]		/* DQS1 */
	str r1 , [r0,#0x4C4]		/* DQS2 */
	str r1 , [r0,#0x4C8]		/* DQS3 */

/* re-enable SDE (chip selects) if they were set initially */
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	ldr r1 , [r0,#0x000]
	orr r1 , #0x80000000
	str r1 , [r0,#0x000]

/* Enable auto refresh (R9)*/
	ldr r0 ,=MMDC_P0_BASE_ADDR	/* Base Address Set*/
	str r9 , [r0,#0x020]

/* Timeout Counter Reset*/
	mov r6 , #0

/* clear the MDSCR (including the con_req bit) */
	mov r1 , #0
	str r1 , [r0,#0x01C]

/* poll to make sure the con_ack bit is clear */
con_ack_loop2:
	/* timeout error check*/
	cmp r6 , r11
	beq con_ack_timeout2

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x01C]
	and r2 , r1 , #0x4000
	cmp r2 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne con_ack_loop2
	/* cmp ok -> end */
	b con_ack_end2
con_ack_timeout2:
	b soc_reset
con_ack_end2:

/* copy error check data */
	mov r0 , r8

/* Pop(load) Registers */
	ldmfd sp!, {v1-v8}

/* Retrun */
	mov pc, lr

.endfunc

/******************************************/
/******************************************/
/* WriteLeveling  program */
.section .text
.global mmdc_writeleveling
.func mmdc_writeleveling
mmdc_writeleveling:

/* Push(Store) Register(r4-r11)*/
	stmfd sp!, {v1-v8}

/* error counter register(r8) Reset*/
	mov r8 , #0
/* timeout counter value set(r11)*/
	ldr r11 , =CONFIG_CALIB_TIMEOUT

/* Set the write-leveling delay-line offset to "0" */
	ldr r0 , =MMDC_P0_BASE_ADDR
	mov r1 , #0
	str r1 , [r0,#0x80C]
	str r1 , [r0,#0x810]

/* disable auto refresh */
/* BackUp MDREF register Data (R9)*/
	ldr r9 , [r0,#0x020]		/* MMDC1_MDREF */
/* refresh disable*/
	ldr r1 , =0x0000C000
	str r1 , [r0,#0x020]

/* ZQ calibration disabled */
/* Backup MPZQHWCTRL register Data(R10) */
	ldr r10 , [r0,#0x800]
	bic r1 , r10 , #3
	str r1 , [r0,#0x800]

/* BackUp MDMISC register Data (R7)*/
	ldr r7 , [r0,#0x018]		/* MMDC1_MDMISC */
/* set RALAT to max & set WALAT to max */
	ldr r2 ,=0x000301C0
	orr r1 , r7 ,r2
	str r1 , [r0,#0x018]

/* Timeout Counter Reset*/
	mov r6 , #0

/* Configure the external DDR device to enter write leveling mode */
/* Setting to CON_ACK*/
/* Setting to MR1 */
/* Setting to WL_EN */
	ldr r1 , =0x00808231
	str r1 , [r0,#0x01C]

/* poll to make sure the con_ack bit(bit14) was asserted */
wl_con_ack_loop:
	/* timeout error check*/
	cmp r6 , r11
	beq wl_con_ack_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x01C]
	and r2 , r1 , #0x4000
	cmp r2 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	beq wl_con_ack_loop
	/* cmp ok -> end */
	b wl_con_ack_end
wl_con_ack_timeout:
	b soc_reset
wl_con_ack_end:

/* Timeout Counter Reset*/
	mov r6 , #0

/* Start WriteLeveling */
	mov r1 , #1
	str r1 , [r0,#0x808]

/* Poll for completion */
hw_wl_en_loop:
	/* timeout error check*/
	cmp r6 , r11
	beq hw_wl_en_timeout

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x808]
	and r2 , r1 , #1
	cmp r2 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne hw_wl_en_loop
	/* cmp ok -> end */
	b hw_wl_en_end
hw_wl_en_timeout:
	b soc_reset
hw_wl_en_end:

/* error check*/
	ldr r1 , [r0,#0x808]
	and r1 , #0xF00
	cmp r1 , #0
	beq writelev_end
/* error found*/
	add r8 , r8 , #1
writelev_end:

/* Configure the external DDR device to exit write leveling mode */
/* Setting to MR1*/
	ldr r1 , =0x00048031
	str r1 , [r0,#0x01c]

/* Enable auto refresh (R9) */
	str r9 , [r0,#0x020]
/* Enable ZQ calibration (R10) */
	str r10 , [r0,#0x800]

/* restore MDMISC value(RALAT,WALAT) (R7)*/
/* WALAT=1 set */
	bic r7 , r7 , #0x30000
	orr r7 , r7 , #0x10000
	str r7 , [r0,#0x018]

/* Timeout Counter Reset*/
	mov r6 , #0

/* clear the MDSCR (including the con_req bit) */
	mov r1 , #0
	str r1 , [r0,#0x01C]

/* poll to make sure the con_ack bit is clear */
wl_con_ack_loop2:

	/* timeout error check*/
	cmp r6 , r11
	beq wl_con_ack_timeout2

	/* 1ms wait */
	nop_wait_ms

	/* register check */
	ldr r1 , [r0,#0x01C]
	and r2 , r1 , #0x4000
	cmp r2 , #0

	/* timeout counter increment */
	add r6 , r6 , #1

	/* cmp error -> loop */
	bne wl_con_ack_loop2
	/* cmp ok -> end */
	b wl_con_ack_end2
wl_con_ack_timeout2:
	b soc_reset
wl_con_ack_end2:

/* copy error check data */
	mov r0 , r8

/* Pop(load) Registers */
	ldmfd sp!, {v1-v8}

/* Retrun */
	mov    pc, lr

.endfunc
