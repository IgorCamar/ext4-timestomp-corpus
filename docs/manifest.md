# Manifest format (`ext4tc-manifest/0.1`)

One JSON file per image.

| Key | Meaning |
|---|---|
| `schema` | Format version |
| `scenario` | Recipe id |
| `image`, `image_sha256` | Image file name and hash |
| `environment` | Kernel release, e2fsprogs version, generation time (UTC) |
| `filesystem` | Size, inode size, journal mode from the recipe |
| `operations[]` | One entry per operation, in order |
| `final_state` | Timestamps of every touched file after all operations and post-activity |

Each operation keeps its recipe fields (`technique`, `target`, `fields`, `value`, ...) and adds:

- `real_time_utc`: when it was applied;
- `before` / `after`: the target's inode number and timestamps, read from the image with `debugfs` (not from the page cache). A mounted image is synced, not unmounted, so reading adds no gap to the journal sequence;
- `source_before` / `source_after` (T2 only): the source file, because reading it can change its atime.

Timestamps are stored as on disk: `{"sec": <int>, "nsec": <int>}`, decoded from the ext4 inode including the extra epoch bits.

`after` and `final_state` can differ, because later operations or activity may change a file again. `final_state` is what the finished image contains.
