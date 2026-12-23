# Manifest format (`ext4tc-manifest/0.1`)

One JSON file per image.

| Key | Meaning |
|---|---|
| `schema` | Format version |
| `scenario` | Recipe id |
| `image`, `image_sha256` | Image file name and hash |
| `environment` | Kernel release, e2fsprogs version, generation time (UTC) |
| `filesystem` | Size, inode size, journal mode and, if set, journal size (`journal_mb`) from the recipe |
| `background_files`, `post_activity` | Files written before the first operation, and activity after the last one |
| `operations[]` | One entry per operation, in order |
| `final_state` | Timestamps of every touched file after all operations and post-activity |

Each operation keeps its recipe fields (`technique`, `target`, `fields`, `value`, ...). In T3, `while_mounted` says whether the image was mounted, `via: device` that `debugfs` wrote to the loop device instead of the image file, and `drop_caches` whether the kernel caches were dropped afterwards. It adds:

- `real_time_utc`: when it was applied;
- `before` / `after`: the target's inode number and timestamps, read from the image with `debugfs` (not from the page cache). A mounted image is synced, not unmounted, so reading adds no gap to the journal sequence;
- `exists: false` in `before` means that the operation created the file;
- `checksum_valid: false` in `after` and `final_state`: the inode checksum does not match the inode. It only appears after a raw write that leaves the old checksum (T5);
- `source_before` / `source_after` (T2 only): the source file, because reading it can change its atime.

Timestamps are stored as on disk: `{"sec": <int>, "nsec": <int>}`, decoded from the ext4 inode including the extra epoch bits. Images with 128-byte inodes have no `crtime`, and their `nsec` is always 0.

`after` and `final_state` can differ, because later operations or activity may change a file again. `verify_manifest.py` prints a `NOTE` in these cases. `final_state` is what the finished image contains.
