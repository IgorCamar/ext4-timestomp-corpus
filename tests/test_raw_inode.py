"""Tests for the raw inode writer. No image, root or VM needed."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "generator"))
from raw_inode import crc32c, inode_checksum, patch, set_checksum, stored_checksum  # noqa: E402

STAMP = {"sec": 1579080600, "nsec": 123456000}


def raw_inode(size=256):
    raw = bytearray(range(256))[:size]
    if size > 128:
        struct.pack_into("<H", raw, 0x80, 32)
    return bytes(raw)


class RawInode(unittest.TestCase):
    def test_crc32c_check_value(self):  # standard CRC-32C check value, before the final inversion
        self.assertEqual(crc32c(0xFFFFFFFF, b"123456789") ^ 0xFFFFFFFF, 0xE3069283)

    def test_patch_changes_only_the_requested_timestamp(self):
        raw = raw_inode()
        new = patch(raw, {"mtime": STAMP})
        self.assertEqual({i for i in range(256) if raw[i] != new[i]} - {*range(0x10, 0x14), *range(0x88, 0x8C)}, set())
        self.assertEqual(struct.unpack_from("<I", new, 0x10)[0], STAMP["sec"])
        self.assertEqual(struct.unpack_from("<I", new, 0x88)[0] >> 2, STAMP["nsec"])

    def test_checksum_round_trip(self):
        for size in (128, 256):
            with self.subTest(size):
                raw = raw_inode(size)
                done = set_checksum(raw, inode_checksum(raw, 13, 7))
                self.assertEqual(stored_checksum(done), inode_checksum(done, 13, 7))
                self.assertNotEqual(inode_checksum(patch(done, {"mtime": STAMP}), 13, 7), stored_checksum(done))

    def test_what_the_format_cannot_hold_is_refused(self):
        with self.assertRaises(ValueError):
            patch(raw_inode(128), {"crtime": STAMP})
        with self.assertRaises(ValueError):
            patch(raw_inode(), {"mtime": {"sec": 1 << 31, "nsec": 0}})


if __name__ == "__main__":
    unittest.main()
