"""The machine's clock: what a guard counts on, what a start asks of the launcher, and a case's
result when its machine was refused."""
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from xzboot import emulator, rehearse


class Clocks:
    """A machine's clock and the host's, each moved by hand."""
    def __init__(self):
        self.machine_now, self.host_now = 100.0, 5000.0

    def machine(self):
        return self.machine_now

    def host(self):
        return self.host_now


class Guards(unittest.TestCase):
    def setUp(self):
        self.clocks = Clocks()
        self.guard = emulator.Guard(30, clock=self.clocks.machine, host=self.clocks.host)

    def test_a_guard_counts_the_machine_s_clock_and_not_the_host_s(self):
        self.clocks.host_now += 1000        # a host busy with other work: the machine barely ran
        self.clocks.machine_now += 29
        self.assertFalse(self.guard.passed())
        self.clocks.machine_now += 1
        self.assertTrue(self.guard.passed())
        self.assertIn("30 s of the machine's clock", self.guard.said())

    def test_a_machine_whose_clock_stands_is_ended_by_the_host_bound(self):
        self.clocks.host_now += emulator.HUNG_HOST_SECONDS - 1
        self.assertFalse(self.guard.passed())
        self.clocks.host_now += 1
        self.assertTrue(self.guard.passed())
        self.assertIn("stopped or hung", self.guard.said())

    def test_with_no_machine_running_the_seconds_are_the_host_s(self):
        self.assertIsNone(emulator._clock)
        guard = emulator.Guard(30, host=self.clocks.host)
        self.clocks.host_now += 30
        self.assertTrue(guard.passed())
        with self.assertRaisesRegex(ValueError, "no machine is running"):
            emulator.machine_seconds()


class MonitorClock(unittest.TestCase):
    class Qmp:
        def __init__(self):
            self.ns, self.reads, self.broken = 2_000_000_000, 0, False

        def cmd(self, command, path, property):
            assert (command, path, property) == ("qom-get", "/machine", "clock-ns")
            self.reads += 1
            if self.broken:
                raise OSError("monitor closed")
            return self.ns

    def test_the_clock_is_the_machine_s_clock_ns_read_no_oftener_than_its_period(self):
        qmp, clocks = self.Qmp(), Clocks()
        read = emulator.monitor_clock(qmp, host=clocks.host)
        self.assertEqual(read(), 2.0)
        qmp.ns = 3_000_000_000
        self.assertEqual((read(), qmp.reads), (2.0, 1))
        clocks.host_now += emulator.CLOCK_READ_SECONDS
        self.assertEqual((read(), qmp.reads), (3.0, 2))

    def test_a_monitor_that_stops_answering_leaves_the_last_reading(self):
        qmp, clocks = self.Qmp(), Clocks()
        read = emulator.monitor_clock(qmp, host=clocks.host)
        read()
        qmp.broken = True
        clocks.host_now += 1
        self.assertEqual(read(), 2.0)


class Start(unittest.TestCase):
    def test_every_machine_starts_counted_and_none_timed_or_sole(self):
        args = Namespace(rom="rom.bin", lease_wait=600)
        argv = emulator.start_argv(args, "zlktr-emu", "run", "nand.img")
        self.assertIn("--counted", argv)
        self.assertNotIn("--timed", argv)
        self.assertNotIn("--sole", argv)

    def test_the_lost_connection_is_recovery_s_case(self):
        self.assertIn("loader-install-lost", rehearse.RECOVERY_CASES)
        self.assertIn("release-write-admitted", rehearse.RECOVERY_CASES)
        self.assertNotIn("release-write-lost", rehearse.CASES)


class Recorded(unittest.TestCase):
    def test_a_case_result_is_written_as_its_result_json(self):
        with tempfile.TemporaryDirectory() as directory:
            result = emulator.recorded(directory, "a-case", lambda: {"case": "a-case", "status": "passed"})
            self.assertEqual(result["status"], "passed")
            self.assertIn('"passed"', (Path(directory) / "a-case/result.json").read_text())
            self.assertNotIn("load_start", result)

    def test_a_case_whose_machine_the_lease_refused_is_blocked_not_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            refused = {"case": "a-case", "status": "failed", "error": "BlockingIOError: shared emulator lease unavailable; see qemu.stderr"}
            self.assertEqual(emulator.recorded(directory, "a-case", lambda: dict(refused))["status"], "blocked")
            failed = {"case": "a-case", "status": "failed", "error": "ValueError: loader install failed"}
            self.assertEqual(emulator.recorded(directory, "a-case", lambda: failed)["status"], "failed")

    def test_a_campaign_with_a_refused_trial_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            def campaign():
                trials = [emulator.recorded(directory, "t-1", lambda: {"status": "passed"}),
                          emulator.recorded(directory, "t-2", lambda: {"status": "failed", "error": "BlockingIOError: held"})]
                return {"case": "a-faults", "status": "failed", "trials": trials}
            self.assertEqual(emulator.recorded(directory, "a-faults", campaign)["status"], "blocked")

    def test_a_case_that_raises_still_has_a_result(self):
        with tempfile.TemporaryDirectory() as directory:
            def raises():
                raise ValueError("loader install: not done")

            def refused():
                raise BlockingIOError("held")
            result = emulator.recorded(directory, "a-case", raises)
            self.assertEqual((result["status"], result["error"]), ("failed", "ValueError: loader install: not done"))
            self.assertEqual(emulator.recorded(directory, "b-case", refused)["status"], "blocked")

    def test_a_needed_case_s_refusal_blocks_the_one_that_needs_it(self):
        with tempfile.TemporaryDirectory() as directory:
            args = Namespace()
            self.assertEqual(emulator.prerequisite(args, directory, "loader-install", lambda: {"status": "passed"})["status"], "passed")
            with self.assertRaises(BlockingIOError):
                emulator.prerequisite(args, directory, "loader-install", lambda: {"status": "failed", "error": "BlockingIOError: held"})


if __name__ == "__main__":
    unittest.main()
