"""A package's blocks in the chip, where a fault strikes it, and the states a cut in it can leave; on made bytes."""
import tempfile
import unittest
from pathlib import Path

from xzboot import states, writes
from xzboot.nand import BOOT_SIZE, ERASE, RAW_BLOCK, RAW_PAGE, SLOTS, driver_view, raw
from xzboot.slot import RAW_SLOT


class Blocks(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def loader(self):
        """Copy 1's package in small: two FCB blocks redirected, a firmware block, the FCBs made final."""
        for name, fill in (("after", b"\xa5"), ("redirect", b"\x5a")):
            (self.path / f"{name}.raw").write_bytes(driver_view(fill * raw(BOOT_SIZE)))
        step = lambda offset, kind, source: dict(offset=offset, kind=kind, source=source)
        steps = [step(ERASE, "fcb-redirect", "redirect"), step(0, "fcb-redirect", "redirect"), step(0x100000, "firmware", "after"), step(ERASE, "fcb", "after"), step(0, "fcb", "after")]
        return writes.Package(1, self.path, dict(steps=steps, files=dict(after=dict(file="after.raw"), redirect=dict(file="redirect.raw"))))

    def test_a_loader_package_s_blocks_are_its_steps_from_their_sources(self):
        package = self.loader()
        self.assertEqual([(at // RAW_BLOCK, block[:1]) for at, block in package.blocks()],
                         [(1, b"\x5a"), (0, b"\x5a"), (8, b"\xa5"), (1, b"\xa5"), (0, b"\xa5")])
        chip = bytes(9 * RAW_BLOCK)
        firsts = lambda data: [data[b * RAW_BLOCK] for b in (0, 1, 2, 8)]
        self.assertEqual(firsts(package.written(chip, 1)), [0, 0x5a, 0, 0])
        self.assertEqual(firsts(package.written(chip)), [0xa5, 0xa5, 0, 0xa5])

    def test_the_guard_lets_through_each_block_once(self):
        self.assertEqual(self.loader().guard().count("fail program"), 2)
        self.assertIn("fail program 128-511 ", self.loader().guard())
        self.assertIn("fail erase 576-131071 ", self.loader().guard())

    def test_a_cut_strikes_the_first_firmware_block_and_a_refusal_the_first_erase(self):
        self.assertEqual(writes.fault_at(self.loader(), "cut"), (2, "cut program 512 keep=64"))
        self.assertEqual(writes.fault_at(self.loader(), "refused"), (0, "fail erase 64 keep=64"))

    def test_a_slot_package_s_blocks_lie_in_its_slot(self):
        (self.path / "kernel_b-after.raw").write_bytes(driver_view(b"\xa5" * RAW_SLOT))
        package = writes.Package("b", self.path, dict(actions=[dict(offset=ERASE, nand_offset=SLOTS["b"][0] + ERASE)]))
        (at, block), = package.blocks()
        self.assertEqual((at, len(block)), (raw(SLOTS["b"][0] + ERASE), RAW_BLOCK))
        self.assertEqual(writes.fault_at(package, "cut")[0], 0)


class Interrupted(unittest.TestCase):
    def test_every_state_of_a_block_is_there_in_the_order_it_is_written(self):
        new = b"\x11" * RAW_PAGE + b"\xff" * RAW_PAGE + b"\x22" * RAW_PAGE + b"\xff" * (61 * RAW_PAGE)
        found = list(states.interrupted(bytes(RAW_BLOCK), [(0, new)], ["firmware"]))
        self.assertEqual([label.split(":")[-1] for label, _ in found],
                         ["before", "erase-torn", "erased", "page00-torn", "page00", "page02-torn", "page02", "after"])
        self.assertEqual(found[-1][1], new)
        self.assertEqual(found[3][1][:RAW_PAGE], b"\x11" * (RAW_PAGE // 2) + b"\xff" * (RAW_PAGE // 2))


if __name__ == "__main__":
    unittest.main()
