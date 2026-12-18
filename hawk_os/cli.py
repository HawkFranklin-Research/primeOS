"""CLI & GUI-ready NDJSON entrypoint for hawk-os-builder."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import __version__
from .builder import build_golden_image, export_raw_image
from .config import list_profiles, load_config
from .events import EventBus
from .fetcher import fetch_all
from .flasher import flash_batch, flash_single_stick
from .safety import list_usb_disks, validate_target_device
from .verifier import verify_device


def cmd_doctor(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    iso_spec = str(cfg.os.get("iso_path") or "").strip()
    iso_ok = bool(iso_spec and Path(iso_spec).exists())

    tools = [
        "parted",
        "sgdisk",
        "wipefs",
        "mkfs.exfat",
        "mkfs.vfat",
        "mkfs.ext4",
        "grub-install",
        "rsync",
        "tar",
        "zstd",
        "curl",
        "git",
        "ssh",
        "blkid",
        "lsblk",
        "losetup",
    ]
    if not iso_ok:
        tools.insert(0, "debootstrap")

    missing = [t for t in tools if not shutil.which(t)]
    report = {
        "version": __version__,
        "profile": cfg.profile_name,
        "profile_path": str(cfg.profile_path),
        "target_os": f"Ubuntu {cfg.os['version']} ({cfg.os['codename']}, {cfg.os['arch']})",
        "iso_path": iso_spec or None,
        "iso_present": iso_ok,
        "golden_archive": str(cfg.golden_archive),
        "golden_ready": cfg.golden_archive.exists(),
        "missing_tools": missing,
    }
    if bus.json_mode:
        bus.result("doctor", "Host readiness check complete", report)
        return 0 if not missing else 1

    print(f"Hawk-OS Builder v{__version__} — Host Readiness Check")
    print(f"  Profile : {cfg.profile_name} ({cfg.profile_path})")
    print(f"  Target  : {report['target_os']}")
    print(f"  ISO     : {iso_spec or '(debootstrap mode)'} ({'FOUND' if iso_ok else 'MISSING'})")
    print(f"  Golden  : {cfg.golden_archive} ({'READY' if cfg.golden_archive.exists() else 'not built yet'})")
    print("\nRequired host tools:")
    for t in tools:
        p = shutil.which(t)
        print(f"  {t:<15} {'OK (' + p + ')' if p else 'MISSING'}")
    if missing:
        print(f"\nInstall missing tools with: sudo apt-get install -y {' '.join(missing)}")
        return 1
    print("\nAll required host tools are installed and ready!")
    return 0


def cmd_list_profiles(args: argparse.Namespace, bus: EventBus) -> int:
    profs = list_profiles()
    if bus.json_mode:
        bus.result("profiles", f"Found {len(profs)} profile(s)", {"profiles": profs})
        return 0
    for p in profs:
        print(f"- {p['name']}: {p['display_name']}\n    {p['description']}\n    ({p['path']})")
    return 0


def cmd_list_usb(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    disks = list_usb_disks(cfg)
    protected = {lbl.lower() for lbl in cfg.safety.get("protected_labels", [])}
    rows = []
    for d in disks:
        is_prot = any(lbl.lower() in protected for lbl in d.labels)
        rows.append(
            {
                "path": d.path,
                "size_gib": round(d.size_gib, 2),
                "vendor": d.vendor,
                "model": d.model,
                "serial": d.serial,
                "labels": d.labels,
                "status": "PROTECTED" if is_prot else "FLASHABLE",
            }
        )
    if bus.json_mode:
        bus.result("usb", f"Detected {len(rows)} USB drive(s)", {"devices": rows})
        return 0
    if not rows:
        print("No USB block devices detected.")
        return 0
    print(f"{'DEVICE':<10} {'SIZE':>8} {'VENDOR/MODEL':<28} {'LABELS':<24} {'STATUS'}")
    print("-" * 88)
    for r in rows:
        vm = f"{r['vendor']} {r['model']}".strip()[:27]
        lbls = ",".join(r["labels"])[:23] or "(none)"
        print(f"{r['path']:<10} {r['size_gib']:>6.1f}G  {vm:<28} {lbls:<24} {r['status']}")
    return 0


def cmd_portable(args, bus):
    from .portable import build, verify
    path = Path(args.directory)
    count = build(load_config(args.profile), path) if args.cmd == "build-portable" else verify(path)
    bus.result(args.cmd, f"Verified {count} files", {"directory": str(path), "files": count})
    return 0


def cmd_fetch(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    fetch_all(cfg, force=args.force, bus=bus)
    return 0


def cmd_build_golden(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    build_golden_image(
        cfg,
        clean_work=not args.reuse_work,
        password_override=args.password,
        bus=bus,
    )
    return 0


def cmd_export_raw_img(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    export_raw_image(
        cfg,
        image_size_gib=args.size_gib,
        image_size_bytes=args.size_bytes,
        compress=not args.no_compress,
        hostname=args.hostname,
        bus=bus,
    )
    return 0


def cmd_flash(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    info = validate_target_device(args.device, cfg, allow_large=args.allow_large)
    hostname = args.hostname or f"{cfg.os.get('hostname_prefix', 'hawk-coder')}-001"
    if not args.yes:
        print(
            f"\nABOUT TO COMPLETELY ERASE AND FLASH:\n"
            f"  Profile  : {cfg.profile_name}\n"
            f"  Device   : {info.path}\n"
            f"  Hardware : {info.vendor} {info.model} ({info.size_gib:.1f} GiB, serial={info.serial})\n"
            f"  Labels   : {', '.join(info.labels) or '(none)'}\n"
            f"  Hostname : {hostname}\n"
            f"  Layout   : {cfg.partitions['share_size_mib']} MiB {cfg.partitions['share_fs'].upper()} "
            f"({cfg.partitions['share_label']}) + {cfg.partitions['efi_size_mib']} MiB EFI + ext4 Ubuntu {cfg.os['version']}\n"
        )
        ans = input(f"Type '{info.name}' to confirm erasing {info.path}: ").strip()
        if ans != info.name:
            print("Aborted.")
            return 1
    flash_single_stick(
        cfg,
        args.device,
        hostname=hostname,
        confirmed=info,
        allow_large=args.allow_large,
        power_off=args.power_off,
        bus=bus,
    )
    return 0


def cmd_flash_batch(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    validated = [validate_target_device(d, cfg, allow_large=args.allow_large) for d in args.devices]
    if not args.yes:
        print(f"\nABOUT TO ERASE AND FLASH {len(validated)} USB PENDRIVES IN PARALLEL ({cfg.profile_name}):")
        for idx, info in enumerate(validated):
            h = f"{args.prefix or cfg.os['hostname_prefix']}-{args.start_index + idx:03d}"
            print(f"  - {info.path} ({info.vendor} {info.model}, {info.size_gib:.1f} GiB) -> {h}")
        ans = input("Type 'FLASH-ALL' to proceed: ").strip()
        if ans != "FLASH-ALL":
            print("Aborted.")
            return 1
    results = flash_batch(
        cfg,
        args.devices,
        prefix=args.prefix,
        start_index=args.start_index,
        workers=args.workers,
        confirmed=validated,
        allow_large=args.allow_large,
        power_off=args.power_off,
        bus=bus,
    )
    failed = sum(1 for r in results if not r["ok"])
    if bus.json_mode:
        bus.result("flash-batch", "Batch flash complete", {"results": results, "failed": failed})
    else:
        print("\n=== Batch Summary ===")
        for r in results:
            st = "PASS" if r["ok"] else f"FAIL ({r.get('error')})"
            print(f"  {r['device']:<10} {r['hostname']:<18} {st}")
        print(f"Production ledger updated: {cfg.ledger_csv}")
    return 1 if failed else 0


def cmd_verify(args: argparse.Namespace, bus: EventBus) -> int:
    cfg = load_config(args.profile)
    report = verify_device(cfg, args.device)
    if bus.json_mode:
        bus.result("verify", "Verification complete", report)
    else:
        print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hawk-os",
        description="Hawk-OS 26.04.1 LTS Portable Extended Coder — Profile-Driven Golden Image & USB Factory",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Client profile name in profiles/ (e.g. 'default', 'example-client') or path to .toml",
    )
    parser.add_argument(
        "--json-events",
        action="store_true",
        help="Emit machine-readable NDJSON progress/result events for GUI integration",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Check host dependencies, ISO, and Golden Image status")
    sub.add_parser("list-profiles", help="List available client build profiles")
    sub.add_parser("list-usb", help="List connected USB pendrives and safety status")

    for name, help_text in [
        ("build-portable", "Mode B: prepare a new folder on existing storage"),
        ("verify-portable", "Mode B: check a bundle without launching it"),
    ]:
        sub.add_parser(name, help=help_text).add_argument("directory")

    p_fetch = sub.add_parser("fetch", help="Stage 1: Download & cache all upstream assets on host")
    p_fetch.add_argument("--force", action="store_true", help="Re-download cached installers")

    p_build = sub.add_parser("build-golden", help="Stage 2 (sudo): Build Golden Master from Ubuntu 26.04.1 ISO")
    p_build.add_argument("--reuse-work", action="store_true", help="Reuse existing work/<profile>/rootfs")
    p_build.add_argument("--password", default=None, help="Override default user password")

    p_exp = sub.add_parser(
        "export-raw-img",
        help="Stage 3-Win/Linux (sudo): Export raw bootable .img.zst (flashable from Windows Rufus/GUI or Linux)",
    )
    sizes = p_exp.add_mutually_exclusive_group()
    sizes.add_argument("--size-bytes", type=int, help="Exact target capacity in bytes (512-byte aligned)")
    sizes.add_argument("--size-gib", type=int, default=24, help="Base raw image size in GiB (auto-grows on first boot)")
    p_exp.add_argument("--no-compress", action="store_true", help="Leave uncompressed .img")
    p_exp.add_argument("--hostname", default=None, help="Default hostname baked into raw image")

    p_flash = sub.add_parser("flash", help="Stage 3 (sudo): Flash & verify a single USB stick")
    p_flash.add_argument("device", help="Target USB disk path (e.g. /dev/sda)")
    p_flash.add_argument("--hostname", default=None, help="Unique hostname for this stick")
    p_flash.add_argument("--yes", action="store_true", help="Skip interactive confirmation")
    p_flash.add_argument("--allow-large", action="store_true", help="Allow USB disks > max_usb_size_gib")
    p_flash.add_argument("--power-off", action="store_true", help="Safely power off USB after verify")

    p_batch = sub.add_parser("flash-batch", help="Stage 3 (sudo): Flash multiple sticks in parallel")
    p_batch.add_argument("devices", nargs="+", help="Target USB disk paths")
    p_batch.add_argument("--prefix", default=None, help="Hostname prefix")
    p_batch.add_argument("--start-index", type=int, default=1, help="Starting stick index")
    p_batch.add_argument("--workers", type=int, default=4, help="Parallel flash workers")
    p_batch.add_argument("--yes", action="store_true", help="Skip interactive confirmation")
    p_batch.add_argument("--allow-large", action="store_true")
    p_batch.add_argument("--power-off", action="store_true")

    p_ver = sub.add_parser("verify", help="Verify an already-flashed Hawk-OS pendrive (sudo)")
    p_ver.add_argument("device", help="USB disk path (e.g. /dev/sda)")

    args = parser.parse_args(argv)
    bus = EventBus(json_mode=args.json_events)
    dispatch = {
        "build-portable": cmd_portable,
        "verify-portable": cmd_portable,
        "doctor": cmd_doctor,
        "list-profiles": cmd_list_profiles,
        "list-usb": cmd_list_usb,
        "fetch": cmd_fetch,
        "build-golden": cmd_build_golden,
        "export-raw-img": cmd_export_raw_img,
        "flash": cmd_flash,
        "flash-batch": cmd_flash_batch,
        "verify": cmd_verify,
    }
    try:
        return dispatch[args.cmd](args, bus)
    except Exception as exc:
        bus.error(args.cmd, str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
