/*
 * cmd_ddr3.c
 *
 * Copyright (C) 2014 Pioneer Corp. All rights reserved.
 */
#include <common.h>
#include <asm/arch/mx6.h>
#include <asm/io.h>
#include <command.h>
#include <watchdog.h>

static int ddr3_test_readwrite(u32 start, u32 end, u32 pattern, u32 times, u32 size, u32 read_flag)
{
	u32 i, k;
	u8* ptr8;
	u16* ptr16;
	u32* ptr32;
	u32 count = (end - start + 1) / size;
	
	for(k = 0; k < times; k++) {
		
		WATCHDOG_RESET();
		printf("\rtest %d/%d", k+1, times);
		
		if( !((read_flag == 1) && (k > 0)) ) {
			// write
			// printf("\bw");
			switch(size) {
				case 1:
					ptr8 = (u8*)start;
					for(i = 0; i < count; i++) {
						*ptr8++ = (u8)pattern;
					}
					break;
				case 2:
					ptr16 = (u16*)start;
					for(i = 0; i < count; i++) {
						*ptr16++ = (u16)pattern;
					}
					break;
				case 4:
					ptr32 = (u32*)start;
					for(i = 0; i < count; i++) {
						*ptr32++ = (u32)pattern;
					}
					break;
			}
		}
		
		// read
		// printf("\br");
		switch(size) {
			case 1:
				ptr8 = (u8*)start;
				for(i = 0; i < count; i++) {
					if(*ptr8 != (u8)pattern) {
						printf("\nerror. address(%x) value(%x)\n", (u32)ptr8, *ptr8);
					}
					ptr8++;
				}
				break;
			case 2:
				ptr16 = (u16*)start;
				for(i = 0; i < count; i++) {
					if(*ptr16 != (u16)pattern) {
						printf("\nerror. address(%x) value(%x)\n", (u32)ptr16, *ptr16);
					}
					ptr16++;
				}
				break;
			case 4:
				ptr32 = (u32*)start;
				for(i = 0; i < count; i++) {
					if(*ptr32 != (u32)pattern) {
						printf("\nerror. address(%x) value(%x)\n", (u32)ptr32, *ptr32);
					}
					ptr32++;
				}
				break;
		}
	}
	printf("\ndone.\n");
	return 0;
}
int do_ddr3_test(cmd_tbl_t * cmdtp, int flag, int argc, char *argv[])
{
	char* cmd = argv[1];
	u32 start, end, pattern, times, size;
	
	if(flag & CMD_FLAG_REPEAT) {
		cmd_usage(cmdtp);
		return 1;;
	}
	if(argc < 6) {
		cmd_usage(cmdtp);
		return 1;
	}
	
	if((size = cmd_get_data_size(argv[0], 4)) < 0) {
		cmd_usage(cmdtp);
		return 1;
	}
	
	if(strcmp(cmd, "read") == 0) {
		start	= simple_strtoul(argv[2], NULL, 16);
		end		= simple_strtoul(argv[3], NULL, 16);
		pattern	= simple_strtoul(argv[4], NULL, 16);
		times	= simple_strtoul(argv[5], NULL, 16);
		return ddr3_test_readwrite(start, end, pattern, times, size, 1);
	}
	else if(strcmp(cmd, "write") == 0) {
		start	= simple_strtoul(argv[2], NULL, 16);
		end		= simple_strtoul(argv[3], NULL, 16);
		pattern	= simple_strtoul(argv[4], NULL, 16);
		times	= simple_strtoul(argv[5], NULL, 16);
		return ddr3_test_readwrite(start, end, pattern, times, size, 0);
	}
	cmd_usage(cmdtp);
	return 1;
}

U_BOOT_CMD(
	ddr3test,	6,	1,	do_ddr3_test,
	"simple DDR3 read/write test",
	"[.b .w .l] [read/write] start end pattern times"
);

#define MMDC_P0_IPS_BASE_ADDR 	0x021B0000
#define MMDC_P1_IPS_BASE_ADDR 	0x021B4000
#define MDCTL_OFFSET			0x000
#define MDPDC_OFFSET			0x004
#define MDMISC_OFFSET			0x018
#define MDSCR_OFFSET			0x01C
#define MDREF_OFFSET			0x020
#define MAPSR_OFFSET			0x404
#define MPZQHWCTRL_OFFSET		0x800
#define MPWLGCR_OFFSET			0x808
#define MPWLDECTRL0_OFFSET		0x80C
#define MPWLDECTRL1_OFFSET		0x810
#define MPDGCTRL0_OFFSET		0x83C
#define MPRDDLCTL_OFFSET		0x848
#define MPDGCTRL1_OFFSET		0x840
#define MPWRDLCTL_OFFSET		0x850
#define MPRDDLHWCTL_OFFSET		0x860
#define MPDGHWST0_OFFSET		0x87C
#define MPWRDLHWCTL_OFFSET		0x864
#define MPDGHWST1_OFFSET		0x880
#define MPDGHWST2_OFFSET		0x884
#define MPDGHWST3_OFFSET		0x888
#define MPPDCMPR1_OFFSET		0x88C
#define MPSWDAR_OFFSET			0x894
#define MPMUR_OFFSET			0x8B8

#define IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS0 IOMUXC_BASE_ADDR + 0x4bc
#define IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS1 IOMUXC_BASE_ADDR + 0x4c0
#define IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS2 IOMUXC_BASE_ADDR + 0x4c4
#define IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS3 IOMUXC_BASE_ADDR + 0x4c8

static unsigned int reg32_read(volatile unsigned int addr)
{
	return readl(addr);
}

static void reg32_write(volatile unsigned int addr, unsigned int reg)
{
	writel(reg, addr);
}

static int write_level_calib(int ddr_mr1)
{
	int temp1, temp2, temp3;
	int errorcount = 0;

	// disable DDR logic power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET)) & 0xffff00ff);
	
	// disable Adopt power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET)) | 0x1);
	
	printf("Start write leveling calibration \n");
	
	// disable auto refresh and ZQ calibration
	// before proceeding with Write Leveling calibration
	temp1 = reg32_read(MMDC_P0_IPS_BASE_ADDR + MDREF_OFFSET);
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDREF_OFFSET), 0x0000C000);
	temp2 = reg32_read(MMDC_P0_IPS_BASE_ADDR + MPZQHWCTRL_OFFSET);
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPZQHWCTRL_OFFSET), temp2 & ~(0x3));
	
	// Configure the external DDR device to enter write leveling mode
	// through Load Mode Register command
	// Register setting:
	// Bits[31:16] MR1 value (0x0080 write leveling enable)
	// Bit[9] set WL_EN to enable MMDC DQS output
	// Bits[6:4] set CMD bits for Load Mode Register programming
	// Bits[2:0] set CMD_BA to 0x1 for DDR MR1 programming
	reg32_write(MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET,0x00808231);
	
	// Activate automatic calibration by setting MPWLGCR[HW_WL_EN]
	reg32_write(MMDC_P0_IPS_BASE_ADDR + MPWLGCR_OFFSET,0x00000001);
	
	// Upon completion of this process the MMDC de-asserts the MPWLGCR[HW_WL_EN]
	while (reg32_read(MMDC_P0_IPS_BASE_ADDR + MPWLGCR_OFFSET) & 0x00000001) ;
	
	// check for any errors: check both PHYs for x64 configuration, if x32, check only PHY0
	if ((reg32_read(MMDC_P0_IPS_BASE_ADDR + MPWLGCR_OFFSET) & 0x00000F00) /*||
		(reg32_read(MMDC_P1_IPS_BASE_ADDR + MPWLGCR_OFFSET) & 0x00000F00)*/)
	{
		errorcount++;
	}
	
	printf("Write leveling calibration completed\n");
	
	// User should issue MRS command to exit write leveling mode
	// through Load Mode Register command
	// Register setting:
	// Bits[31:16] MR1 value "ddr_mr1" value from initialization
	// Bit[9] clear WL_EN to disable MMDC DQS output
	// Bits[6:4] set CMD bits for Load Mode Register programming
	// Bits[2:0] set CMD_BA to 0x1 for DDR MR1 programming
	reg32_write( MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET,((ddr_mr1 << 16)+0x8031));
	
	// re-enable to auto refresh and zq cal
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDREF_OFFSET), temp1);
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPZQHWCTRL_OFFSET), temp2);
//	reg32_write((MMDC_P1_IPS_BASE_ADDR + MPZQHWCTRL_OFFSET), temp3);
	printf("MMDC_MPWLDECTRL0 after write level cal: 0x%08X\n",
			reg32_read(MMDC_P0_IPS_BASE_ADDR + MPWLDECTRL0_OFFSET));
	printf("MMDC_MPWLDECTRL1 after write level cal: 0x%08X\n",
			reg32_read(MMDC_P0_IPS_BASE_ADDR + MPWLDECTRL1_OFFSET));
//	printf("MMDC_MPWLDECTRL0 after write level cal: 0x%08X\n",
//			reg32_read(MMDC_P1_IPS_BASE_ADDR + MPWLDECTRL0_OFFSET));
//	printf("MMDC_MPWLDECTRL1 after write level cal: 0x%08X\n",
//			reg32_read(MMDC_P1_IPS_BASE_ADDR + MPWLDECTRL1_OFFSET));
	
	// enable DDR logic power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET)) | 0x00005500);
	
	// enable Adopt power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET)) & 0xfffffff7);
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET),0); //clear CON_REQ
	
	return errorcount;
}

int modify_dg_result(int reg_st0, int reg_st1, int reg_ctrl)
{
	// DQS gating absolute offset should be modified from reflecting (HW_DG_LOWx +HW_DG_UPx)/2
	// to reflecting (HW_DG_UPx - 0x80)
	int dg_tmp_val0,dg_tmp_val1, dg_tmp_val2;
	int dg_dl_abs_offset0, dg_dl_abs_offset1;
	int dg_hc_del0, dg_hc_del1;
	
	dg_tmp_val0 = ((reg32_read(reg_st0) & 0x07ff0000) >>16) - 0xc0;
	dg_tmp_val1 = ((reg32_read(reg_st1) & 0x07ff0000) >>16) - 0xc0;
	dg_dl_abs_offset0 = dg_tmp_val0 & 0x7f;
	dg_hc_del0 = (dg_tmp_val0 & 0x780) << 1;
	dg_dl_abs_offset1 = dg_tmp_val1 & 0x7f;
	dg_hc_del1 = (dg_tmp_val1 & 0x780) << 1;
	dg_tmp_val2 = dg_dl_abs_offset0 + dg_hc_del0 + ((dg_dl_abs_offset1 +
	dg_hc_del1) << 16);
	reg32_write((reg_ctrl),
				reg32_read((reg_ctrl)) & 0xf0000000);
	reg32_write((reg_ctrl),
				reg32_read((reg_ctrl)) & 0xf0000000);
	reg32_write((reg_ctrl),
				reg32_read((reg_ctrl)) | dg_tmp_val2);
	
	return 1;
}

int calibration(void)
{
	int temp1;
	int g_error_read_dqs_gating;
	int g_error_read_cal;
	int g_error_write_cal;
	int data_bus_size;
	int temp_ref;
	int cs0_enable = 0;
	int cs1_enable = 0;
	int cs0_enable_initial = 0;
	int cs1_enable_initial = 0;
	// int PDDWord = 0x55aaaa55; // original values, these work, but can get slightly better below
	int PDDWord = 0x00FFFF00; // best so far, place into MPPDCMPR1
	int errorcount = 0;
	
#if 0
	// check to see which chip selects are enabled
	cs0_enable_initial = (reg32_read(MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET) & 0x80000000) >> 31;
	cs1_enable_initial = (reg32_read(MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET) & 0x40000000) >> 30;
#endif

	// disable DDR logic power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET)) & 0xffff00ff);
	
	// disable Adopt power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET)) | 0x1);
	
	// set the device ODT during read:
	// reg32_write((MMDC_P0_IPS_BASE_ADDR + MPODTCTRL_OFFSET),
	// reg32_read((MMDC_P0_IPS_BASE_ADDR + MPODTCTRL_OFFSET)) | 0x8);
	//set DQS pull ups
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS0,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS0) | 0x7000);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS1,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS1) | 0x7000);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS2,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS2) | 0x7000);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS3,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS3) | 0x7000);
#if 0
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS4,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS4) | 0x7000);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS5,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS5) | 0x7000);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS6,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS6) | 0x7000);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS7,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS7) | 0x7000);
#endif
	temp1 = reg32_read(MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET);
#if 0
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET), 6); //set RALAT to max
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET), 7);
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET), 8);
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET), 16); //set WALAT to max
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET), 17);
#else
	//set RALAT & WALAT to max
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET), temp1 | 0x000301C0);
#endif
	
	// disable auto refresh
	// before proceeding with calibration
	temp_ref = reg32_read(MMDC_P0_IPS_BASE_ADDR + MDREF_OFFSET);
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDREF_OFFSET), 0x0000C000);
	
	// per the ref manual, issue one refresh cycle MDSCR[CMD]= 0x2, this also sets the CON_REQ bit.
	if (cs0_enable_initial == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x00008020);
	if (cs1_enable_initial == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x00008028);
		
	// poll to make sure the con_ack bit was asserted
	while (!(reg32_read((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET)) & 0x00004000)) ;
	
	// check MDMISC register CALIB_PER_CS to see which CS calibration is targeted to (under normal
	// cases, it should be cleared as this is the default value, indicating calibration is directed to CS0).
	// Disable the other chip select not being target for calibration to avoid any potential issues
	// This will get re-enabled at end of calibration
	if ((reg32_read(MMDC_P0_IPS_BASE_ADDR + MDMISC_OFFSET) & 0x00100000) == 0) {
#if 0
		reg32clrbit((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET), 30); // clear SDE_1
#else
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET),
					reg32_read((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET)) & 0xbfffffff);
#endif
	} else {
#if 0
		reg32clrbit((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET), 31); // clear SDE_0
#else
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET),
					reg32_read((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET)) & 0x7fffffff);
#endif
	}
#if 0
	// check to see which chip selects are now enabled for the remainder of the calibration
	cs0_enable = (reg32_read(MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET) & 0x80000000) >> 31;
	cs1_enable = (reg32_read(MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET) & 0x40000000) >> 30;
#else
	cs0_enable = 1;
#endif

	// check to see what is the data bus size:
	data_bus_size= (reg32_read(MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET) & 0x30000) >> 16;
	
	// Issue the Precharge-All command to the DDR device for both chip selects
	// Note, CON_REQ bit should also remain set
	// If only using one chip select, then precharge only the desired chip select
	if (cs0_enable == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x04008050); // CS0
	if (cs1_enable == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x04008058); // CS1
		
	// Write the pre-defined value into MPPDCMPR1
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPPDCMPR1_OFFSET), PDDWord);
	
	// Issue a write access to the external DDR device by setting the bit SW_DUMMY_WR (bit 0)
	// in the MPSWDAR0 and then poll this bit until it clears to indicate completion of the
	// write access.
#if 0
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MPSWDAR_OFFSET), 0);
#else
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPSWDAR_OFFSET), 
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPSWDAR_OFFSET)) | 0x00000001);
#endif
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPSWDAR_OFFSET)) & 0x00000001);
	
	// Set the RD_DL_ABS_OFFSET# bits to their default values (will be calibrated later in
	// the read delay-line calibration)
	// Both PHYs for x64 configuration, if x32, do only PHY0
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPRDDLCTL_OFFSET), 0x40404040);
#if 0
	if (data_bus_size == 0x2) {
		reg32_write((MMDC_P1_IPS_BASE_ADDR + MPRDDLCTL_OFFSET), 0x40404040);
	}
#endif

	//Force a measurment, for previous delay setup to take effect:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPMUR_OFFSET), 0x800);
#if 0
	if (data_bus_size == 0x2) {
		reg32_write((MMDC_P1_IPS_BASE_ADDR + MPMUR_OFFSET), 0x800);
	}
#endif
	//@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
	// Read DQS Gating calibration
	//@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
	printf("Starting DQS gating calibration...\n");
	// Reset the read data FIFOs (two resets); only need to issue reset to PHY0 since in x64
	// mode, the reset will also go to PHY1
	// read data FIFOs reset1
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
	reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
	
	// read data FIFOs reset2
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
	
	// Start the automatic read DQS gating calibration process by asserting MPDGCTRL0[HW_DG_EN]
	// and MPDGCTRL0[DG_CMP_CYC] and then poll MPDGCTRL0[HW_DG_EN]] until this bit clears to
	// indicate completion.
	// Also, ensure that MPDGCTRL0[HW_DG_ERR] is clear to indicate no errors were seen during
	// calibration.
#if 0
	// Set bit 30: chooses option to wait 32 cycles instead of 16 before comparing read data
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET), 30);
	// Set bit 28 to start automatic read DQS gating calibration
	reg32setbit((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET), 28);
#else
	// Set bit 30: chooses option to wait 32 cycles instead of 16 before comparing read data
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET), 
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x40000000);
	// Set bit 28 to start automatic read DQS gating calibration
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET), 
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x10000000);
#endif
	
	// Poll for completion
	// MPDGCTRL0[HW_DG_EN] should be 0
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x10000000);
	
	// Check to see if any errors were encountered during calibration
	// (check MPDGCTRL0[HW_DG_ERR])
	// check both PHYs for x64 configuration, if x32, check only PHY0
	if (data_bus_size == 0x2) {
		if ((reg32_read(MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET) & 0x00001000) /*||
			(reg32_read(MMDC_P1_IPS_BASE_ADDR + MPDGCTRL0_OFFSET) & 0x00001000)*/) {
			errorcount++; // increment the errorcount variable
			g_error_read_dqs_gating = 1; // set the g_error_read_dqs_gating
		}
	} else {
		if (reg32_read(MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET) & 0x00001000) {
			errorcount++; // increment the errorcount variable
			g_error_read_dqs_gating = 1; // set the g_error_read_dqs_gating
		}
	}
	
	// DQS gating absolute offset should be modified from reflecting (HW_DG_LOWx + HW_DG_UPx)/2
	// to reflecting (HW_DG_UPx - 0x80)
	modify_dg_result(MMDC_P0_IPS_BASE_ADDR + MPDGHWST0_OFFSET,
					MMDC_P0_IPS_BASE_ADDR + MPDGHWST1_OFFSET,
					MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET);
	modify_dg_result(MMDC_P0_IPS_BASE_ADDR + MPDGHWST2_OFFSET,
					MMDC_P0_IPS_BASE_ADDR + MPDGHWST3_OFFSET,
					MMDC_P0_IPS_BASE_ADDR + MPDGCTRL1_OFFSET);
#if 0
	if (data_bus_size == 0x2) {
		modify_dg_result((MMDC_P1_IPS_BASE_ADDR + MPDGHWST0_OFFSET),
						(MMDC_P1_IPS_BASE_ADDR + MPDGHWST1_OFFSET),
						(MMDC_P1_IPS_BASE_ADDR + MPDGCTRL0_OFFSET));
		modify_dg_result((MMDC_P1_IPS_BASE_ADDR + MPDGHWST2_OFFSET),
						(MMDC_P1_IPS_BASE_ADDR + MPDGHWST3_OFFSET),
						(MMDC_P1_IPS_BASE_ADDR + MPDGCTRL1_OFFSET));
	}
#endif
	printf("DQS gating calibration completed.\n");
	
	//@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
	// Read delay Calibration
	//@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
	printf("Starting read calibration...\n");
	
	// Reset the read data FIFOs (two resets); only need to issue reset to PHY0 since in x64
	// mode, the reset will also go to PHY1
	// read data FIFOs reset1
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
	reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
	
	// read data FIFOs reset2
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
	
	// Issue the Precharge-All command to the DDR device for both chip selects
	// If only using one chip select, then precharge only the desired chip select
	
	if (cs0_enable == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x04008050); // CS0
	if (cs1_enable == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x04008058); // CS1
		
	// Read delay-line calibration
	// Start the automatic read calibration process by asserting MPRDDLHWCTL[HW_RD_DL_EN]
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPRDDLHWCTL_OFFSET), 0x00000030);
	
	// poll for completion
	// MMDC indicates that the write data calibration had finished by setting
	// MPRDDLHWCTL[HW_RD_DL_EN] = 0
	// Also, ensure that no error bits were set
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPRDDLHWCTL_OFFSET)) & 0x00000010) ;
	
	// check both PHYs for x64 configuration, if x32, check only PHY0
	if (data_bus_size == 0x2) {
		if ((reg32_read(MMDC_P0_IPS_BASE_ADDR + MPRDDLHWCTL_OFFSET) & 0x0000000f) /*||
			(reg32_read(MMDC_P1_IPS_BASE_ADDR + MPRDDLHWCTL_OFFSET) & 0x0000000f)*/) {
			errorcount++; // increment the errorcount variable
			g_error_read_cal = 1; // set the g_error_read_cal
		}
	} else {
		if (reg32_read(MMDC_P0_IPS_BASE_ADDR + MPRDDLHWCTL_OFFSET) & 0x0000000f) {
			errorcount++; // increment the errorcount variable
			g_error_read_cal = 1; // set the g_error_read_cal
		}
	}
	
	printf("Read calibration completed\n");
	//@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
	// Write delay Calibration
	//@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
	printf("Starting write calibration...\n");
	
	// Reset the read data FIFOs (two resets); only need to issue reset to PHY0 since in x64
	// mode, the reset will also go to PHY1
	// read data FIFOs reset1
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
	
	// read data FIFOs reset2
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
	
	// Issue the Precharge-All command to the DDR device for both chip selects
	// If only using one chip select, then precharge only the desired chip select
	if (cs0_enable == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x04008050); // CS0
	if (cs1_enable == 1)
		reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x04008058); // CS1
		
	// Set the WR_DL_ABS_OFFSET# bits to their default values
	// Both PHYs for x64 configuration, if x32, do only PHY0
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPWRDLCTL_OFFSET), 0x40404040);
#if 0
	if (data_bus_size == 0x2) {
		reg32_write((MMDC_P1_IPS_BASE_ADDR + MPWRDLCTL_OFFSET), 0x40404040);
	}
#endif
	
	//Force a measurment, for previous delay setup to effect:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPMUR_OFFSET), 0x800);
#if 0
	if (data_bus_size == 0x2) {
		reg32_write((MMDC_P1_IPS_BASE_ADDR + MPMUR_OFFSET), 0x800);
	}
#endif
	
	// Start the automatic write calibration process by asserting MPWRDLHWCTL0[HW_WR_DL_EN]
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPWRDLHWCTL_OFFSET), 0x00000030);
	
	// poll for completion
	// MMDC indicates that the write data calibration had finished by setting
	// MPWRDLHWCTL[HW_WR_DL_EN] = 0
	// Also, ensure that no error bits were set
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPWRDLHWCTL_OFFSET)) & 0x00000010) ;
	
	// check both PHYs for x64 configuration, if x32, check only PHY0
	if (data_bus_size == 0x2) {
		if ((reg32_read(MMDC_P0_IPS_BASE_ADDR + MPWRDLHWCTL_OFFSET) & 0x0000000f) /*||
			(reg32_read(MMDC_P1_IPS_BASE_ADDR + MPWRDLHWCTL_OFFSET) & 0x0000000f)*/) {
			errorcount++; // increment the errorcount variable
			g_error_write_cal = 1; // set the g_error_write_cal
		}
	} else {
		if (reg32_read(MMDC_P0_IPS_BASE_ADDR + MPWRDLHWCTL_OFFSET) & 0x0000000f) {
			errorcount++; // increment the errorcount variable
			g_error_write_cal = 1; // set the g_error_write_cal
		}
	}
	printf("Write calibration completed\n");
	
	// Reset the read data FIFOs (two resets); only need to issue reset to PHY0 since in x64
	// mode, the reset will also go to PHY1
	// read data FIFOs reset1
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P0_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);

#if 0	
	// read data FIFOs reset2
	reg32_write((MMDC_P1_IPS_BASE_ADDR + MPDGCTRL0_OFFSET),
				reg32_read((MMDC_P1_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) | 0x80000000);
	while (reg32_read((MMDC_P1_IPS_BASE_ADDR + MPDGCTRL0_OFFSET)) & 0x80000000);
#endif

	printf("\n");
	
	// enable DDR logic power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MDPDC_OFFSET)) | 0x00005500);
	
	// enable Adopt power down timer:
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET),
				reg32_read((MMDC_P0_IPS_BASE_ADDR + MAPSR_OFFSET)) & 0xfffffff7);

#if 0
	//restore MDMISC value (RALAT, WALAT)
	reg32_write((MMDC_P1_IPS_BASE_ADDR + MDMISC_OFFSET), temp1);
#endif

	// device ODT back to normal:
	// reg32_write((MMDC_P0_IPS_BASE_ADDR + MPODTCTRL_OFFSET),
	// reg32_read((MMDC_P0_IPS_BASE_ADDR + MPODTCTRL_OFFSET)) & 0xfffffff7);
	//clear DQS pull ups
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS0,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS0) & 0xffff0fff);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS1,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS1) & 0xffff0fff);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS2,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS2) & 0xffff0fff);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS3,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS3) & 0xffff0fff);
#if 0
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS4,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS4) & 0xffff0fff);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS5,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS5) & 0xffff0fff);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS6,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS6) & 0xffff0fff);
	reg32_write(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS7,
				reg32_read(IOMUXC_SW_PAD_CTL_PAD_DRAM_SDQS7) & 0xffff0fff);
#endif

#if 0
	// re-enable SDE (chip selects) if they were set initially
	if (cs1_enable_initial == 1) {
		reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET), 30); // set SDE_1
	}
	if (cs0_enable_initial == 1) {
		reg32setbit((MMDC_P0_IPS_BASE_ADDR + MDCTL_OFFSET), 31); // set SDE_0
	}
#endif

	// re-enable to auto refresh
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDREF_OFFSET), temp_ref);
	
	// clear the MDSCR (including the con_req bit)
	reg32_write((MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET), 0x0); // CS0
	
	// poll to make sure the con_ack bit is clear
	while ((reg32_read(MMDC_P0_IPS_BASE_ADDR + MDSCR_OFFSET) & 0x00004000)) ;
	// print out the registers that were updated as a result of the calibration process
	
	printf("MMDC registers updated from calibration \n");
	printf("Error Info : g_error_read_dqs_gating = %x, g_error_read_cal = %x, g_error_write_cal = %x\n",
			g_error_read_dqs_gating, g_error_read_cal, g_error_write_cal);
	
	printf("\nRead DQS Gating calibration\n");
	printf("MPDGCTRL0 PHY0 (0x021b083c) = 0x%08X\n", reg32_read(0x021b083c));
	printf("MPDGCTRL1 PHY0 (0x021b0840) = 0x%08X\n", reg32_read(0x021b0840));
	printf("MPDGCTRL0 PHY1 (0x021b483c) = 0x%08X\n", reg32_read(0x021b483c));
	printf("MPDGCTRL1 PHY1 (0x021b4840) = 0x%08X\n", reg32_read(0x021b4840));
	printf("\nRead calibration\n");
	printf("MPRDDLCTL PHY0 (0x021b0848) = 0x%08X\n", reg32_read(0x021b0848));
	printf("MPRDDLCTL PHY1 (0x021b4848) = 0x%08X\n", reg32_read(0x021b4848));
	printf("\nWrite calibration\n");
	printf("MPWRDLCTL PHY0 (0x021b0850) = 0x%08X\n", reg32_read(0x021b0850));
	printf("MPWRDLCTL PHY1 (0x021b4850) = 0x%08X\n", reg32_read(0x021b4850));
	printf("\n");
	
	// registers below are for debugging purposes
	// these print out the upper and lower boundaries captured during read DQS gating calibration
	printf("Status registers, upper and lower bounds, for read DQS gating. \n");
	printf("MPDGHWST0 PHY0 (0x021b087c) = 0x%08X\n", reg32_read(0x021b087c));
	printf("MPDGHWST1 PHY0 (0x021b0880) = 0x%08X\n", reg32_read(0x021b0880));
	printf("MPDGHWST2 PHY0 (0x021b0884) = 0x%08X\n", reg32_read(0x021b0884));
	printf("MPDGHWST3 PHY0 (0x021b0888) = 0x%08X\n", reg32_read(0x021b0888));
	printf("MPDGHWST0 PHY1 (0x021b487c) = 0x%08X\n", reg32_read(0x021b487c));
	printf("MPDGHWST1 PHY1 (0x021b4880) = 0x%08X\n", reg32_read(0x021b4880));
	printf("MPDGHWST2 PHY1 (0x021b4884) = 0x%08X\n", reg32_read(0x021b4884));
	printf("MPDGHWST3 PHY1 (0x021b4888) = 0x%08X\n", reg32_read(0x021b4888));
	
	return errorcount;
}//calibration

int do_ddr3_cal(cmd_tbl_t * cmdtp, int flag, int argc, char *argv[])
{
	char* cmd = argv[1];
	u32 write_level_offset = 0x42;
	int errorcount = 0;
	
	if(argc < 1) {
		cmd_usage(cmdtp);
		printf("no write_level_offset. Execute %08x\n", write_level_offset);
	}
	
	write_level_offset	= simple_strtoul(argv[1], NULL, 16);
	
	write_level_calib(write_level_offset);
	
	errorcount = calibration();
	
	printf("errorcount = %d\n", errorcount);
	
	return 1;
}

U_BOOT_CMD(
	ddr3cal,	1,	1,	do_ddr3_cal,
	"DDR3 Calibration",
	"write_level_offset(HEX)"
);
