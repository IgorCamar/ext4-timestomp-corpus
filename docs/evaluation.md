# Tool evaluation

`harness/evaluate.py` runs the tools on every image and compares them with the manifests. It writes:

- `results/evaluation.md`: one technique × condition table per tool, then one row per operation;
- `results/evaluation.csv`: the rows per operation;
- `results/raw/`: what each tool printed for each image. This folder is not in git; it is published with the images.

The final tables are kept in git, so each version of the code carries the results it produced.

`harness/setup_tools.sh` installs the tools at fixed versions. FJTA runs with the library versions its author lists as tested, including pytsk3 20250729 and The Sleuth Kit 4.14.0, built from source because Ubuntu 24.04 packages older ones.

## What is measured

**FJTA** raises `TIMESTOMP` events, so it is scored against the ground truth:

| Outcome | Meaning |
|---|---|
| detected | The manipulated file was flagged. The next columns list which timestamps were flagged and which were not. |
| missed | The false timestamps are in the image and nothing was flagged. |
| other file only | The file was not flagged, but another one was. |
| nothing left to detect | The final image holds the original values. |
| no alarm (correct) / false alarm | T0 and the legitimate operations C1–C5. |
| tool error | The tool stopped with an error. |

**The Sleuth Kit** shows timestamps and does not judge them. "TSK values correct" means that `istat` (with nanoseconds) and `fls -m` (whole seconds) equal the final state in the manifest. "Signs in the inode" lists two well-known signs visible in the `istat` output alone: a time earlier than crtime, and zero nanoseconds. It is a baseline for what the inode shows without the journal, not a detector.

The conditions are the scenario variants: no activity, light activity (`_light`), busy (`_busy`) and 128-byte inodes (`_i128`). `-` means that there is no such scenario.

## Reproducing the tables

Every build has new random content and real times, so hashes and times differ. The outcome for the manipulated file was the same in five builds. The names under "Other files flagged" and the zero nanoseconds of T4 and C4 can change.

## Persistence

`harness/persistence.py` rebuilds T1, T2 and T3 images with more and more rounds of activity and repeats the evaluation on each. It writes `results/persistence.md`.

## Limitations

- Synthetic images of 64 and 256 MiB with one manipulated binary each. The results say how a tool treats each technique, not how often it succeeds on real systems.
- The controls are chosen because they look like manipulation. The share of false alarms among them is not a false alarm rate.
- Only `data=ordered`, the only journal mode FJTA documents as supported.
