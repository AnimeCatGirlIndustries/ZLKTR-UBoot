"""Kernel slot packages: action lists and marker admission, on synthetic bytes."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xzboot import slot
from xzboot.nand import SLOTS
from xzboot.slot import MTD, RAW_SLOT, SIZE, actions, markers_clear
from xzboot.contract import PAGE
from xzboot.nand import ERASE, RAW_PAGE

RAW_BLOCK = ERASE // PAGE * RAW_PAGE
START = SLOTS['b'][0]


class SlotPackage(unittest.TestCase):
    def test_actions_name_only_changed_blocks_in_order(self):
        before = bytearray(b"\xff" * RAW_SLOT)
        after = bytearray(before)
        for block in (0, 1, 79):
            after[block * RAW_BLOCK + 5] = 0
        before[40 * RAW_BLOCK] = 0  # a stock remnant the install erases
        found = actions(bytes(before), bytes(after), START)
        self.assertEqual([a["offset"] for a in found], [0, ERASE, 40 * ERASE, 79 * ERASE])
        self.assertEqual(found[-1]["nand_offset"], START + 79 * ERASE)
        self.assertTrue(all(a["bytes"] == ERASE and a["before_sha256"] != a["after_sha256"] for a in found))

    def test_identical_slot_needs_no_writes(self):
        data = bytes(range(256)) * (RAW_SLOT // 256)
        self.assertEqual(actions(data, data, START), [])

    def test_a_slot_is_put_back_to_a_whole_fit_or_to_nothing(self):
        fit = b"\xd0\x0d\xfe\xed" + (0x2000).to_bytes(4, "big")
        for name, capture, read, held in (("erased", b"\xff" * RAW_SLOT, b"\xff" * SIZE, None),
                                          ("a FIT", bytes(RAW_SLOT), fit.ljust(SIZE, b"\0"), 0x2000), ("another image", bytes(RAW_SLOT), bytes(SIZE), False)):
            with self.subTest(name), tempfile.TemporaryDirectory() as directory, patch.object(slot, "load_before", lambda *a: (b"", {})), \
                    patch.object(slot, "decode", lambda data: (read, {"uncorrectable-blocks": 0, "corrected-bits": 0})), patch.object(slot, "write", lambda *a: a[-1]):
                path = Path(directory) / "slot.raw"
                path.write_bytes(capture)
                if held is False:
                    with self.assertRaisesRegex(ValueError, "holds no FIT"):
                        slot.restore(None, "a", path, None, None, "emulator")
                else:
                    self.assertEqual(slot.restore(None, "a", path, None, None, "emulator")["held"].get("fit_bytes"), held)

    def test_marker_pages_must_stay_good(self):
        image = bytearray(b"\xff" * RAW_SLOT)
        markers_clear(bytes(image))
        image[2 * RAW_PAGE + PAGE] = 0  # page 2 carries no marker
        markers_clear(bytes(image))
        image[(ERASE // PAGE + 1) * RAW_PAGE + PAGE] = 0  # page 1 of block 1
        with self.assertRaises(ValueError):
            markers_clear(bytes(image))

    def test_slot_geometry(self):
        self.assertEqual((SLOTS['a'][0], SLOTS['b'][0], SIZE), (0x500000, 0xf00000, 0xa00000))
        self.assertEqual(MTD, {'a': 3, 'b': 4})


if __name__ == "__main__":
    unittest.main()
