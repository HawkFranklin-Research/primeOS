"""Ironclad block-device safety interlocks to prevent ever wiping an internal or protected drive."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .config import HawkConfig


@dataclass
class BlockDeviceInfo:
    path: str
    name: str
    size_bytes: int
    tran: str
    model: str
    serial: str
    vendor: str
    rm: bool
    labels: list[str]
    mountpoints: list[str]

    @property
    def size_gib(self) -> float:
        return self.size_bytes / (1024 ** 3)


def _run_lsblk_json() -> list[dict]:
    cmd = [
        "lsblk",
        "-b",
        "-J",
        "-o",
        "NAME,PATH,TYPE,SIZE,TRAN,MODEL,SERIAL,VENDOR,RM,LABEL,MOUNTPOINTS",
    ]
    out = subprocess.check_output(cmd, text=True)
    return json.loads(out).get("blockdevices", [])


def _collect_children_meta(node: dict) -> tuple[list[str], list[str]]:
    labels: list[str] = []
    mounts: list[str] = []
    if node.get("label"):
        labels.append(str(node["label"]))
    for mp in node.get("mountpoints") or []:
        if mp:
            mounts.append(str(mp))
    for child in node.get("children") or []:
        cl, cm = _collect_children_meta(child)
        labels.extend(cl)
        mounts.extend(cm)
    return labels, mounts


def get_root_disk_name() -> str:
    """Return parent disk name (e.g. 'nvme0n1') backing '/'."""
    root_src = subprocess.check_output(
        ["findmnt", "-nr", "-o", "SOURCE", "/"], text=True
    ).strip()
    pkname = subprocess.check_output(
        ["lsblk", "-no", "PKNAME", root_src], text=True
    ).strip()
    return pkname


def list_usb_disks(cfg: HawkConfig) -> list[BlockDeviceInfo]:
    """Return all connected USB whole-disk block devices."""
    devices: list[BlockDeviceInfo] = []
    for node in _run_lsblk_json():
        if node.get("type") != "disk":
            continue
        tran = (node.get("tran") or "").lower()
        size_bytes = int(node.get("size") or 0)
        if tran != "usb" or size_bytes == 0:
            continue
        labels, mounts = _collect_children_meta(node)
        devices.append(
            BlockDeviceInfo(
                path=node["path"],
                name=node["name"],
                size_bytes=size_bytes,
                tran=tran,
                model=(node.get("model") or "").strip(),
                serial=(node.get("serial") or "").strip() or "UNKNOWN",
                vendor=(node.get("vendor") or "").strip(),
                rm=bool(node.get("rm")),
                labels=sorted(set(labels)),
                mountpoints=sorted(set(mounts)),
            )
        )
    return devices


def validate_target_device(
    device_path: str,
    cfg: HawkConfig,
    allow_large: bool = False,
) -> BlockDeviceInfo:
    """Strictly verify device_path is a safe, non-protected, non-system USB pendrive."""
    resolved = str(Path(device_path).resolve())
    root_disk = get_root_disk_name()
    protected = {lbl.lower() for lbl in cfg.safety.get("protected_labels", [])}

    # Find matching whole disk
    target: BlockDeviceInfo | None = None
    all_nodes = _run_lsblk_json()
    for node in all_nodes:
        if node.get("path") == resolved:
            if node.get("type") != "disk":
                raise ValueError(
                    f"REFUSED: {resolved} is type '{node.get('type')}', not a whole disk (e.g. /dev/sdd)."
                )
            labels, mounts = _collect_children_meta(node)
            target = BlockDeviceInfo(
                path=node["path"],
                name=node["name"],
                size_bytes=int(node.get("size") or 0),
                tran=(node.get("tran") or "").lower(),
                model=(node.get("model") or "").strip(),
                serial=(node.get("serial") or "").strip() or "UNKNOWN",
                vendor=(node.get("vendor") or "").strip(),
                rm=bool(node.get("rm")),
                labels=sorted(set(labels)),
                mountpoints=sorted(set(mounts)),
            )
            break

    if target is None:
        raise ValueError(f"REFUSED: Block device {resolved} not found.")

    if target.name == root_disk or target.name.startswith("nvme") or target.name.startswith("mmcblk"):
        raise ValueError(
            f"SAFETY BLOCK: {target.path} ({target.name}) is an internal/root/MMC device!"
        )

    if target.tran != "usb":
        raise ValueError(
            f"SAFETY BLOCK: {target.path} transport is '{target.tran}', not 'usb'!"
        )

    for mp in target.mountpoints:
        if mp in ("/", "/boot", "/boot/efi", "/home"):
            raise ValueError(f"SAFETY BLOCK: {target.path} is mounted on system path '{mp}'!")

    for lbl in target.labels:
        if lbl.lower() in protected:
            raise ValueError(
                f"SAFETY BLOCK: {target.path} has protected volume label '{lbl}' (configured in config.toml)!"
            )

    min_gib = float(cfg.safety.get("min_usb_size_gib", 28))
    max_gib = float(cfg.safety.get("max_usb_size_gib", 512))
    if target.size_gib < min_gib:
        raise ValueError(
            f"SAFETY BLOCK: {target.path} is {target.size_gib:.1f} GiB (< minimum {min_gib} GiB)."
        )
    if not allow_large and target.size_gib > max_gib:
        raise ValueError(
            f"SAFETY BLOCK: {target.path} is {target.size_gib:.1f} GiB (> {max_gib} GiB). Pass --allow-large if intentional."
        )

    return target


def unmount_device_partitions(device_path: str) -> None:
    """Unmount all mounted partitions of device_path before partitioning."""
    out = subprocess.check_output(
        ["lsblk", "-nr", "-o", "PATH,MOUNTPOINT", device_path], text=True
    )
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip():
            part_dev = parts[0]
            subprocess.run(["umount", "-f", part_dev], check=False)


def assert_unique_devices(devices: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    resolved_list: list[str] = []
    for d in devices:
        r = str(Path(d).resolve())
        if r in seen:
            raise ValueError(f"Duplicate target device specified: {r}")
        seen.add(r)
        resolved_list.append(r)
    return resolved_list
