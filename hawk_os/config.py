"""Profile-aware configuration loader for hawk-os-builder (Python 3.11+ stdlib tomllib)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
PROFILES_DIR = ROOT_DIR / "profiles"
DEFAULT_PROFILE_PATH = PROFILES_DIR / "default.toml"


@dataclass
class HawkConfig:
    root_dir: Path
    profile_path: Path
    profile_name: str
    cache_dir: Path
    work_dir: Path
    dist_dir: Path
    logs_dir: Path
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def profile(self) -> dict[str, Any]:
        return self.raw.get("profile", {"name": self.profile_name})

    @property
    def os(self) -> dict[str, Any]:
        return self.raw["os"]

    @property
    def partitions(self) -> dict[str, Any]:
        return self.raw["partitions"]

    @property
    def modules(self) -> dict[str, bool]:
        return self.raw.get("modules", {})

    @property
    def software(self) -> dict[str, Any]:
        return self.raw["software"]

    @property
    def branding(self) -> dict[str, Any]:
        return self.raw.get("branding", {})

    @property
    def safety(self) -> dict[str, Any]:
        return self.raw["safety"]

    @property
    def golden_archive(self) -> Path:
        ver = self.os["version"]
        return self.dist_dir / f"hawk-os-{self.profile_name}-{ver}-golden.tar.zst"

    @property
    def golden_manifest(self) -> Path:
        ver = self.os["version"]
        return self.dist_dir / f"hawk-os-{self.profile_name}-{ver}-golden.manifest.json"

    @property
    def raw_disk_image(self) -> Path:
        ver = self.os["version"]
        return self.dist_dir / f"hawk-os-{self.profile_name}-{ver}-usb.img"

    @property
    def ledger_csv(self) -> Path:
        return self.logs_dir / "production_ledger.csv"

    def module_enabled(self, name: str, default: bool = True) -> bool:
        return bool(self.modules.get(name, default))

    def ensure_dirs(self) -> None:
        for d in (self.cache_dir, self.work_dir, self.dist_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)


def list_profiles() -> list[dict[str, str]]:
    """Return metadata for all profiles under profiles/*.toml (GUI-ready)."""
    items: list[dict[str, str]] = []
    if not PROFILES_DIR.is_dir():
        return items
    for p in sorted(PROFILES_DIR.glob("*.toml")):
        with p.open("rb") as f:
            raw = tomllib.load(f)
        prof = raw.get("profile", {})
        items.append(
            {
                "name": prof.get("name", p.stem),
                "display_name": prof.get("display_name", p.stem),
                "description": prof.get("description", ""),
                "path": str(p),
            }
        )
    return items


def resolve_profile_path(profile_spec: str | Path | None = None) -> Path:
    if profile_spec is None:
        return DEFAULT_PROFILE_PATH
    p = Path(profile_spec)
    if p.exists():
        return p.resolve()
    candidate = PROFILES_DIR / f"{profile_spec}.toml"
    if candidate.exists():
        return candidate.resolve()
    raise FileNotFoundError(
        f"Profile '{profile_spec}' not found (checked {p} and {candidate}). "
        f"Available: {[item['name'] for item in list_profiles()]}"
    )


def load_config(profile_spec: str | Path | None = None) -> HawkConfig:
    path = resolve_profile_path(profile_spec)
    with path.open("rb") as f:
        raw = tomllib.load(f)
    prof_name = raw.get("profile", {}).get("name", path.stem)
    cfg = HawkConfig(
        root_dir=ROOT_DIR,
        profile_path=path,
        profile_name=prof_name,
        cache_dir=ROOT_DIR / "cache",
        work_dir=ROOT_DIR / "work" / prof_name,
        dist_dir=ROOT_DIR / "dist",
        logs_dir=ROOT_DIR / "logs",
        raw=raw,
    )
    cfg.ensure_dirs()
    return cfg
