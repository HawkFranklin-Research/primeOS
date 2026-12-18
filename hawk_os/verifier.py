"""Post-flash integrity verification for Hawk-OS USB pendrives."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import HawkConfig
from .safety import validate_target_device


def verify_mounted_stick(
    root_mnt: Path,
    expected_root_uuid: str | None = None,
    expected_hostname: str | None = None,
    cfg: HawkConfig | None = None,
) -> dict:
    """Verify critical boot files, fstab, repos, and binaries on a mounted Hawk-OS stick."""
    errors: list[str] = []
    checks: dict[str, bool] = {}

    required_paths = {
        "efi_removable_boot": root_mnt / "boot/efi/EFI/BOOT/BOOTX64.EFI",
        "grub_cfg": root_mnt / "boot/grub/grub.cfg",
        "vmlinuz_kernel": root_mnt / "boot",
        "fstab": root_mnt / "etc/fstab",
        "opencode_repo": root_mnt / "opt/opencode/.git",
        "opencode_bin": root_mnt / "usr/local/bin/opencode",
        "rea_repo": root_mnt / "opt/rea/.git",
        "rea_bin": root_mnt / "usr/local/bin/rea",
        "miniconda": root_mnt / "opt/miniconda3/bin/conda",
        "node_bin": root_mnt / "opt/node/bin/node",
        "bun_bin": root_mnt / "opt/bun/bin/bun",
        "uv_bin": root_mnt / "usr/local/bin/uv",
        "ollama_bin": root_mnt / "usr/local/bin/ollama",
        "chrome_mcp": root_mnt / "opt/node/bin/chrome-devtools-mcp",
        "firstboot_unit": root_mnt / "etc/systemd/system/hawk-os-firstboot.service",
    }

    optional = {
        "opencode_repo": "opencode", "opencode_bin": "opencode", "bun_bin": "opencode",
        "rea_repo": "rea_mcp", "rea_bin": "rea_mcp", "miniconda": "miniconda",
        "uv_bin": "uv", "ollama_bin": "ollama", "chrome_mcp": "chrome_devtools_mcp",
    }
    for name, path in required_paths.items():
        if cfg and name in optional and not cfg.module_enabled(optional[name]):
            continue
        if name == "vmlinuz_kernel":
            ok = any(path.glob("vmlinuz-*")) and any(path.glob("initrd.img-*"))
        else:
            ok = path.exists() or path.is_symlink()
        checks[name] = ok
        if not ok:
            errors.append(f"Missing required item: {name} ({path})")

    if expected_root_uuid and (root_mnt / "etc/fstab").exists():
        fstab_txt = (root_mnt / "etc/fstab").read_text(encoding="utf-8")
        ok_uuid = expected_root_uuid in fstab_txt
        checks["fstab_root_uuid"] = ok_uuid
        if not ok_uuid:
            errors.append(f"Root UUID {expected_root_uuid} not found in /etc/fstab")

    if expected_hostname and (root_mnt / "etc/hostname").exists():
        actual_host = (root_mnt / "etc/hostname").read_text(encoding="utf-8").strip()
        ok_host = actual_host == expected_hostname
        checks["hostname_match"] = ok_host
        if not ok_host:
            errors.append(f"Hostname mismatch: expected '{expected_hostname}', got '{actual_host}'")

    return {"ok": len(errors) == 0, "checks": checks, "errors": errors}


def verify_device(cfg: HawkConfig, device_path: str) -> dict:
    """Mount an already-flashed Hawk-OS pendrive read-only and run full integrity checks."""
    if os.geteuid() != 0:
        raise PermissionError("verify requires root privileges (run with sudo).")

    info = validate_target_device(device_path, cfg)
    part_prefix = f"{info.path}p" if info.path[-1].isdigit() else info.path
    p2 = f"{part_prefix}2"
    p4 = f"{part_prefix}4"

    root_uuid = subprocess.check_output(
        ["blkid", "-s", "UUID", "-o", "value", p4], text=True
    ).strip()

    tmp = Path(tempfile.mkdtemp(prefix="hawk-verify-"))
    root_mnt = tmp / "root"
    root_mnt.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["mount", "-o", "ro", p4, str(root_mnt)], check=True)
        subprocess.run(["mount", "-o", "ro", p2, str(root_mnt / "boot/efi")], check=True)
        return verify_mounted_stick(root_mnt, expected_root_uuid=root_uuid, cfg=cfg)
    finally:
        subprocess.run(["umount", "-lf", str(root_mnt / "boot/efi")], check=False)
        subprocess.run(["umount", "-lf", str(root_mnt)], check=False)
        shutil.rmtree(tmp, ignore_errors=True)
