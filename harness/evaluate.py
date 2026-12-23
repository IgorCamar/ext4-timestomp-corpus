"""Run FJTA, The Sleuth Kit and Plaso on the corpus and compare them with the manifests.

FJTA raises TIMESTOMP events, so it is scored: did it flag the manipulated
file, and which timestamps? The Sleuth Kit and Plaso only show timestamps, so
they are checked for correct values. Two well-known signs are looked for in
what istat shows: a time earlier than crtime, and zero nanoseconds.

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
import tempfile
from pathlib import Path

FIELDS = ("atime", "mtime", "ctime", "crtime")
ISTAT_LABELS = {"Accessed": "atime", "File Modified": "mtime",
                "Inode Modified": "ctime", "File Created": "crtime"}
PLASO_LABELS = {"Last Access Time": "atime", "Content Modification Time": "mtime",
                "Metadata Modification Time": "ctime", "Creation Time": "crtime"}
PLASO_IMAGE = "ext4tc-plaso"  # local tag set by harness/setup_tools.sh
CONDITIONS = ("no activity", "light activity", "busy", "128-byte inodes", "data=journal", "data=writeback",
              "target changed later")
COLUMNS = ("scenario", "op", "technique", "condition", "target", "fjta", "fjta_fields", "fjta_missed_fields",
           "fjta_other_files", "tsk_values_correct", "plaso_values_correct", "inode_signs")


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
              "T2": {"atime", "mtime"}, "T4": set(FIELDS),
              **dict.fromkeys(("T3", "T5", "T6"), set(op.get("fields", [])))}[op["technique"]]
    return fields & op["after"].keys()  # 128-byte inodes have no crtime


def edit_lost(op: dict, final: dict) -> bool:
    """True if none of the false values is left in the image."""
    fields = manipulated_fields(op)
    return bool(fields) and op["before"].get("exists") is not False and all(
        final.get(f) != op["after"].get(f) for f in fields)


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


# --- Plaso --------------------------------------------------------------

def parse_plaso(text: str) -> dict[int, dict]:
    """psort `json_line` output of the filestat parser -> inode -> timestamps."""
    out: dict[int, dict] = {}
    for line in text.splitlines():
        e = json.loads(line)
        if e.get("data_type") != "fs:stat" or e["timestamp_desc"] not in PLASO_LABELS:
            continue
        t = e["date_time"]
        # 128-byte inodes give PosixTime, in whole seconds
        scale = {"PosixTimeInNanoseconds": 10**9, "PosixTime": 1}[t["__class_name__"]]
        sec, rest = divmod(t["timestamp"], scale)
        out.setdefault(int(e["inode"]), {})[PLASO_LABELS[e["timestamp_desc"]]] = {"sec": sec, "nsec": rest}
    return out


def plaso_result(timeline: dict[int, dict] | None, inode: int, truth: dict) -> str:
    if timeline is None:
        return "tool error"
    return "yes" if timeline.get(inode) == truth else "no"


def run_plaso(img: Path) -> tuple[str | None, str]:
    """Timeline of one image as JSON lines (None if Plaso failed) and its log.

    Only the filestat parser runs: the corpus has no logs or databases to parse."""
    quiet = ["-q", "--status_view", "none"]
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o777)  # the container runs as its own user
        docker = ["sudo", "docker", "run", "--rm", "--network", "none", "-v", f"{img.resolve().parent}:/img:ro",
                  "-v", f"{tmp}:/out", PLASO_IMAGE]
        log = ""
        for args in (["log2timeline", *quiet, "--single-process", "--hashers", "none", "--parsers", "filestat",
                      "--partitions", "all", "--logfile", "/out/1.log.gz", "--storage-file", "/out/t.plaso",
                      f"/img/{img.name}"],
                     ["psort", *quiet, "-o", "json_line", "--logfile", "/out/2.log.gz", "-w", "/out/t.jsonl",
                      "/out/t.plaso"]):
            p = subprocess.run([*docker, *args], capture_output=True, text=True)
            log += p.stdout + p.stderr
            if p.returncode:
                return None, log
        timeline = Path(tmp, "t.jsonl")
        return (timeline.read_text() if timeline.exists() else None), log


# --- report -------------------------------------------------------------

def condition(m: dict) -> str:
    if m["filesystem"].get("inode_size", 256) == 128:
        return "128-byte inodes"
    if m["filesystem"].get("journal_mode", "ordered") != "ordered":  # these also have light activity
        return f"data={m['filesystem']['journal_mode']}"
    if m.get("post_activity", {}).get("chmod"):
        return "target changed later"
    if m.get("background_files"):
        return "busy"
    return "light activity" if m.get("post_activity", {}).get("files") else "no activity"


def variant(op: dict) -> str:
    """Technique as shown in the tables, with what sets the operation apart."""
    mounted = ["mounted"] * bool(op.get("while_mounted")) + ["device"] * (op.get("via") == "device") \
        + ["caches dropped"] * bool(op.get("drop_caches"))
    detail = {"T3": ", ".join(mounted),
              "T4": "modify" if op.get("action") == "modify" else "",
              "T5": "" if op.get("update_checksum", True) else "old checksum",
              "T6": "arbitrary" if op.get("nsec") else "zero"}.get(op["technique"], "")
    return op["technique"] + (f" ({detail})" if detail else "")


def evaluate(mpath: Path, fjta_dir: Path, raw: Path | None = None, plaso: bool = False) -> list[dict]:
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
    timeline = None
    if plaso:
        text, log = run_plaso(mpath.parent / m["image"])
        keep("plaso.log", log)
        if text is None:
            print(f"Plaso failed on {m['image']}", file=sys.stderr)
        else:
            timeline = parse_plaso(keep("plaso.jsonl", text))
    targets = {op["after"]["inode"] for op in m["operations"] if not is_control(op)}
    rows = []
    for op in m["operations"]:
        final, ino = m["final_state"][op["target"]], op["after"]["inode"]
        shown = parse_istat(keep(f"istat-{ino}.txt", run("istat", "-z", "UTC", img, str(ino))))
        truth = {f: final[f] for f in FIELDS if f in final}
        correct = shown == truth and all(body[ino][f] == v["sec"] for f, v in truth.items())
        rows.append({"scenario": m["scenario"], "op": op["index"], "technique": op["technique"],
                     "condition": condition(m), "variant": variant(op),
                     "target": op["target"], **classify(op, final, flagged, targets),
                     "tsk_values_correct": "yes" if correct else "no",
                     "plaso_values_correct": plaso_result(timeline, ino, truth) if plaso else "not run",
                     "inode_signs": inode_signs(shown)})
    return rows


def matrix(rows: list[dict], value) -> list[str]:
    """Technique x condition table; `value` gives the text of one operation."""
    lines = ["| Technique | " + " | ".join(CONDITIONS) + " |", "|---|" + "---|" * len(CONDITIONS)]
    for tech in sorted({r["variant"] for r in rows}):
        cells = [", ".join(sorted({value(r) for r in rows if r["variant"] == tech and r["condition"] == c})) or "-"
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
             "Generated by `harness/evaluate.py`; see `docs/methodology.md` for how to read it.", "",
             *[f"- {k}: {v}" for k, v in versions.items()], "",
             "## FJTA, by technique and condition", "", *matrix(rows, lambda r: r["fjta"]), "",
             "## The Sleuth Kit, timestamps shown correctly", "",
             *matrix(rows, lambda r: r["tsk_values_correct"]), "",
             "## Plaso, timestamps shown correctly", "",
             *matrix(rows, lambda r: r["plaso_values_correct"]), "", "## By operation", "",
             "| Scenario | Technique | Condition | File | FJTA | Timestamps flagged | Not flagged | Other files flagged "
             "| TSK values correct | Plaso values correct | Signs in the inode |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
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
            for r in evaluate(m, a.fjta, raw, plaso=True)]
    env = json.loads(a.manifests[0].read_text())["environment"]
    version = re.search(r'"(.+)"', (a.fjta / "journalparser/version.py").read_text()).group(1)
    commit = run("git", "-C", str(a.fjta), "describe", "--always", "--dirty").strip()
    write_report(rows, a.out, {
        "FJTA": f"{version} ({commit})",
        "pytsk3 (used by FJTA)": run(str(a.fjta / ".venv/bin/python"), "-c",
                                     "import pytsk3; print(pytsk3.get_version())").strip(),
        "The Sleuth Kit": run("istat", "-V").strip().split()[-1],
        "Plaso": run("sudo", "docker", "run", "--rm", "--network", "none", PLASO_IMAGE,
                     "log2timeline", "--version").strip().split()[-1],
        "Corpus built with": f"kernel {env['kernel']}, {env['e2fsprogs']}"})
    print((a.out / "evaluation.md").read_text())


if __name__ == "__main__":
    main()
