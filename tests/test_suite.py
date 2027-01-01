"""A suite's start from its run file, and a campaign whose needed case failed."""
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from xzboot import installation, rehearse, runfile


class MissingInput(unittest.TestCase):
    def run_file(self, directory, rom=bytes(0x18000), volumes=("new", "installed")):
        """A run file whose inputs are all made here, and the named parts left out or wrong."""
        store = directory / "root"
        for name in ("tool", "kernel", "root"):
            (directory / name).mkdir()
        for volume in volumes:
            (store / volume).mkdir()
            (store / volume / "manifest.json").write_text("{}")
        text = f'[tools]\nemulator = "{directory}/tool"\nservices = "{directory}/tool"\n[loader]\nbuild = "{directory}/tool"\n'
        text += f'[stores]\nkernel = "{directory}/kernel"\nroot = "{store}"\n[rollout]\nsystem_volume = "new"\ninstalled_system_volume = "installed"\n'
        for name in runfile.CAPTURES:
            data = rom if name == "rom" else name.encode()
            if data is not None:
                (directory / name).write_bytes(data)
            text += f'[captures.{name}]\npath = "{directory}/{name}"\nsha256 = "{hashlib.sha256(data or b"").hexdigest()}"\n'
        path = directory / "run.toml"
        path.write_text(text)
        return runfile.Run(path)

    def suite(self, **inputs):
        """(the suite's exit status, its recorded status, what it printed)."""
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as said, \
                patch.object(rehearse, "verify_build", side_effect=ValueError("the build was reached")):
            out = Path(directory) / "out"
            args = Namespace(run=self.run_file(Path(directory), **inputs), seconds=90, out=out, only=None, build=Path(directory))
            status = rehearse.run(args)
            return status, json.loads((out / "result.json").read_text())["status"], said.getvalue()

    def test_a_missing_or_wrong_input_is_printed_and_fails_before_the_build_is_read(self):
        for inputs, why in ((dict(rom=None), "capture rom not found"), (dict(rom=b"short"), "expected 96 KiB ROM capture"),
                            (dict(volumes=("installed",)), "system volume new is not in the root store"),
                            (dict(volumes=("new",)), "system volume installed is not in the root store")):
            with self.subTest(why=why):
                status, recorded, said = self.suite(**inputs)
                self.assertEqual((status, recorded), (1, "failed"))
                self.assertIn("ERROR: ", said)
                self.assertIn(why, said)
                self.assertNotIn("the build was reached", said)

    def test_with_every_input_there_the_suite_goes_on_to_the_build(self):
        self.assertIn("the build was reached", self.suite()[2])


class NeededCase(unittest.TestCase):
    def test_a_campaign_ends_when_the_case_it_needs_failed(self):
        for campaign, runner, needed in (("fault_campaign", "run_case", "loader-install"), ("slot_faults", "slot_case", "kernel-install"),
                                         ("copy_faults", "copy_case", "loader-a-install")):
            with self.subTest(campaign=campaign), tempfile.TemporaryDirectory() as directory, \
                    patch.object(installation, runner, side_effect=ValueError("not installed")) as run:
                with self.assertRaisesRegex(ValueError, "must pass|not passed|failed"):
                    getattr(installation, campaign)(None, None, None, Path(directory))
                run.assert_called_once()
                self.assertEqual(json.loads((Path(directory) / needed / "result.json").read_text())["status"], "failed")


if __name__ == "__main__":
    unittest.main()
