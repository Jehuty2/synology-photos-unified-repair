# Security policy

## Status

This is alpha software, not an official Synology tool. There is no promise of support or security maintenance for previous commits or unverified DSM/Photos versions. The current main branch is the only development target.

## Reporting security issues

Please do not post vulnerability details, exploit code, private media, paths, session tokens or database dumps in public issues.

Use the repository's Security → Advisories → **Report a vulnerability** private channel if available. If the button is unavailable, request a private reporting channel without disclosing the issue details in public.

Include only the minimum necessary, redacted technical information:

- Affected commit and DSM/Photos versions
- Impact and steps to reproduce on disposable data
- Expected versus actual result
- Suggested fix, if known

Reporters should not test against other people's NAS devices. Maintainers will review reports on a best-effort basis; there is no guaranteed response time. Coordinate public disclosure after a fix or mitigation can be documented.

## Safe use

Review downloaded code, verify its source, use the read-only audit and small trial before live writes, keep offline/independent backups, and never expose DSM or database access for the sake of this tool. Do not disable authentication or endpoint protection. Do not upload generated logs or backups to the repository.

For suspected data loss or integrity problems, stop repair immediately, retain the backup/journal locally and seek qualified recovery assistance. Do not manually re-import the full table dump without assessing other subsequent changes.
