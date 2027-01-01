"""What the rollout case takes its start for, and its last step."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xzboot import rollout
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


if __name__ == "__main__":
    unittest.main()
