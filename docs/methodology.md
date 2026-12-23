# Methodology

How the images are built, how the ground truth is read and how the tools are scored. The [manifest format](manifest.md) and the [datasheet](datasheet.md) have their own pages.

## 1. Building an image

`generator/generate.py` turns one recipe (`recipes/*.yaml`) into one image. It runs as root inside a disposable VM and uses the real kernel and e2fsprogs. The manifest records the versions of both.

1. Create a file of the requested size and format it with `mkfs.ext4`, with the inode size of the recipe and the journal enabled.
2. Mount it with the journal mode of the recipe, `data=ordered` unless the scenario says otherwise.
3. Write the background files, if any, and the files listed in the recipe. All content is random.
4. Apply the operations in order. Read the timestamps of the target before and after each one.
5. Run the later activity, if any: a `chmod` of the target, or new 4 KiB files in one or more rounds. With several rounds, each one deletes the files of the previous round and ends with `sync`.
6. Unmount, wait until no process uses the image any more, read the final timestamps of every file named in the recipe, and hash the image with SHA-256.

### How each operation is applied

| Code | Command or action |
|---|---|
| T0 | Nothing |
| T1 | `touch -a -d` and `touch -m -d`, one call per timestamp |
| T2 | `cp --preserve=timestamps`, from a source made old with T1 |
| T3 | `debugfs -w -R "set_inode_field ..."`, one call per timestamp, with the image unmounted or mounted (`while_mounted`). When mounted, it writes to the image file or to the loop device (`via: device`), and the kernel caches can be dropped afterwards (`drop_caches`) |
| T4 | The clock is set to the false date, the file is created or gets one more byte, `sync` runs and the clock is put back |
| T5 | `generator/raw_inode.py` writes the timestamps into the image file, unmounted, without the kernel or e2fsprogs. The inode checksum is recalculated or left as it was (`update_checksum`) |
| T6 | `debugfs -w -R "set_inode_field ... <field>_extra ..."`, unmounted. Only the nanoseconds change; the two epoch bits of the same field are kept |
| C1 | `cp -p` of an old file from another file system |
| C2 | `tar -x` of an archive with an old file |
| C3 | `rsync -a` of an old file from another file system |
| C4 | The file is created with the clock one hour fast and edited after the correction |
| C5 | Append one byte, `chmod`, rename and rename back |

T4 and C4 change the system clock. They refuse to run unless `EXT4TC_DISPOSABLE_VM=1` is set. The clock is restored from a monotonic timer, so the time spent in the operation is kept.

The generator uses a private mount namespace, so services that start when the clock jumps do not keep an image in use.

### Why the mounted T3 has several forms

On a live system, `debugfs` writes to the block device, which the kernel also caches. Pomeranz (2024) shows that `stat` keeps the old timestamps until the caches are dropped. Writing to the image file behind a loop device is different: it bypasses that cache.

| Set | `debugfs` writes to | Caches dropped | Represents |
|---|---|---|---|
| `t3_debugfs_mounted` | image file | no | Editing the image or virtual disk from outside while it is in use |
| `t3_debugfs_mounted_device` | loop device | no | Editing a live system |
| `t3_debugfs_mounted_device_drop` | loop device | yes | Editing a live system and making the change visible |

**Do not take `t3_debugfs_mounted` as a live system edit.** In that set, later activity in other files brings the original timestamps back. Through the device, the edit stays. The `_chmod` variants change the target itself afterwards: without dropping the caches, atime, mtime and crtime return to the original values and ctime gets the time of the `chmod`; after dropping them, the edit stays and only ctime changes. `final_state` in each manifest shows what is left.

### Why T5 has two forms

With `metadata_csum`, the `mkfs.ext4` default, each inode holds a CRC32C of the file system UUID, the inode number, the inode generation and the inode itself ([kernel documentation](https://docs.kernel.org/filesystems/ext4/checksums.html)). A raw write that ignores it leaves an inode that the kernel refuses to open and that `e2fsck -fn` reports. A raw write that recalculates it leaves an inode that `e2fsck -fn` accepts. The corpus has both.

### Nanoseconds

The upper 30 bits of each `_extra` field are nanoseconds and the lower 2 extend the seconds ([kernel documentation](https://docs.kernel.org/filesystems/ext4/inodes.html)). Pomeranz (2024) describes how to set the field with `debugfs`. 128-byte inodes do not have it, so T6 has no `_i128` variant.

## 2. Ground truth

The ground truth is what the image holds, not what the recipe asked for.

- Timestamps are read from the image itself with `debugfs`, not from the page cache.
- A mounted image is synced before each reading and stays mounted. Unmounting would add journal activity that the recipe did not ask for.
- The manifest keeps the state before and after each operation, the source of a copy, the real time of the operation and the final state.

`harness/verify_manifest.py` then checks each image separately:

1. The SHA-256 equals the one in the manifest.
2. The timestamps read now equal the recorded final state.
3. Each operation changed what its technique should change, and nothing else. Times set by the kernel must fall between 1 second before and 30 seconds after the start of the operation. The inode checksum must be valid, except after a T5 that leaves the old one.

An image is part of the corpus only if it ends with `OK`.

## 3. Tools

`harness/setup_tools.sh` installs them at fixed versions.

| Tool | Version | How it runs |
|---|---|---|
| FJTA | 20260408, commit `418242a` | `fjta.py -i`, with the library versions its author lists as tested |
| The Sleuth Kit | 4.14.0, built from source | `istat -z UTC` and `fls -r -m / -z UTC` |
| Plaso | 20261027, official container image fixed by digest | `log2timeline --parsers filestat --hashers none --single-process`, then `psort -o json_line` |

Plaso runs only its `filestat` parser, the one that reads file system timestamps. The images hold random data, so there are no logs or databases for the other parsers. The container has no network access and sees the images read-only.

## 4. Scoring

`harness/evaluate.py` runs every tool on every image and writes one row per operation.

### FJTA

FJTA raises `TIMESTOMP` events, so it is scored against the ground truth. A file is matched by inode number.

| Outcome | Meaning |
|---|---|
| detected | The manipulated file was flagged. The next columns list which timestamps were flagged and which were not. |
| missed | The false timestamps are in the image and nothing was flagged. |
| other file only | The file was not flagged, but another one was. |
| nothing left to detect | The final image holds none of the false values. |
| no alarm (correct) / false alarm | T0 and the legitimate operations C1–C5. Any flagged file counts as a false alarm. |
| tool error | The tool stopped with an error. |

### The Sleuth Kit and Plaso

They show timestamps and do not judge them, so they are not scored as detectors. The question is whether the values are correct:

- **TSK values correct**: `istat` (with nanoseconds) and `fls -m` (whole seconds) equal the final state in the manifest.
- **Plaso values correct**: the `filestat` events of the file equal the final state in the manifest, with nanoseconds.

A "yes" means that the tool shows what the inode holds. It does not mean that the tool noticed the manipulation.

### Signs in the inode

This column lists two well-known signs visible in the `istat` output alone: a time earlier than crtime, and zero nanoseconds. It is a baseline for what the inode shows without the journal, not a detector. `istat` does not check the inode checksum, so a wrong one is not listed here.

### Conditions

The conditions are the scenario variants: no activity, light activity (`_light`), busy (`_busy`), 128-byte inodes (`_i128`), and light activity with `data=journal` (`_journal`) or `data=writeback` (`_writeback`), and a later change to the target itself (`_chmod`). `-` means that there is no such scenario.

## 5. Persistence

`harness/persistence.py` rebuilds the T1, T2 and T3 images with more and more rounds of activity, three times each, and runs FJTA on each one. It then repeats T3 with journals of 4, 8 and 16 MiB. It writes `results/persistence.md`.

## 6. Outputs and reproduction

| Output | Contents |
|---|---|
| `results/evaluation.md` | One technique × condition table per tool, then one row per operation |
| `results/evaluation.csv` | The rows per operation |
| `results/persistence.md` | The persistence table |
| `results/raw/` | What each tool printed for each image. Not in git; published with the images |

The final tables are kept in git, so each version of the code carries the results it produced.

- **From the published images:** the tables can be compared line by line.
- **From a new build:** content is random and times are real, so hashes and times differ. What repeats is the effect of each technique. Every scenario was built and evaluated with FJTA and The Sleuth Kit five more times, and ten times for the `_busy` and `t3_debugfs_mounted_device` scenarios. The FJTA outcome matched the table every time in 78 of the 80 scenarios. The other two differed in one build out of ten: `t0_control_busy` gave a false alarm and `c3_rsync_busy` gave none. Plaso was run on one build only. The names under "Other files flagged" and the zero nanoseconds of T4 and C4 can change.

## 7. Limitations

- Synthetic images of 64 and 256 MiB with one manipulated binary each. The results say how a tool treats each technique, not how often it succeeds on real systems.
- The controls are chosen because they look like manipulation. The share of false alarms among them is not a false alarm rate.
- One kernel version, one e2fsprogs version and one distribution.
- The device of the mounted edits is a loop device, not a physical disk.
- `data=journal` and `data=writeback` are covered only for T0–T3, with light activity. FJTA documents only `data=ordered` as supported, so its results there are outside its stated scope.
- Only one of the evaluated tools raises alarms.
- Persistence is measured on 64 MiB images, with the target in the same inode table block as the later activity.

## Reference

Pomeranz, H. (2024, September 4). *More on EXT4 timestamps and timestomping*. Righteous IT. https://righteousit.com/2024/09/04/more-on-ext4-timestamps-and-timestomping/
