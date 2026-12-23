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
import time
from contextlib import contextmanager
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from inspect_inode import read_inode  # noqa: E402
from raw_inode import write_timestamps  # noqa: E402

TECHNIQUES = {"T0", "T1", "T2", "T3", "T4", "T5", "T6",  # manipulation (T0: none)
              "C1", "C2", "C3", "C4", "C5"}       # legitimate use, see README
DEBUGFS_FIELDS = {"atime", "mtime", "ctime", "crtime"}


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def private_mounts() -> None:
    """Hide the mounts of this process from the rest of the system.

    A clock jump makes systemd start overdue services, some with their own copy
    of the mount table. While one runs, an unmounted image is still in use and
    can change after its hash was taken.
    """
    os.unshare(os.CLONE_NEWNS)
    sh("mount", "--make-rprivate", "/")


def in_disposable_vm() -> bool:
    """T4 and C4 change the system clock, so they only run where that is harmless."""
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
        if self.fs.get("journal_mb"):  # otherwise mkfs.ext4 chooses by image size
            args += ["-J", f"size={self.fs['journal_mb']}"]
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
            deadline = time.monotonic() + 10
            while sh("losetup", "-j", str(self.path)):  # still in use, so it can still change
                if time.monotonic() > deadline:
                    raise RuntimeError(f"{self.path} is still in use after umount")
                time.sleep(0.05)

    def device(self) -> str:
        """Loop device of the mounted image."""
        return sh("losetup", "-j", str(self.path)).split(":")[0]

    def p(self, rel: str) -> Path:
        return self.mnt / rel.lstrip("/")


@contextmanager
def shifted_clock(date: str):
    """Run a block with the system clock set to `date`, then put it back."""
    if not in_disposable_vm():
        raise RuntimeError("this technique changes the system clock: run only in the VM "
                           "with EXT4TC_DISPOSABLE_VM=1")
    real, started = time.time(), time.monotonic()
    try:
        sh("date", "-u", "-s", date)
        yield
        sh("sync")
    finally:
        time.clock_settime(time.CLOCK_REALTIME, real + time.monotonic() - started)


def copy_from_outside(img: Image, op: dict) -> None:
    """C1-C3: bring an old file from another file system, as a backup or package would."""
    dest = img.p(op["target"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ext4tc-src-") as tmp:
        src = Path(tmp) / dest.name
        src.write_bytes(os.urandom(op.get("size", 1024)))
        old = int(dt.datetime.fromisoformat(op["value"].replace("Z", "+00:00")).timestamp())
        os.utime(src, (old, old))
        if op["technique"] == "C1":
            sh("cp", "-p", str(src), str(dest))
        elif op["technique"] == "C2":
            sh("tar", "-C", tmp, "-cf", f"{tmp}.tar", dest.name)
            sh("tar", "-C", str(dest.parent), "-xf", f"{tmp}.tar")
            os.unlink(f"{tmp}.tar")
        else:
            sh("rsync", "-a", str(src), str(dest))


def to_debugfs_time(value: str) -> str:
    """ISO 8601 -> debugfs format YYYYMMDDHHMMSS (UTC)."""
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    return t.strftime("%Y%m%d%H%M%S")


def to_stamp(value: str) -> dict:
    """ISO 8601 -> {"sec", "nsec"}."""
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return {"sec": int(t.replace(microsecond=0).timestamp()), "nsec": t.microsecond * 1000}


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
        written_to = str(img.path)
        if op.get("while_mounted"):
            img.mount()
            if op.get("via") == "device":  # as on a live system; the kernel caches the device, not the file
                written_to = img.device()
        else:
            img.umount()
        for field in op["fields"]:
            if field not in DEBUGFS_FIELDS:
                raise ValueError(f"T3 field not supported: {field}")
            sh("debugfs", "-w", "-R",
               f"set_inode_field {target} {field} {to_debugfs_time(op['value'])}",
               written_to)
        if op.get("drop_caches"):  # makes the kernel read the edited inode again
            sh("sync")
            Path("/proc/sys/vm/drop_caches").write_text("3")
    elif tech == "T4":  # create or modify the file under a shifted clock
        img.mount()
        if op.get("action", "create") == "create":  # before the shift: only the file gets the fake time
            img.p(target).parent.mkdir(parents=True, exist_ok=True)
        with shifted_clock(op["value"]):
            action = op.get("action", "create")
            if action == "create":
                img.p(target).write_bytes(os.urandom(op.get("size", 1024)))
            elif action == "modify":
                with open(img.p(target), "ab") as f:
                    f.write(b"x")
    elif tech == "T5":  # bytes written into the image file, without kernel or e2fsprogs
        img.umount()
        stamp = to_stamp(op["value"])
        write_timestamps(img.path, "/" + target.lstrip("/"), {f: stamp for f in op["fields"]},
                         op["update_checksum"])
    elif tech == "T6":  # only the nanoseconds change; the low 2 bits extend the seconds
        img.umount()
        now = read_inode(str(img.path), "/" + target.lstrip("/"))
        for field in op["fields"]:
            extra = op["nsec"] << 2 | (now[field]["sec"] >> 32 & 3)
            sh("debugfs", "-w", "-R", f"set_inode_field {target} {field}_extra {extra}", str(img.path))
    elif tech in ("C1", "C2", "C3"):
        img.mount()
        copy_from_outside(img, op)
    elif tech == "C4":  # the clock was fast, was corrected, and the file is still in use
        img.mount()
        img.p(target).parent.mkdir(parents=True, exist_ok=True)
        with shifted_clock(f"@{int(time.time()) + op['fast_by_s']}"):
            img.p(target).write_bytes(os.urandom(op.get("size", 1024)))
        with open(img.p(target), "ab") as f:
            f.write(b"x")
    elif tech == "C5":  # ordinary use: edit, change permissions, rename and back
        img.mount()
        p, other = img.p(target), img.p(target + ".renamed")
        with open(p, "ab") as f:
            f.write(b"x")
        p.chmod(0o600)
        p.rename(other)
        other.rename(p)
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


def background(img: Image, count: int) -> None:
    """Files that were already there, 50 per directory."""
    for i in range(count):
        p = img.p(f"data/d{i // 50:03d}/f{i:05d}.bin")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(os.urandom(int.from_bytes(os.urandom(2), "big") % 16384))


def post_activity(img: Image, files: int = 0, rounds: int = 1, chmod: str | None = None) -> None:
    """New 4 KiB files. With several rounds, each one also deletes the files of
    the round before and ends in a sync, so the journal keeps moving. `chmod`
    names a file that gets new permissions, which makes the kernel write its inode."""
    if chmod:
        img.mount()
        img.p(chmod).chmod(0o600)
    previous: list[Path] = []
    for _ in range(rounds if files else 0):
        img.mount()
        for p in previous:
            p.unlink()
        previous = [img.p(f"noise_{os.urandom(4).hex()}.bin") for _ in range(files)]
        for p in previous:
            p.write_bytes(os.urandom(4096))
        if rounds > 1:
            sh("sync")


def build(recipe_path: Path, out_dir: Path) -> Path:
    recipe = yaml.safe_load(recipe_path.read_text())
    sid = recipe["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    img = Image(out_dir / f"{sid}.img", recipe.get("filesystem", {}))
    img.create()
    img.mount()
    background(img, recipe.get("background_files", 0))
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

    post_activity(img, **recipe.get("post_activity", {}))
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
        "background_files": recipe.get("background_files", 0),
        "post_activity": recipe.get("post_activity", {}),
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
    private_mounts()
    for r in a.recipes:
        print(build(r, a.out))


if __name__ == "__main__":
    main()
