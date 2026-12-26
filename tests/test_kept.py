"""A chip image kept in the build store by its inputs' hashes: found again by the same inputs,
made again on a miss, never trusted when its bytes differ from its record."""
import json
import tempfile
import unittest
from pathlib import Path

from xzboot import kept

INPUTS = {"laid_out_chip": "a" * 64, "system_volume": "b" * 64, "kernel_a_fit": "c" * 64}


class Kept(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Path(self.directory.name) / "build"
        self.store.mkdir()
        self.image = Path(self.directory.name) / "start.img"
        self.image.write_bytes(b"\xff" * 4096 + b"cells" + b"\xff" * 4096)

    def tearDown(self):
        self.directory.cleanup()

    def test_the_key_is_the_inputs_whatever_their_order_and_moves_with_any_of_them(self):
        one = kept.key("start-chip", INPUTS)
        self.assertEqual(one, kept.key("start-chip", dict(reversed(list(INPUTS.items())))))
        self.assertNotEqual(one, kept.key("start-chip", INPUTS | {"system_volume": "d" * 64}))
        self.assertNotEqual(one, kept.key("other-chip", INPUTS))
        self.assertRegex(one, "^[0-9a-f]{64}$")

    def test_a_miss_is_none_and_writes_nothing(self):
        into = Path(self.directory.name) / "got.img"
        self.assertIsNone(kept.fetch(self.store, "start-chip", INPUTS, into))
        self.assertFalse(into.exists())
        self.assertEqual(list(self.store.iterdir()), [])

    def test_what_is_kept_comes_back_byte_for_byte_with_its_record(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"present": "0c45dcf8"})
        into = Path(self.directory.name) / "got.img"
        record = kept.fetch(self.store, "start-chip", INPUTS, into)
        self.assertEqual(into.read_bytes(), self.image.read_bytes())
        self.assertEqual(record, {"present": "0c45dcf8"})
        manifest = json.loads((self.store / "chip" / kept.key("start-chip", INPUTS) / "manifest.json").read_text())
        self.assertEqual((manifest["kind"], manifest["inputs"]), ("start-chip", INPUTS))
        self.assertEqual(manifest["image_sha256"], kept.sha256(self.image))

    def test_other_inputs_miss(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {})
        self.assertIsNone(kept.fetch(self.store, "start-chip", INPUTS | {"kernel_a_fit": "e" * 64}, Path(self.directory.name) / "got.img"))

    def test_an_entry_whose_bytes_differ_from_its_record_is_a_miss(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {})
        entry = self.store / "chip" / kept.key("start-chip", INPUTS)
        manifest = json.loads((entry / "manifest.json").read_text())
        (entry / "manifest.json").write_text(json.dumps(manifest | {"image_sha256": "0" * 64}))
        into = Path(self.directory.name) / "got.img"
        self.assertIsNone(kept.fetch(self.store, "start-chip", INPUTS, into))
        self.assertFalse(into.exists())

    def test_a_sound_entry_is_never_replaced(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 1})
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 2})          # the same bytes: left as it is
        into = Path(self.directory.name) / "got.img"
        self.assertEqual(kept.fetch(self.store, "start-chip", INPUTS, into), {"made": 1})
        self.image.write_bytes(b"other cells")
        with self.assertRaises(kept.Differs):
            kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 3})
        self.assertEqual(kept.fetch(self.store, "start-chip", INPUTS, into), {"made": 1})

    def test_an_entry_that_fails_its_manifest_is_replaced(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 1})
        entry = self.store / "chip" / kept.key("start-chip", INPUTS)
        manifest = json.loads((entry / "manifest.json").read_text())
        (entry / "manifest.json").write_text(json.dumps(manifest | {"image_sha256": "0" * 64}))
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 2})
        into = Path(self.directory.name) / "got.img"
        self.assertEqual(kept.fetch(self.store, "start-chip", INPUTS, into), {"made": 2})
        self.assertEqual([p.name for p in (self.store / "chip").iterdir()], [kept.key("start-chip", INPUTS)])

    def test_the_sha_of_a_sound_entry_and_none_without_one(self):
        self.assertEqual(kept.kept_sha256(self.store, "start-chip", INPUTS), (None, None))
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 1})
        self.assertEqual(kept.kept_sha256(self.store, "start-chip", INPUTS), (kept.sha256(self.image), {"made": 1}))


if __name__ == "__main__":
    unittest.main()
