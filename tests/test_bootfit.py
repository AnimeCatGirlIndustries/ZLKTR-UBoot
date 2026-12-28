"""A whole boot-fit run on a machine that is not there: what it records and how it ends when what
was asked of the guest is not done."""
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xzboot import bootfit, emulator


class Run(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fit = self.directory / "boot.itb"
        self.fit.write_bytes(b"\xd0\x0d\xfe\xed")
        self.banner, self.gone = "SSH-2.0-dropbear", False
        self.command = SimpleNamespace(returncode=0, stdout="", stderr="")
        console = SimpleNamespace(until=lambda *a, **k: b"", data=b"Starting kernel ...\nLinux\n")

        @contextmanager
        def guest(framework, args, nand, directory, *rest, **options):
            directory.mkdir()
            yield console, SimpleNamespace(cmd=self.monitor), directory / "void.log"

        def sleep(seconds):
            self.now += 5
        for name, value in dict(guest=guest, load_framework=lambda tree: {}, unit_fixture=lambda *a: None, tftp_put=lambda *a: None,
                                ssh_banner=lambda *a: self.banner, hub_state=lambda qmp: {}, in_guest=lambda *a, **k: self.command,
                                ).items():
            self.enterContext(patch.object(bootfit, name, value))
        self.enterContext(patch.object(emulator, "_clock", lambda: self.now))
        self.enterContext(patch.object(bootfit.time, "sleep", sleep))

    def monitor(self, *a, **k):
        if self.gone and self.asked:
            raise ConnectionError("qmp closed")
        self.asked = True
        return 0

    def boot(self, **asked):
        self.asked = False
        run_file = SimpleNamespace(check=lambda: None, tools=dict(framework="tree"), captures=dict(rom="rom"))
        path, result = bootfit.boot_fit(self.fit, run_file, None, out=self.directory / "out", watch=30, **asked)
        self.assertEqual(json.loads(path.read_text())["status"], result["status"])
        return result

    def test_a_run_whose_guest_did_what_was_asked_is_done(self):
        self.assertEqual(self.boot(then=["true"])["status"], "done")

    def test_a_run_that_asked_nothing_is_done_without_ssh(self):
        self.banner = ""
        self.assertEqual(self.boot()["status"], "done")

    def test_what_was_not_done_fails_the_run_with_the_boot_s_records_kept(self):
        self.banner = ""
        result = self.boot(then=["true"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("SSH did not answer in the 30 s watched", result["error"])
        self.assertEqual((result["kernel_first_lines"], result["resets_during_watch"]), (["Starting kernel ...", "Linux"], 0))
        self.assertIn("host_times", result)

    def test_a_guest_that_went_away_under_a_command_still_leaves_the_reason(self):
        self.gone = True
        self.command = SimpleNamespace(returncode=255, stdout="", stderr="closed by remote host")
        result = self.boot(then=["poweroff"])
        self.assertEqual((result["status"], result["error"]), ("failed", "ConnectionError: qmp closed"))
        self.assertIn("poweroff: closed by remote host", result["unmet"])


if __name__ == "__main__":
    unittest.main()
