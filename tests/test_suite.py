"""A suite's start from its run file, and which cases it runs."""
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from xzboot import runfile, suite


class MissingInput(unittest.TestCase):
    def run_file(self, directory, rom=bytes(0x18000), volumes=("new", "installed")):
        """A run file whose inputs are all made here, and the named parts left out or wrong."""
        store = directory / "root"
        for name in ("tool", "kernel", "root"):
            (directory / name).mkdir()
        (directory / "tool/u-boot-dtb.imx").write_bytes(b"")
        for volume in volumes:
            (store / volume).mkdir()
            (store / volume / "manifest.json").write_text("{}")
        text = f'[tools]\nemulator = "{directory}/tool"\nservices = "{directory}/tool"\n[loader]\nbuild = "{directory}/tool"\n'
        text += f'[stores]\nkernel = "{directory}/kernel"\nroot = "{store}"\n[rollout]\nsystem_volume = "new"\ninstalled_system_volume = "installed"\npresent = "{directory}/tool"\n'
        for name in runfile.CAPTURES:
            data = rom if name == "rom" else name.encode()
            if data is not None:
                (directory / name).write_bytes(data)
            text += f'[captures.{name}]\npath = "{directory}/{name}"\nsha256 = "{hashlib.sha256(data or b"").hexdigest()}"\n'
        path = directory / "run.toml"
        path.write_text(text)
        return runfile.Run(path)

    def start(self, **inputs):
        """(the suite's exit status, its recorded status, what it printed)."""
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as said, \
                patch.object(suite, "load_spec", side_effect=ValueError("the build was reached")):
            out = Path(directory) / "out"
            args = Namespace(spec=None, run=self.run_file(Path(directory), **inputs), seconds=90, out=out, only=None, build=Path(directory))
            status = suite.run(args)
            return status, json.loads((out / "result.json").read_text())["status"], said.getvalue()

    def test_a_missing_or_wrong_input_is_printed_and_fails_before_the_build_is_read(self):
        for inputs, why in ((dict(rom=None), "capture rom not found"), (dict(rom=b"short"), "expected 96 KiB ROM capture"),
                            (dict(volumes=("installed",)), "system volume new is not in the root store"),
                            (dict(volumes=("new",)), "system volume installed is not in the root store")):
            with self.subTest(why=why):
                status, recorded, said = self.start(**inputs)
                self.assertEqual((status, recorded), (1, "failed"))
                self.assertIn("ERROR: ", said)
                self.assertIn(why, said)
                self.assertNotIn("the build was reached", said)

    def test_copy_2_holds_what_copy_1_does_unless_the_run_file_says_another(self):
        with tempfile.TemporaryDirectory() as directory:
            run = self.run_file(Path(directory))
            self.assertEqual(run.present_second, run.present_build)
            (Path(directory) / "second").mkdir()
            run.path.write_text(run.path.read_text().replace("[rollout]\n", f'[rollout]\npresent_second = "{directory}/second"\n'))
            run = runfile.Run(run.path)
            self.assertEqual(run.present_second, (Path(directory) / "second").resolve())
            with self.assertRaisesRegex(ValueError, "the present loader is not published at .*second"):
                run.check()

    def test_with_every_input_there_the_suite_goes_on_to_the_build(self):
        self.assertIn("the build was reached", self.start()[2])


class Selection(unittest.TestCase):
    """A run of a suite whose cases are made here."""
    def run_suite(self, only=None, results=("passed", "passed")):
        ran = []
        cases = {name: lambda args, out, name, status=status: ran.append(name) or dict(case=name, status=status)
                 for name, status in zip(("one", "two"), results)}
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            (root / "reference").mkdir()
            (root / "reference/validation.json").write_text('{"suites": {"made": "old"}, "selected": {"made": ["older"]}}')
            (root / "manifest.json").write_text("{}")
            run = Namespace(path=root / "run.toml", report=lambda: dict(sha256="0"), check=lambda: None)
            args = Namespace(spec=None, run=run, seconds=90, out=root / "out", only=only, build=root, package_dir=root)
            with patch.object(suite, "ROOT", root), patch.object(suite, "SUITES", {"made": cases}), patch.object(suite.codec, "build", lambda: None), \
                    patch.object(suite, "load_spec", lambda *a: (None, dict(profile="made", target="emulator", artifacts=dict(initrd=dict(path="root", sha256="1"))))), \
                    patch.object(suite, "verify_build", lambda *a: {}), patch.object(suite, "verify_package", lambda *a: None), \
                    patch.object(suite, "depends_on", lambda args: dict(build_manifest_sha256="0", sources_sha256={}, emulator=dict(commit="0", build_record_sha256="0"))):
                status = suite.run(args)
            return status, ran, json.loads((root / "reference/validation.json").read_text())

    def test_a_full_pass_is_the_suite_s_entry_and_removes_what_was_selected(self):
        status, ran, index = self.run_suite()
        self.assertEqual((status, ran), (0, ["one", "two"]))
        self.assertEqual([c["case"] for c in index["suites"]["made"]["cases"]], ["one", "two"])
        self.assertEqual(index["suites"]["made"]["image"], dict(initrd="1"), "which image was run")
        self.assertEqual(index["selected"], {})

    def test_selected_cases_stand_beside_the_last_full_pass(self):
        status, ran, index = self.run_suite(only=["two"])
        self.assertEqual((status, ran, index["suites"]["made"], len(index["selected"]["made"])), (0, ["two"], "old", 2))

    def test_a_suite_ends_at_its_first_failed_case_and_records_nothing(self):
        status, ran, index = self.run_suite(results=("failed", "passed"))
        self.assertEqual((status, ran, index["suites"]["made"], index["selected"]["made"]), (1, ["one"], "old", ["older"]))

    def test_a_case_of_another_suite_is_refused(self):
        self.assertEqual(self.run_suite(only=["three"])[:2], (1, []))


if __name__ == "__main__":
    unittest.main()
