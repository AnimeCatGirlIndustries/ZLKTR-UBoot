"""The machine's clock: what a guard counts on, what a start asks of the launcher, and a case's
result however it ends."""
import contextlib
import io
import json
import socket
import subprocess
import tempfile
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from xzboot import emulator, services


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
        with patch.object(emulator, "Qmp", lambda path: socket.getdefaulttimeout()):
            self.assertEqual(emulator.qmp_connect("qmp"), emulator.HUNG_HOST_SECONDS)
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


class ServicesTool(unittest.TestCase):
    """A loader or kernel-slot write by its services runner: here a shell."""
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "install.json"
        self.enterContext(patch.object(emulator, "_clock", lambda: 100.0))
        self.enterContext(patch.object(services, "PROJECT", self.out.parent))

    def run_tool(self, script, cut=None):
        with patch.object(services, "argv", lambda *a: ["sh", "-c", script]):
            return services.run(1, "slot", "install", "package", self.out, cut=cut)

    def test_its_result_is_what_it_wrote_and_its_words_are_in_the_log(self):
        self.assertEqual(self.run_tool(f"echo written; echo '{{\"done\": 13}}' >{self.out}"), {"done": 13})
        self.assertEqual(self.out.with_suffix(".log").read_text(), "written\n")

    def test_a_failure_names_the_log_and_is_a_status_where_one_is_meant(self):
        with self.assertRaisesRegex(ValueError, "slot install failed: see .*install.log"):
            self.run_tool("echo refused >&2; exit 3")
        self.assertEqual(self.run_tool("echo refused >&2; exit 3", cut=lambda: False), 3)
        self.assertEqual(self.out.with_suffix(".log").read_text(), "refused\n")

    def test_more_words_than_a_pipe_holds_do_not_stop_it(self):
        self.assertEqual(self.run_tool("head -c 300000 /dev/zero | tr '\\0' x", cut=lambda: False), 0)
        self.assertEqual(self.out.with_suffix(".log").stat().st_size, 300000)

    def test_a_cut_ends_it_with_its_connection(self):
        looks = iter([False, False])
        self.assertEqual(self.run_tool("echo one; sleep 60; echo two", cut=lambda: next(looks, True)), -9)
        self.assertEqual(self.out.with_suffix(".log").read_text(), "one\n")

    def test_its_records_go_to_the_case_s_store_and_never_the_machine_s(self):
        with patch.dict("os.environ", {"XS_STORE": "/the/machine/s"}):
            self.run_tool(f'echo "{{\\"store\\": \\"$XS_STORE\\"}}" >{self.out}')
        self.assertEqual(json.loads(self.out.read_text())["store"], str(self.out.parent / "xs-store"))


class Start(unittest.TestCase):
    def test_a_machine_that_does_not_start_leaves_no_clock(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(emulator, "start_argv", lambda *a: ["sh", "-c", "exit 1"]), \
                patch.object(emulator, "emu_command", lambda: "unused"), \
                patch.object(emulator, "_clock", lambda: 1.0):      # as an earlier machine that was not cleaned up would leave
            with self.assertRaisesRegex(RuntimeError, "xz-emu exited 1"), emulator.guest(Namespace(), None, Path(directory) / "case"):
                pass
            self.assertIsNone(emulator._clock)

    def test_a_machine_has_its_holder_s_name(self):
        for environment, name in (({}, "xz-uboot"), ({"ZLKTR_HOLDER": "a-session"}, "a-session")):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", environment), \
                    patch.object(emulator, "start_argv", lambda *a: ["sh", "-c", f'echo "$ZLKTR_HOLDER" >{directory}/holder; exit 1']), \
                    patch.object(emulator, "emu_command", lambda: "unused"):
                if not environment:
                    emulator.os.environ.pop("ZLKTR_HOLDER", None)
                with self.assertRaises(RuntimeError), emulator.guest(Namespace(), None, Path(directory) / "case"):
                    pass
                self.assertEqual((Path(directory) / "holder").read_text().strip(), name)

    def test_every_machine_starts_counted(self):
        argv = emulator.start_argv(Namespace(run=Namespace(captures=dict(rom="rom.bin"))), "zlktr-emu", "run", "nand.img")
        self.assertIn("--counted", argv)


class Monitor(unittest.TestCase):
    def connect(self, *answers):
        """A monitor whose machine says `answers`, one line each, after the greeting and the capabilities' answer."""
        with tempfile.TemporaryDirectory(dir="/tmp") as directory, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(f"{directory}/qmp")
            server.listen()
            with patch.object(emulator.Qmp, "_answer", lambda self: {}):
                qmp = emulator.Qmp(Path(directory) / "qmp")
            self.addCleanup(qmp.s.close)
            self.addCleanup(qmp.f.close)
            with server.accept()[0] as machine:
                machine.sendall(b"".join(answer + b"\n" for answer in answers))
        return qmp

    def test_an_answer_is_what_follows_the_events(self):
        qmp = self.connect(b'{"event": "RESET"}', b'{"return": 7}', b'{"error": {"desc": "no such property"}}')
        self.assertEqual(qmp._answer(), {"return": 7})
        self.assertEqual(qmp._answer(), {"error": {"desc": "no such property"}})

    def test_a_monitor_that_closed_is_an_error(self):
        with self.assertRaisesRegex(EOFError, "qmp closed"):
            self.connect()._answer()

    def test_a_refused_command_is_an_error_with_its_reason(self):
        qmp = self.connect()
        with patch.object(qmp, "f", Namespace(write=lambda data: None, close=lambda: None)), \
                patch.object(qmp, "_answer", lambda: {"error": {"desc": "no such property"}}), self.assertRaisesRegex(RuntimeError, "no such property"):
            qmp.cmd("qom-get")


class Launcher(unittest.TestCase):
    def test_a_report_names_the_launcher_s_sources_and_none_found_is_refused(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(emulator, "PROJECT", Path(directory)):
            with self.assertRaisesRegex(ValueError, "launcher"):
                emulator.launcher_sources()
            source = Path(directory) / "src/zlktr_emu/cli.py"
            source.parent.mkdir(parents=True)
            source.write_text("x")
            self.assertEqual(emulator.launcher_sources(), {"src/zlktr_emu/cli.py": emulator.sha256(source)})


class Cases(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_a_case_passes_when_nothing_in_it_failed_and_keeps_its_result(self):
        with emulator.Case(self.out, "a-case") as case:
            case.nand.write_bytes(b"cells")
            case.unchanged(case.keep("before.img"), "the boot")
        self.assertEqual(json.loads((self.out / "a-case/result.json").read_text()), dict(case="a-case", status="passed", steps=[]))
        self.assertFalse(case.run.path.exists())

    def test_a_failure_is_the_case_s_result_and_its_files_go(self):
        with emulator.Case(self.out, "a-case") as case:
            case.nand.write_bytes(b"cells")
            before = case.keep("before.img")
            case.nand.write_bytes(b"other")
            case.unchanged(before, "the boot")
        kept = json.loads((self.out / "a-case/result.json").read_text())
        self.assertEqual((kept["status"], kept["error"]), ("failed", "ValueError: the boot changed the chip"))
        self.assertFalse(case.run.path.exists())

    def test_an_interrupt_ends_the_run(self):
        with self.assertRaises(KeyboardInterrupt), emulator.Case(self.out, "a-case"):
            raise KeyboardInterrupt


class WriteGuard(unittest.TestCase):
    def test_only_the_named_pages_are_let_through(self):
        self.assertEqual(emulator.except_pages([(128, 191), (0, 63)]),
                         "clear;fail program 64-127 times=always;fail erase 64-127 times=always;"
                         "fail program 192-131071 times=always;fail erase 192-131071 times=always")
