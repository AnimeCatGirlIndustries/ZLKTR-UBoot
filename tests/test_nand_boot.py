"""Fixture admission: control checksums, bad-block boundaries and capacity."""
import struct
import tempfile
import unittest
from pathlib import Path

from xzboot.contract import PAGE
from xzboot.nand import ERASE, RAW_PAGE, block_plan, check_fcb, firmware_payload, longer, parity_13_8, update_fcb


def fcb_page():
    # Synthetic metadata, containing no captured controller data.
    fcb = bytearray(512)
    fields = {4: 0x20424346, 8: 0x01000000, 20: 2048, 24: 2112, 28: 64,
              44: 4, 48: 512, 52: 512, 56: 4, 60: 10, 64: 3,
              104: 512, 108: 1024, 112: 113, 116: 113, 120: 256,
              124: 1999, 128: 0, 132: 2048}
    for offset, value in fields.items():
        struct.pack_into("<I", fcb, offset, value)
    struct.pack_into("<I", fcb, 0, ~sum(fcb[4:]) & 0xffffffff)
    page = bytearray(b"\xff" * RAW_PAGE)
    page[12:524] = fcb
    page[524:1036] = bytes(map(parity_13_8, fcb))
    return bytes(page)


class NandBoot(unittest.TestCase):
    def test_declared_rom_extent_has_programmable_padding(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            image = b"image" * 300
            (build / "u-boot-dtb.imx").write_bytes(image)
            info = {"image": {"second": {"size": 6144}}}
            data = firmware_payload(build, info)
            self.assertEqual(len(data), 6144)
            self.assertEqual(data[1024:1024 + len(image)], image)
            self.assertNotEqual(data[-2048:], b"\xff" * 2048)

    def test_a_longer_firmware_declares_the_page_it_gained(self):
        firmware = bytearray(4 * PAGE)
        struct.pack_into("<I", firmware, 0x600, 0x402000d1)
        struct.pack_into("<3I", firmware, 0x600 + 32, 0x17800000, len(firmware), 0)
        made = longer(bytes(firmware))
        self.assertEqual((len(made), struct.unpack_from("<3I", made, 0x620)), (5 * PAGE, (0x17800000, 5 * PAGE, 0)))
        self.assertEqual(made[:0x624] + made[0x628:len(firmware)], bytes(firmware[:0x624] + firmware[0x628:]))
        with self.assertRaises(ValueError):
            longer(bytes(4 * PAGE))

    def test_control_rejects_bad_checksum_parity_and_layout(self):
        page = fcb_page()
        for index in (12, 60, 524):
            damaged = bytearray(page); damaged[index] ^= 1
            with self.assertRaises(ValueError):
                check_fcb(damaged)
        with self.assertRaises(ValueError):
            check_fcb(page[10:] + page[:10])

    def test_firmware_count_update_preserves_other_control_bytes(self):
        page = fcb_page(); changed = update_fcb(page, 196)
        self.assertEqual(check_fcb(changed), (196, 196))
        self.assertEqual(page[:12], changed[:12])
        self.assertEqual(page[16:124], changed[16:124])
        self.assertEqual(page[132:524], changed[132:524])
        self.assertEqual(page[1036:], changed[1036:])
        with self.assertRaises(ValueError):
            update_fcb(page, 513)

    def test_bad_blocks_at_both_edges_cannot_cross_slot(self):
        start, span = 0x500000, 4 * ERASE
        plan = block_plan(start, span, 2 * ERASE, (start, start + 3 * ERASE))
        self.assertEqual(plan, [(start + ERASE, 0, ERASE), (start + 2 * ERASE, ERASE, ERASE)])
        with self.assertRaises(ValueError):
            block_plan(start, span, 2 * ERASE + 2048, (start, start + 3 * ERASE))
        with self.assertRaises(ValueError):
            block_plan(start, span, 2048, (start + span,))

    def test_mixed_loader_lengths_preserve_primary(self):
        page = fcb_page()
        primary, _ = check_fcb(page)
        self.assertEqual(check_fcb(update_fcb(page, primary, 208)), (primary, 208))
        with self.assertRaises(ValueError):
            update_fcb(page, primary, 513)

    def test_payload_budget_survives_eight_bad_blocks(self):
        bad = [0x500000 + i * ERASE for i in range(8)]
        self.assertEqual(len(block_plan(0x500000, 0xa00000, 9 << 20, bad)), 72)
        with self.assertRaises(ValueError):
            block_plan(0x500000, 0xa00000, (9 << 20) + 2048, bad)
        with self.assertRaises(ValueError):
            block_plan(0x500000, 0xa00000, 0xa00001)
