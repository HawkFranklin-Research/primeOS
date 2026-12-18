"""Resolve profile-selected assets before writing either type of media."""

import hashlib
import json
import re
import shutil
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ollama_files(cache, models):
    """Return only complete manifests and their verified content-addressed blobs."""
    selected = {}
    for model in models:
        if not re.fullmatch(r"[\w-][\w.-]*(?:/[\w-][\w.-]*)?(?::[\w-][\w.-]*)?", model):
            raise ValueError(f"Unsupported registry model name: {model}")
        name, _, tag = model.partition(":")
        if "/" not in name:
            name = "library/" + name
        rel = Path("manifests/registry.ollama.ai") / name / (tag or "latest")
        manifest = cache / rel
        if not manifest.is_file() or not manifest.resolve().is_relative_to(
            cache.resolve()
        ):
            raise ValueError(f"Missing complete manifest for {model}")
        doc = json.loads(manifest.read_bytes())
        if not doc["layers"]:
            raise ValueError("Empty model manifest")
        selected[rel] = manifest
        for entry in [doc["config"], *doc["layers"]]:
            key = entry["digest"]
            if not re.fullmatch("sha256:[a-f0-9]{64}", key):
                raise ValueError("Invalid model digest")
            path = Path("blobs") / key.replace(":", "-")
            blob = cache / path
            if (
                not blob.resolve().is_relative_to(cache.resolve())
                or blob.stat().st_size != entry["size"]
            ):
                raise ValueError(f"Invalid blob size or path: {path}")
            if path not in selected and digest(blob) != key[7:]:
                raise ValueError(f"Corrupt model blob: {path}")
            selected[path] = blob
    return selected


def copy_assets(files, dest):
    for relative, src in files.items():
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)


def model_cache(cfg):
    name = cfg.software.get("model_cache", "ollama-models")
    if not re.fullmatch(r"[\w-]+", name):
        raise ValueError("Expected one cache directory name")
    return cfg.cache_dir / name
