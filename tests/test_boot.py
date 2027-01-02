"""What a case takes a loader's words for: which loader ran, from where it started what, and which slots it read."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xzboot import boot, emulator, release, unattended

ONE, OTHER = "Build: 0f33bab8\r", "Build: 0c45dcf8\r"


def said(line, *more, entry="failure stops at the console"):
    return "\n".join(("U-Boot 2026.10-xdj-xz", line, entry) + more)


class WhichLoader(unittest.TestCase):
    def test_a_start_is_one_build_s_and_entered_as_named(self):
        boot.ran(said(ONE), ONE)
        boot.ran(said(ONE, entry="failure restarts primary"), ONE, "secondary")
        for why, text in (("not the one that says", said(OTHER)), ("not the one that says", said(ONE) + said(ONE)),
                          ("not entered as primary", said(ONE, entry="failure restarts primary"))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                boot.ran(text, ONE)

    def test_linux_is_started_from_the_source_named_with_every_part_checked_once(self):
        good = "sha256+ OK\n" * 3 + "Starting kernel\nzlktr.source=nand-b"
        boot.verified(good, "nand-b")
        for text, source in ((good, "tftp"), ("sha256+ OK\n" + good, "nand-b"), (good.replace("Starting kernel", ""), "nand-b")):
            with self.assertRaises(ValueError):
                boot.verified(text, source)


class RomStart(unittest.TestCase):
    def start(self, data, void="", start=0):
        keys = []
        def sent(key):
            keys.append(key)
            console.data += emulator.PROMPT
        console = SimpleNamespace(data=bytearray(data), alive=lambda: None, uart=SimpleNamespace(sendall=sent))
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "void.log"
            log.write_text(void)
            return boot.rom_start(console, log, 5, start), keys

    def test_the_loader_is_stopped_at_its_prompt_by_one_key(self):
        self.assertEqual(self.start(b"Hit any key to stop autoboot: 1"), ("prompt", [b" "]))

    def test_an_earlier_start_s_prompt_is_not_this_one_s(self):
        before = b"Hit any key to stop autoboot: 1 " + emulator.PROMPT
        self.assertEqual(self.start(before + b"Hit any key to stop autoboot: 1", start=len(before)), ("prompt", [b" "]))

    def test_the_downloader_is_known_by_the_usb_controller_and_no_loader_may_have_run(self):
        touched = "read 0x00124001 0x0 pc 0x1\nwrite 0x02184940 0x0 pc 0x2\n"
        self.assertEqual(self.start(b"", touched), ("downloader", []))
        with self.assertRaisesRegex(ValueError, "partial firmware"):
            self.start(b"U-Boot 2026.10-xdj-xz", touched)

    def test_linux_touching_that_controller_is_not_the_downloader(self):
        """Linux sets it up too, and a reset then leads to the next start on the same log."""
        linux = "read 0x02184804 0x0 pc 0xc033fdf8\nwrite 0x02184804 0x80 pc 0xc033fe20\n"
        for log in (linux, linux + "read 0x02184824 0x0 pc 0xc0", "read 0x02184824 0x0 pc 0x18000\n"):   # the second's last line is still being written
            with self.subTest(log=log):
                self.assertEqual(self.start(b"Hit any key to stop autoboot: 1", log), ("prompt", [b" "]))
        self.assertEqual(self.start(b"", linux + "read 0x02184824 0x0 pc 0x6f2\n"), ("downloader", []))


class Slots(unittest.TestCase):
    INFO = {"contract": {"boot": {"order": [dict(source=s) for s in ("tftp", "nand-a", "nand-b")],
                                  "recovery_order": [dict(source=s) for s in ("tftp", "nand-b", "nand-a")]}}}

    def test_the_order_is_the_contract_s_for_the_entry(self):
        self.assertEqual((unattended.slot_order(self.INFO, "primary"), unattended.slot_order(self.INFO, "secondary")), (["a", "b"], ["b", "a"]))

    def test_what_a_slot_s_content_makes_the_reader_say(self):
        for content, line in ((unattended.whole, "Slot B: FIT of 9 bytes read from kernel_b"), (unattended.damaged, "Slot B: FIT of 9 bytes read from kernel_b"),
                              (unattended.oversize, "Slot B: no bootable FIT (-27)"), (None, "Slot B: no bootable FIT (-2)")):
            self.assertEqual(unattended.slot_said("b", content, 9), line)


class Released(unittest.TestCase):
    """The release started by the first copy, up to its hold."""
    def released(self, line=ONE, source="nand-a", fired=0, later="", slots="Slot A: FIT of 9 bytes read from kernel_a"):
        console = SimpleNamespace(data=said(line, "XZ_NETWORK_BOOT_FAILED", slots, "sha256+ OK", "sha256+ OK", "Starting kernel",
                                            f"Kernel command line: root=ubi0:system zlktr.source={source}").encode(), until=lambda *a: None)
        with tempfile.TemporaryDirectory() as directory, patch.object(release, "machine_seconds", lambda: 0.0), \
                patch.object(release, "machine_wait", lambda s, check, poll: (setattr(console, "data", console.data + later.encode()), check())), \
                patch.object(release, "ubi_only", lambda build: ""):
            fit = Path(directory) / "boot.itb"
            fit.write_bytes(bytes(9))
            (Path(directory) / "manifest.json").write_text(json.dumps(dict(build_id="0f33bab8")))
            return release.released(console, SimpleNamespace(cmd=lambda *a, **k: fired), (fit,), Path(directory), 1, hold=7)

    def test_it_starts_from_kernel_a_and_stays_up(self):
        self.assertEqual(self.released()["held_seconds"], 7)
        for why, arguments in (("not the one that says", dict(line=OTHER)), ("not started from nand-a", dict(source="tftp")), ("NAND write", dict(fired=1)),
                               ("kernel_a first", dict(slots="Slot A: no bootable FIT")), ("did not stay up", dict(later="U-Boot 2026.10-xdj-xz"))):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                self.released(**arguments)


if __name__ == "__main__":
    unittest.main()
