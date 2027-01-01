import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from xzboot import rehearse, release_write
from xzboot.contract import PAGE
from xzboot.nand import RAW_PAGE
from xzboot.release_write import cpio_member, outside_ubi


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


class Answers:
    """A machine that gives each command the next answer of a list."""
    def __init__(self, *answers):
        self.answers, self.commands = list(answers), []

    def ssh(self, command):
        self.commands.append(command)
        return self.answers.pop(0)


class HeldBlock(unittest.TestCase):
    """The hold's command in a shell, begun again after each part of itself a lost connection
    can leave done."""
    def hold(self, before):
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / "step-3"
            Path(f"{staged}.raw").write_bytes(b"block")
            command = release_write.hold_block(staged).replace("busybox ", "")
            for part in before:
                subprocess.run(["sh", "-c", part.format(s=staged)], check=True)
            said = subprocess.run(["sh", "-c", command], capture_output=True, text=True).stdout.strip()
            self.assertTrue(said.endswith("held"), said)
            self.assertTrue(Path(f"{staged}.raw").is_fifo())
            self.assertEqual(Path(f"{staged}.real").read_bytes(), b"block")

    def test_the_block_is_held_from_the_start_and_from_each_part_done(self):
        parts = ["mkfifo {s}.pipe", "ln {s}.raw {s}.real", "mv -f {s}.pipe {s}.raw"]
        for done in range(len(parts) + 1):
            with self.subTest(done=done):
                self.hold(parts[:done])

    def test_a_block_that_is_not_there_is_not_held(self):
        with tempfile.TemporaryDirectory() as directory:
            command = release_write.hold_block(Path(directory) / "step-3").replace("busybox ", "")
            self.assertFalse(subprocess.run(["sh", "-c", command], capture_output=True, text=True).stdout.strip().endswith("held"))


class OnTheMachine(unittest.TestCase):
    def test_a_program_runs_or_does_not_and_no_answer_is_neither(self):
        self.assertTrue(release_write.running(Answers((0, "412")), "deck"))
        self.assertFalse(release_write.running(Answers((0, "none")), "deck"))
        with self.assertRaisesRegex(ValueError, "did not say whether deck runs"):
            release_write.running(Answers((0, "")), "deck")

    def test_the_plans_that_wait_are_counted_and_a_failed_read_is_no_plan_waiting(self):
        self.assertEqual(release_write.plans_waiting(Answers((0, "1"))), 1)
        self.assertEqual(release_write.plans_waiting(Answers((1, "0"))), 0)
        with self.assertRaisesRegex(ValueError, "could not be read"):
            release_write.plans_waiting(Answers((127, "")))

    def test_the_held_uptime_is_read_only_with_the_deck_stopped(self):
        self.assertEqual(release_write.held_uptime(Answers((0, "none\n88.25 300.10"))), 88.25)
        with self.assertRaisesRegex(ValueError, "did not stay held"):
            release_write.held_uptime(Answers((0, "412\n88.25 300.10")))

    def restart(self, *uptimes):
        waited, result = [], {}
        machine = Answers(*((0, f"none\n{up} 1.0") for up in uptimes))
        console = types.SimpleNamespace(data=release_write.LOADER_BANNER.encode())
        with patch.object(release_write, "machine_wait", waited.append), patch.object(release_write, "new_loader", lambda *a: None):
            release_write.restarted(None, console, None, None, None, None, "", machine, 20.0, result, lambda text: None)
        return waited, result["held_seconds"]

    def test_the_hold_is_waited_for_again_while_the_guest_s_uptime_is_short(self):
        held = release_write.HELD_SECONDS
        self.assertEqual(self.restart(30.0, 20.0 + held - 1, 21.0 + held), ([held - 10, 1], held + 1))

    def test_an_uptime_that_went_back_is_a_restart_under_the_hold(self):
        with self.assertRaisesRegex(ValueError, "went back"):
            self.restart(30.0, 5.0)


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
    def test_the_cases_are_in_the_recovery_suite(self):
        self.assertIn("loader-install-lost", rehearse.RECOVERY_CASES)
        self.assertIn("release-write-admitted", rehearse.RECOVERY_CASES)

    def run_case(self, case):
        called = []
        args = types.SimpleNamespace(release_write_start=(None, "start.img", {}))
        with patch.object(release_write, "install_lost", lambda *a: called.append(("lost", a[2], a[4]))), \
                patch.object(release_write, "release_write", lambda *a: called.append(("release", a[2], a[4]))):
            rehearse.run_case(args, {}, None, Path("out"), case)
        return called

    def test_the_lost_connection_is_recovery_s_case_on_the_start_chip(self):
        self.assertEqual(self.run_case("loader-install-lost"), [("lost", "start.img", "loader-install-lost")])

    def test_the_release_write_cases_are_the_release_s(self):
        self.assertEqual(self.run_case("release-write-admitted"), [("release", "start.img", "release-write-admitted")])


if __name__ == "__main__":
    unittest.main()
