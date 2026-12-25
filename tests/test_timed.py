"""Which cases take the emulator timed, what a start then asks of the launcher, and the host's
load in a case's result."""
import json
import stat
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from xzboot import emulator


def fake_xs(directory, body):
    """An `xs` that runs `body` (shell)."""
    path = Path(directory) / "xs"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class TimedCases(unittest.TestCase):
    def test_the_power_cut_families_and_the_release_image_captures_are_timed(self):
        for case in ("loader-faults", "loader-a-faults", "kernel-faults", "loader-states", "loader-a-states",
                     "release-write", "release-write-cut-firmware", "release-write-cut-fcb",
                     "release-write-lost", "release-write-refused"):
            self.assertTrue(emulator.timed(case), case)

    def test_the_rest_are_not(self):
        for case in ("rollout", "loader-install", "kernel-install", "recovery-tftp", "auto-slot-a", "slot-a",
                     "release-tftp", "release-slot-a", "utility-tftp"):
            self.assertFalse(emulator.timed(case), case)

    def test_every_timed_name_is_a_case(self):
        from xzboot.rehearse import CASES
        self.assertLessEqual(set(emulator.TIMED_CASES), set(CASES))


class Start(unittest.TestCase):
    def argv(self, **named):
        args = Namespace(rom="rom", lease_wait=600, **named)
        return emulator.start_argv(args, "command", "run", "nand")

    def test_a_timed_case_asks_the_launcher_for_a_timed_start(self):
        self.assertIn("--timed", self.argv(timed=True))

    def test_another_does_not(self):
        self.assertNotIn("--timed", self.argv(timed=False))
        self.assertNotIn("--timed", self.argv())


class Load(unittest.TestCase):
    def test_the_reading_and_the_limit_are_the_lease_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            xs = fake_xs(directory, """echo '{"limit": 8.0, "load": 3.5, "processors": 8, "wait": 120}'""")
            self.assertEqual(emulator.host_load(xs), {"limit": 8.0, "load": 3.5, "processors": 8, "wait": 120})

    def test_no_reading_is_none(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(emulator.host_load(fake_xs(directory, "exit 1")))
            self.assertIsNone(emulator.host_load(Path(directory) / "absent"))

    def test_a_case_result_carries_the_load_at_its_start_and_end_and_the_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            (out / "a-case").mkdir()
            readings = iter([{"limit": 8.0, "load": 2.0, "processors": 8, "wait": 120},
                             {"limit": 8.0, "load": 9.25, "processors": 8, "wait": 120}])

            def case():
                result = {"case": "a-case", "status": "failed"}
                (out / "a-case/result.json").write_text(json.dumps(result))
                return result

            result = emulator.with_load(out, "a-case", case, read=lambda: next(readings))
            self.assertEqual((result["load_start"], result["load_end"], result["load_limit"]), (2.0, 9.25, 8.0))
            self.assertEqual(json.loads((out / "a-case/result.json").read_text()), result)

    def test_a_case_whose_machine_the_lease_refused_is_blocked_not_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            refused = {"case": "a-case", "status": "failed", "error": "BlockingIOError: shared emulator lease unavailable; see qemu.stderr"}
            self.assertEqual(emulator.with_load(directory, "a-case", lambda: refused, read=lambda: None)["status"], "blocked")
            trial = {"case": "a-faults", "status": "failed", "trials": [{"status": "passed"}, dict(refused)]}
            self.assertEqual(emulator.with_load(directory, "a-faults", lambda: trial, read=lambda: None)["status"], "blocked")
            failed = {"case": "a-case", "status": "failed", "error": "ValueError: loader delivery host timeout"}
            self.assertEqual(emulator.with_load(directory, "a-case", lambda: failed, read=lambda: None)["status"], "failed")

    def test_with_no_reading_the_result_says_so(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            result = emulator.with_load(out, "a-case", lambda: {"case": "a-case", "status": "passed"}, read=lambda: None)
            self.assertEqual((result["load_start"], result["load_end"]), (None, None))
            self.assertNotIn("load_limit", result)


if __name__ == "__main__":
    unittest.main()
