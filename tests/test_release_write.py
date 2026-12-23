import unittest

from xzboot.release_write import cpio_member


def entry(name, data):
    """One newc cpio entry."""
    name = name.encode() + b"\0"
    fields = [0, 0o100755, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0]
    head = b"070701" + b"".join(f"{value:08x}".encode() for value in fields) + name
    head += b"\0" * (-len(head) % 4)
    return head + data + b"\0" * (-len(data) % 4)


class RecoveryWriter(unittest.TestCase):
    def test_a_file_is_found_past_others_and_a_second_archive(self):
        first = entry("sbin", b"") + entry("sbin/recovery-reboot", b"restart!") + entry("TRAILER!!!", b"")
        second = entry("sbin/mtd-block-write", b"the writer's bytes") + entry("TRAILER!!!", b"")
        archive = first + b"\0" * 512 + second
        self.assertEqual(cpio_member(archive, "sbin/mtd-block-write"), b"the writer's bytes")
        self.assertEqual(cpio_member(archive, "sbin/recovery-reboot"), b"restart!")

    def test_a_missing_file_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no sbin/mtd-block-write"):
            cpio_member(entry("sbin/other", b"x") + entry("TRAILER!!!", b""), "sbin/mtd-block-write")


if __name__ == "__main__":
    unittest.main()
