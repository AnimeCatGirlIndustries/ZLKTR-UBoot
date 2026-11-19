# Small firmware components and their locations

Two components match the description of firmware at a fixed boot address. Both
are available locally; their locations and roles are different. NAND addresses
below exclude OOB bytes. None of this work changes the controller.

| Component | Where it lives | Local evidence |
|---|---|---|
| XZ DDR initialization plugin | Embedded in each NAND U-Boot copy, inside `boot`; stock code entry at NAND `0x00100458` and `0x00200458` | Captured boot partition; vendor `flash_header.S` and `mmdc_calibration.S`; modern port's `plugin.S`, DDR table and calibration helper |
| i.MX6 boot ROM | SoC address space `0x00000000`–`0x00017fff`; separate from the NAND chip and its partitions | xzii's private `unit/bench/unit-registers-04/bootrom.bin` and capture metadata |
| ROM control metadata | FCBs in the first page of NAND blocks 0–3; DBBT headers in blocks 4–7 | Captured boot partition; these are structures used by ROM, not another executable firmware image |

## DDR plugin

The stock ROM reads an initial 16 KiB from a firmware copy into on-chip RAM at
`0x00907000`, then enters the plugin at `0x00907458`. The plugin initializes and
calibrates DDR, asks the ROM to copy the rest of U-Boot into DDR, and returns the
second image-header location so ROM can enter U-Boot proper. It has no separate
partition because it is part of each bootloader image.

xzii describes the exact headers, offsets, register sequence and return contract
in [boot-rom.md, sections 6.2–6.3](../../xzii/docs/components/emulator/reference/boot-rom.md#62-it-is-a-plugin-image-with-no-dcd).
The fresh capture here includes both copies. The first 16 KiB of copy one hashes
to `05a5db87b70333479ab2b3c38978888297799e58c087c5029afac2d1c6205723`, matching
xzii's documented capture.

The modern plugin is built from
[plugin.S](../u-boot/board/pioneerdj/xdj_xz/plugin.S), with all 85 vendor DDR
initialization writes and the documented calibration adaptations. Its headers
and addresses are generated for this build; stock offsets must not be reused.
Its initial ROM load is 64 KiB. Every guest test executes the real
ROM/plugin call-and-return path from NAND.

## Boot ROM capture

The captured file is a 96 KiB address-space image, SHA-256
`d75a3532cb39c4e66623f1bf0105863ee83280ee06e6e8a99860b913e4cd9309`.
Its last 4 KiB page at `0x17000` was unreadable and is **zero-filled**, as recorded
in the adjacent `registers.json`. The other 23 pages were read twice. This is not
a claim to possess every ROM byte. The readable ROM supplies the NAND boot path
used by xzii's earlier stock tests and the new modern-loader tests.

Notes are in [boot-rom.md, section 9](../../xzii/docs/components/emulator/reference/boot-rom.md#9-the-units-rom-image).
The framework's [boot_rom launcher](../../xzii/emulator/launch.py) loads this ROM
at address zero and starts from reset. Firmware remains solely in the emulated
NAND image; no DDR helper, U-Boot binary, kernel, DTB or initramfs is preloaded.

The boot ROM is not an extra blob that an installer should overwrite. The
initialization plugin and FCB/DBBT metadata are the pieces an eventual NAND
image must preserve or regenerate correctly. The [NAND strategy](nand-strategy.md)
keeps two firmware-copy spans; a passing image-size check alone does not establish
that every corruption will trigger fallback.
