import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xzboot import lost_connection, rehearse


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
            command = lost_connection.hold_block(staged).replace("busybox ", "")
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
            command = lost_connection.hold_block(Path(directory) / "step-3").replace("busybox ", "")
            self.assertFalse(subprocess.run(["sh", "-c", command], capture_output=True, text=True).stdout.strip().endswith("held"))


class OnTheMachine(unittest.TestCase):
    def test_a_program_runs_or_does_not_and_no_answer_is_neither(self):
        self.assertTrue(lost_connection.running(Answers((0, "412")), "deck"))
        self.assertFalse(lost_connection.running(Answers((0, "none")), "deck"))
        with self.assertRaisesRegex(ValueError, "did not say whether deck runs"):
            lost_connection.running(Answers((0, "")), "deck")

    def test_the_plans_that_wait_are_counted_and_a_failed_read_is_no_plan_waiting(self):
        self.assertEqual(lost_connection.plans_waiting(Answers((0, "1"))), 1)
        self.assertEqual(lost_connection.plans_waiting(Answers((1, "0"))), 0)
        with self.assertRaisesRegex(ValueError, "could not be read"):
            lost_connection.plans_waiting(Answers((127, "")))


class Dispatch(unittest.TestCase):
    def test_the_case_is_in_the_recovery_suite_and_reaches_its_runner(self):
        self.assertIn(lost_connection.CASE, rehearse.RECOVERY_CASES)
        with patch.object(lost_connection, "install_lost", lambda args, info, out: out):
            self.assertEqual(rehearse.run_case(None, {}, None, Path("out"), lost_connection.CASE), Path("out"))


if __name__ == "__main__":
    unittest.main()
