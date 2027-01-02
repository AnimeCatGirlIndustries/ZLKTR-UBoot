import errno
import fcntl
import shutil
import struct
import re
import unittest
from pathlib import Path

import tempfile

import os
from unittest import mock

from xzboot import bootcopy, contract, runfile, slot
from xzboot.contract import check_ranges, elf_entry, main_ivt, parse_imx, published_image, sealed, unsealed
from xzboot.ddr import BOARD, VENDOR, rendered, vendor_writes


class MemoryContract(unittest.TestCase):
    def test_adjacent_regions_are_valid(self):
        check_ranges([("kernel", 0x12000000, 0x1000000), ("dtb", 0x13000000, 0x10000)])

    def test_overlaps_are_rejected_regardless_of_input_order(self):
        with self.assertRaisesRegex(ValueError, "overlaps"):
            check_ranges([("dtb", 0x13000000, 0x10000), ("kernel", 0x12000000, 0x1000001)])

    def test_invalid_bounds(self):
        for start, size in ((0x0fffffff, 1), (0x50000000, 1), (0x4fffffff, 2), (0x12000000, 0), (0x12000000, -1)):
            with self.subTest(start=start, size=size), self.assertRaises(ValueError):
                check_ranges([("invalid", start, size)])

    def test_elf_rejects_other_formats(self):
        for data in (b"", bytes(52), b"\x7fELF\x02\x01\x01" + bytes(45)):
            with self.subTest(data=data[:7]), self.assertRaises(ValueError):
                elf_entry(data)


class BuildStore(unittest.TestCase):
    def named(self, value):
        env = {k: v for k, v in os.environ.items() if k != "ZLKTR_BUILD_DIR"}
        if value is not None:
            env["ZLKTR_BUILD_DIR"] = value
        return mock.patch.dict(os.environ, env, clear=True)

    def test_the_build_store_is_the_environments_and_never_defaulted(self):
        with tempfile.TemporaryDirectory() as there:
            with self.named(there):
                self.assertEqual(contract.build_store(), Path(there))
                self.assertEqual(runfile.resolve("$ZLKTR_BUILD_DIR/kernel"), (Path(there) / "kernel").resolve())
            with self.named(str(Path(there) / "absent")), self.assertRaisesRegex(ValueError, "not a directory"):
                contract.build_store()
        for value, reason in ((None, "names no build directory"), ("", "names no build directory"), ("build", "not an absolute")):
            with self.subTest(value=value), self.named(value):
                with self.assertRaisesRegex(ValueError, reason):
                    contract.build_store()
                with self.assertRaisesRegex(ValueError, reason):
                    runfile.resolve("$ZLKTR_BUILD_DIR/kernel")

    def test_the_command_refuses_a_run_with_no_build_directory(self):
        import contextlib
        import io
        from xzboot import cli
        said = io.StringIO()
        with self.named(None), contextlib.redirect_stdout(said):
            self.assertEqual(cli.main(["test", "--image", "recovery"]), 1)
        self.assertIn("ERROR: ZLKTR_BUILD_DIR names no build directory", said.getvalue())

    def test_a_path_outside_the_build_store_needs_none(self):
        with self.named(None):
            self.assertEqual(runfile.resolve("runs/default.toml"), (contract.ROOT / "runs/default.toml").resolve())


class VendorDDR(unittest.TestCase):
    def test_port_preserves_complete_ordered_sequence(self):
        self.assertEqual((BOARD / "ddr-init.inc").read_text(), rendered())

    def test_xz_geometry_and_mode_commands_selected(self):
        writes = vendor_writes()
        self.assertIn((0x021b0000, 0x84190000), writes)
        self.assertNotIn((0x021b0000, 0x83190000), writes)
        self.assertEqual([v for a, v in writes if a == 0x021b001c],
                         [0x8000, 0x02088032, 0x8033, 0x48031, 0x19408030, 0x04008040, 0])

    def test_calibration_changes_are_bounded(self):
        source = (VENDOR / "mmdc_calibration.S").read_text()
        source = source.split("/* macro */", 1)[1].split("/* WriteLeveling  program */", 1)[0]
        source = source.replace(".global mmdc_calibration", "").replace("CONFIG_CALIB_TIMEOUT", "XZ_DDR_CALIB_TIMEOUT")
        # Compare all active instructions except the explicitly corrected pad
        # accesses and the stop added after requesting a watchdog reset.
        for name, value in (("on", "0x00007038"), ("off", "0x00000038")):
            source = re.sub(r"/\* set DQS pull up " + name + r" \*/.*?/\* DQS3 \*/",
                            "xz_sdqs_pull " + value, source, flags=re.S)
        source = source.replace("strh r1 , [r0,#0] /* reset*/",
                                "strh r1 , [r0,#0]\n1:\n b 1b")

        def instructions(text):
            text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            return "".join(text.split())

        self.assertEqual(instructions(source), instructions((BOARD / "ddr-calibration.inc").read_text()))

    def test_calibration_uses_quad_pad_addresses(self):
        header = (BOARD.parents[2] / "arch/arm/include/asm/arch-mx6/mx6q-ddr.h").read_text()
        plugin = (BOARD / "plugin.S").read_text()
        writes = dict(vendor_writes())
        for index, address in enumerate((0x020e05a8, 0x020e05b0, 0x020e0524, 0x020e051c)):
            name = f"MX6_IOM_DRAM_SDQS{index}"
            self.assertRegex(header, rf"#define {name}\s+0x{address:08x}\b")
            self.assertIn("DDR_WRITE " + name + ", \\value", plugin)
            self.assertEqual(writes[address], 0x38)


class AudioPads(unittest.TestCase):
    def test_the_plugin_first_takes_the_audio_pads_off_their_links(self):
        """Before the DDR set-up, so before the ROM loads the rest of the loader: each pad's mux
        register, by the names of the processor's pin table, given ALT5, its GPIO."""
        plugin = (BOARD / "plugin.S").read_text()
        called = re.search(r"\.macro imx6_ddr_setting\n(.*?)\.endm", plugin, re.S)[1].split()
        self.assertEqual(called, ["bl", "xz_audio_pads_rest", "bl", "xz_ddr_init"])
        rest = re.search(r"^xz_audio_pads_rest:\n(.*?)\tbx lr", plugin, re.S | re.M)[1]
        first, second, *stores = rest.strip().splitlines()
        self.assertEqual((first, second.strip()), ("ldr r0, =0x020e0000", "mov r1, #5"))
        pins = (BOARD.parents[2] / "arch/arm/include/asm/arch-mx6/mx6q_pins.h").read_text()
        want = {int(at, 16) for at in re.findall(r"MX6_PAD_DECL\(CSI0_DAT[4-7]__AUD3_\w+,\s*\w+, (\w+), 4,", pins)}
        want |= {int(at, 16) for at in re.findall(r"MX6_PAD_DECL\(KEY_(?:COL|ROW)[01]__AUD5_\w+,\s*\w+, (\w+), 2,", pins)}
        self.assertEqual(len(want), 8)
        self.assertEqual({int(re.fullmatch(r"\tstr r1, \[r0, #(0x\w+)\]", store)[1], 16) for store in stores}, want)


class ImageContract(unittest.TestCase):
    def setUp(self):
        # Small synthetic dual-IVT image; real artifacts are checked separately.
        self.plugin = bytearray(128)
        struct.pack_into("<I", self.plugin, 80, 0x480)
        self.binary = b"UBOOT-PAYLOAD"
        self.entry = 0x17800000
        self.data = bytearray(512 + len(self.binary))
        self.data[44:128] = self.plugin[:-44]
        struct.pack_into("<11I", self.data, 0, 0x402000d1, 0x90742c, 0, 0,
                         0x907420, 0x907400, 0, 0, 0x907000, 0x10000, 1)
        start = self.entry - 512 - 0x400
        own = start + 0x480
        struct.pack_into("<11I", self.data, 128, 0x402000d1, self.entry, 0, 0,
                         own + 32, own, 0, 0, start, 2048, 0)
        self.data[512:] = self.binary

    def parse(self):
        return parse_imx(self.data, self.plugin, self.binary, self.entry)

    def test_valid_image(self):
        self.assertEqual(self.parse()["nand_pages"], 1)

    def test_rejects_corrupt_headers_and_load_bounds(self):
        for offset, value in ((0, 0), (16, 0), (36, 64), (40, 0),
                              (128 + 4, self.entry + 4), (128 + 20, 0),
                              (128 + 36, 0x102000), (128 + 36, 512)):
            with self.subTest(offset=offset, value=value):
                saved = self.data[:]
                struct.pack_into("<I", self.data, offset, value)
                with self.assertRaises(ValueError):
                    self.parse()
                self.data = saved

    def test_rejects_changed_main_payload(self):
        self.data[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "payload differs"):
            self.parse()

    def test_rejects_wrong_plugin_return_offset(self):
        struct.pack_into("<I", self.plugin, 80, 0x484)
        with self.assertRaisesRegex(ValueError, "second-IVT offset"):
            self.parse()

    def published(self, data):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "u-boot-dtb.imx").write_bytes(data)
            return published_image(directory)

    def test_published_image_reads_the_extent_the_build_records(self):
        # The image alone gives what the build tree's own check gives. The fixture's extent is
        # one page, so the file is padded to fill it as a real ROM image does.
        built = self.parse()
        found = self.published(bytes(self.data).ljust(2048 - 0x400, b"\0"))
        self.assertEqual(found["second"], built["second"])
        self.assertEqual(found["nand_pages"], built["nand_pages"])

    def test_published_image_refuses_a_truncated_image(self):
        with self.assertRaisesRegex(ValueError, "no main IVT"):
            self.published(bytes(self.data[:150]))

    def test_published_image_refuses_an_extent_shorter_than_the_file(self):
        with self.assertRaisesRegex(ValueError, "ROM extent"):
            self.published(bytes(self.data).ljust(4096, b"\0"))

    def test_rejects_truncation(self):
        self.data = self.data[:150]
        with self.assertRaises(ValueError):
            self.parse()


class Seal(unittest.TestCase):
    """The image's own length and hash at its end."""

    def image(self, length, size):
        data, at, start = bytearray(length), 64, 0x177ff000
        struct.pack_into("<8I", data, at, 0x402000D1, start + 0x1000, 0, 0, start + 0x400 + at + 32, start + 0x400 + at, 0, 0)
        struct.pack_into("<3I", data, at + 32, start, size, 0)
        return bytes(data)

    def test_it_ends_the_image_and_covers_the_rest(self):
        image = self.image(3000, 4096)
        whole = sealed(image)
        self.assertEqual((whole[:3000], len(whole), whole[-8:], unsealed(whole)), (image, 3048, b"XZLOADER", image))
        self.assertEqual(sealed(whole), whole)
        for at in (0, 2999, 3000, 3032):
            changed = bytearray(whole)
            changed[at] ^= 1
            with self.subTest(at=at), self.assertRaisesRegex(ValueError, "own length and hash"):
                unsealed(bytes(changed))
        for data in (image, whole[:-1], whole[1:], b"XZLOADER", b""):
            with self.assertRaises(ValueError):
                unsealed(data)

    def test_the_rom_reads_a_page_more_only_when_it_has_to(self):
        for length, size in ((3024, 4096), (3025, 6144)):
            with self.subTest(length=length):
                whole = sealed(self.image(length, 4096))
                self.assertEqual(main_ivt(whole)[1]["size"], size)
                self.assertEqual(main_ivt(unsealed(whole))[1]["size"], size)


class WholeDirectory(unittest.TestCase):
    """What a restore needs is there whole and on the disk, or not at all."""
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.parent / "made" / "restore"

    def test_it_appears_whole_and_only_after_every_file_is_on_the_disk(self):
        seen = []

        def synced(path):
            seen.append((Path(path).name, self.out.exists()))
        with mock.patch.object(contract, "synced", synced), contract.whole_directory(self.out) as making:
            (making / "a.raw").write_bytes(b"a")
            (making / "manifest.json").write_text("{}")
            self.assertFalse(self.out.exists())
        self.assertEqual({name for name, there in seen if not there},
                         {self.parent.name, "a.raw", "manifest.json", making.name})
        self.assertEqual(seen[-1], ("made", True))
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["a.raw", "manifest.json"])
        self.assertEqual([p.name for p in self.out.parent.iterdir()], ["restore"])

    def test_a_failure_leaves_nothing_under_its_name_or_beside_it(self):
        with self.assertRaisesRegex(OSError, "disk full"), contract.whole_directory(self.out) as making:
            (making / "a.raw").write_bytes(b"a")
            raise OSError("disk full")
        self.assertEqual(list(self.out.parent.iterdir()), [])

    def test_a_directory_that_is_there_is_never_replaced(self):
        self.out.mkdir(parents=True)
        (self.out / "kept").write_text("kept")
        with self.assertRaisesRegex(ValueError, "already exists"), contract.whole_directory(self.out):
            self.fail("made over an existing directory")
        self.assertEqual((self.out / "kept").read_text(), "kept")

    def test_every_directory_made_for_it_is_on_the_disk(self):
        out, seen = self.parent / "x" / "y" / "restore", []
        with mock.patch.object(contract, "synced", seen.append), contract.whole_directory(out):
            pass
        for path in (self.parent, self.parent / "x", self.parent / "x" / "y"):
            self.assertIn(path, seen)

    def test_a_name_that_may_not_be_on_the_disk_is_taken_back(self):
        def synced(path):
            if self.out.exists():
                raise OSError("disk gone")
        with mock.patch.object(contract, "synced", synced), self.assertRaisesRegex(OSError, "disk gone"):
            with contract.whole_directory(self.out) as making:
                (making / "a.raw").write_bytes(b"a")
        self.assertEqual(list(self.out.parent.iterdir()), [])

    @unittest.skipUnless(hasattr(fcntl, "F_FULLFSYNC"), "the host has no full sync")
    def test_a_volume_without_the_full_sync_gets_the_plain_one(self):
        for code, plain in ((errno.ENOTSUP, True), (errno.EIO, False)):
            with self.subTest(code=code), mock.patch.object(contract.fcntl, "fcntl", side_effect=OSError(code, "full")), \
                    mock.patch.object(contract.os, "fsync") as fsync:
                if plain:
                    contract.synced(self.parent)
                else:
                    with self.assertRaises(OSError):
                        contract.synced(self.parent)
                self.assertEqual(fsync.called, plain)

    def writers(self):
        """Each producer of what a restore needs, on the smallest input it takes."""
        capture = self.parent / "capture"
        capture.mkdir()
        (capture / "capture.json").write_text("{}")
        (capture / "boot.raw").write_bytes(b"old")
        after = self.parent / "after.raw"
        after.write_bytes(b"new")
        for path in (*capture.iterdir(), capture):
            path.chmod(0o555 if path.is_dir() else 0o444)
        self.addCleanup(capture.chmod, 0o755)
        boot, raw = bytes(bootcopy.RAW_BOOT), bytes(slot.RAW_SLOT)
        return (lambda out: bootcopy.write(out, "build", "install", 2, "emulator", boot, boot, b"env", b"ecc", {}, {}),
                lambda out: slot.write(out, "build", "b", "install", "emulator", raw, raw, bytes(slot.SIZE), {}, {}),
                lambda out: slot.after_state(capture, out, "boot", after))

    def test_every_package_and_the_state_after_it_are_whole_or_absent(self):
        def cut(path):
            if Path(path).suffix == ".json":
                raise OSError("cut")
        with mock.patch.object(bootcopy, "binding", return_value={}), mock.patch.object(slot, "binding", return_value={}):
            for number, write in enumerate(self.writers()):
                with self.subTest(writer=number):
                    out = self.parent / "made" / str(number)
                    with mock.patch.object(contract, "synced", cut), self.assertRaisesRegex(OSError, "cut"):
                        write(out)
                    self.assertEqual(list(out.parent.iterdir()), [])
                    write(out)
                    self.assertTrue(list(out.glob("*.json")))
                    shutil.rmtree(out)

    def test_a_restore_that_would_write_nothing_is_not_made(self):
        """Made without the install it undoes, from the capture that already holds what it puts back:
        the plan would call it installed, and the writer would refuse it once the install is there."""
        boot, raw, out = bytes(bootcopy.RAW_BOOT), bytes(slot.RAW_SLOT), self.parent / "restore"
        with mock.patch.object(bootcopy, "binding", return_value={}), mock.patch.object(slot, "binding", return_value={}):
            for write in (lambda: bootcopy.write(out, "build", "restore", 2, "emulator", boot, boot, b"env", b"ecc", {}, {}),
                          lambda: slot.write(out, "build", "b", "restore", "emulator", raw, raw, bytes(slot.SIZE), {}, {})):
                with self.assertRaisesRegex(ValueError, "--after"):
                    write()
                self.assertFalse(out.exists())

    def test_a_file_and_a_directory_can_be_synced(self):
        (self.parent / "a").write_bytes(b"a")
        contract.synced(self.parent / "a")
        contract.synced(self.parent)


if __name__ == "__main__":
    unittest.main()
