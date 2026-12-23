# Datasheet

What the corpus contains, how it was made and what it can and cannot be used for. The headings follow *Datasheets for Datasets* (Gebru et al., 2021). Details of the procedure are in the [methodology](methodology.md).

| | |
|---|---|
| Name | ext4-timestomp-corpus |
| Version | 0.1.0 |
| Author | Igor C. C. Silva ([ORCID](https://orcid.org/0009-0009-5906-4176)) |
| DOI | [10.5281/zenodo.25577910](https://doi.org/10.5281/zenodo.25577910) |
| Contents | 80 ext4 images, 80 manifests, raw output of three tools |
| Size | About 315 MB to download, 8.4 GiB uncompressed (62 images of 64 MiB and 18 of 256 MiB) |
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
| T3, `debugfs`, mounted, through the image file | 4 | same |
| T3, `debugfs`, mounted, through the device | 5 | same, and `_chmod` |
| T3, `debugfs`, mounted, through the device, caches dropped | 5 | same, and `_chmod` |
| T4, file created under a shifted clock | 4 | same |
| T4, file modified under a shifted clock | 4 | same |
| T5, raw write, checksum recalculated | 4 | same |
| T5, raw write, old checksum kept | 4 | same |
| T6, nanoseconds set to zero | 3 | base, `_light`, `_busy` |
| T6, nanoseconds set to 123456789 | 3 | same |
| T0–T3 (unmounted) in other journal modes | 8 | `_journal`, `_writeback` |
| C1–C5, legitimate operations | 20 | base, `_light`, `_busy`, `_i128` |

- **Labels.** The manifest gives the technique, the target file, the requested values, the timestamps before and after each operation, the final state and the SHA-256 of the image. See the [manifest format](manifest.md).
- **Operations.** 86 in total. The six T2 images have two, because the source of the copy is first made old with T1. The others have one.
- **File contents.** Random bytes. File names are invented and the same in every image.
- **Personal or confidential data.** None. No image comes from a real computer, person or case.
- **Relationships.** Images are independent. The variants of one technique differ only in size, inode size, journal mode or activity.
- **Mounted edits.** `t3_debugfs_mounted` writes to the image file, not to the device, so it does not represent an edit on a live system. Use the `t3_debugfs_mounted_device` sets for that. The [methodology](methodology.md) explains the difference. In some mounted images the false values are gone at the end, and `final_state` shows it.
- **Known errors.** The four `t5_raw_old_checksum` images have one inode with a wrong checksum, on purpose. `e2fsck` reports it and the kernel refuses to open that file. Do not repair them.
- **Splits.** There are none. The corpus is too small and too regular for training.

The raw output of FJTA, The Sleuth Kit and Plaso for every image comes with the images, so the result tables can be checked without running the tools.

## Collection process

The images were generated on 23 December 2026, not collected. Each one was built from a recipe in a disposable VM with Ubuntu 24.04, kernel 6.8.0-86-generic and e2fsprogs 1.47.0. A separate program checked that every image matches its manifest and that each operation had exactly the expected effect. All 80 passed. They come from three runs of the generator on that day, with the same kernel and e2fsprogs.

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

- One kernel, one e2fsprogs version and one distribution.
- `data=journal` and `data=writeback` only for T0–T3, with light activity.
- Images of 64 and 256 MiB, with one manipulated binary each and little activity.
- Each image isolates one technique. Combinations, such as `touch` followed by forged nanoseconds, are not covered.
- T5 covers dates from 1970 to 2038 and T6 one arbitrary value.
- Not covered: file systems without `metadata_csum`, encryption, fast commit, external journals, physical disks and SSD effects.

## Distribution

- **Code, recipes and final tables:** https://github.com/IgorCamar/ext4-timestomp-corpus
- **Images, manifests and raw output:** Zenodo, [10.5281/zenodo.25577910](https://doi.org/10.5281/zenodo.25577910). `SHA256SUMS` lists every file.

A new build from the recipes gives images with the same effects but different hashes, because contents are random and times are real. To refer to an exact image, cite the published version.

## Maintenance

Maintained by the author. Report errors as issues in the repository. Published images do not change: corrections and new scenarios come out as a new version, and older versions stay available.

## Reference

Gebru, T., Morgenstern, J., Vecchione, B., Vaughan, J. W., Wallach, H., Daumé III, H., & Crawford, K. (2021). Datasheets for datasets. *Communications of the ACM, 64*(12), 86–92. https://doi.org/10.1145/3458723
