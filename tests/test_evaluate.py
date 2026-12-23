"""Tests for the scoring rules. No tools, images or VM needed."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "harness"))
from evaluate import (classify, condition, fjta_flags, inode_signs, matrix, parse_bodyfile,  # noqa: E402
                      parse_istat, parse_plaso, plaso_result, edit_lost, variant)

FIELDS = ("atime", "mtime", "ctime", "crtime")
REAL, FAKE = {"sec": 2000, "nsec": 5}, {"sec": 1000, "nsec": 5}
real, fake = dict.fromkeys(FIELDS, REAL), dict.fromkeys(FIELDS, FAKE)


def op(tech, before=real, after=fake):
    return {"technique": tech, "fields": list(FIELDS), "before": before, "after": {"inode": 13, **after}}


def event(inode, name, action, info=""):
    return {"inode": inode, "names": {"2": [name]}, "action": action, "info": info}


class Scoring(unittest.TestCase):
    def score(self, o, final, flagged, targets=frozenset({13})):
        return classify(o, final, flagged, targets)["fjta"]

    def test_flags_read_only_timestomp_events(self):
        flags = fjta_flags([event(13, "a", "ACCESS|TIMESTOMP", "Atime: 1:2 (Timestomp)|Mtime: 1:2"),
                            event(14, "b", "ACCESS", "Atime: 1:2")])
        self.assertEqual(flags, {13: {"name": "a", "fields": {"atime"}}})

    def test_outcomes(self):
        hit = {13: {"name": "a", "fields": {"atime"}}}
        other = {14: {"name": "bin", "fields": {"mtime"}}}
        self.assertEqual(self.score(op("T3"), fake, hit), "detected")
        self.assertEqual(self.score(op("T3"), fake, {}), "missed")
        self.assertEqual(self.score(op("T3"), real, {}), "nothing left to detect")
        self.assertEqual(self.score(op("T4", {"exists": False}), fake, other), "other file only")
        self.assertEqual(self.score(op("T0", real, real), real, {}, set()), "no alarm (correct)")
        self.assertEqual(self.score(op("T0", real, real), real, other, set()), "false alarm")

    def test_missed_fields_are_listed(self):
        r = classify(op("T3"), fake, {13: {"name": "a", "fields": {"atime", "mtime", "ctime"}}}, {13})
        self.assertEqual(r["fjta_missed_fields"], ["crtime"])

    def test_t4_modify_only_stamps_mtime_and_ctime(self):
        o = {**op("T4"), "action": "modify"}
        r = classify(o, fake, {13: {"name": "a", "fields": {"mtime", "ctime"}}}, {13})
        self.assertEqual(r["fjta_missed_fields"], [])

    def test_any_alarm_on_legitimate_use_is_false(self):
        hit = {13: {"name": "a", "fields": {"mtime"}}}
        self.assertEqual(self.score(op("C2"), fake, hit, set()), "false alarm")
        self.assertEqual(self.score(op("C2"), fake, {}, set()), "no alarm (correct)")

    def test_128_byte_inode_does_not_miss_crtime(self):
        after = {f: FAKE for f in FIELDS if f != "crtime"}
        r = classify(op("T4", real, after), after, {13: {"name": "a", "fields": set(after)}}, {13})
        self.assertEqual(r["fjta_missed_fields"], [])

    def test_tool_error_is_not_a_miss(self):
        self.assertEqual(self.score(op("T1"), fake, None), "tool error")

    def test_istat_without_nanoseconds(self):
        t = parse_istat("Accessed:\t1970-01-01 00:16:40 (UTC)\n")
        self.assertEqual(t, {"atime": {"sec": 1000, "nsec": 0}})
        self.assertEqual(inode_signs(t), [])

    def test_wrong_file_flagged(self):
        self.assertEqual(self.score(op("T1"), fake, {99: {"name": "a", "fields": {"mtime"}}}), "other file only")

    def test_condition(self):
        m = {"filesystem": {"inode_size": 256}, "background_files": 0, "post_activity": {"files": 20}}
        self.assertEqual(condition(m), "light activity")
        self.assertEqual(condition({**m, "background_files": 9}), "busy")
        self.assertEqual(condition({**m, "filesystem": {"inode_size": 128}}), "128-byte inodes")

    def test_matrix_separates_mounted_edits(self):
        row = {"condition": "busy", "variant": variant({"technique": "T3"}), "x": "a"}
        lines = matrix([row, {**row, "variant": variant({"technique": "T3", "while_mounted": True}), "x": "b"}], lambda r: r["x"])
        self.assertEqual(lines[2:], ["| T3 | - | - | a | - | - | - | - |", "| T3 (mounted) | - | - | b | - | - | - | - |"])

    def test_edit_is_lost_when_no_false_value_is_left(self):
        old, fake, later = ({"sec": s, "nsec": 0} for s in (100, 5, 200))
        op = {"technique": "T3", "fields": ["mtime", "ctime"], "before": {"mtime": old, "ctime": old},
              "after": {"mtime": fake, "ctime": fake}}
        self.assertTrue(edit_lost(op, {"mtime": old, "ctime": old}))
        self.assertTrue(edit_lost(op, {"mtime": old, "ctime": later}))  # a later chmod set ctime
        self.assertFalse(edit_lost(op, {"mtime": fake, "ctime": later}))

    def test_variants(self):
        live = {"technique": "T3", "while_mounted": True, "via": "device"}
        self.assertEqual(variant(live), "T3 (mounted, device)")
        self.assertEqual(variant({**live, "drop_caches": True}), "T3 (mounted, device, caches dropped)")
        self.assertEqual(variant({"technique": "T4", "action": "modify"}), "T4 (modify)")
        self.assertEqual(variant({"technique": "T5", "update_checksum": False}), "T5 (old checksum)")
        self.assertEqual(variant({"technique": "T5", "update_checksum": True}), "T5")
        self.assertEqual(variant({"technique": "T6", "nsec": 0}), "T6 (zero)")
        self.assertEqual(variant({"technique": "T6", "nsec": 5}), "T6 (arbitrary)")

    def test_istat_and_bodyfile(self):
        t = parse_istat("Accessed:\t1970-01-01 00:33:20.000000005 (UTC)\n"
                        "File Modified:\t1970-01-01 00:16:40.000000000 (UTC)\n")
        self.assertEqual(t, {"atime": REAL, "mtime": {"sec": 1000, "nsec": 0}})
        self.assertEqual(parse_bodyfile("0|/a|13|r/rrw-r--r--|0|0|1|1|2|3|4"),
                         {13: {"atime": 1, "mtime": 2, "ctime": 3, "crtime": 4}})

    def test_plaso_timeline(self):
        def line(desc, cls, value, data_type="fs:stat"):
            return json.dumps({"data_type": data_type, "inode": "13", "timestamp_desc": desc,
                               "date_time": {"__class_name__": cls, "timestamp": value}})
        t = parse_plaso("\n".join([
            line("Last Access Time", "PosixTimeInNanoseconds", 2000 * 10**9 + 5),
            line("Content Modification Time", "PosixTime", 1000),
            line("Creation Time", "PosixTimeInNanoseconds", -1),
            line("Creation Time", "PosixTime", 7, "other:data")]))
        self.assertEqual(t, {13: {"atime": REAL, "mtime": {"sec": 1000, "nsec": 0},
                                  "crtime": {"sec": -1, "nsec": 999999999}}})

    def test_plaso_result(self):
        self.assertEqual(plaso_result({13: real}, 13, real), "yes")
        self.assertEqual(plaso_result({13: fake}, 13, real), "no")
        self.assertEqual(plaso_result({}, 13, real), "no")
        self.assertEqual(plaso_result(None, 13, real), "tool error")

    def test_inode_signs(self):
        self.assertEqual(inode_signs(real), [])
        self.assertEqual(inode_signs({**real, "mtime": {"sec": 1000, "nsec": 0}}),
                         ["mtime < crtime", "zero ns: mtime"])


if __name__ == "__main__":
    unittest.main()
