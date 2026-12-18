"""Stage 3: Partition, flash, personalize, install GRUB, and verify 1..100+ USB pendrives."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from .config import HawkConfig
from .events import EventBus
from .safety import (
    BlockDeviceInfo,
    assert_unique_devices,
    unmount_device_partitions,
    validate_target_device,
)
from .verifier import verify_mounted_stick


_LEDGER_LOCK = threading.Lock()


def _require_root() -> None:
    if os.geteuid() != 0:
        raise PermissionError("flash / flash-batch requires root privileges (run with sudo).")


def _run(cmd: list[str], prefix: str = "") -> None:
    tag = f"[{prefix}] " if prefix else ""
    print(f"  {tag}$ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True)


def _part_path(disk: str, num: int) -> str:
    if disk[-1].isdigit():
        return f"{disk}p{num}"
    return f"{disk}{num}"


def _blkid_uuid(part: str) -> str:
    return subprocess.check_output(
        ["blkid", "-s", "UUID", "-o", "value", part], text=True
    ).strip()


def _append_ledger(
    cfg: HawkConfig,
    info: BlockDeviceInfo,
    hostname: str,
    golden_sha: str,
    status: str,
    notes: str = "",
) -> None:
    with _LEDGER_LOCK:
        ledger = cfg.ledger_csv
        write_header = not ledger.exists()
        with ledger.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(
                    [
                        "timestamp_utc",
                        "profile",
                        "device",
                        "vendor",
                        "model",
                        "serial",
                        "size_gib",
                        "hostname",
                        "golden_sha256",
                        "status",
                        "notes",
                    ]
                )
            writer.writerow(
                [
                    datetime.now(timezone.utc).isoformat(),
                    cfg.profile_name,
                    info.path,
                    info.vendor,
                    info.model,
                    info.serial,
                    f"{info.size_gib:.2f}",
                    hostname,
                    golden_sha[:16],
                    status,
                    notes,
                ]
            )


def _unmount_tree(root_mnt: Path) -> None:
    for rel in ("sys", "proc", "dev/pts", "dev", "boot/efi", ""):
        mp = root_mnt / rel if rel else root_mnt
        if mp.exists():
            subprocess.run(["umount", "-lf", str(mp)], check=False, stderr=subprocess.DEVNULL)


def populate_partitioned_disk(
    cfg: HawkConfig,
    disk_path: str,
    hostname: str,
    tag: str,
    enable_firstboot_grow: bool = False,
    expected_device: BlockDeviceInfo | None = None,
    allow_large: bool = False,
) -> dict[str, str]:
    """Shared disk formatter/populator used by BOTH USB flashing AND raw .img export."""
    from .assets import copy_assets, digest, model_cache, ollama_files

    manifest = json.loads(cfg.golden_manifest.read_bytes())
    if (manifest["profile"] != cfg.profile_name or manifest["default_user"] != cfg.os["default_user"]
            or manifest["sha256"] != digest(cfg.golden_archive)):
        raise ValueError("Golden archive or profile mismatch")
    models = cfg.software.get("preload_ollama_models", [])
    if models and not cfg.module_enabled("ollama"):
        raise ValueError("Model preload requires Ollama")
    from . import hybrid
    bundle = hybrid.prepare(cfg, models)
    selected = {} if bundle else ollama_files(model_cache(cfg), models)
    parts = cfg.partitions
    share_mib = int(parts["share_size_mib"])
    share_fs = str(parts.get("share_fs", "exfat")).lower()
    share_label = str(parts.get("share_label", "HAWK_DRIVE"))
    efi_mib = int(parts["efi_size_mib"])
    efi_label = str(parts.get("efi_label", "HAWK_EFI"))
    bios_mib = int(parts.get("bios_grub_size_mib", 2))
    os_label = str(parts.get("os_label", "HAWK_OS"))

    p1 = _part_path(disk_path, 1)
    p2 = _part_path(disk_path, 2)
    p4 = _part_path(disk_path, 4)

    work_mnt = Path(tempfile.mkdtemp(prefix=f"hawk-flash-{tag}-"))
    root_mnt = work_mnt / "root"
    root_mnt.mkdir(parents=True, exist_ok=True)

    try:
        if expected_device is not None:
            current = validate_target_device(disk_path, cfg, allow_large=allow_large)
            if current != expected_device or current.serial == "UNKNOWN":
                raise RuntimeError("USB identity changed or missing after preflight")
        elif not (enable_firstboot_grow and disk_path.startswith("/dev/loop")):
            raise RuntimeError("A validated USB identity is required")
        unmount_device_partitions(disk_path)
        _run(["wipefs", "-a", disk_path], prefix=tag)
        _run(["sgdisk", "--zap-all", disk_path], prefix=tag)

        _run(
            [
                "sgdisk",
                "-n", f"1:2048:+{share_mib}M", "-t", "1:0700", "-c", f"1:{share_label}",
                "-n", f"2:0:+{efi_mib}M",      "-t", "2:ef00", "-c", f"2:{efi_label}",
                "-n", f"3:0:+{bios_mib}M",     "-t", "3:ef02", "-c", "3:BIOS_BOOT",
                "-n", "4:0:0",                 "-t", "4:8300", "-c", f"4:{os_label}",
                disk_path,
            ],
            prefix=tag,
        )
        _run(["partprobe", disk_path], prefix=tag)
        _run(["udevadm", "settle"], prefix=tag)

        if share_fs == "exfat":
            _run(["mkfs.exfat", "-L", share_label, p1], prefix=tag)
        elif share_fs == "fat32":
            _run(["mkfs.vfat", "-F", "32", "-n", share_label[:11], p1], prefix=tag)
        else:
            raise ValueError(f"Unsupported share_fs '{share_fs}' (use 'exfat' or 'fat32')")

        _run(["mkfs.vfat", "-F", "32", "-n", efi_label[:11], p2], prefix=tag)
        _run(["mkfs.ext4", "-F", "-L", os_label, "-m", "1", p4], prefix=tag)
        _run(["udevadm", "settle"], prefix=tag)

        uuid_share = _blkid_uuid(p1)
        uuid_efi = _blkid_uuid(p2)
        uuid_root = _blkid_uuid(p4)

        _run(["mount", "-o", "noatime", p4, str(root_mnt)], prefix=tag)
        (root_mnt / "boot/efi").mkdir(parents=True, exist_ok=True)
        (root_mnt / "mnt/hawk-drive").mkdir(parents=True, exist_ok=True)
        _run(["mount", p2, str(root_mnt / "boot/efi")], prefix=tag)

        _run(
            [
                "tar",
                "-I",
                "zstd -T0 -d",
                "--numeric-owner",
                "--xattrs",
                "--acls",
                "-xf",
                str(cfg.golden_archive),
                "-C",
                str(root_mnt),
            ],
            prefix=tag,
        )

        (root_mnt / "etc/hostname").write_text(f"{hostname}\n", encoding="utf-8")
        (root_mnt / "etc/hosts").write_text(
            f"127.0.0.1 localhost\n127.0.1.1 {hostname}\n"
            "::1 localhost ip6-localhost ip6-loopback\n",
            encoding="utf-8",
        )
        (root_mnt / "etc/machine-id").write_text("", encoding="utf-8")
        (root_mnt / "var/lib/hawk-os-firstboot.done").unlink(missing_ok=True)
        if enable_firstboot_grow:
            (root_mnt / "etc/hawk-os-grow-root").write_text("1\n", encoding="utf-8")

        # Stamp modular per-profile boot behavior (GUI/client-configurable: command, shell, or none)
        boot_cfg = cfg.raw.get("boot", {})
        default_user = cfg.os["default_user"]
        user_home = root_mnt / "home" / default_user
        boot_mode = str(boot_cfg.get("boot_mode", "shell")).lower()
        boot_cmd = str(boot_cfg.get("boot_command") or "").strip()
        fallback_cmd = str(boot_cfg.get("boot_fallback_command") or "").strip()
        wait_ollama = bool(boot_cfg.get("wait_for_ollama", False))
        wifi_prompt = bool(boot_cfg.get("check_wifi_prompt", True))

        if boot_cfg.get("autologin_tty1", False):
            autologin_dir = root_mnt / "etc/systemd/system/getty@tty1.service.d"
            autologin_dir.mkdir(parents=True, exist_ok=True)
            (autologin_dir / "autologin.conf").write_text(
                "[Service]\n"
                "ExecStart=\n"
                f"ExecStart=-/sbin/agetty --autologin {default_user} --noclear %I $TERM\n",
                encoding="utf-8",
            )

        else:
            (root_mnt / "etc/systemd/system/getty@tty1.service.d/autologin.conf").unlink(missing_ok=True)

        boot_script = root_mnt / "usr/local/bin/hawk-opencode-boot"
        if boot_mode == "command" and boot_cmd:
            lines = [
                "#!/usr/bin/env bash",
                "source /etc/profile.d/hawk-os.sh",
                "echo ''",
            ]
            if wait_ollama:
                lines += [
                    "for _ in $(seq 1 10); do",
                    "    curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && break",
                    "    sleep 0.5",
                    "done",
                ]
            if wifi_prompt:
                lines += [
                    "if ! nm-online -q -t 2 2>/dev/null; then",
                    "    echo '================================================================='",
                    "    echo '  No Internet detected (Ethernet or saved Wi-Fi not connected).'",
                    "    echo '    [w] Connect Wi-Fi (nmtui)'",
                    "    echo '    [o] Continue OFFLINE (default in 5s)'",
                    "    echo '    [s] Drop to admin zsh shell'",
                    "    echo '================================================================='",
                    "    if read -r -t 5 -n 1 KEY; then",
                    "        echo ''",
                    "        case \"${KEY,,}\" in",
                    "            w) nmtui || true ;;",
                    "            s) echo '>>> Dropped to admin zsh shell (run wifi anytime).'; exit 0 ;;",
                    "        esac",
                    "    fi",
                    "else",
                    f"    echo '>>> Online! Launching: {boot_cmd} (Press s within 2s for shell)'",
                    "    if read -r -t 2 -n 1 KEY && [[ \"${KEY,,}\" == 's' ]]; then",
                    "        echo ''",
                    "        exit 0",
                    "    fi",
                    "fi",
                ]
            exec_line = f"{boot_cmd} || {fallback_cmd} || true" if fallback_cmd else f"{boot_cmd} || true"
            lines += [
                "echo ''",
                exec_line,
                "echo ''",
                "echo '>>> Returned to admin zsh shell (passwordless sudo; run wifi anytime).'",
            ]
            boot_script.write_text("\n".join(lines) + "\n", encoding="utf-8")
            boot_script.chmod(0o755)
            zshrc = user_home / ".zshrc"
            if zshrc.exists():
                ztxt = zshrc.read_text(encoding="utf-8")
                if "hawk-opencode-boot" not in ztxt:
                    ztxt += (
                        '\nif [[ "$(tty 2>/dev/null)" == "/dev/tty1" && -z "${HAWK_OPENCODE_LAUNCHED:-}" '
                        '&& -x /usr/local/bin/hawk-opencode-boot ]]; then\n'
                        '    export HAWK_OPENCODE_LAUNCHED=1\n'
                        '    /usr/local/bin/hawk-opencode-boot\n'
                        'fi\n'
                    )
                    zshrc.write_text(ztxt, encoding="utf-8")
        else:
            boot_script.unlink(missing_ok=True)

        # Pre-seed optional Wi-Fi credentials from profile [[wifi.networks]]
        wifi_nets = cfg.raw.get("wifi", {}).get("networks", [])
        if wifi_nets:
            nm_dir = root_mnt / "etc/NetworkManager/system-connections"
            nm_dir.mkdir(parents=True, exist_ok=True)
            import uuid as _uuid

            for net in wifi_nets:
                ssid = str(net["ssid"])
                psk = str(net["psk"])
                safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in ssid)
                conn_file = nm_dir / f"{safe_name}.nmconnection"
                conn_file.write_text(
                    "[connection]\n"
                    f"id={ssid}\n"
                    f"uuid={_uuid.uuid5(_uuid.NAMESPACE_DNS, ssid)}\n"
                    "type=wifi\n"
                    "autoconnect=true\n\n"
                    "[wifi]\n"
                    "mode=infrastructure\n"
                    f"ssid={ssid}\n\n"
                    "[wifi-security]\n"
                    "key-mgmt=wpa-psk\n"
                    f"psk={psk}\n\n"
                    "[ipv4]\n"
                    "method=auto\n\n"
                    "[ipv6]\n"
                    "method=auto\n",
                    encoding="utf-8",
                )
                conn_file.chmod(0o600)

        if selected:
            dst_models = root_mnt / "usr/share/ollama/.ollama/models"
            copy_assets(selected, dst_models)
            ollama_files(dst_models, models)
            _run(["chroot", str(root_mnt), "chown", "-R", "ollama:ollama",
                  "/usr/share/ollama"], prefix=tag)

        share_mount_type = "exfat" if share_fs == "exfat" else "vfat"
        share_opts = "defaults,nofail,umask=000,x-systemd.device-timeout=5"
        if bundle:
            share_opts = hybrid.configure(root_mnt, bundle, default_user)
        fstab = (
            "# Generated by hawk-os-builder — tuned for USB flash longevity\n"
            f"UUID={uuid_root}  /                ext4   noatime,commit=60,errors=remount-ro  0  1\n"
            f"UUID={uuid_efi}   /boot/efi        vfat   umask=0077,nofail                    0  2\n"
            f"UUID={uuid_share} /mnt/hawk-drive  {share_mount_type}  {share_opts}          0  0\n"
            "tmpfs             /tmp             tmpfs  defaults,noatime,mode=1777,size=25%  0  0\n"
            "tmpfs             /var/log         tmpfs  defaults,noatime,mode=0755,size=128M 0  0\n"
        )
        (root_mnt / "etc/fstab").write_text(fstab, encoding="utf-8")

        share_mnt = work_mnt / "share"
        share_mnt.mkdir(parents=True, exist_ok=True)
        _run(["mount", p1, str(share_mnt)], prefix=tag)
        try:
            if bundle:
                hybrid.install(bundle, share_mnt)
                if cfg.raw["hybrid"].get("pin_opencode"):
                    model = models[0] if ":" in models[0] else models[0] + ":latest"
                    hybrid.pin_local_coder(root_mnt, share_mnt / bundle.name, model)
            header = cfg.branding.get("share_readme_header", "HAWK-OS Portable Drive")
            (share_mnt / "README.txt").write_text(
                f"{header} ({hostname})\n"
                "==================================================\n"
                f"This {share_mib // 1024} GiB partition works like a standard USB drive on Windows, macOS, and Linux.\n"
                f"To boot into your persistent Ubuntu {cfg.os['version']} LTS Server Portable OS:\n"
                "  1. Plug into any x86_64 PC/laptop.\n"
                "  2. Open UEFI/BIOS Boot Menu (F12 / F2 / Esc / F8) and select this USB stick.\n"
                "  3. Login and run 'opencode', 'ollama', 'rea', 'colab', or 'nmtui' for Wi-Fi.\n",
                encoding="utf-8",
            )
        finally:
            subprocess.run(["umount", str(share_mnt)], check=False)

        # A portable disk must never depend on the build host's system drives.
        grub_defaults = root_mnt / "etc/default/grub.d"
        grub_defaults.mkdir(exist_ok=True)
        (grub_defaults / "99-portable.cfg").write_text(
            'GRUB_DISABLE_OS_PROBER=true\nGRUB_TIMEOUT_STYLE=menu\nGRUB_TIMEOUT=3\n'
            'GRUB_CMDLINE_LINUX_DEFAULT="rootwait"\n'
        )
        for src, rel in (("/dev", "dev"), ("/dev/pts", "dev/pts"), ("/proc", "proc"), ("/sys", "sys")):
            _run(["mount", "--bind", src, str(root_mnt / rel)], prefix=tag)

        _run(
            [
                "chroot",
                str(root_mnt),
                "grub-install",
                "--target=x86_64-efi",
                "--efi-directory=/boot/efi",
                "--bootloader-id=HAWK_OS",
                "--removable",
                "--no-nvram",
                "--recheck",
            ],
            prefix=tag,
        )
        subprocess.run(
            ["chroot", str(root_mnt), "grub-install", "--target=i386-pc", "--recheck", disk_path],
            check=True,
        )
        _run(["chroot", str(root_mnt), "update-grub"], prefix=tag)

        report = verify_mounted_stick(root_mnt, expected_root_uuid=uuid_root, expected_hostname=hostname, cfg=cfg)
        if not report["ok"]:
            raise RuntimeError(f"Post-flash verification FAILED: {report['errors']}")

        _run(["sync"], prefix=tag)
        return {"uuid_root": uuid_root, "uuid_efi": uuid_efi, "uuid_share": uuid_share}
    finally:
        _unmount_tree(root_mnt)
        # Never recursively delete a mount tree if an unmount failed.
        for directory in (work_mnt / "share", root_mnt, work_mnt):
            if directory.exists():
                directory.rmdir()


def flash_single_stick(
    cfg: HawkConfig,
    device_path: str,
    hostname: str,
    allow_large: bool = False,
    power_off: bool = False,
    bus: EventBus | None = None,
    confirmed: BlockDeviceInfo | None = None,
) -> dict:
    """Flash one validated USB pendrive from the Golden Master archive."""
    _require_root()
    bus = bus or EventBus()
    if not cfg.golden_archive.exists():
        raise FileNotFoundError(
            f"Golden Master not found at {cfg.golden_archive}. Run `sudo ./hawk-os build-golden` first!"
        )

    info = validate_target_device(device_path, cfg, allow_large=allow_large)
    if confirmed is not None and info != confirmed:
        raise RuntimeError("USB device changed after selection")
    golden_sha = "unknown"
    if cfg.golden_manifest.exists():
        golden_sha = json.loads(cfg.golden_manifest.read_text(encoding="utf-8")).get("sha256", "unknown")

    bus.info(
        "flash",
        f"Flashing {info.path} ({info.vendor} {info.model}, {info.size_gib:.1f} GiB) as '{hostname}'",
        percent=10,
    )
    try:
        uuids = populate_partitioned_disk(
            cfg, info.path, hostname=hostname, tag=info.name,
            expected_device=info, allow_large=allow_large,
        )
        _append_ledger(cfg, info, hostname, golden_sha, "PASS", notes=f"uuid={uuids['uuid_root']}")
        res = {"device": info.path, "hostname": hostname, "serial": info.serial, "ok": True, **uuids}
        bus.result("flash", f"SUCCESS: {info.path} flashed & verified as '{hostname}'", res)
        return res
    except Exception as exc:
        _append_ledger(cfg, info, hostname, golden_sha, "FAIL", notes=str(exc))
        bus.error("flash", f"FAILED on {info.path}: {exc}")
        raise
    finally:
        if power_off:
            subprocess.run(["udisksctl", "power-off", "-b", info.path], check=False)


def flash_batch(
    cfg: HawkConfig,
    devices: list[str],
    prefix: str | None = None,
    start_index: int = 1,
    workers: int = 4,
    allow_large: bool = False,
    power_off: bool = False,
    bus: EventBus | None = None,
    confirmed: list[BlockDeviceInfo] | None = None,
) -> list[dict]:
    _require_root()
    bus = bus or EventBus()
    resolved = assert_unique_devices(devices)
    validated = [validate_target_device(d, cfg, allow_large=allow_large) for d in resolved]
    if confirmed is not None and validated != confirmed:
        raise RuntimeError("USB selection changed after confirmation")
    approved = {info.path: info for info in validated}
    host_prefix = prefix or cfg.os.get("hostname_prefix", "hawk-coder")

    jobs = [(info.path, f"{host_prefix}-{start_index + idx:03d}") for idx, info in enumerate(validated)]

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as pool:
        futs = {
            pool.submit(
                flash_single_stick,
                cfg,
                dev,
                host,
                allow_large=allow_large,
                power_off=power_off,
                bus=bus, confirmed=approved[dev],
            ): (dev, host)
            for dev, host in jobs
        }
        for fut in as_completed(futs):
            dev, host = futs[fut]
            try:
                results.append(fut.result())
            except Exception as exc:
                results.append({"device": dev, "hostname": host, "ok": False, "error": str(exc)})
    return results
