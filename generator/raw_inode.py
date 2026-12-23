"""Write ext4 timestamps straight into an image file, without the kernel or
e2fsprogs. debugfs is used only to find where the inode is.

With metadata_csum (the mkfs.ext4 default) every inode carries a CRC32C. The
kernel refuses an inode whose checksum does not match, so a raw write either
updates it or leaves a visible trace. See
https://docs.kernel.org/filesystems/ext4/inodes.html and checksums.html
"""
from __future__ import annotations

import re
import struct
import subprocess
from pathlib import Path

SUPERBLOCK = 1024
INCOMPAT_CSUM_SEED = 0x2000
RO_COMPAT_METADATA_CSUM = 0x400
SECONDS = {"atime": 0x08, "ctime": 0x0C, "mtime": 0x10, "crtime": 0x90}
EXTRA = {"ctime": 0x84, "mtime": 0x88, "atime": 0x8C, "crtime": 0x94}  # nanoseconds and epoch bits
GENERATION, CHECKSUM_LO, EXTRA_ISIZE, CHECKSUM_HI = 0x64, 0x7C, 0x80, 0x82


def _crc_table() -> list[int]:
    table = []
    for n in range(256):
        for _ in range(8):
            n = (n >> 1) ^ (0x82F63B78 if n & 1 else 0)
        table.append(n)
    return table


_TABLE = _crc_table()


def crc32c(crc: int, data: bytes) -> int:
    """CRC32C as the kernel's ext4_chksum(): no final inversion."""
    for b in data:
        crc = _TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc


def inode_checksum(raw: bytes, number: int, seed: int) -> int:
    """Checksum of one raw inode. Only the low 16 bits exist in 128-byte inodes."""
    data = bytearray(raw)
    has_hi = len(raw) > 128 and struct.unpack_from("<H", raw, EXTRA_ISIZE)[0] >= 4
    data[CHECKSUM_LO:CHECKSUM_LO + 2] = b"\0\0"
    if has_hi:
        data[CHECKSUM_HI:CHECKSUM_HI + 2] = b"\0\0"
    crc = crc32c(crc32c(crc32c(seed, struct.pack("<I", number)), raw[GENERATION:GENERATION + 4]), data)
    return crc if has_hi else crc & 0xFFFF


def stored_checksum(raw: bytes) -> int:
    lo = struct.unpack_from("<H", raw, CHECKSUM_LO)[0]
    if len(raw) > 128 and struct.unpack_from("<H", raw, EXTRA_ISIZE)[0] >= 4:
        return lo | struct.unpack_from("<H", raw, CHECKSUM_HI)[0] << 16
    return lo


def patch(raw: bytes, stamps: dict[str, dict]) -> bytes:
    """Put {"field": {"sec", "nsec"}} into a raw inode. The checksum is not touched."""
    data = bytearray(raw)
    for field, t in stamps.items():
        if not 0 <= t["sec"] < 1 << 31:
            raise ValueError("only dates from 1970 to 2038 are supported")
        if field == "crtime" and len(raw) == 128:
            raise ValueError("128-byte inodes have no crtime")
        struct.pack_into("<I", data, SECONDS[field], t["sec"])
        if len(raw) > 128:
            struct.pack_into("<I", data, EXTRA[field], t["nsec"] << 2)  # epoch bits stay 0 before 2038
    return bytes(data)


def set_checksum(raw: bytes, checksum: int) -> bytes:
    data = bytearray(raw)
    struct.pack_into("<H", data, CHECKSUM_LO, checksum & 0xFFFF)
    if len(raw) > 128 and struct.unpack_from("<H", raw, EXTRA_ISIZE)[0] >= 4:
        struct.pack_into("<H", data, CHECKSUM_HI, checksum >> 16)
    return bytes(data)


def write_timestamps(image: Path, path: str, stamps: dict[str, dict], update_checksum: bool) -> None:
    """Change the timestamps of one file. The image must not be mounted."""
    with open(image, "r+b") as f:
        f.seek(SUPERBLOCK)
        sb = f.read(1024)
        block_size = 1024 << struct.unpack_from("<I", sb, 0x18)[0]
        inode_size = struct.unpack_from("<H", sb, 0x58)[0]
        incompat, ro_compat = struct.unpack_from("<II", sb, 0x60)
        if not ro_compat & RO_COMPAT_METADATA_CSUM:
            raise ValueError("the image has no metadata checksums")
        seed = (struct.unpack_from("<I", sb, 0x270)[0] if incompat & INCOMPAT_CSUM_SEED
                else crc32c(0xFFFFFFFF, sb[0x68:0x78]))

        where = subprocess.run(["debugfs", "-R", f"imap {path}", str(image)],
                               capture_output=True, text=True, check=True).stdout
        m = re.search(r"Inode (\d+) .*?block (\d+), offset (0x[0-9a-f]+)", where, re.S)
        if not m:
            raise FileNotFoundError(f"{path} not found in {image}")
        number, offset = int(m[1]), int(m[2]) * block_size + int(m[3], 16)

        f.seek(offset)
        raw = f.read(inode_size)
        if stored_checksum(raw) != inode_checksum(raw, number, seed):
            raise RuntimeError("the inode checksum was not valid before the write")
        raw = patch(raw, stamps)
        if update_checksum:
            raw = set_checksum(raw, inode_checksum(raw, number, seed))
        f.seek(offset)
        f.write(raw)
