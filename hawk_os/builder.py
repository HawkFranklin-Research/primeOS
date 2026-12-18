"""Stage 2: Build Golden Master rootfs from Ubuntu 26.04.1 Live Server ISO (or debootstrap)
and optionally export a raw cross-platform .img (flashable from Windows OR Linux)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .config import HawkConfig
from .events import EventBus


BIND_MOUNTS = [
    ("/dev", "dev"),
    ("/dev/pts", "dev/pts"),
    ("/proc", "proc"),
    ("/sys", "sys"),
]


def _require_root(action: str) -> None:
    if os.geteuid() != 0:
        raise PermissionError(f"{action} requires root privileges (run with sudo).")


def _run(cmd: list[str], env: dict[str, str] | None = None) -> None:
    print(f"  $ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True, env=env)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _unmount_chroot(rootfs: Path) -> None:
    targets = [
        rootfs / "tmp/hawk-post-hook.sh",
        rootfs / "tmp/hawk-templates",
        rootfs / "tmp/hawk-cache",
        rootfs / "sys",
        rootfs / "proc",
        rootfs / "dev/pts",
        rootfs / "dev",
    ]
    for mp in targets:
        if mp.exists():
            subprocess.run(["umount", "-lf", str(mp)], check=False, stderr=subprocess.DEVNULL)


def _check_cached_assets(cfg: HawkConfig) -> None:
    required = ["node-linux-x64.tar.xz"]
    if cfg.module_enabled("opencode"):
        required += ["opencode-src/.git", "bun-linux-x64.zip"]
    if cfg.module_enabled("rea_mcp"):
        required.append("rea-src/.git")
    if cfg.module_enabled("miniconda"):
        required.append("Miniconda3-latest-Linux-x86_64.sh")
    if cfg.module_enabled("uv") or cfg.module_enabled("google_colab_cli"):
        required.append("uv-x86_64-unknown-linux-gnu.tar.gz")
    if cfg.module_enabled("ollama"):
        required.append("ollama-linux-amd64.tar.zst")

    missing = [r for r in required if not (cfg.cache_dir / r).exists()]
    if missing:
        raise FileNotFoundError(
            "Missing cached assets in cache/:\n  - "
            + "\n  - ".join(missing)
            + "\nRun `./hawk-os fetch` first (as your normal user so GitHub SSH works)!"
        )


def _extract_rootfs_from_iso(iso_path: Path, variant: str, rootfs: Path, bus: EventBus) -> None:
    """Mount official Ubuntu 26.04.1 Server ISO and extract its layered squashfs via kernel overlayfs.
    Uses the exact same overlay layering as Canonical's Subiquity installer (handles whiteouts natively)."""
    if not iso_path.exists():
        raise FileNotFoundError(f"Ubuntu Server ISO not found: {iso_path}")

    tmp = Path(tempfile.mkdtemp(prefix="hawk-iso-extract-"))
    iso_mnt = tmp / "iso"
    sq_min = tmp / "sq_minimal"
    sq_srv = tmp / "sq_server"
    merged = tmp / "merged"
    for d in (iso_mnt, sq_min, sq_srv, merged):
        d.mkdir(parents=True, exist_ok=True)

    mounted: list[Path] = []
    try:
        bus.info("build", f"Mounting ISO: {iso_path.name}", percent=10)
        _run(["mount", "-o", "loop,ro", str(iso_path), str(iso_mnt)])
        mounted.append(iso_mnt)

        min_sq = iso_mnt / "casper/ubuntu-server-minimal.squashfs"
        srv_sq = iso_mnt / "casper/ubuntu-server-minimal.ubuntu-server.squashfs"
        if not min_sq.exists():
            raise FileNotFoundError(f"Expected squashfs missing inside ISO: {min_sq}")

        _run(["mount", "-t", "squashfs", "-o", "loop,ro", str(min_sq), str(sq_min)])
        mounted.append(sq_min)

        if variant == "ubuntu-server" and srv_sq.exists():
            bus.info("build", "Mounting layered Ubuntu Server squashfs via overlayfs...", percent=15)
            _run(["mount", "-t", "squashfs", "-o", "loop,ro", str(srv_sq), str(sq_srv)])
            mounted.append(sq_srv)
            _run(
                [
                    "mount",
                    "-t",
                    "overlay",
                    "overlay",
                    "-o",
                    f"lowerdir={sq_srv}:{sq_min}",
                    str(merged),
                ]
            )
            mounted.append(merged)
            copy_src = merged
        else:
            copy_src = sq_min

        bus.info("build", f"Copying official Ubuntu Server rootfs -> {rootfs}...", percent=20)
        _run(["rsync", "-aHAX", "--numeric-ids", f"{copy_src}/", f"{rootfs}/"])
    finally:
        for mp in reversed(mounted):
            subprocess.run(["umount", "-lf", str(mp)], check=False, stderr=subprocess.DEVNULL)
        shutil.rmtree(tmp, ignore_errors=True)


def build_golden_image(
    cfg: HawkConfig,
    clean_work: bool = True,
    password_override: str | None = None,
    bus: EventBus | None = None,
) -> Path:
    _require_root("build-golden")
    if not (password_override or cfg.os.get("default_password")):
        raise ValueError("Set a nonempty default_password in a private build profile.")
    bus = bus or EventBus()
    _check_cached_assets(cfg)

    rootfs = cfg.work_dir / "rootfs"
    if clean_work and rootfs.exists():
        _unmount_chroot(rootfs)
        bus.info("build", f"Cleaning previous work rootfs: {rootfs}", percent=5)
        shutil.rmtree(rootfs)
    rootfs.mkdir(parents=True, exist_ok=True)

    iso_spec = str(cfg.os.get("iso_path") or "").strip()
    codename = cfg.os["codename"]
    mirror = cfg.os["mirror"]
    arch = cfg.os["arch"]

    if not (rootfs / "usr/bin").exists():
        if iso_spec:
            _extract_rootfs_from_iso(
                Path(iso_spec),
                variant=str(cfg.os.get("iso_variant", "ubuntu-server")),
                rootfs=rootfs,
                bus=bus,
            )
            base_source = f"iso:{Path(iso_spec).name}"
        else:
            if not shutil.which("debootstrap"):
                raise RuntimeError(
                    "iso_path is empty and debootstrap is not installed! "
                    "Set os.iso_path in profile or run: sudo apt-get install -y debootstrap"
                )
            bus.info("build", f"Running debootstrap for Ubuntu {cfg.os['version']} ({codename})...", percent=15)
            _run(["debootstrap", f"--arch={arch}", codename, str(rootfs), mirror])
            base_source = f"debootstrap:{codename}"
    else:
        base_source = "reused-work-rootfs"

    # Ensure host DNS works inside chroot (Ubuntu Server ISO may have a symlinked stub resolv.conf)
    resolv_dst = rootfs / "etc/resolv.conf"
    if resolv_dst.is_symlink() or resolv_dst.exists():
        resolv_dst.unlink()
    shutil.copyfile("/etc/resolv.conf", resolv_dst)

    provision_dst = rootfs / "tmp/chroot_provision.sh"
    shutil.copyfile(cfg.root_dir / "scripts/chroot_provision.sh", provision_dst)
    provision_dst.chmod(0o755)

    (rootfs / "tmp/hawk-cache").mkdir(parents=True, exist_ok=True)
    (rootfs / "tmp/hawk-templates").mkdir(parents=True, exist_ok=True)

    post_hook_spec = str(cfg.software.get("post_provision_script") or "").strip()
    post_hook_dst = rootfs / "tmp/hawk-post-hook.sh"
    if post_hook_spec:
        hook_src = Path(post_hook_spec)
        if not hook_src.is_absolute():
            hook_src = (cfg.root_dir / hook_src).resolve()
        if not hook_src.exists():
            raise FileNotFoundError(f"post_provision_script not found: {hook_src}")
        shutil.copyfile(hook_src, post_hook_dst)
        post_hook_dst.chmod(0o755)

    try:
        bus.info("build", "Binding virtual filesystems & running modular chroot provisioner...", percent=35)
        for src, rel in BIND_MOUNTS:
            _run(["mount", "--bind", src, str(rootfs / rel)])
        _run(["mount", "--bind", "-o", "ro", str(cfg.cache_dir), str(rootfs / "tmp/hawk-cache")])
        _run(
            [
                "mount",
                "--bind",
                "-o",
                "ro",
                str(cfg.root_dir / "templates"),
                str(rootfs / "tmp/hawk-templates"),
            ]
        )

        sw = cfg.software
        chroot_env = os.environ.copy()
        chroot_env.update(
            {
                "HAWK_PROFILE": cfg.profile_name,
                "HAWK_CODENAME": codename,
                "HAWK_MIRROR": mirror,
                "HAWK_USER": cfg.os["default_user"],
                "HAWK_PASS": password_override or cfg.os["default_password"],
                "HAWK_TZ": cfg.os["timezone"],
                "HAWK_LOCALE": cfg.os["locale"],
                "HAWK_BANNER_TITLE": cfg.branding.get(
                    "banner_title", f"HAWK-OS {cfg.os['version']} LTS — Portable Extended Coder"
                ),
                "HAWK_MOD_OPENCODE": "1" if cfg.module_enabled("opencode") else "0",
                "HAWK_MOD_REA": "1" if cfg.module_enabled("rea_mcp") else "0",
                "HAWK_MOD_CHROME_MCP": "1" if cfg.module_enabled("chrome_devtools_mcp") else "0",
                "HAWK_MOD_OLLAMA": "1" if cfg.module_enabled("ollama") else "0",
                "HAWK_MOD_MINICONDA": "1" if cfg.module_enabled("miniconda") else "0",
                "HAWK_MOD_UV": "1" if cfg.module_enabled("uv") else "0",
                "HAWK_MOD_COLAB": "1" if cfg.module_enabled("google_colab_cli") else "0",
                "HAWK_EXTRA_APT": " ".join(sw.get("extra_apt_packages", [])),
                "HAWK_EXTRA_PIP": " ".join(sw.get("extra_pip_packages", [])),
                "HAWK_EXTRA_NPM": " ".join(sw.get("extra_npm_packages", [])),
                "HAWK_HAS_POST_HOOK": "1" if post_hook_spec else "0",
                "HAWK_AUTOLOGIN_TTY1": "1" if cfg.raw.get("boot", {}).get("autologin_tty1", False) else "0",
                "HAWK_AUTO_OPENCODE": "1" if cfg.raw.get("boot", {}).get("auto_launch_opencode", False) else "0",
            }
        )
        _run(["chroot", str(rootfs), "/tmp/chroot_provision.sh"], env=chroot_env)
    finally:
        _unmount_chroot(rootfs)
        provision_dst.unlink(missing_ok=True)
        post_hook_dst.unlink(missing_ok=True)
        shutil.rmtree(rootfs / "tmp/hawk-cache", ignore_errors=True)
        shutil.rmtree(rootfs / "tmp/hawk-templates", ignore_errors=True)

    bus.info("build", f"Packing Golden Master archive -> {cfg.golden_archive.name}", percent=85)
    tmp_archive = cfg.golden_archive.with_suffix(".zst.tmp")
    _run(
        [
            "tar",
            "-I",
            "zstd -T0 -3",
            "--numeric-owner",
            "--xattrs",
            "--acls",
            "-C",
            str(rootfs),
            "-cf",
            str(tmp_archive),
            ".",
        ]
    )
    tmp_archive.replace(cfg.golden_archive)

    sha = _sha256_file(cfg.golden_archive)
    size_bytes = cfg.golden_archive.stat().st_size
    fetch_meta = {}
    fetch_meta_path = cfg.cache_dir / "fetch_metadata.json"
    if fetch_meta_path.exists():
        fetch_meta = json.loads(fetch_meta_path.read_text(encoding="utf-8"))

    manifest = {
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "profile": cfg.profile_name,
        "base_source": base_source,
        "os_version": cfg.os["version"],
        "os_codename": codename,
        "arch": arch,
        "default_user": cfg.os["default_user"],
        "modules": cfg.modules,
        "archive": cfg.golden_archive.name,
        "size_bytes": size_bytes,
        "sha256": sha,
        "sources": fetch_meta,
    }
    cfg.golden_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    bus.result(
        "build",
        f"Golden Master ready: {cfg.golden_archive} ({size_bytes / (1024**3):.2f} GiB)",
        manifest,
    )
    return cfg.golden_archive


def export_raw_image(
    cfg: HawkConfig,
    image_size_gib: int = 24,
    compress: bool = True,
    hostname: str | None = None,
    bus: EventBus | None = None,
    image_size_bytes: int | None = None,
) -> Path:
    """Export a single bootable raw GPT .img (or .img.zst) that can be flashed directly
    from Windows (Rufus / Etcher / future Windows GUI) OR Linux dd!
    On first boot, hawk-os-firstboot expands p4 (ext4) to fill the full 64GB+ USB stick."""
    _require_root("export-raw-img")
    bus = bus or EventBus()
    if not cfg.golden_archive.exists():
        raise FileNotFoundError(
            f"Golden Master not found: {cfg.golden_archive}. Run build-golden first."
        )

    from .flasher import populate_partitioned_disk

    raw_img = cfg.raw_disk_image
    size = image_size_bytes if image_size_bytes is not None else image_size_gib * 1024**3
    if size % 512 or size <= (int(cfg.partitions["share_size_mib"]) + 1024) * 1024**2:
        raise ValueError("Image must be 512-byte aligned with space for Ubuntu")
    bus.info("export", f"Allocating {size} bytes -> {raw_img.name}", percent=10)
    if raw_img.exists() or raw_img.is_symlink():
        raise FileExistsError(f"Move existing image before rebuilding: {raw_img}")
    with raw_img.open("xb") as output:
        output.truncate(size)
    raw_img.chmod(0o600)

    loop_dev = subprocess.check_output(
        ["losetup", "--find", "--show", "--partscan", str(raw_img)], text=True
    ).strip()
    try:
        host = hostname or f"{cfg.os.get('hostname_prefix', 'hawk-coder')}-portable"
        bus.info("export", f"Populating GPT partitions + GRUB on loop device {loop_dev}...", percent=30)
        populate_partitioned_disk(
            cfg=cfg,
            disk_path=loop_dev,
            hostname=host,
            tag="raw-img",
            enable_firstboot_grow=True,
        )
    finally:
        subprocess.run(["losetup", "-d", loop_dev], check=False)

    final_path = raw_img
    if compress:
        bus.info("export", "Compressing raw image with zstd (fast Windows/Linux distribution)...", percent=80)
        zst_path = raw_img.with_suffix(".img.zst")
        _run(["zstd", "-T0", "-3", "--rm", "-f", str(raw_img), "-o", str(zst_path)])
        final_path = zst_path

    sha = _sha256_file(final_path)
    bus.result(
        "export",
        f"Cross-platform raw image ready: {final_path} ({final_path.stat().st_size / (1024**3):.2f} GiB)",
        {"path": str(final_path), "sha256": sha},
    )
    return final_path
