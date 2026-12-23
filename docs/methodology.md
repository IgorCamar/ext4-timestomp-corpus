# Methodology

How the images are built, how the ground truth is read and how the tools are scored. The [manifest format](manifest.md) and the [datasheet](datasheet.md) have their own pages.

## 1. Building an image

`generator/generate.py` turns one recipe (`recipes/*.yaml`) into one image. It runs as root inside a disposable VM and uses the real kernel and e2fsprogs. The manifest records the versions of both.

1. Create a file of the requested size and format it with `mkfs.ext4`, with the inode size of the recipe and the journal enabled.
2. Mount it with `data=ordered`.
3. Write the background files, if any, and the files listed in the recipe. All content is random.
4. Apply the operations in order. Read the timestamps of the target before and after each one.
5. Run the later activity, if any: new 4 KiB files, in one or more rounds. With several rounds, each one deletes the files of the previous round and ends with `sync`.
6. Unmount, read the final timestamps of every file named in the recipe, and hash the image with SHA-256.

### How each operation is applied

| Code | Command or action |
|---|---|
| T0 | Nothing |
| T1 | `touch -a -d` and `touch -m -d`, one call per timestamp |
| T2 | `cp --preserve=timestamps`, from a source made old with T1 |
| T3 | `debugfs -w -R "set_inode_field ..."`, one call per timestamp, with the image unmounted or mounted (`while_mounted`) |
| T4 | The clock is set to the false date, the file is created, `sync` runs and the clock is put back |
| C1 | `cp -p` of an old file from another file system |
| C2 | `tar -x` of an archive with an old file |
| C3 | `rsync -a` of an old file from another file system |
| C4 | The file is created with the clock one hour fast and edited after the correction |
| C5 | Append one byte, `chmod`, rename and rename back |

T4 and C4 change the system clock. They refuse to run unless `EXT4TC_DISPOSABLE_VM=1` is set. The clock is restored from a monotonic timer, so the time spent in the operation is kept.

## 2. Ground truth

The ground truth is what the image holds, not what the recipe asked for.

- Timestamps are read from the image itself with `debugfs`, not from the page cache.
- A mounted image is synced before each reading and stays mounted. Unmounting would add journal activity that the recipe did not ask for.
- The manifest keeps the state before and after each operation, the source of a copy, the real time of the operation and the final state.

`harness/verify_manifest.py` then checks each image separately:

1. The SHA-256 equals the one in the manifest.
2. The timestamps read now equal the recorded final state.
3. Each operation changed what its technique should change, and nothing else. Times set by the kernel must fall between 1 second before and 30 seconds after the start of the operation.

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
| nothing left to detect | The final image holds the original values. |
| no alarm (correct) / false alarm | T0 and the legitimate operations C1–C5. Any flagged file counts as a false alarm. |
| tool error | The tool stopped with an error. |

### The Sleuth Kit and Plaso

They show timestamps and do not judge them, so they are not scored as detectors. The question is whether the values are correct:

- **TSK values correct**: `istat` (with nanoseconds) and `fls -m` (whole seconds) equal the final state in the manifest.
- **Plaso values correct**: the `filestat` events of the file equal the final state in the manifest, with nanoseconds.

A "yes" means that the tool shows what the inode holds. It does not mean that the tool noticed the manipulation.

### Signs in the inode

This column lists two well-known signs visible in the `istat` output alone: a time earlier than crtime, and zero nanoseconds. It is a baseline for what the inode shows without the journal, not a detector.

### Conditions

The conditions are the scenario variants: no activity, light activity (`_light`), busy (`_busy`) and 128-byte inodes (`_i128`). `-` means that there is no such scenario.

## 5. Persistence

`harness/persistence.py` rebuilds the T1, T2 and T3 images with more and more rounds of activity, three times each, and runs FJTA on each one. It writes `results/persistence.md`.

## 6. Outputs and reproduction

| Output | Contents |
|---|---|
| `results/evaluation.md` | One technique × condition table per tool, then one row per operation |
| `results/evaluation.csv` | The rows per operation |
| `results/persistence.md` | The persistence table |
| `results/raw/` | What each tool printed for each image. Not in git; published with the images |

The final tables are kept in git, so each version of the code carries the results it produced.

- **From the published images:** the tables can be compared line by line.
- **From a new build:** content is random and times are real, so hashes and times differ. What repeats is the effect of each technique. The FJTA outcome for the manipulated file was the same in five builds. The names under "Other files flagged" and the zero nanoseconds of T4 and C4 can change.

## 7. Limitations

- Synthetic images of 64 and 256 MiB with one manipulated binary each. The results say how a tool treats each technique, not how often it succeeds on real systems.
- The controls are chosen because they look like manipulation. The share of false alarms among them is not a false alarm rate.
- One kernel version, one e2fsprogs version and only `data=ordered`, the only journal mode FJTA documents as supported.
- Only one of the evaluated tools raises alarms.
- Persistence is measured with one journal size.
