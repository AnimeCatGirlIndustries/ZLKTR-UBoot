import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from xzboot import rehearse, release_write
from xzboot.contract import PAGE
from xzboot.nand import RAW_PAGE
from xzboot.release_write import cpio_member, outside_ubi, runner_lines


def entry(name, data):
    """One newc cpio entry."""
    name = name.encode() + b"\0"
    fields = [0, 0o100755, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0]
    head = b"070701" + b"".join(f"{value:08x}".encode() for value in fields) + name
    head += b"\0" * (-len(head) % 4)
    return head + data + b"\0" * (-len(data) % 4)


class RecoveryWriter(unittest.TestCase):
    def test_a_file_is_found_past_others_and_a_second_archive(self):
        first = entry("sbin", b"") + entry("sbin/recovery-reboot", b"restart!") + entry("TRAILER!!!", b"")
        second = entry("sbin/mtd-block-write", b"the writer's bytes") + entry("TRAILER!!!", b"")
        archive = first + b"\0" * 512 + second
        self.assertEqual(cpio_member(archive, "sbin/mtd-block-write"), b"the writer's bytes")
        self.assertEqual(cpio_member(archive, "sbin/recovery-reboot"), b"restart!")

    def test_a_missing_file_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no sbin/mtd-block-write"):
            cpio_member(entry("sbin/other", b"x") + entry("TRAILER!!!", b""), "sbin/mtd-block-write")


class RunnerLines(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.log = Path(self.directory.name) / "runner.log"

    def test_a_runner_ended_at_a_line_leaves_what_it_said(self):
        began = time.monotonic()
        with runner_lines(["sh", "-c", "echo staged; echo 'Verified step 0: x'; sleep 60"], self.log) as lines:
            self.assertTrue(any(line.startswith("Verified step 0:") for line in lines))
        self.assertLess(time.monotonic() - began, 30)
        self.assertEqual(self.log.read_text(), "staged\nVerified step 0: x\n")

    def test_a_runner_that_ends_by_itself_before_the_line_keeps_its_reason(self):
        with runner_lines(["sh", "-c", "echo refused: the deck runs; exit 1"], self.log) as lines:
            self.assertFalse(any(line.startswith("Verified step 0:") for line in lines))
        self.assertEqual(self.log.read_text(), "refused: the deck runs\n")

    def test_a_silent_runner_is_ended_at_the_bound(self):
        began = time.monotonic()
        with runner_lines(["sh", "-c", "sleep 60"], self.log, seconds=1) as lines:
            self.assertEqual(list(lines), [])
        self.assertLess(time.monotonic() - began, 30)

    def test_the_bound_is_on_silence_not_on_the_runner_s_life(self):
        with runner_lines(["sh", "-c", "for i in 1 2 3 4; do sleep 0.6; echo $i; done"], self.log, seconds=2) as lines:
            self.assertEqual(list(lines), ["1\n", "2\n", "3\n", "4\n"])

    def test_a_failure_while_reading_still_ends_the_runner_and_keeps_the_log(self):
        with self.assertRaisesRegex(ValueError, "not held"):
            with runner_lines(["sh", "-c", "echo one; sleep 60"], self.log) as lines:
                next(lines)
                raise ValueError("not held")
        self.assertEqual(self.log.read_text(), "one\n")


class Chip(unittest.TestCase):
    def test_a_chip_without_its_ubi_partition_from_a_file_or_from_bytes(self):
        cells = bytes(range(256)) * RAW_PAGE          # 256 raw pages
        ubi = dict(offset=16 * PAGE, bytes=200 * PAGE)
        with tempfile.TemporaryDirectory() as directory, patch.object(release_write, "partition", lambda name, build: ubi):
            path = Path(directory) / "nand.img"
            path.write_bytes(cells)
            expected = cells[:16 * RAW_PAGE] + cells[216 * RAW_PAGE:]
            self.assertEqual(outside_ubi(path, None), expected)
            self.assertEqual(outside_ubi(bytearray(cells), None), expected)
            self.assertEqual(outside_ubi(cells, None), expected)


class Dispatch(unittest.TestCase):
    def run_case(self, case):
        called = []
        args = types.SimpleNamespace(release_write_start=(None, "start.img", {}))
        with patch.object(release_write, "install_lost", lambda *a: called.append(("lost", a[3], a[5]))), \
                patch.object(release_write, "release_write", lambda *a: called.append(("release", a[3], a[5]))):
            rehearse.run_case({}, args, {}, None, Path("out"), case)
        return called

    def test_the_lost_connection_is_recovery_s_case_on_the_start_chip(self):
        self.assertEqual(self.run_case("loader-install-lost"), [("lost", "start.img", "loader-install-lost")])

    def test_the_release_write_cases_are_the_release_s(self):
        self.assertEqual(self.run_case("release-write-admitted"), [("release", "start.img", "release-write-admitted")])


if __name__ == "__main__":
    unittest.main()
