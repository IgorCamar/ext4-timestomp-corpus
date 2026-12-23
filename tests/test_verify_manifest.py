"""Tests for the expected-effect checks. No image, root or VM needed.

Usage: python3 -m unittest discover tests
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "harness"))
from verify_manifest import check_op, parse_time  # noqa: E402

REAL = "2026-12-23T13:00:00+00:00"
OLD = "2020-01-15T09:30:00Z"
NOW = {"sec": parse_time(REAL)["sec"], "nsec": 497739529}
FAKE = parse_time(OLD)
FIELDS = ("atime", "mtime", "ctime", "crtime")


def inode(**changes):
    return {"inode": 13, **{f: dict(NOW) for f in FIELDS}, **changes}


def op(tech, after, before=None, **extra):
    return copy.deepcopy({"technique": tech, "target": "f", "value": OLD, "real_time_utc": REAL,
                          "before": before or inode(), "after": after, **extra})


MISSING = {"path": "f", "exists": False}
KEPT_NS = {"sec": FAKE["sec"], "nsec": NOW["nsec"]}
FAST = {"sec": NOW["sec"] + 3600, "nsec": 7}
LATER = {"sec": NOW["sec"] + 1, "nsec": 7}
VALID = {
    "T0": op("T0", inode()),
    "T1": op("T1", inode(atime=FAKE, mtime=FAKE)),
    "T2": op("T2", inode(atime=FAKE, mtime=FAKE), MISSING,
             source_before=inode(atime=FAKE, mtime=FAKE), source_after=inode(mtime=FAKE)),
    "T3": op("T3", inode(crtime=KEPT_NS), fields=["crtime"]),
    "T4": op("T4", inode(**{f: KEPT_NS for f in FIELDS}), MISSING),
    "T5": op("T5", inode(**{f: FAKE for f in FIELDS}), fields=list(FIELDS), update_checksum=True),
    "T6": op("T6", inode(**{f: {**NOW, "nsec": 0} for f in FIELDS}), fields=list(FIELDS), nsec=0),
    "C1": op("C1", inode(atime=FAKE, mtime=FAKE), MISSING),
    "C2": op("C2", inode(mtime=FAKE), MISSING),
    "C3": op("C3", inode(mtime=FAKE), MISSING),
    "C4": op("C4", inode(atime=FAST, crtime=FAST), MISSING, fast_by_s=3600),
    "C5": op("C5", inode(mtime=LATER, ctime=LATER)),
}


class CheckOp(unittest.TestCase):
    def test_valid_operations_pass(self):
        for tech, o in VALID.items():
            with self.subTest(tech):
                self.assertEqual(check_op(o), [])

    def test_any_wrong_timestamp_is_reported(self):
        for tech, o in VALID.items():
            for field in FIELDS:
                with self.subTest(tech=tech, field=field):
                    bad = copy.deepcopy(o)
                    bad["after"][field] = {"sec": 1, "nsec": 1}
                    self.assertTrue(check_op(bad))

    def test_missing_target_is_reported(self):
        self.assertTrue(check_op(op("T3", MISSING, MISSING, fields=["mtime"])))

    def test_t2_source_change_is_reported(self):
        bad = copy.deepcopy(VALID["T2"])
        bad["source_after"]["mtime"] = dict(NOW)
        self.assertTrue(check_op(bad))

    def test_t4_modify_keeps_atime_and_crtime(self):
        ok = op("T4", inode(mtime=KEPT_NS, ctime=KEPT_NS), action="modify")
        self.assertEqual(check_op(ok), [])

    def test_128_byte_inode_has_no_crtime(self):
        before, after = inode(), inode(atime=FAKE, mtime=FAKE)
        del before["crtime"], after["crtime"]
        self.assertEqual(check_op(op("T1", after, before)), [])

    def test_t5_checksum_must_be_in_the_expected_state(self):
        kept = {**copy.deepcopy(VALID["T5"]), "update_checksum": False}
        self.assertTrue(check_op(kept))
        kept["after"]["checksum_valid"] = False
        self.assertEqual(check_op(kept), [])
        self.assertTrue(check_op({**kept, "update_checksum": True}))

    def test_wrong_checksum_after_another_technique_is_reported(self):
        self.assertTrue(check_op(op("T0", inode(checksum_valid=False))))

    def test_unknown_technique_is_reported(self):
        self.assertTrue(check_op(op("T9", inode())))


if __name__ == "__main__":
    unittest.main()
