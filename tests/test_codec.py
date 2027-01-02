"""The page codec is built from the emulator project the run file names."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xzboot import codec, emulator


class Build(unittest.TestCase):
    def test_it_is_compiled_from_the_named_project_s_source(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "machine").mkdir()
            (project / "machine/bch.c").touch()
            (project / "cc").write_text(f'#!/bin/sh\necho "$@" >{directory}/said\n')
            (project / "cc").chmod(0o755)
            with patch.object(emulator, "PROJECT", project), patch.object(codec, "TOOL", project / "host/nandpack"), \
                    patch.dict("os.environ", HOSTCC=str(project / "cc")):
                self.assertEqual(codec.build(), project / "host/nandpack")
            self.assertIn(f"{project}/machine/bch.c", (project / "said").read_text())


if __name__ == "__main__":
    unittest.main()
