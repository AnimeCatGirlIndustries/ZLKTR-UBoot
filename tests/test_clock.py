"""The machine's clock: what a guard counts on, what a start asks of the launcher, and a case's
result when its machine was refused."""
import contextlib
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from xzboot import bootfit, emulator, installation, rehearse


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

    def test_a_hold_ends_when_the_machine_s_clock_is_there_and_not_before(self):
        self.clocks.host_now += 1000
        self.clocks.machine_now += 29
        self.assertTrue(self.guard.short())
        self.clocks.machine_now += 1
        self.assertFalse(self.guard.short())

    def test_a_hold_on_a_machine_whose_clock_stands_is_an_error_at_the_host_bound(self):
        self.clocks.machine_now += 12
        self.clocks.host_now += emulator.HUNG_HOST_SECONDS
        with self.assertRaisesRegex(ValueError, "moved 12.0 s of 30 .*stopped or hung"):
            self.guard.short()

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

    class Process:
        returncode = None

        def poll(self):
            return self.returncode

    def setUp(self):
        self.qmp, self.process, self.clocks = self.Qmp(), self.Process(), Clocks()
        self.read = emulator.monitor_clock(self.qmp, self.process, host=self.clocks.host)

    def test_the_clock_is_the_machine_s_clock_ns_read_no_oftener_than_its_period(self):
        self.assertEqual(self.read(), 2.0)
        self.qmp.ns = 3_000_000_000
        self.assertEqual((self.read(), self.qmp.reads), (2.0, 1))
        self.clocks.host_now += emulator.CLOCK_READ_SECONDS
        self.assertEqual((self.read(), self.qmp.reads), (3.0, 2))

    def test_an_emulator_that_exited_ends_a_wait_at_once_by_name(self):
        guard = emulator.Guard(30, clock=self.read, host=self.clocks.host)
        self.process.returncode = -9
        for look in (guard.passed, guard.short):
            with self.assertRaisesRegex(emulator.MachineGone, "the emulator exited with -9"):
                look()

    def test_a_monitor_that_fails_is_an_error_and_not_a_clock_that_stands(self):
        self.read()
        self.qmp.broken = True
        self.clocks.host_now += 1
        with self.assertRaisesRegex(emulator.MachineGone, "no clock: OSError: monitor closed"):
            self.read()

    def test_an_answer_is_waited_for_up_to_the_host_bound(self):
        before = socket.getdefaulttimeout()
        framework = {"monitor": Namespace(Qmp=lambda path: socket.getdefaulttimeout())}
        self.assertEqual(emulator.qmp_connect(framework, "qmp"), emulator.HUNG_HOST_SECONDS)
        self.assertEqual(socket.getdefaulttimeout(), before)


class Running(unittest.TestCase):
    """A machine is running: its clock is the one set by hand, and each sleep moves it."""
    def setUp(self):
        self.now, self.step = 100.0, 1.0
        self.enterContext(patch.object(emulator, "_clock", lambda: self.now))
        self.enterContext(patch.object(emulator.time, "sleep", self.sleep))

    def sleep(self, seconds):
        self.now += self.step


class Waits(Running):
    def test_a_hold_checks_as_it_waits_and_once_more_when_the_seconds_are_up(self):
        looks = []
        emulator.machine_wait(3, check=lambda: looks.append(self.now))
        self.assertEqual(looks, [100.0, 101.0, 102.0, 103.0])

    def test_a_failed_check_at_the_end_of_a_hold_is_not_missed(self):
        def check():
            if self.now >= 103:
                raise ValueError("reset")
        with self.assertRaisesRegex(ValueError, "reset"):
            emulator.machine_wait(3, check=check)

    def test_a_hold_with_no_machine_is_an_error(self):
        with patch.object(emulator, "_clock", None), self.assertRaisesRegex(ValueError, "no machine is running"):
            emulator.machine_wait(3)

    def test_a_hold_on_a_standing_clock_ends_at_the_host_bound(self):
        self.step = 0
        with patch.object(emulator, "HUNG_HOST_SECONDS", 0), self.assertRaisesRegex(ValueError, "stopped or hung"):
            emulator.machine_wait(3)

    def process(self, polls):
        left = [None] * polls + [0]
        return Namespace(poll=lambda: left.pop(0) if len(left) > 1 else left[0])

    def test_a_host_process_is_waited_for_until_it_ends(self):
        self.assertEqual(emulator.guarded(self.process(4), 30, "the write").spent(), 4)

    def test_a_host_process_past_its_seconds_is_an_error_by_name(self):
        with self.assertRaisesRegex(ValueError, "the write: not done in 3 s of the machine's clock"):
            emulator.guarded(self.process(100), 3, "the write")

    def test_a_stop_ends_the_wait_with_the_process_running(self):
        process = self.process(100)
        emulator.guarded(process, 30, "the write", stop=lambda: self.now >= 102)
        self.assertEqual((self.now, process.poll()), (102.0, None))

    def test_a_wait_for_a_machine_that_is_gone_ends_at_once(self):
        def gone():
            raise emulator.MachineGone("the emulator exited with -9")
        with patch.object(emulator, "_clock", gone), self.assertRaises(emulator.MachineGone):
            emulator.guarded(self.process(100), 30, "the write")


class Answered(Running):
    def machine(self, *answers):
        left = list(answers)
        return Namespace(ssh=lambda command: left.pop(0) if len(left) > 1 else left[0])

    def test_a_connection_that_failed_is_made_again(self):
        self.assertEqual(emulator.answered(self.machine((255, ""), (255, ""), (0, "up\n")), "true"), (0, "up"))
        self.assertEqual(self.now, 102)

    def test_a_command_s_own_failure_is_its_answer(self):
        self.assertEqual(emulator.answered(self.machine((1, "no such file")), "cat x"), (1, "no such file"))

    def test_a_guest_that_never_answers_is_an_error_at_the_guard(self):
        with self.assertRaisesRegex(ValueError, "no answer over SSH in 5 s of the machine's clock: cat x"):
            emulator.answered(self.machine((255, "")), "cat x", seconds=5)


class Runners(unittest.TestCase):
    """Real host processes, the machine's clock standing for them unless a test moves it."""
    def setUp(self):
        self.now = 100.0
        self.enterContext(patch.object(emulator, "_clock", lambda: self.now))
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "runner.log"

    def test_a_runner_left_at_a_line_is_ended_and_leaves_what_it_said(self):
        with emulator.runner(["sh", "-c", "echo staged; echo 'Verified step 0: x'; sleep 60"], self.log) as run:
            self.assertTrue(any(line.startswith("Verified step 0:") for line in run.lines(5, "the write")))
        self.assertEqual(run.process.returncode, -9)
        self.assertEqual(self.log.read_text(), "staged\nVerified step 0: x\n")

    def test_a_runner_that_ends_by_itself_keeps_its_reason_and_status(self):
        with emulator.runner(["sh", "-c", "echo refused: the deck runs; exit 1"], self.log) as run:
            self.assertEqual(list(run.lines(5, "the write")), ["refused: the deck runs\n"])
            run.process.wait()
        self.assertEqual((run.process.returncode, self.log.read_text()), (1, "refused: the deck runs\n"))

    def test_a_silent_runner_is_an_error_at_the_machine_s_seconds_and_keeps_its_log(self):
        with self.assertRaisesRegex(ValueError, "the write: silent for 5 s of the machine's clock"):
            with emulator.runner(["sh", "-c", "echo one; sleep 60"], self.log) as run:
                for _ in run.lines(5, "the write"):
                    self.clock_moves_on_the_next_look()
        self.assertEqual(self.log.read_text(), "one\n")

    def clock_moves_on_the_next_look(self):
        looks = iter([100.0])
        self.enterContext(patch.object(emulator, "_clock", lambda: next(looks, 105.0)))

    def test_a_failure_in_the_block_ends_the_runner_and_keeps_the_log(self):
        with self.assertRaisesRegex(ValueError, "not held"):
            with emulator.runner(["sh", "-c", "echo one; sleep 60"], self.log) as run:
                next(run.lines(5, "the write"))
                raise ValueError("not held")
        self.assertEqual((run.process.returncode, self.log.read_text()), (-9, "one\n"))

    def test_a_program_being_started_as_the_runner_is_ended_does_not_live_on(self):
        for _ in range(20):         # left right after a line, as the shell starts its next program
            with emulator.runner(["sh", "-c", "echo one; sleep 60; echo two"], self.log) as run:
                next(run.lines(5, "the write"))
            self.assertFalse(run.reader.is_alive())
            with self.assertRaises(OSError):
                emulator.os.killpg(run.process.pid, 0)

    def test_a_program_of_the_runner_s_that_outlives_it_is_ended_with_the_group(self):
        with patch.object(emulator, "REAP_SECONDS", 1), emulator.runner(["sh", "-c", "sleep 60 & echo $!; exit 0"], self.log) as run:
            child = next(run.lines(5, "the write")).strip()
            run.process.wait()
            run.reader.join(0)
        deadline = time.monotonic() + 30
        while subprocess.run(["ps", "-o", "stat=", "-p", child], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z"):
            self.assertLess(time.monotonic(), deadline, "the runner's program is still running")
            time.sleep(0.05)
        self.assertFalse(run.reader.is_alive())


class RunThrough(unittest.TestCase):
    """A loader or kernel-slot write by its services runner."""
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "install.json"
        self.enterContext(patch.object(emulator, "_clock", lambda: 100.0))
        self.enterContext(patch.object(installation, "runner_env", lambda out: None))

    def run_through(self, script, stop=lambda: False, check=True):
        with patch.object(installation, "XS", self.out.parent / "a/b/xs"):
            return installation.run_through(["sh", "-c", script], self.out, 30, "loader install", stop, check)

    def test_its_result_is_what_it_wrote_and_its_words_are_in_the_log(self):
        self.assertEqual(self.run_through(f"echo written; echo '{{\"done\": 13}}' >{self.out}"), {"done": 13})
        self.assertEqual(self.out.with_suffix(".log").read_text(), "written\n")

    def test_a_failure_names_the_log_and_is_a_status_without_check(self):
        with self.assertRaisesRegex(ValueError, "loader install failed: see .*install.log"):
            self.run_through("echo refused >&2; exit 3")
        self.assertEqual(self.run_through("echo refused >&2; exit 3", check=False), {"returncode": 3})
        self.assertEqual(self.out.with_suffix(".log").read_text(), "refused\n")

    def test_more_words_than_a_pipe_holds_do_not_stop_it(self):
        self.assertEqual(self.run_through("head -c 300000 /dev/zero | tr '\\0' x", check=False), {"returncode": 0})
        self.assertEqual(self.out.with_suffix(".log").stat().st_size, 300000)

    def test_a_stop_ends_it_with_its_connection(self):
        looks = iter([False, False])
        done = self.run_through("echo one; sleep 60; echo two", stop=lambda: next(looks, True), check=False)
        self.assertEqual((done["returncode"], self.out.with_suffix(".log").read_text()), (-9, "one\n"))


class BootFit(unittest.TestCase):
    """boot-fit's own waits: each look at the machine's clock moves it by `step`."""
    def setUp(self):
        self.now, self.step = 100.0, 0.0
        self.enterContext(patch.object(emulator, "_clock", self.look))
        self.enterContext(patch.object(bootfit, "POLL_SECONDS", 0.05))

    def look(self):
        self.now += self.step
        return self.now

    def test_a_file_is_sent_whole_to_a_command_slower_than_a_look(self):
        data = bytes(range(256)) * 4096         # more than a pipe holds: part of it is unsent at the first look
        done = bootfit.in_guest(["sh", "-c", "sleep 0.3; wc -c; echo late >&2; exit 3"], data=data)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (3, str(len(data)), "late\n"))

    def test_a_command_past_its_seconds_is_ended_and_named(self):
        self.step = 2.0
        with self.assertRaisesRegex(ValueError, "not done in 5 s of the machine's clock: sleep 60"):
            bootfit.in_guest(["sh", "-c", "sleep 60"], seconds=5)

    def store(self, *programs):
        """store_file run by a shell that has only `programs`."""
        with tempfile.TemporaryDirectory() as directory:
            tools = Path(directory) / "bin"
            tools.mkdir()
            for name in ("cat", "chmod", *programs):
                tool = tools / name
                tool.write_text(f'#!/bin/sh\necho "{name}-digest  $1"\n') if name in programs else tool.symlink_to(f"/bin/{name}")
                if name in programs:
                    tool.chmod(0o755)
            stored = Path(directory) / "file"
            done = subprocess.run(["/bin/sh", "-c", bootfit.store_file(stored)], input=b"bytes", capture_output=True, env={"PATH": str(tools)})
            self.assertEqual(stored.read_bytes(), b"bytes")
            return done.returncode, done.stdout.decode().split(" ")[0].strip(), done.stderr.decode().strip()

    def test_a_stored_file_is_hashed_with_what_the_image_has_and_no_which(self):
        self.assertEqual(self.store("sha256sum", "md5sum"), (0, "sha256:sha256sum-digest", ""))
        self.assertEqual(self.store("md5sum"), (0, "md5:md5sum-digest", ""))
        self.assertEqual(self.store(), (1, "", "no hash program"))

    def ask(self, ssh, stage=(), then=()):
        """ask_guest with `ssh`, a shell program standing for ssh that gets the guest's command as $1."""
        result = {}
        try:
            bootfit.ask_guest(["sh", "-c", ssh, "ssh"], stage, then, result)
        except ValueError as exc:
            return result, str(exc)
        return result, None

    # The guest's shell: its /tmp is the test's, and it has only cat, chmod and a real SHA-256.
    GUEST = 'sha256sum() { shasum -a 256 "$@"; }; eval "$(printf %s "$1" | sed "s|/tmp/|$PWD/|g")"'

    def staged(self, name, data=b"bytes"):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(contextlib.chdir(directory))
        (directory / "from").mkdir()
        (directory / "from" / name).write_bytes(data)
        return directory / "from" / name

    def test_a_file_is_staged_whole_and_the_command_then_run(self):
        path = self.staged("a b")
        result, unmet = self.ask(self.GUEST, [path], ["cat '/tmp/a b'"])
        self.assertIsNone(unmet)
        self.assertEqual((result["staged"][0]["matches"], result["then"][0]["out"]), (True, ["bytes"]))

    def test_an_altered_file_is_named_and_no_command_run(self):
        path = self.staged("a")
        result, unmet = self.ask(self.GUEST.replace("sha256sum() {", "sha256sum() { echo x >>$1;"), [path], ["true"])
        self.assertIn("a arrived altered: sha256:", unmet)
        self.assertEqual((result["staged"][0]["matches"], "then" in result), (False, False))

    def test_a_file_that_cannot_be_stored_or_a_login_refused_fails_with_the_reason(self):
        path = self.staged("a")
        for ssh in ("echo 'No space left' >&2; exit 1", "echo 'No space left' >&2; exit 255"):
            result, unmet = self.ask(ssh, [path], ["true"])
            self.assertEqual((unmet, "then" in result), ("a was not stored and hashed in the guest: No space left", False))

    def test_a_command_that_was_not_run_is_an_error_and_its_own_failure_is_not(self):
        self.assertIsNone(self.ask("exit 3", then=["true"])[1])
        result, unmet = self.ask("echo 'Permission denied' >&2; exit 255", then=["reboot"])
        self.assertEqual((unmet, result["then"][0]["rc"]), ("the command was not run in the guest, or its connection was lost: reboot: Permission denied", 255))

    def test_reads_that_fail_with_nothing_asked_are_only_recorded(self):
        self.assertEqual(self.ask("exit 255"), ({"inside": {"rc": 255, "out": [], "err": ""}}, None))

    def test_ssh_that_never_answers_fails_only_a_run_that_asked_something_of_it(self):
        result = {"ssh_banner": ""}
        self.assertIsNone(bootfit.unmet_inside(1, (), (), 90, result))
        for asked in ((["file"], ()), ((), ["true"])):
            self.assertIn("SSH did not answer in the 90 s watched", str(bootfit.unmet_inside(1, *asked, 90, result)))
        self.assertEqual(result, {"ssh_banner": ""})

    def test_a_watch_too_short_for_ssh_is_refused_before_anything_starts(self):
        path = self.staged("a.itb", b"\xd0\x0d\xfe\xed")
        with self.assertRaisesRegex(ValueError, "need a longer --watch than 20 s"):
            bootfit.boot_fit(path, None, None, out=path.parent / "out", watch=20, then=["true"])
        self.assertFalse((path.parent / "out").exists())

    def test_a_connection_is_never_shared(self):
        self.assertEqual(bootfit.guest_ssh(2222)[:5], ["ssh", "-S", "none", "-p", "2222"])

    def stub(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        stub = bootfit.Stub.__new__(bootfit.Stub)
        stub.s, stub.buffer = ours, b""
        return stub, theirs

    def test_a_breakpoint_s_stop_may_come_after_many_looks_and_in_pieces(self):
        stub, theirs = self.stub()
        theirs.sendall(b"+$T05")
        later = threading.Timer(0.3, theirs.sendall, [b"thread:1;#00"])
        later.start()
        self.addCleanup(later.join)
        self.assertEqual(stub._read_packet(30), "T05thread:1;")

    def test_a_stub_that_does_not_answer_is_an_error_at_the_machine_s_seconds(self):
        self.step = 2.0
        with self.assertRaisesRegex(ValueError, "the debugger stub did not answer in 5 s of the machine's clock"):
            self.stub()[0]._read_packet(5)


class Start(unittest.TestCase):
    def test_a_machine_the_lease_refused_leaves_no_clock(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(emulator, "start_argv", lambda *a: ["sh", "-c", "exit 75"]), \
                patch.object(emulator, "emu_command", lambda: "unused"), \
                patch.object(emulator, "_clock", lambda: 1.0):      # as an earlier machine that was not cleaned up would leave
            with self.assertRaises(BlockingIOError), emulator.guest({}, Namespace(lease_wait=0), None, Path(directory) / "case"):
                pass
            self.assertIsNone(emulator._clock)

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


class Launcher(unittest.TestCase):
    def test_a_report_names_the_launcher_s_sources_and_none_found_is_refused(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(emulator, "emu", lambda: Path(directory)):
            with self.assertRaisesRegex(ValueError, "launcher"):
                emulator.launcher_sources()
            source = Path(directory) / "src/zlktr_emu/cli.py"
            source.parent.mkdir(parents=True)
            source.write_text("x")
            self.assertEqual(emulator.launcher_sources(), {"src/zlktr_emu/cli.py": emulator.sha256(source)})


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
