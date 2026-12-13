# Synology Photos Unified Repair

[中文说明](README.zh-CN.md)

**Experimental community project / alpha.** A one-shot, server-side tool for repairing the historical backlog of missing Synology Photos photo thumbnails, video posters and compatible playback previews without changing original media. It uses ImageMagick, FFmpeg and Intel VA-API, with bounded concurrency, per-item checks, database backups and a resume journal.

The focus is existing media that already failed to generate previews, not new-upload monitoring, general media management, or codec licensing changes. This is not a Synology product, official support utility, AME replacement or scheduled monitoring service.

## Compatibility and safety

- Development environment: DSM 7.3.2 Update 6, Synology Photos **1.9.1-10928**, x86-64, Intel N100, shared space. Other hardware and versions are unverified. The script rejects a different Photos version.
- In the original private development environment, HEIC repair (100-item batch) and one complete HEVC video repair with an H.264/AAC high-quality preview were verified. The public configuration and generalized reference-index parser were subsequently adapted and tested locally. **The full-library run and generalized public build have not yet been validated on DSM.**
- The script writes Synology's **undocumented internal PostgreSQL database** and derivative files. This is unsupported and could affect Photos indexing, previews or upgrades. Back up the original media and Photos application data independently before using it. A table dump is not a substitute for a complete backup.
- No original media is overwritten or removed, and existing derivative paths are not overwritten. If conflicting files or database states are detected, the item is skipped or the run stops.
- Scope: shared space only (`id_user=0`). The observed pending states are thumbnail types 0/1/3 with status 2 and video type 6 with status 3. Active client conversion states 101/102 are excluded. This is not a comprehensive corruption scanner.
- HDR, unusual codecs, RAW/DNG, rotation, silent videos, and other atypical formats are experimental. Errors are recorded, not converted into a misleading success status. The optional ExifTool fallback can try an embedded JPEG from a DNG.
- Stop any client-side Image Assistant jobs and avoid re-indexing/updates during repair. Do not run two tools that modify the same database concurrently.

## Requirements

- Python 3 on DSM, local PostgreSQL `psql` and `pg_dump`, root execution via a manually run Task Scheduler task.
- SynoCommunity ImageMagick and FFmpeg 7 (including FFprobe).
- Working Intel VA-API driver, `/dev/dri/renderD128`; the SynoCli Video Drivers and optional diagnostic tools can help.
- A known-good **native** Synology Photos high-quality H.264/AAC video preview, its three JPEG thumbnails, and nested `SYNOINDEX_MEDIA_INFO`. This is used only as a read-only structural reference. Its preview must have no rotation metadata and the same archive-19 layout. No sample private media or metadata are distributed.

## Use

Review the script before running it as root. Download `repair.py` locally from this repository and upload it to a secure folder on your NAS. Do not execute a remote download directly. Verify the file's SHA-256 separately if desired.

Read-only candidate counts (default):

```sh
python3 /path/to/repair.py --audit
```

Small, deliberately enabled trial: in DSM Control Panel → Task Scheduler → User-defined script, set the user to root and run manually. Replace the example paths with actual local paths. Pass the reference video's **original** path, not the derivative.

```sh
python3 -u /path/to/repair.py --execute --limit 12 \
  --reference '/volume1/photo/example/known-good-video.MOV'
```

If the shared folder is on another volume, also pass `--photo-root /volume2/photo`. Verify the repaired items in Photos, including playback using the **High** quality option. Only then consider running all candidates with the same command and `--limit 0`. The default limit is 12 and the default behavior without `--execute` is read-only. No recurring task is installed.

## Implementation

- ImageMagick creates three JPEG previews; FFmpeg creates compatible H.264/AAC MP4 derivative videos.
- Target video long edge is up to 1024 pixels, usually around 2 Mb/s, with output frame rate capped at 30 fps. Original video stays intact.
- The CPU load is sampled for adaptive dispatch; up to 3 image workers and one video worker. High load or memory use pauses dispatch, not active encoding. This is a soft target, not a hard CPU quota.
- Exact database ID and full path matching, transaction-guarded writes, no-clobber installation via an atomic hard link, SHA-256/MD5 checks, per-item snapshots and journal.
- Disk-space reserve is the greater of 100 GiB or 5% of the shared volume.
- Read-only audit, initial small trial, no resident service. Work is logged in `@photos-preview-repair` beside the shared photo directory. Backups and logs can contain **private filenames and database records**: do not post them publicly without redacting them.
- `progress.json` is the latest progress snapshot; `results.jsonl` lists per-item errors and partial successes. The backup SQL is for recovery by a qualified operator, not for blindly re-importing.

## Development

Run local, synthetic layout/parser tests (no NAS, no original media, no database mutation):

```sh
python3 -m unittest discover -s tests -v
```

Contributions and reproducible, anonymized reports are welcome. Include DSM/Photos version, package versions and sanitized error snippets. Never include passwords, session tokens, original files or unredacted database dumps.

MIT license. Synology, DSM and Synology Photos are trademarks of their respective owners.
