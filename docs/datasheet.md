# Datasheet

What the corpus contains, how it was made and what it can and cannot be used for. The headings follow *Datasheets for Datasets* (Gebru et al., 2021). Details of the procedure are in the [methodology](methodology.md).

| | |
|---|---|
| Name | ext4-timestomp-corpus |
| Version | 0.1.0 |
| Author | Igor Câmara |
| Contents | 34 ext4 images, 34 manifests, raw output of three tools |
| Size | About 110 MB to download, 3.25 GiB uncompressed (28 images of 64 MiB and 6 of 256 MiB) |
| Licence | CC BY 4.0 for images and manifests, Apache-2.0 for the code |

## Motivation

The corpus exists to test forensic tools against ext4 images whose timestamp manipulation (timestomping) is known and documented. The images are written by the real Linux kernel and e2fsprogs with the journal enabled, and the ground truth is read back from each image. It is test material and does not propose a detector.

## Composition

**One item** is an image (`<scenario>.img`) and its manifest (`<scenario>.manifest.json`). An image is a bare ext4 file system, with no partition table.

| Group | Scenarios | Variants |
|---|---|---|
| T0, no manipulation | 4 | base, `_light`, `_busy`, `_i128` |
| T1, `touch` | 4 | same |
| T2, `cp --preserve=timestamps` | 4 | same |
| T3, `debugfs`, unmounted | 4 | same |
| T3, `debugfs`, mounted | 4 | same |
| T4, file created under a shifted clock | 4 | same |
| C1–C5, legitimate operations | 10 | base, `_light` |

- **Labels.** The manifest gives the technique, the target file, the requested values, the timestamps before and after each operation, the final state and the SHA-256 of the image. See the [manifest format](manifest.md).
- **Operations.** 38 in total. The four T2 images have two, because the source of the copy is first made old with T1. The others have one.
- **File contents.** Random bytes. File names are invented and the same in every image.
- **Personal or confidential data.** None. No image comes from a real computer, person or case.
- **Relationships.** Images are independent. The variants of one technique differ only in size, inode size or activity.
- **Splits.** There are none. The corpus is too small and too regular for training.

The raw output of FJTA, The Sleuth Kit and Plaso for every image comes with the images, so the result tables can be checked without running the tools.

## Collection process

The images were generated on 23 December 2026, not collected. Each one was built from a recipe in a disposable VM with Ubuntu 24.04, kernel 6.8.0-86-generic and e2fsprogs 1.47.0. A separate program checked that every image matches its manifest and that each operation had exactly the expected effect. All 34 passed.

## Preprocessing

None. The images are published as the generator left them, only compressed for download.

## Uses

**Suitable for**

- checking whether a tool reads ext4 timestamps correctly, including nanoseconds and 128-byte inodes;
- seeing how a tool treats each technique, and legitimate operations that look like it;
- regression tests for parsers of the ext4 inode and journal;
- teaching and training in file system forensics.

**Not suitable for**

- estimating detection or false alarm rates: the scenarios are few and were chosen by hand;
- training or validating machine learning models;
- drawing conclusions about large volumes, long periods of use or other file systems;
- proving manipulation in a real case. A sign that appears here may have an innocent cause elsewhere.

## Limitations

- One kernel, one e2fsprogs version, one distribution and `data=ordered` only.
- Images of 64 and 256 MiB, with one manipulated binary each and little activity.
- T4 creates new files only. It does not modify existing ones.
- The controls have no `_busy` or `_i128` variants.
- Not covered: direct raw writes to the inode (T5), forged nanoseconds (T6), encryption, fast commit, external journals and SSD effects.

## Distribution

- **Code, recipes and final tables:** https://github.com/IgorCamar/ext4-timestomp-corpus
- **Images, manifests and raw output:** Zenodo. `SHA256SUMS` lists every file.

A new build from the recipes gives images with the same effects but different hashes, because contents are random and times are real. To refer to an exact image, cite the published version.

## Maintenance

Maintained by the author. Report errors as issues in the repository. Published images do not change: corrections and new scenarios come out as a new version, and older versions stay available.

## Reference

Gebru, T., Morgenstern, J., Vecchione, B., Vaughan, J. W., Wallach, H., Daumé III, H., & Crawford, K. (2021). Datasheets for datasets. *Communications of the ACM, 64*(12), 86–92. https://doi.org/10.1145/3458723
