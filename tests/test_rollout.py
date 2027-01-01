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


NEXT, PRESENT = "Build: 0f33bab8\r", "Build: 0c45dcf8\r"


def said(build, *lines, stops="failure stops at the console"):
    """What a loader says at a start, and the kernel after it."""
    return "\n".join(("U-Boot 2026.10-xdj-xz", build, stops) + lines)


class WhichLoader(unittest.TestCase):
    """Both copies' loaders say one version: only the build line and the entry tell them apart."""

    def test_the_next_loader_from_copy_1_alone(self):
        rollout.next_loader(said(NEXT), NEXT)
        for why, text in (("not the next one", said(PRESENT)), ("not the next one", said(NEXT) + said(NEXT)),
                          ("not entered as primary", said(NEXT, stops="failure restarts the primary"))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                rollout.next_loader(text, NEXT)

    def booted(self, build=NEXT, source="tftp", fired=0):
        text = said(build, "sha256+ OK", "sha256+ OK", f"root=ubi0:system zlktr.source={source}")
        console = SimpleNamespace(data=text.encode(), until=lambda *a: None)
        with patch.object(rollout, "machine_seconds", lambda: 0.0), patch.object(rollout, "machine_wait", lambda s, check, poll: check()):
            return rollout.booted_release(console, SimpleNamespace(cmd=lambda *a, **k: fired), None, NEXT, 1, 0, "", source="tftp", hold=7)

    def test_the_release_by_tftp_is_the_next_loader_s(self):
        self.assertEqual(self.booted()["held_seconds"], 7)
        for why, arguments in (("not the next one", dict(build=PRESENT)), ("started from tftp", dict(source="nand-a")), ("NAND write", dict(fired=1))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                self.booted(**arguments)

    def test_recovery_from_kernel_b_is_the_present_loader_s(self):
        lines = ("XZ_NETWORK_BOOT_FAILED", "Slot B: FIT of 9 bytes read from kernel_b") + ("sha256+ OK",) * 3 + ("zlktr.source=nand-b",)
        rollout.recovery_from_slot(said(PRESENT, *lines), NEXT, 9)
        for why, text in (("did not run the present loader", said(NEXT, *lines)), ("kernel_b first", said(PRESENT, "Slot A: no bootable FIT", *lines)),
                          ("network step", said(PRESENT, *lines[1:])), ("started from kernel_b", said(PRESENT, *lines[:-1], "zlktr.source=tftp"))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                rollout.recovery_from_slot(text, NEXT, 9)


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

    def test_a_plan_that_is_no_update_is_refused(self):
        rollout.update_only(dict(operation="update"))
        for operation in ("install", None):
            with self.assertRaisesRegex(ValueError, "not laid out for an update"):
                rollout.update_only(dict(operation=operation))


if __name__ == "__main__":
    unittest.main()
