# ext4-timestomp-corpus

A reproducible corpus of ext4 images with **documented timestamp manipulation (timestomping)** and ground truth, plus a harness to verify the images and evaluate forensic tools against them.

The images are written by the real Linux kernel and e2fsprogs, with the journal enabled, and the ground truth is read back from each image. This repository holds the recipes and the code that builds, verifies and evaluates the corpus. It does not contain the images, which are [on Zenodo](https://doi.org/10.5281/zenodo.25577910).

Before using the corpus, read the [datasheet](docs/datasheet.md): what it contains, what it is for and what it is not for.

> Version 0.1.0. Techniques T0–T6 and five controls of legitimate use are implemented, and FJTA, The Sleuth Kit and Plaso are evaluated ([results](results/evaluation.md)).

## Requirements

- [VirtualBox](https://www.virtualbox.org/) and [Vagrant](https://developer.hashicorp.com/vagrant) (tested with 7.2.24 and 2.4.9 on Windows 10)
- 2 GB of free memory and about 10 GB of disk
- An internet connection for the first start, which downloads Ubuntu 24.04

Everything else is installed inside the VM. Mounting images and changing the clock happen **only there**, never on your computer.

## Quick start

```bash
vagrant up      # creates the VM
vagrant ssh     # opens a shell in it
```

Inside the VM, build and verify the corpus:

```bash
cd /vagrant
sudo EXT4TC_DISPOSABLE_VM=1 python3 generator/generate.py recipes/*.yaml --out build/
for m in build/*.manifest.json; do python3 harness/verify_manifest.py "$m"; done
```

Every image must end with `OK`. A `NOTE` is not an error: it says that a timestamp changed again after the operation.

T4 and C4 change the system clock and refuse to run unless `EXT4TC_DISPOSABLE_VM=1` is set.

When you are done, leave the VM with `exit` and stop it with `vagrant halt`, or delete it with `vagrant destroy`.

## Evaluate the tools

Inside the VM:

```bash
bash harness/setup_tools.sh   # installs the tools, a few minutes the first time
python3 harness/evaluate.py build/*.manifest.json --out results/
sudo FJTA_DIR=$HOME/fjta python3 harness/persistence.py --out results/   # a few minutes
```

| Output | Contents | In git |
|---|---|---|
| [`results/evaluation.md`](results/evaluation.md), [`.csv`](results/evaluation.csv) | Final tables: technique × condition for each tool, and every operation | yes |
| [`results/persistence.md`](results/persistence.md) | The evaluation repeated after more and more activity | yes |
| `results/raw/` | What each tool printed: FJTA timelines and logs, bodyfiles, `istat`, Plaso timelines | no, goes to Zenodo with the images |

To check the tables, run the commands above and compare with `git diff results/`. See the [methodology](docs/methodology.md) for what each column means.

To pack the images and the raw output for publication, with checksums:

```bash
bash harness/package_dataset.sh 0.1.0   # writes build/ext4-timestomp-corpus-0.1.0/
```

## Techniques

| Code | Technique | Implemented |
|---|---|---|
| T0 | No manipulation (control) | yes |
| T1 | `touch -a / -m` (atime, mtime) | yes |
| T2 | `cp --preserve=timestamps` | yes |
| T3 | `debugfs set_inode_field` (any of atime, mtime, ctime, crtime), mounted or not | yes |
| T4 | File created or modified under a shifted system clock | yes (VM only) |
| T5 | Direct raw write to the inode, with the inode checksum updated or left as it was | yes |
| T6 | Nanosecond field set to zero or to an arbitrary value, seconds unchanged | yes |

The controls are **legitimate** operations. A tool that flags them raises a false alarm.

| Code | Legitimate operation |
|---|---|
| C1 | `cp -p` of an old file from another file system |
| C2 | `tar` extracts an old file |
| C3 | `rsync -a` restores an old file |
| C4 | File created while the clock is one hour fast, then edited after the correction |
| C5 | File edited, given new permissions and renamed |

## Scenarios

One recipe per scenario, 80 in total. The suffix gives the variant:

| Suffix | Variant | T0–T6 | C1–C5 |
|---|---|---|---|
| none | 64 MiB, 256-byte inodes, no later activity | yes | yes |
| `_light` | 20 new 4 KiB files afterwards | yes | yes |
| `_busy` | 256 MiB, 2,000 existing files, then 10 rounds that create 20 files and delete the previous 20 | yes | yes |
| `_i128` | 128-byte inodes, which have no crtime and no nanoseconds | yes, except T6 | yes |
| `_journal`, `_writeback` | As `_light`, mounted with `data=journal` or `data=writeback` instead of `data=ordered` | T0–T3 | no |
| `_chmod` | The manipulated file gets new permissions afterwards | T3 through the device | no |

Some techniques have two sets: T3 unmounted (`t3_debugfs`), mounted and written through the image file (`t3_debugfs_mounted`) or through the loop device (`t3_debugfs_mounted_device`, and `_device_drop` if the kernel caches are dropped afterwards), T4 creating (`t4_clock`) and modifying a file (`t4_clock_modify`), T5 with a correct (`t5_raw`) and an old checksum (`t5_raw_old_checksum`), and T6 with zero (`t6_zero_ns`) and arbitrary nanoseconds (`t6_arbitrary_ns`).

To add a scenario, copy a file in `recipes/`, give it a new `id` and run the generator on it.

## Repository layout

| Path | Contents |
|---|---|
| `recipes/` | One YAML file per scenario |
| `generator/` | Builds an image and its manifest from a recipe |
| `harness/` | Verifies manifests, installs and evaluates the tools, and packs the corpus |
| `results/` | Final tables of the evaluation; `raw/` is not in git |
| `docs/` | [Datasheet](docs/datasheet.md), [methodology](docs/methodology.md) and [manifest format](docs/manifest.md) |
| `tests/` | Unit tests |
| `build/` | Generated images and manifests (not in git) |

## Tests

They need neither root, images nor the VM, only Python 3.12:

```bash
python3 -m unittest discover tests
```

## Troubleshooting

- **`vagrant ssh -c` prints nothing.** The VM is not reachable, usually because it stopped halfway through a shutdown. Run `vagrant halt --force`, then `vagrant up`.
- **`Forcing shutdown of VM...`** can appear on Windows with Hyper-V enabled. It is harmless; wait for the prompt before starting the VM again.
- **The VM hangs while booting.** Keep `vb.cpus = 1` in the `Vagrantfile`. More vCPUs can hang when VirtualBox runs on top of Hyper-V.

## Scope and ethics

Synthetic data only, no real case images. All techniques are publicly documented; the goal is detection and tool evaluation.

## Licence

Code: Apache-2.0 (`LICENSE`). Corpus images, manifests and tool output: CC BY 4.0 (`LICENSE-DATA`).

## Citing

Cite what you used:

| | DOI |
|---|---|
| Images, manifests and raw tool output | [10.5281/zenodo.25577910](https://doi.org/10.5281/zenodo.25577910) |
| Code and recipes | [10.5281/zenodo.25577934](https://doi.org/10.5281/zenodo.25577934) |
| Technical report | [10.5281/zenodo.25577942](https://doi.org/10.5281/zenodo.25577942) |

`CITATION.cff` has the citation of the code.
