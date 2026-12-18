# primeOS

Build a persistent Ubuntu Server installation for a removable USB drive from a Linux workstation. A TOML profile selects the software, partition sizes and console startup command. The builder creates a compressed root filesystem once and reuses it when preparing additional drives.

The command is currently named `hawk-os`. The example builds an amd64 developer workstation with OpenCode. You can change the application or use a shell instead.

**Experimental.** Physical boot, hardware compatibility and batch deployment have not been validated end to end. Flashing erases the entire target disk. Start with an expendable drive and disconnect unrelated storage.

## How it works

| Stage | Command | Result |
| --- | --- | --- |
| Inspect | `doctor`, `list-profiles`, `list-usb` | Check host tools, profile metadata and candidate devices |
| Fetch | `fetch` | Cache upstream repositories and installers under `cache/` |
| Build | `build-golden` | Extract the Ubuntu Server ISO layers, provision a chroot and write a root archive and manifest under `dist/` |
| Deploy | `flash` | Create partitions, extract the archive, configure the target and install GRUB |
| Inspect output | `verify` | Check selected installed paths and filesystem references |

The golden archive contains files. Writing it directly to a block device will not create a bootable disk. The separate `export-raw-img` command targets whole-disk image workflows and remains experimental.

## Prepare the host

Use a dedicated amd64 Linux build environment with Python 3.11+, Bash, root access, loop devices, SquashFS and OverlayFS support. Allow space for the ISO, downloads, unpacked system and compressed output at the same time. Provisioning needs network access even with a local ISO.

Install Git, OpenSSH client, curl, rsync, tar, zstd, util-linux, parted, gdisk, exfatprogs, dosfstools, e2fsprogs and GRUB tools for the intended firmware. The fallback without an ISO requires debootstrap. The example source repositories use GitHub SSH authentication.

```sh
git clone https://github.com/HawkFranklin-Research/primeOS.git
cd primeOS
./hawk-os --help
./hawk-os list-profiles
./hawk-os list-usb
```

## Create a private profile

```sh
mkdir -p -m 700 private
cp profiles/default.toml private/lab.toml
chmod 600 private/lab.toml
```

Edit the copy before building. Keep the public templates free of credentials.

- Set `[profile].name` to a unique simple identifier such as `lab`. It selects the work directory and archive name. The file name selects the profile when passed by path.
- Set `[os].iso_path` to the absolute path of a verified Ubuntu 26.04.1 Live Server amd64 ISO. Set a nonempty `default_password` for the target account. The builder rejects the blank template password.
- Review `[safety].protected_labels` and size limits for your workstation. Example labels cannot identify all valuable disks.
- Choose modules and package lists. The sample includes Node.js, Bun, OpenCode, Ollama, Miniconda, uv, Colab CLI and MCP integrations. Review `templates/opencode.jsonc` when changing integrations.
- Set `[boot].boot_mode` to `command`, `shell` or `none`. For command mode, ensure the selected executable is installed. Console autologin is disabled in the examples.

**Trust boundary.** Profiles, hooks, cached installers and upstream source can affect privileged operations. Review them before building. The provisioned user has passwordless sudo. All drives made from one archive inherit its account credentials. Restrict access to build outputs and change this policy before distributing devices.

## Fetch and build

```sh
./hawk-os --profile private/lab.toml doctor
./hawk-os --profile private/lab.toml fetch
sudo ./hawk-os --profile private/lab.toml build-golden
```

Resolve missing tools and ISO errors before continuing. A clean build can replace the selected work tree. Rebuild after changing installed packages or account settings. Upstream branches and latest-version downloads can change between builds.

The examples preload no models. If you enable `preload_ollama_models`, check the downloaded files and their redistribution terms. The flasher currently copies the entire model cache when preloading is enabled. Use separate checkouts for independent model sets. An installed runtime alone does not provide offline inference.

## Prepare one drive

The example GPT layout uses the following partition order.

| Partition | Size | Purpose |
| --- | --- | --- |
| 1 | 8 GiB exFAT | Shared files accessible from common desktop systems |
| 2 | 512 MiB FAT32 | EFI system partition |
| 3 | 2 MiB | BIOS GRUB area |
| 4 | Remaining space, ext4 | Persistent Linux system and user data |

Back up the target. Check its model, serial number, capacity and mount points immediately before writing. Device names can change after reconnection.

```sh
lsblk -o PATH,TRAN,SIZE,MODEL,SERIAL,LABEL,MOUNTPOINTS
./hawk-os --profile private/lab.toml list-usb
```

**The next command destroys existing data.** Replace the placeholder with the verified whole USB disk. Review the confirmation prompt.

```sh
sudo ./hawk-os --profile private/lab.toml flash /dev/REPLACE_ME --hostname lab-001
sudo ./hawk-os --profile private/lab.toml verify /dev/REPLACE_ME
```

Test booting from the firmware menu. Check console login, networking, application startup and persistence across a reboot. Confirm the shared volume opens on a second computer. File checks cannot establish that firmware will boot the drive.

## Automation and maintenance

Use `./hawk-os --json-events list-profiles` to inspect structured events. Capture subprocess diagnostics separately when integrating longer commands. Inspect `./hawk-os flash-batch --help` for parallel deployment options after validating one device. Keep device ledgers in `logs/` private.

| Source | Responsibility |
| --- | --- |
| `hawk_os/cli.py`, `config.py`, `events.py` | Argument parsing, profile resolution and progress reporting |
| `hawk_os/fetcher.py`, `builder.py` | Asset acquisition and root filesystem assembly |
| `scripts/chroot_provision.sh`, `templates/` | Installed software, services and console configuration |
| `hawk_os/safety.py`, `flasher.py`, `verifier.py` | Device checks, deployment and inspection |

See [AGENTS.md](AGENTS.md) for non-destructive development checks and contribution guidance.
