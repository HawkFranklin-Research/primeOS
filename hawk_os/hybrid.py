"""Use a verified portable bundle as the shared Ollama store on a native disk."""

import json
import re
import shutil
from pathlib import Path

from .assets import ollama_files
from .portable import verify


def prepare(cfg, models):
    options = cfg.raw.get("hybrid", {})
    if not options.get("enabled", False):
        return None
    if cfg.partitions["share_fs"].lower() != "exfat" or not models:
        raise ValueError("Hybrid requires exFAT and a model list")
    bundle = (cfg.profile_path.parent / options["bundle"]).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", bundle.name):
        raise ValueError("Unsafe bundle name")
    if (bundle / "data").exists():
        raise ValueError("Use a clean portable release without personal data")
    verify(bundle)
    linux = json.loads((bundle / "launch.json").read_text())["linux"]
    if linux.get("provider") != "ollama":
        raise ValueError("Expected portable Linux Ollama provider")
    if options.get("pin_opencode"):
        if (
            not cfg.module_enabled("opencode")
            or not (bundle / "app/bin/opencode").is_file()
        ):
            raise ValueError("OpenCode required in both releases")
        boot = cfg.raw.get("boot", {})
        if boot.get("boot_mode") != "command" or not boot.get(
            "boot_command", ""
        ).startswith("ollama launch opencode "):
            raise ValueError("Pinning requires an Ollama OpenCode boot command")
    files = ollama_files(bundle / "models", models)
    for p in bundle.rglob("*"):
        if p.is_symlink():
            raise ValueError("Links are unsupported on shared media")
        if (
            p.is_file()
            and (bundle / "models/blobs") in p.parents
            and p not in files.values()
        ):
            raise ValueError("Unselected model blob")
    size = sum(p.stat().st_size for p in bundle.rglob("*") if p.is_file())
    if size + 256 * 1024**2 > int(cfg.partitions["share_size_mib"]) * 1024**2:
        raise ValueError("Shared partition too small for the portable application")
    return bundle


def configure(root, bundle, user):
    def account_id(name):
        for line in (root / "etc/passwd").read_text().splitlines():
            parts = line.split(":")
            if parts[0] == name:
                return int(parts[2]), int(parts[3])
        raise ValueError(f"Missing native account {name}")

    # The local terminal and inference service must be usable with no network.
    for service in (
        "systemd-networkd-wait-online.service",
        "NetworkManager-wait-online.service",
    ):
        link = root / "etc/systemd/system/network-online.target.wants" / service
        if link.is_symlink():
            link.unlink()
    uid, _ = account_id(user)
    _, gid = account_id("ollama")
    models = f"/mnt/hawk-drive/{bundle.name}/models"
    dropin = root / "etc/systemd/system/ollama.service.d"
    dropin.mkdir(parents=True, exist_ok=True)
    (dropin / "shared.conf").write_text(
        "[Unit]\n"
        "RequiresMountsFor=/mnt/hawk-drive\n"
        "ConditionPathIsMountPoint=/mnt/hawk-drive\n"
        f"ConditionPathIsDirectory={models}/manifests\n"
        "[Service]\n"
        f"Environment=OLLAMA_MODELS={models}\n"
        "Environment=OLLAMA_NOPRUNE=1\n"
    )
    return (
        f"nosuid,nodev,noexec,nofail,uid={uid},gid={gid},fmask=0117,dmask=0007,"
        "x-systemd.device-timeout=30"
    )


def install(bundle, share):
    dest = share / bundle.name
    shutil.copytree(bundle, dest, copy_function=shutil.copyfile)
    if (dest / "checksums.json").read_bytes() != (
        bundle / "checksums.json"
    ).read_bytes():
        raise ValueError("Copied manifest differs")
    verify(dest)


def pin_local_coder(root, share_bundle, model):
    """Configure an opt-in OpenCode release for native and portable terminals."""
    import shlex

    from .assets import digest

    helper = Path(__file__).resolve().parents[1] / "templates/local_coder.py"
    native = root / "usr/local/lib/primeos/local_coder.py"
    native.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(helper, native)
    boot = root / "usr/local/bin/hawk-opencode-boot"
    marker = "# primeOS local provider"
    lines = boot.read_text().splitlines()
    idx = next(
        i
        for i, line in enumerate(lines)
        if line.startswith("ollama launch opencode ") or line == marker
    )
    command = f"/usr/bin/python3 -I /{native.relative_to(root).as_posix()} {shlex.quote(model)}"
    if lines[idx] == marker:
        lines[idx + 1] = command
    else:
        lines[idx : idx + 1] = [marker, command]
    boot.write_text("\n".join(lines) + "\n")
    target = share_bundle / "app/local_coder.py"
    shutil.copyfile(helper, target)
    config = share_bundle / "launch.json"
    spec = json.loads(config.read_bytes())
    spec["linux"]["command"] = ["{python}", "-I", "{root}/app/local_coder.py", model]
    config.write_text(json.dumps(spec))
    checksums = share_bundle / "checksums.json"
    hashes = json.loads(checksums.read_bytes())
    for path in (target, config):
        hashes[path.relative_to(share_bundle).as_posix()] = digest(path)
    checksums.write_text(json.dumps(hashes))
    verify(share_bundle)
