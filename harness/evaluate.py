"""Run FJTA and The Sleuth Kit on the corpus and compare them with the manifests.

FJTA raises TIMESTOMP events, so it is scored: did it flag the manipulated
file, and which timestamps? The Sleuth Kit only shows timestamps, so it is
checked for correct values, and two well-known signs are looked for in what
istat shows: a time earlier than crtime, and zero nanoseconds.

Run inside the VM, after harness/setup_tools.sh:
    python3 harness/evaluate.py build/*.manifest.json --out results/
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

FIELDS = ("atime", "mtime", "ctime", "crtime")
ISTAT_LABELS = {"Accessed": "atime", "File Modified": "mtime",
                "Inode Modified": "ctime", "File Created": "crtime"}
CONDITIONS = ("no activity", "light activity", "busy", "128-byte inodes")
COLUMNS = ("scenario", "op", "technique", "condition", "target", "fjta", "fjta_fields", "fjta_missed_fields",
           "fjta_other_files", "tsk_values_correct", "inode_signs")


def run(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


# --- FJTA ---------------------------------------------------------------

def fjta_flags(events: list[dict]) -> dict[int, dict]:
    """inode -> {"name", "fields"} for every inode with a TIMESTOMP event."""
    flagged: dict[int, dict] = {}
    for e in events:
        if "TIMESTOMP" not in e["action"].split("|"):
            continue
        entry = flagged.setdefault(e["inode"], {"name": str(e["inode"]), "fields": set()})
        for names in e["names"].values():
            entry["name"] = names[0]
        for part in e["info"].split("|"):
            if "(Timestomp" in part:
                entry["fields"].add(part.split(":")[0].strip().lower())
    return flagged


def is_control(op: dict) -> bool:
    return op["technique"] == "T0" or op["technique"].startswith("C")


def manipulated_fields(op: dict) -> set[str]:
    if is_control(op):
        return set()
    if op["technique"] == "T4" and op.get("action") == "modify":
        return {"mtime", "ctime"}
    fields = {"T1": set(op.get("fields", ["atime", "mtime"])),
              "T2": {"atime", "mtime"}, "T3": set(op.get("fields", [])),
              "T4": set(FIELDS)}[op["technique"]]
    return fields & op["after"].keys()  # 128-byte inodes have no crtime


def edit_lost(op: dict, final: dict) -> bool:
    """True if the image ended up with the values from before the operation."""
    fields = manipulated_fields(op)
    return bool(fields) and op["before"].get("exists") is not False and all(
        final.get(f) == op["before"].get(f) for f in fields)


def classify(op: dict, final: dict, flagged: dict[int, dict] | None, targets: set[int]) -> dict:
    """Score FJTA for one operation. `targets` are all manipulated inodes of the
    image; `flagged` is None if FJTA did not finish."""
    if flagged is None:
        return {"fjta": "tool error", "fjta_fields": [], "fjta_missed_fields": [], "fjta_other_files": []}
    hit = flagged.get(op["after"]["inode"])
    others = sorted(v["name"] for i, v in flagged.items() if i not in targets)
    if is_control(op):
        result = "false alarm" if flagged else "no alarm (correct)"
    elif hit:
        result = "detected"
    elif edit_lost(op, final):
        result = "nothing left to detect"
    elif others:
        # the flagged file is not the target of the operation
        result = "other file only"
    else:
        result = "missed"
    found = hit["fields"] if hit else set()
    missed = manipulated_fields(op) - found if hit else set()
    return {"fjta": result, "fjta_fields": sorted(found), "fjta_missed_fields": sorted(missed),
            "fjta_other_files": others}


# --- The Sleuth Kit -----------------------------------------------------

def parse_istat(text: str) -> dict:
    out = {}
    for label, y, rest, ns in re.findall(
            r"^([A-Z][A-Za-z ]+):\s+(\d{4})(-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.(\d{9}))? \(UTC\)", text, re.M):
        if label in ISTAT_LABELS:
            t = dt.datetime.strptime(y + rest, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
            out[ISTAT_LABELS[label]] = {"sec": int(t.timestamp()), "nsec": int(ns or 0)}
    return out


def parse_bodyfile(text: str) -> dict[int, dict]:
    """`fls -m` output -> inode -> seconds. The format has no nanoseconds."""
    out = {}
    for line in text.splitlines():
        cols = line.split("|")
        out[int(cols[2].split("-")[0])] = dict(zip(FIELDS, map(int, cols[7:11])))
    return out


def inode_signs(t: dict) -> list[str]:
    key = lambda f: (t[f]["sec"], t[f]["nsec"])  # noqa: E731
    signs = [f"{f} < crtime" for f in ("atime", "mtime", "ctime")
             if "crtime" in t and key(f) < key("crtime")]
    # 128-byte inodes (no crtime) never have nanoseconds, so zero means nothing
    zero = [f for f in FIELDS if "crtime" in t and t[f]["nsec"] == 0]
    return signs + ([f"zero ns: {' '.join(zero)}"] if zero else [])


# --- report -------------------------------------------------------------

def condition(m: dict) -> str:
    if m["filesystem"].get("inode_size", 256) == 128:
        return "128-byte inodes"
    if m.get("background_files"):
        return "busy"
    return "light activity" if m.get("post_activity", {}).get("files") else "no activity"


def evaluate(mpath: Path, fjta_dir: Path, raw: Path | None = None) -> list[dict]:
    """Score one image. With `raw`, keep what each tool printed in that folder."""
    m = json.loads(mpath.read_text())
    img = str(mpath.parent / m["image"])

    def keep(suffix: str, text: str) -> str:
        if raw:
            (raw / f"{m['scenario']}.{suffix}").write_text(text)
        return text

    p = subprocess.run([str(fjta_dir / ".venv/bin/python"), str(fjta_dir / "fjta.py"), "-i", img],
                       capture_output=True, text=True)
    keep("fjta.jsonl", p.stdout)
    keep("fjta.log", p.stderr)
    if p.returncode:
        print(f"FJTA failed on {m['image']}: {p.stderr.strip().splitlines()[-1]}", file=sys.stderr)
        flagged = None
    else:
        flagged = fjta_flags([json.loads(line) for line in p.stdout.splitlines()])
    body = parse_bodyfile(keep("bodyfile", run("fls", "-r", "-m", "/", "-z", "UTC", img)))
    targets = {op["after"]["inode"] for op in m["operations"] if not is_control(op)}
    rows = []
    for op in m["operations"]:
        final, ino = m["final_state"][op["target"]], op["after"]["inode"]
        shown = parse_istat(keep(f"istat-{ino}.txt", run("istat", "-z", "UTC", img, str(ino))))
        truth = {f: final[f] for f in FIELDS if f in final}
        correct = shown == truth and all(body[ino][f] == v["sec"] for f, v in truth.items())
        rows.append({"scenario": m["scenario"], "op": op["index"], "technique": op["technique"],
                     "condition": condition(m), "mounted": bool(op.get("while_mounted")),
                     "target": op["target"], **classify(op, final, flagged, targets),
                     "tsk_values_correct": "yes" if correct else "no",
                     "inode_signs": inode_signs(shown)})
    return rows


def matrix(rows: list[dict], value) -> list[str]:
    """Technique x condition table; `value` gives the text of one operation."""
    label = lambda r: r["technique"] + (" (mounted)" if r["mounted"] else "")  # noqa: E731
    lines = ["| Technique | " + " | ".join(CONDITIONS) + " |", "|---|" + "---|" * len(CONDITIONS)]
    for tech in sorted({label(r) for r in rows}):
        cells = [", ".join(sorted({value(r) for r in rows if label(r) == tech and r["condition"] == c})) or "-"
                 for c in CONDITIONS]
        lines.append(f"| {tech} | " + " | ".join(cells) + " |")
    return lines


def cell(value) -> str:
    return (", ".join(value) or "-") if isinstance(value, list) else str(value)


def write_report(rows: list[dict], out: Path, versions: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "evaluation.csv", "w", newline="\n") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        w.writerows([[cell(r[c]) for c in COLUMNS] for r in rows])
    lines = ["# Tool evaluation", "",
             "Generated by `harness/evaluate.py`; see `docs/evaluation.md` for how to read it.", "",
             *[f"- {k}: {v}" for k, v in versions.items()], "",
             "## FJTA, by technique and condition", "", *matrix(rows, lambda r: r["fjta"]), "",
             "## The Sleuth Kit, timestamps shown correctly", "",
             *matrix(rows, lambda r: r["tsk_values_correct"]), "", "## By operation", "",
             "| Scenario | Technique | Condition | File | FJTA | Timestamps flagged | Not flagged | Other files flagged "
             "| TSK values correct | Signs in the inode |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append("| " + " | ".join(cell(r[c]) for c in COLUMNS if c != "op") + " |")
    (out / "evaluation.md").write_text("\n".join(lines) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("manifests", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--fjta", type=Path, default=Path(os.environ.get("FJTA_DIR", Path.home() / "fjta")))
    a = ap.parse_args()
    raw = a.out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    rows = [r for m in sorted(a.manifests, key=lambda p: p.name.split(".")[0])
            for r in evaluate(m, a.fjta, raw)]
    env = json.loads(a.manifests[0].read_text())["environment"]
    version = re.search(r'"(.+)"', (a.fjta / "journalparser/version.py").read_text()).group(1)
    commit = run("git", "-C", str(a.fjta), "describe", "--always", "--dirty").strip()
    write_report(rows, a.out, {
        "FJTA": f"{version} ({commit})",
        "pytsk3 (used by FJTA)": run(str(a.fjta / ".venv/bin/python"), "-c",
                                     "import pytsk3; print(pytsk3.get_version())").strip(),
        "The Sleuth Kit": run("istat", "-V").strip().split()[-1],
        "Corpus built with": f"kernel {env['kernel']}, {env['e2fsprogs']}"})
    print((a.out / "evaluation.md").read_text())


if __name__ == "__main__":
    main()
