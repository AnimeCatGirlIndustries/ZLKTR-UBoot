"""A chip image kept in the build store by its inputs' hashes: found again by the same inputs,
made again on a miss, never trusted when its bytes differ from its record."""
import hashlib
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
        self.assertEqual([p.name for p in (self.store / "chip").iterdir() if p.name != ".lock"], [kept.key("start-chip", INPUTS)])

    def test_the_sha_of_a_sound_entry_and_none_without_one(self):
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS), (None, None))
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 1})
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS), (kept.sha256(self.image), {"made": 1}))

    def test_an_error_reading_a_sound_entry_is_raised_and_the_entry_stands(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 1})
        real = kept.gzip.open

        def no_space(*args, **named):
            raise OSError(28, "No space left on device")

        kept.gzip.open = no_space
        try:
            with self.assertRaises(OSError):
                kept.held(self.store, "start-chip", INPUTS)
            with self.assertRaises(OSError):
                kept.fetch(self.store, "start-chip", INPUTS, Path(self.directory.name) / "got.img")
        finally:
            kept.gzip.open = real
        self.assertFalse((Path(self.directory.name) / "got.img.partial").exists())
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS), (kept.sha256(self.image), {"made": 1}))

    def test_two_keeps_at_once_leave_one_entry_and_the_other_bytes_are_refused(self):
        import threading
        other = Path(self.directory.name) / "other.img"
        other.write_bytes(b"other cells")
        gate, results = threading.Barrier(2), {}
        real = kept.locked

        def together(parent):
            try:
                gate.wait(timeout=5)                      # both have packed their entry before either looks
            except threading.BrokenBarrierError:
                pass
            return real(parent)

        def run(name, image):
            try:
                kept.keep(self.store, "start-chip", INPUTS, image, {"by": name})
                results[name] = "kept"
            except kept.Differs:
                results[name] = "differs"

        kept.locked = together
        try:
            threads = [threading.Thread(target=run, args=("a", self.image)), threading.Thread(target=run, args=("b", other))]
            [t.start() for t in threads]
            [t.join() for t in threads]
        finally:
            kept.locked = real
        self.assertEqual(sorted(results.values()), ["differs", "kept"])
        winner = next(name for name, said in results.items() if said == "kept")
        digest, record = kept.held(self.store, "start-chip", INPUTS)
        self.assertEqual(record, {"by": winner})
        self.assertEqual(digest, kept.sha256(self.image if winner == "a" else other))
        self.assertEqual([p.name for p in (self.store / "chip").iterdir() if not p.name.startswith(".lock")], [kept.key("start-chip", INPUTS)])

    def test_what_a_killed_keep_left_is_swept_once_old(self):
        import os
        chip = self.store / "chip"
        (chip / ".making-old").mkdir(parents=True)
        (chip / ".unsound-new").mkdir()
        os.utime(chip / ".making-old", (0, 0))
        kept.keep(self.store, "start-chip", INPUTS, self.image, {})
        self.assertFalse((chip / ".making-old").exists())
        self.assertTrue((chip / ".unsound-new").exists())


    def test_a_name_that_vanishes_under_the_sweep_does_not_fail_the_keep(self):
        chip = self.store / "chip"
        chip.mkdir()
        real = Path.iterdir

        def with_a_ghost(directory):
            return list(real(directory)) + [directory / ".making-gone"]

        Path.iterdir = with_a_ghost
        try:
            kept.keep(self.store, "start-chip", INPUTS, self.image, {})
        finally:
            Path.iterdir = real
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS)[0], kept.sha256(self.image))

    def test_an_entry_without_a_record_is_unsound(self):
        kept.keep(self.store, "start-chip", INPUTS, self.image, {"made": 1})
        entry = self.store / "chip" / kept.key("start-chip", INPUTS)
        manifest = json.loads((entry / "manifest.json").read_text())
        (entry / "manifest.json").write_text(json.dumps(manifest | {"record": None}))
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS), (None, None))


class Obtain(unittest.TestCase):
    """What a case's start chip is: taken, made on a miss, or made again and compared."""
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Path(self.directory.name) / "build"
        self.store.mkdir()
        self.into = Path(self.directory.name) / "start.img"
        self.makings = 0

    def tearDown(self):
        self.directory.cleanup()

    def maker(self, cells=b"cells"):
        def make(into):
            self.makings += 1
            Path(into).write_bytes(cells)
            return {"chip_sha256": hashlib.sha256(cells).hexdigest(), "written_by": {"loader_commit": "abc"}}
        return make

    def test_a_selection_makes_and_keeps_on_a_miss_then_takes(self):
        record, made = kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=False)
        self.assertEqual((made, self.makings), (True, 1))
        self.into.unlink()
        again, made = kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=False)
        self.assertEqual((made, self.makings, again), (False, 1, record))
        self.assertEqual(self.into.read_bytes(), b"cells")

    def test_a_full_suite_always_makes_and_the_same_bytes_leave_the_entry(self):
        kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=False)
        record, made = kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=True)
        self.assertEqual((made, self.makings), (True, 2))
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS)[0], record["chip_sha256"])

    def test_a_full_suite_that_makes_the_kept_bytes_packs_nothing(self):
        kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=False)
        real = kept.keep
        kept.keep = lambda *a, **k: self.fail("kept again")
        try:
            kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=True)
        finally:
            kept.keep = real

    def test_a_full_suite_that_makes_other_bytes_fails_and_names_what_wrote_the_kept_entry(self):
        kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=False)
        with self.assertRaisesRegex(kept.Differs, "written by .*loader_commit.*abc"):
            kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(b"other cells"), fresh=True)
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS)[0], hashlib.sha256(b"cells").hexdigest())

    def test_a_full_suite_with_nothing_kept_keeps_what_it_made(self):
        record, made = kept.obtain(self.store, "start-chip", INPUTS, self.into, self.maker(), fresh=True)
        self.assertEqual(kept.held(self.store, "start-chip", INPUTS), (record["chip_sha256"], record))


if __name__ == "__main__":
    unittest.main()
