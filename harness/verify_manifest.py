"""Check that an image still matches its manifest.

1. The image hash equals the one recorded.
2. For every file the recipe touched, the timestamps read now equal the
   recorded final state.
3. Each operation had the effect its technique should have, and no other:
   requested values were written, side effects are the expected ones and the
   remaining timestamps did not change (see check_op).

Usage: python3 harness/verify_manifest.py build/t1_touch.manifest.json
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "generator"))
from inspect_inode import read_inode  # noqa: E402

FIELDS = ("atime", "mtime", "ctime", "crtime")
# The kernel stamps inodes with a coarse clock that can lag slightly, and an
# operation takes some time to finish.
CLOCK_LAG_S = 1
OP_WINDOW_S = 30


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def parse_time(value: str) -> dict:
    """ISO 8601 -> {"sec", "nsec"}. Values without a time zone are UTC."""
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    whole = t.replace(microsecond=0)
    return {"sec": int(whole.timestamp()), "nsec": t.microsecond * 1000}


def check_op(op: dict) -> list[str]:
    """Return what differs from the technique's expected effect."""
    tech, before, after = op["technique"], op["before"], op["after"]
    if after.get("exists") is False:
        return ["target does not exist after the operation"]
    # 128-byte inodes have no crtime
    fields = [f for f in FIELDS if f in after]
    existed = before.get("exists") is not False
    problems = []

    def unchanged(names, old=before, new=after, who="target"):
        for f in names:
            if old.get(f) != new.get(f):
                problems.append(f"{who} {f} changed unexpectedly")

    def equals(f, want, origin):
        if after.get(f) != want:
            problems.append(f"{f} is {after.get(f)}, expected {want} ({origin})")

    def near(f, start, origin):
        if f in fields and not (start - CLOCK_LAG_S <= after[f]["sec"] <= start + OP_WINDOW_S):
            problems.append(f"{f} is not the {origin}")

    real = parse_time(op["real_time_utc"])["sec"]
    if tech == "T0":
        unchanged(FIELDS)
    elif tech == "T1":
        asked = op.get("fields", ["atime", "mtime"])
        for f in asked:
            equals(f, parse_time(op["value"]), "requested value")
        near("ctime", real, "real time")
        unchanged(f for f in ("atime", "mtime", "crtime") if f not in asked)
    elif tech == "T2":
        src, src_after = op["source_before"], op["source_after"]
        for f in ("atime", "mtime"):
            equals(f, src.get(f), "source value")
        near("ctime", real, "real time")
        if existed:
            unchanged(["crtime"])
        else:
            near("crtime", real, "real time")
        # reading the source may update its atime
        unchanged(("mtime", "ctime", "crtime"), src, src_after, "source")
    elif tech == "T3":
        want = parse_time(op["value"])["sec"]
        for f in op["fields"]:
            got = after.get(f)
            if got is None or got["sec"] != want:
                problems.append(f"{f} is {got}, expected sec {want} (requested value)")
            # the nanoseconds may stay as they were or be zeroed, never invented
            elif got["nsec"] not in (0, before.get(f, {}).get("nsec")):
                problems.append(f"{f} has unexpected nanoseconds")
        unchanged(f for f in FIELDS if f not in op["fields"])
    elif tech == "T4":
        shifted = parse_time(op["value"])["sec"]
        if op.get("action", "create") == "create" and not existed:
            stamped = FIELDS
        else:  # writing to an existing file
            stamped = ("mtime", "ctime")
        for f in stamped:
            near(f, shifted, "shifted clock time")
        unchanged(f for f in FIELDS if f not in stamped)
    elif tech == "T5":
        want = parse_time(op["value"])
        if "crtime" not in fields:  # 128-byte inodes have no nanoseconds
            want["nsec"] = 0
        for f in op["fields"]:
            equals(f, want, "requested value")
        unchanged(f for f in FIELDS if f not in op["fields"])
    elif tech == "T6":
        for f in op["fields"]:
            equals(f, {"sec": before[f]["sec"], "nsec": op["nsec"]}, "same second, requested nanoseconds")
        unchanged(f for f in FIELDS if f not in op["fields"])
    elif tech in ("C1", "C2", "C3"):  # an old file arrives from another file system
        old = parse_time(op["value"])
        equals("mtime", old, "source value")
        if tech == "C1":  # cp -p also keeps atime
            equals("atime", old, "source value")
        else:
            near("atime", real, "real time")
        near("ctime", real, "real time")
        near("crtime", real, "real time")
    elif tech == "C4":  # created with a fast clock, edited after the correction
        for f in ("atime", "crtime"):
            near(f, real + op["fast_by_s"], "fast clock time")
        for f in ("mtime", "ctime"):
            near(f, real, "real time")
    elif tech == "C5":
        for f in ("mtime", "ctime"):
            near(f, real, "real time")
        unchanged(("atime", "crtime"))
    else:
        problems.append(f"no expected effect defined for {tech}")
    # only a raw write that skips the checksum may leave it wrong
    if after.get("checksum_valid", True) != op.get("update_checksum", True):
        problems.append("inode checksum is not in the expected state")
    return problems


def main(mpath: str) -> int:
    m = json.loads(Path(mpath).read_text())
    img = Path(mpath).parent / m["image"]
    problems = []
    if sha256(img) != m["image_sha256"]:
        problems.append("image hash differs from manifest")

    for op in m["operations"]:
        changed = {f for f in FIELDS if op["before"].get(f) != op["after"].get(f)}
        op_summary = ", ".join(sorted(changed)) or "nothing"
        print(f"op {op['index']} {op['technique']} on {op['target']}: changed {op_summary}")
        problems += [f"op {op['index']} ({op['technique']}): {p}" for p in check_op(op)]

    last = {op["target"]: op["after"] for op in m["operations"]}
    for target, after in last.items():  # allowed, but the reader should know
        lost = [f for f in FIELDS if after.get(f) != m["final_state"][target].get(f)]
        if lost:
            print(f"NOTE: {target}: {', '.join(lost)} changed again after the operation")

    for target, after in m["final_state"].items():
        if after.get("exists") is False:
            continue
        now = read_inode(str(img), "/" + target.lstrip("/"))
        for f in (*FIELDS, "checksum_valid"):
            if now.get(f) != after.get(f):
                problems.append(f"{target}: {f} differs from manifest")

    for p in problems:
        print("FAIL:", p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
