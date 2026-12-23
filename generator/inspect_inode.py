"""Read ext4 inode timestamps from an image file with debugfs (read-only).

No mount is needed. Returns, for one path, the inode number and the four
timestamps (atime, mtime, ctime, crtime) as integer seconds plus nanoseconds,
which is how ext4 stores them on disk.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, asdict

FIELDS = ("atime", "mtime", "ctime", "crtime")

# debugfs prints lines such as:
#  ctime: 0x6760a1b2:1a2b3c4d -- Mon Dec 16 21:30:58 2024
_TS = re.compile(r"^\s*(atime|mtime|ctime|crtime):\s+0x([0-9a-f]+)(?::([0-9a-f]+))?", re.M)
_INODE = re.compile(r"^Inode:\s+(\d+)", re.M)


@dataclass
class Timestamp:
    sec: int
    nsec: int

    def as_float(self) -> float:
        return self.sec + self.nsec / 1e9


def _decode(sec_hex: str, extra_hex: str | None) -> Timestamp:
    """Decode ext4 on-disk time.

    The low 32 bits are seconds (signed). The extra field holds 2 epoch bits
    (low bits) and 30 nanosecond bits (high bits). See the kernel's
    ext4_decode_extra_time().
    """
    sec = int(sec_hex, 16)
    if sec >= 1 << 31:
        sec -= 1 << 32
    nsec = 0
    if extra_hex is not None:
        extra = int(extra_hex, 16)
        sec += (extra & 0x3) << 32
        nsec = extra >> 2
    return Timestamp(sec, nsec)


def _stat(image: str, path: str, *options: str) -> subprocess.CompletedProcess:
    return subprocess.run(["debugfs", *options, "-R", f"stat {path}", image],
                          capture_output=True, text=True, check=True)


def read_inode(image: str, path: str) -> dict:
    """`checksum_valid: false` is added when the inode checksum does not match."""
    p = _stat(image, path)
    bad_checksum = "checksum does not match" in p.stderr
    out = _stat(image, path, "-n").stdout if bad_checksum else p.stdout  # -n: ignore checksums
    m = _INODE.search(out)
    if not m:
        raise FileNotFoundError(f"{path} not found in {image}")
    result: dict = {"path": path, "inode": int(m.group(1))}
    for field, sec_hex, extra_hex in _TS.findall(out):
        result[field] = asdict(_decode(sec_hex, extra_hex or None))
    if bad_checksum:
        result["checksum_valid"] = False
    return result


if __name__ == "__main__":
    import json
    import sys

    print(json.dumps(read_inode(sys.argv[1], sys.argv[2]), indent=2))
