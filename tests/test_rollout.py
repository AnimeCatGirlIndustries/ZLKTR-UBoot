"""What the rollout case takes its start for, and its last step."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xzboot import chip, rollout
from xzboot.contract import PAGE
from xzboot.nand import RAW_PAGE


class Attach(unittest.TestCase):
    """The attach of the restored UBI partition: here a chip of four blocks, the last three UBI's,
    the last of them marked bad."""
    SAID = "ubi0: good PEBs: 2, bad PEBs: 1, corrupted PEBs: 0"

    def attach(self, said=SAID, rc=0, fired=0):
        block = 64 * RAW_PAGE
        cells = bytearray(b"\xff" * (4 * block))
        cells[3 * block + PAGE] = 0
        answers = [(0, 'mtd0: 00080000 00020000 "boot"\nmtd4: 00060000 00020000 "ubi"'), (rc, said)]
        commands = []

        def ssh(command):
            commands.append(command)
            return answers.pop(0)
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (directory / "start.img").write_bytes(cells)
        with patch.object(rollout, "partition", lambda name, build: dict(offset=0x20000, bytes=0x60000)):
            record = rollout.attach_restored(SimpleNamespace(ssh=ssh), SimpleNamespace(cmd=lambda *a, **k: fired), None, directory / "start.img", directory)
        self.assertIn("ubiattach -m 4 ", commands[1])
        return record

    def test_the_counts_are_those_the_start_chip_implies(self):
        self.assertEqual(self.attach()["counts"], ("2", "1", "0"))

    def test_another_count_a_warning_a_write_or_no_attach_fails(self):
        for why, arguments in (("not \\('2', '1', '0'\\)", dict(said="good PEBs: 3, bad PEBs: 0, corrupted PEBs: 0")),
                               ("UBI warnings", dict(said=self.SAID + "\nubi0 warning: scrub")),
                               ("attempted a NAND write", dict(fired=1)), ("did not attach", dict(rc=1))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                self.attach(**arguments)


class PutBack(unittest.TestCase):
    """A chip of four blocks, the middle two UBI's."""
    UBI = dict(offset=0x20000, bytes=0x40000)
    BLOCK = 64 * RAW_PAGE

    def changed(self, *blocks, bound=1):
        then = bytes(4 * self.BLOCK)
        now = bytearray(then)
        for block in blocks:
            now[block * self.BLOCK + 5] = 1
        return rollout.put_back(bytes(now), then, self.UBI, bound)

    def test_inside_ubi_bounded_outside_nothing(self):
        self.assertEqual((self.changed(), self.changed(2)), (0, 1))
        for why, blocks in (("outside the UBI", (0,)), ("outside the UBI", (3,)), ("changed 2 UBI blocks", (1, 2))):
            with self.subTest(blocks=blocks), self.assertRaisesRegex(ValueError, why):
                self.changed(*blocks)



class Volume(unittest.TestCase):
    def put(self, review, done):
        answers = [review, done]
        with patch.object(chip.services, "run", lambda *a, **k: answers.pop(0)):
            return chip.put_volume(1, Path("/store/volume"), Path("/out"))

    def test_only_an_update_that_kept_config_and_data_is_a_volume_put_in(self):
        good = dict(passed=True, image_sha256="volume", kept=["config", "data"])
        self.assertEqual(self.put(dict(operation="update"), good), good)
        for why, review, done in (("not laid out for an update", dict(operation="install"), good), ("not put into", dict(operation="update"), good | dict(image_sha256="x")),
                                  ("config and data were kept", dict(operation="update"), good | dict(kept=[]))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                self.put(review, done)


if __name__ == "__main__":
    unittest.main()
