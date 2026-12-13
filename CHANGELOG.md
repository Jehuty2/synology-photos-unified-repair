# Changelog

User-visible changes and compatibility notes are recorded here. Until stable releases exist, version references are Git commit IDs. The first public milestone is planned as 0.1.0-alpha after the initial integration checks.

## Unreleased — experimental alpha

- Add one-shot shared-space thumbnail, video poster and H.264/AAC preview repair.
- Add Intel VA-API encoding and bounded adaptive task dispatch.
- Match media by database ID and complete path; use serial, guarded SQL transactions with backups.
- Preserve existing originals and derivatives; record conflicts instead of overwriting them.
- Skip unsupported RAW files without halting unrelated repairs; optionally extract embedded JPEG previews using ExifTool.
- Add a configurable local reference video and validated archive metadata parsing; no personal reference metadata is included.
- Default to audit; require explicit execution with a default 12-item trial.
- Add English/Chinese safety documentation and local synthetic tests.

Known limitations: only one Photos schema version has been explored, public configuration has not been verified on DSM, and full-library validation remains pending. HDR, rotation and uncommon media formats require additional tests.
