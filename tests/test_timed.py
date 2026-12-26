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
    def test_every_timed_case_is_a_case_and_the_lost_connection_is_recovery_s(self):
        from xzboot import rehearse
        for case in emulator.TIMED_CASES:
            self.assertIn(case, rehearse.CASES, case)
        self.assertIn("loader-install-lost", rehearse.RECOVERY_CASES)
        self.assertIn("release-write-admitted", rehearse.RECOVERY_CASES)
        self.assertNotIn("release-write-lost", rehearse.CASES)

    def test_the_power_cut_families_and_the_release_image_captures_are_timed(self):
        for case in ("loader-faults", "loader-a-faults", "kernel-faults", "loader-states", "loader-a-states",
                     "release-write", "release-write-cut-firmware", "release-write-cut-fcb",
                     "release-write-admitted", "release-write-refused"):
            self.assertTrue(emulator.timed(case), case)

    def test_the_rest_are_not(self):
        for case in ("rollout", "loader-install", "loader-install-lost", "kernel-install", "recovery-tftp", "auto-slot-a", "slot-a",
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
            self.assertEqual(emulator.with_load(directory, "a-case", lambda: dict(refused), read=lambda: None)["status"], "blocked")
            failed = {"case": "a-case", "status": "failed", "error": "ValueError: loader delivery host timeout"}
            self.assertEqual(emulator.with_load(directory, "a-case", lambda: failed, read=lambda: None)["status"], "failed")

    def test_a_campaign_with_a_refused_trial_is_blocked_and_so_is_the_trial(self):
        with tempfile.TemporaryDirectory() as directory:
            def campaign():
                trials = [emulator.with_load(directory, "t-1", lambda: {"status": "passed"}, read=lambda: None),
                          emulator.with_load(directory, "t-2", lambda: {"status": "failed", "error": "BlockingIOError: held"}, read=lambda: None)]
                return {"case": "a-faults", "status": "failed", "trials": trials}
            result = emulator.with_load(directory, "a-faults", campaign, read=lambda: None)
            self.assertEqual((result["status"], result["trials"][1]["status"]), ("blocked", "blocked"))
            self.assertEqual(json.loads((Path(directory) / "a-faults/result.json").read_text()), result)
            self.assertEqual(json.loads((Path(directory) / "t-2/result.json").read_text())["status"], "blocked")

    def test_a_case_that_raises_still_has_a_result_and_its_readings(self):
        with tempfile.TemporaryDirectory() as directory:
            reading = {"limit": 8.0, "load": 9.0, "processors": 8, "wait": 120}

            def raises():
                raise ValueError("capture host timeout")

            def refused():
                raise BlockingIOError("shared emulator lease unavailable")

            result = emulator.with_load(directory, "a-case", raises, read=lambda: reading)
            self.assertEqual((result["status"], result["error"], result["load_end"]), ("failed", "ValueError: capture host timeout", 9.0))
            self.assertEqual(emulator.with_load(directory, "b-case", refused, read=lambda: reading)["status"], "blocked")

    def test_a_needed_case_starts_as_itself_and_its_refusal_blocks_the_one_that_needs_it(self):
        with tempfile.TemporaryDirectory() as directory:
            args = Namespace(timed=True)
            seen = []

            def install():
                seen.append(args.timed)
                return {"case": "loader-install", "status": "passed"}

            emulator.prerequisite(args, directory, "loader-install", install)
            self.assertEqual((seen, args.timed), ([False], True))
            with self.assertRaises(BlockingIOError):
                emulator.prerequisite(args, directory, "loader-install", lambda: {"status": "failed", "error": "BlockingIOError: held"})
            self.assertTrue(args.timed)

    def test_with_no_reading_the_result_says_so(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            result = emulator.with_load(out, "a-case", lambda: {"case": "a-case", "status": "passed"}, read=lambda: None)
            self.assertEqual((result["load_start"], result["load_end"]), (None, None))
            self.assertNotIn("load_limit", result)


if __name__ == "__main__":
    unittest.main()
