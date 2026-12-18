# Working on primeOS

These instructions apply throughout this repository. Read README.md before changing the builder. The executable remains `hawk-os` and the Python package is `hawk_os`.

## Protect the host and private data

- Treat this repository as public. Keep secrets, private profiles, client information, personal paths, drive identifiers and unpublished plans out of source, issues, logs and commit messages.
- Avoid scanning generated trees. Keep private files, caches, root filesystems, images, manifests and device ledgers untracked. Stage specific files and inspect the staged diff before publishing.
- Use read-only inspection by default. Never run a privileged build, mount an image, download large assets or flash hardware as a routine test.
- Before destructive work, obtain explicit authorization for the target and recheck its serial, size, transport and mount points. Stop on ambiguity. Preserve protections for system disks and protected volumes. Never bypass confirmation to make a test pass.

## Make changes

- Keep application choices in profiles and templates. Keep generic device operations independent of the chosen application.
- Trace configuration from TOML through the Python loader to provisioning and flashing. Update both sample profiles and README.md when changing a public setting.
- Preserve CLI arguments and structured event fields where possible. Never print credentials in progress events or errors.
- Prefer Python standard library code and small Bash provisioning steps. Mock block devices and subprocesses for tests. Check error handling and cleanup paths.

## Non-destructive checks

```sh
python3 -m py_compile hawk-os hawk_os/*.py
bash -n scripts/chroot_provision.sh
bash -n templates/motd.sh
./hawk-os --help
./hawk-os list-profiles
./hawk-os --json-events list-profiles
git diff --cached --check
```

Report which checks ran and which require hardware. A successful syntax check or file verification does not prove bootability.
