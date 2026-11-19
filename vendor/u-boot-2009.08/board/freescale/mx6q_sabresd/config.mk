LDSCRIPT := $(SRCTREE)/board/$(VENDOR)/$(BOARD)/u-boot.lds

sinclude $(OBJTREE)/board/$(VENDOR)/$(BOARD)/config.tmp

ifndef TEXT_BASE
	ifdef CONFIG_PDJ
		TEXT_BASE = 0x17800000
	else
		TEXT_BASE = 0x27800000
	endif
endif
