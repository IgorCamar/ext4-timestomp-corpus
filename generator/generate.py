"""Build one ext4 image from a YAML recipe and write its ground-truth manifest.

Run as root INSIDE the disposable VM (see Vagrantfile). It creates a loop
image, populates files, applies the timestamp-manipulation techniques listed
in the recipe and records, for every operation, the timestamps read from the
image before and after.

Usage:
    sudo python3 generator/generate.py recipes/t1_touch.yaml --out build/
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from inspect_inode import read_inode  # noqa: E402

TECHNIQUES = {"T0", "T1", "T2", "T3", "T4"}
DEBUGFS_FIELDS = {"atime", "mtime", "ctime", "crtime"}


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def in_disposable_vm() -> bool:
    """T4 changes the system clock, so it only runs where that is harmless."""
    return os.environ.get("EXT4TC_DISPOSABLE_VM") == "1"


class Image:
    def __init__(self, path: Path, fs: dict):
        self.path = path
        self.fs = fs
        self.mnt = Path(tempfile.mkdtemp(prefix="ext4tc-"))
        self.mounted = False

    def create(self) -> None:
        sh("truncate", "-s", f"{self.fs.get('size_mb', 64)}M", str(self.path))
        args = ["mkfs.ext4", "-q", "-F", "-I", str(self.fs.get("inode_size", 256))]
        if self.fs.get("label"):
            args += ["-L", self.fs["label"]]
        sh(*args, str(self.path))

    def mount(self) -> None:
        if not self.mounted:
            opts = f"loop,data={self.fs.get('journal_mode', 'ordered')}"
            sh("mount", "-o", opts, str(self.path), str(self.mnt))
            self.mounted = True

    def umount(self) -> None:
        if self.mounted:
            sh("sync")
            sh("umount", str(self.mnt))
            self.mounted = False

    def p(self, rel: str) -> Path:
        return self.mnt / rel.lstrip("/")


def to_debugfs_time(value: str) -> str:
    """ISO 8601 -> debugfs format YYYYMMDDHHMMSS (UTC)."""
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    return t.strftime("%Y%m%d%H%M%S")


def apply_op(img: Image, op: dict) -> None:
    tech, target = op["technique"], op["target"]
    if tech == "T0":
        return
    if tech == "T1":  # touch: atime and/or mtime, through the kernel
        img.mount()
        for field in op.get("fields", ["atime", "mtime"]):
            flag = {"atime": "-a", "mtime": "-m"}[field]
            sh("touch", flag, "-d", op["value"], str(img.p(target)))
    elif tech == "T2":  # cp --preserve=timestamps
        img.mount()
        img.p(target).parent.mkdir(parents=True, exist_ok=True)
        sh("cp", "--preserve=timestamps", str(img.p(op["source"])), str(img.p(target)))
    elif tech == "T3":  # debugfs writes the inode directly
        if op.get("while_mounted"):
            img.mount()  # reproduces the risky live edit described by Kroll (2025)
        else:
            img.umount()
        for field in op["fields"]:
            if field not in DEBUGFS_FIELDS:
                raise ValueError(f"T3 field not supported: {field}")
            sh("debugfs", "-w", "-R",
               f"set_inode_field {target} {field} {to_debugfs_time(op['value'])}",
               str(img.path))
    elif tech == "T4":  # create or modify the file under a shifted clock
        if not in_disposable_vm():
            raise RuntimeError("T4 changes the system clock: run only in the VM "
                               "with EXT4TC_DISPOSABLE_VM=1")
        img.mount()
        if op.get("action", "create") == "create":  # before the shift: only the file gets the fake time
            img.p(target).parent.mkdir(parents=True, exist_ok=True)
        real = dt.datetime.now(dt.timezone.utc)
        try:
            sh("date", "-u", "-s", op["value"])
            action = op.get("action", "create")
            if action == "create":
                img.p(target).write_bytes(os.urandom(op.get("size", 1024)))
            elif action == "modify":
                with open(img.p(target), "ab") as f:
                    f.write(b"x")
            sh("sync")
        finally:
            sh("date", "-u", "-s", real.strftime("%Y-%m-%d %H:%M:%S"))
    else:
        raise ValueError(f"unknown technique {tech}")


def snapshot(img: Image, target: str) -> dict:
    """Read the target's timestamps from the image itself (not the page cache).

    A mounted image stays mounted: `sync` commits the journal and writes the
    metadata back, so debugfs sees the current inode. Unmounting here would add
    journal transactions that the recipe did not ask for.
    """
    if img.mounted:
        sh("sync")
    try:
        return read_inode(str(img.path), "/" + target.lstrip("/"))
    except FileNotFoundError:
        return {"path": target, "exists": False}


def build(recipe_path: Path, out_dir: Path) -> Path:
    recipe = yaml.safe_load(recipe_path.read_text())
    sid = recipe["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    img = Image(out_dir / f"{sid}.img", recipe.get("filesystem", {}))
    img.create()
    img.mount()
    for f in recipe.get("files", []):
        p = img.p(f["path"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(os.urandom(f.get("size", 1024)))
    sh("sync")

    ops_log = []
    for i, op in enumerate(recipe.get("operations", [])):
        if op["technique"] not in TECHNIQUES:
            raise ValueError(f"operation {i}: unknown technique {op['technique']}")
        before = snapshot(img, op["target"])
        src_before = snapshot(img, op["source"]) if "source" in op else None
        started = dt.datetime.now(dt.timezone.utc).isoformat()
        apply_op(img, op)
        entry = {"index": i, **op, "real_time_utc": started,
                 "before": before, "after": snapshot(img, op["target"])}
        if src_before is not None:  # reading the source can itself change its atime
            entry["source_before"] = src_before
            entry["source_after"] = snapshot(img, op["source"])
        ops_log.append(entry)

    for _ in range(recipe.get("post_activity", {}).get("files", 0)):
        img.mount()
        (img.p(f"noise_{os.urandom(4).hex()}.bin")).write_bytes(os.urandom(4096))
    img.umount()
    shutil.rmtree(img.mnt, ignore_errors=True)

    touched = {f["path"] for f in recipe.get("files", [])}
    for op in recipe.get("operations", []):
        touched.add(op["target"])
        if "source" in op:
            touched.add(op["source"])
    final_state = {t: snapshot(img, t) for t in sorted(touched)}

    manifest = {
        "schema": "ext4tc-manifest/0.1",
        "scenario": sid,
        "description": recipe.get("description", ""),
        "recipe_file": recipe_path.name,
        "image": img.path.name,
        "image_sha256": sha256(img.path),
        "environment": {
            "kernel": platform.release(),
            "e2fsprogs": subprocess.run(["mkfs.ext4", "-V"], capture_output=True,
                                        text=True).stderr.strip().splitlines()[0],
            "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        },
        "filesystem": recipe.get("filesystem", {}),
        "operations": ops_log,
        "final_state": final_state,
    }
    mpath = out_dir / f"{sid}.manifest.json"
    mpath.write_text(json.dumps(manifest, indent=2))
    return mpath


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("recipes", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, default=Path("build"))
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run as root inside the VM (mount and debugfs -w need it)")
    for r in a.recipes:
        print(build(r, a.out))


if __name__ == "__main__":
    main()
