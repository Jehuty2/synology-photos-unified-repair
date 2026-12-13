# Contributing / 贡献指南

Thank you for helping improve this experimental tool. English and Chinese contributions are welcome.

## Before starting

- Read the [README](README.md) compatibility and backup warnings and the [security policy](SECURITY.md).
- Search existing issues first. Open an issue before substantial changes to database writes, filesystem publication or supported versions.
- Only test with disposable or independently backed-up media/database copies. Do not run contributor code as root on production NAS systems.

## Pull requests

1. Fork the repository and create a focused branch.
2. Prefer small changes with a clear explanation and synthetic regression tests.
3. Run:
   ```sh
   python3 -m py_compile repair.py
   python3 -m unittest discover -s tests -v
   ```
4. Document behavior, risks, and any compatibility claims. Distinguish mocked tests, local tests and actual NAS tests.
5. Open a PR using the provided template. All contributions are under the existing MIT license.

Tests must not touch live media, production databases or remote accounts. Never submit private paths, file names, database dumps, credentials, logs containing tokens or package binaries. Replace them with synthetic fixtures that preserve structure.

The project is maintained on a best-effort basis. There is no guaranteed support or fix turnaround.
