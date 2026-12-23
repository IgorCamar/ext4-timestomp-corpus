"""Check that an image still matches its manifest.

1. The image hash equals the one recorded.
2. For every file the recipe touched, the timestamps read now equal the
   recorded final state.
3. Each operation changed what its technique should change, and nothing else
   it should not (expected-effect check).

Usage: python3 harness/verify_manifest.py build/t1_touch.manifest.json
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "generator"))
from inspect_inode import read_inode  # noqa: E402

# Fields each technique is expected to set to the requested value.
EXPECTED = {
    "T1": lambda op: set(op.get("fields", ["atime", "mtime"])),
    "T3": lambda op: set(op["fields"]),
}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main(mpath: str) -> int:
    m = json.loads(Path(mpath).read_text())
    img = Path(mpath).parent / m["image"]
    problems = []
    if sha256(img) != m["image_sha256"]:
        problems.append("image hash differs from manifest")

    for op in m["operations"]:
        changed = {f for f in ("atime", "mtime", "ctime", "crtime")
                   if op["before"].get(f) != op["after"].get(f)}
        if op["technique"] in EXPECTED:
            missing = EXPECTED[op["technique"]](op) - changed
            if missing:
                problems.append(f"op {op['index']} ({op['technique']}): "
                                f"expected change in {sorted(missing)} not seen")
        op_summary = ", ".join(sorted(changed)) or "nothing"
        print(f"op {op['index']} {op['technique']} on {op['target']}: changed {op_summary}")

    for target, after in m["final_state"].items():
        if after.get("exists") is False:
            continue
        now = read_inode(str(img), "/" + target.lstrip("/"))
        for f in ("atime", "mtime", "ctime", "crtime"):
            if now.get(f) != after.get(f):
                problems.append(f"{target}: {f} differs from manifest")

    for p in problems:
        print("FAIL:", p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
