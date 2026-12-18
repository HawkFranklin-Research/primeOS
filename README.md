# primeOS

Build a bootable Ubuntu workstation, a portable application, or both on one USB drive. The Linux CLI is called `hawk-os`. TOML profiles select the applications, startup behavior and storage layout.

| Mode | User experience | What the installer writes |
| --- | --- | --- |
| A · Native | Select the USB at boot to run a persistent Ubuntu Server installation | Replaces the entire target disk |
| B · Portable | Open a launcher inside the running host OS | Creates a new folder on an existing writable filesystem |
| [Hybrid](#hybrid-deployment) | Boot Ubuntu or launch the Linux app from a running system | Replaces the target disk and shares one model store across both modes |

**Start with the portable demo** to try the CLI without writing a USB. For bootable media, follow [host preparation](#prepare-the-host) and [private profile setup](#create-a-private-profile). For a combined drive, follow [Hybrid deployment](#hybrid-deployment) before flashing.

### Validation status

A hybrid trial image reached automatic login and OpenCode with the local Ollama model selected in offline UEFI and legacy BIOS virtual machines. The physical USB matched the tested image byte for byte by SHA-256. Physical boot, Secure Boot, end-to-end inference, Windows launch and batch installation remain unverified.

## Mode B · Portable applications

Use Python 3.11+ on Linux. From the repository root, try the offline notebook without attaching a USB. Each build needs a new output directory.

```sh
./hawk-os build-portable dist-demo
./hawk-os verify-portable dist-demo
sh dist-demo/Start.sh
```

Use a new directory on a mounted drive instead of `dist-demo` to install directly, or copy the complete folder later. The parent must exist. No root, partitioning, bootloader or ISO is involved. Launch with `sh Start.sh` on Linux or double-click `Start.cmd` on Windows. The launcher needs Python 3.11+. It prefers a relocatable interpreter staged at `runtime/linux/bin/python3` or `runtime/windows/python.exe` under the application source, then falls back to the host's `python3` or `python.exe`. The examples rely on the host. Native executables need a compatible CPU, system libraries and executable storage. Insertion alone does not launch software.

The launcher hashes packaged files before running and uses writable `data/` as the application working directory. Checksums detect accidental changes, not malicious modification. Treat applications and USB contents as trusted code. Use a separate directory per app and version. Preserve data when upgrading. Verification time scales with payload size.

### Configure a portable profile

Set `[portable].source` to a clean staging directory relative to the TOML file. Every ordinary file there is distributed. Remove credentials and development artifacts. Hidden files, symlinks and private key extensions are rejected. Supply one or both of `[portable.linux]` and `[portable.windows]`. Each command is an argument array, launched without a shell. Available substitutions include `{python}`, `{root}`, `{data}` and the backend's `{port}`.

- `none` runs a standalone application.
- `command` starts a foreground service on an allocated loopback port, waits for HTTP readiness, exports `PRIME_ENDPOINT` to the client and stops the service when the client exits. Use this for a packaged custom inference server. A runtime such as LiteRT or Unsloth needs its own compatible server and dependencies.
- `ollama` additionally sets the service address and model directory. Only manifests and verified blobs selected in `[software].preload_ollama_models` are packaged. Optional `model_cache` selects a subdirectory of `cache/`, defaulting to `ollama-models`.

The following Linux example uses a previously built root filesystem. Review third-party redistribution rights before packaging binaries or weights.

```sh
python3 examples/portable/stage_coder.py work/lab/rootfs private/coder-linux
```

Replace the portable sections in your private profile with the following. Set your model list, fetch assets, and build with `./hawk-os --profile private/lab.toml build-portable dist/primeOS-coder-linux`. Use storage that supports files over 4 GiB for large models. A Windows version requires Windows binaries and a separate Windows command.

```toml
[portable]
source = "coder-linux"

[portable.linux]
private_home = true
provider = "ollama"
service = ["{root}/app/bin/ollama", "serve"]
health = "/api/tags"
command = ["{root}/app/bin/ollama", "launch", "opencode", "--model", "qwen2.5-coder:7b"]
```

The optional private home redirects common home and XDG paths into the bundle. It does not sandbox applications or guarantee that all host writes are redirected. Run tests with `python3 -m unittest discover -s tests -v`.

## Mode A · Native boot

Build a persistent Ubuntu Server installation for a removable USB drive from a Linux workstation. A TOML profile selects the software, partition sizes and console startup command. The builder creates a compressed root filesystem once and reuses it when preparing additional drives.

The command is currently named `hawk-os`. The example builds an amd64 developer workstation with OpenCode. You can change the application or use a shell instead.

**Experimental.** Physical boot, hardware compatibility and batch deployment have not been validated end to end. Flashing erases the entire target disk. Start with an expendable drive and disconnect unrelated storage.

### How it works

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

The examples preload no models. If you enable `preload_ollama_models`, check the downloaded files and their redistribution terms. The flasher checks the golden archive digest and selected model files before erasing a target, then verifies the copied model blobs. USB flashing requires an available device serial. An installed runtime alone does not provide offline inference.

## Prepare one drive

For hybrid media, complete the [hybrid build](#hybrid-deployment) first. The table below describes the native-only defaults.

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

## Hybrid deployment

Hybrid media uses Mode A's GPT layout and places a clean Linux Mode B release on the first partition. Native Ollama requires that partition at startup and reads its model directory directly. The portable launcher uses the same directory when another Linux computer mounts the USB. Changes to the shared model files affect both environments. Keep a backup and treat the unencrypted share as writable by anyone with physical access.

### Build a combined drive

The example assumes the private profile is `private/lab.toml` and its internal name is `lab`. Keep the rest of the profile intact. Edit the existing sections instead of adding duplicate TOML headers.

1. Configure [the native build](#create-a-private-profile) and the [Linux portable application](#configure-a-portable-profile). Replace both demo targets with the Linux example. Run the staging script only after the golden build finishes.
2. Set the fields below. Keep the model name consistent across the model list and both commands. Choose a model your hardware can run and review its distribution terms.
3. Build a clean portable release. Launching it creates a personal `data/` directory, so test a copy. The hybrid builder rejects releases containing personal data.

```toml
[partitions]
share_fs = "exfat"
share_size_mib = 20480

[modules]
ollama = true
opencode = true

[software]
preload_ollama_models = ["qwen2.5-coder:7b"]

[boot]
boot_mode = "command"
boot_command = "ollama launch opencode --model qwen2.5-coder:7b"
wait_for_ollama = true

[hybrid]
enabled = true
pin_opencode = true
bundle = "../dist/primeOS-coder-linux"
```

`pin_opencode` selects the first preloaded model and limits OpenCode to the local provider for the session. It requires the Linux OpenCode binary in the bundle. Leave it disabled for other applications. Paths to the bundle and staging directory are relative to the TOML file.

```sh
./hawk-os --profile private/lab.toml doctor
./hawk-os --profile private/lab.toml fetch
sudo ./hawk-os --profile private/lab.toml build-golden
python3 examples/portable/stage_coder.py work/lab/rootfs private/coder-linux
./hawk-os --profile private/lab.toml build-portable dist/primeOS-coder-linux
./hawk-os verify-portable dist/primeOS-coder-linux
sudo ./hawk-os --profile private/lab.toml export-raw-img --size-gib 56 --no-compress
```

The last command creates a test image on the build host. Use `--size-bytes` instead of `--size-gib` for an exact 512-byte-aligned capacity. A raw image spans the entire requested disk, including free space. Allow room for the uncompressed OS and model files. Test with a VM snapshot before [preparing a physical drive](#prepare-one-drive). The flash command rebuilds the disk from the profile, golden archive and portable bundle.

### Example layout and startup

| Partition | Trial size | Purpose |
| --- | ---: | --- |
| Shared exFAT | 20 GiB | Portable Linux release, model weights and ordinary files |
| EFI system | 512 MiB | Removable UEFI bootloader |
| BIOS boot | 2 MiB | Legacy GRUB boot support |
| Ubuntu ext4 | Remaining space, about 36.8 GiB on the trial device | Persistent OS, installed tools and user files |

**Native startup.** Select the USB from the firmware boot menu. Ubuntu mounts the share at `/mnt/hawk-drive`. Ollama starts only when the mount and model manifests are available. The native OS uses its own executables.

**Portable startup.** Open the shared volume on a compatible Linux host and run `sh primeOS-coder-linux/Start.sh` from its root. The launcher checks the release before opening the application. Large models can take several minutes to verify. Keep the USB connected until the application exits, then eject it safely.

**Maintenance.** The two modes share weights, not user sessions. Updating model files outside the builder can invalidate the portable checksums. Rebuild and verify a clean release before deploying an update. Back up both the shared files and native user data before reflashing.
