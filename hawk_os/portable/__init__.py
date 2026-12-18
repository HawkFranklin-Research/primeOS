"""Mode B produces a new directory without changing any partition table."""

import json
import shutil
import tempfile
from pathlib import Path

from ..assets import copy_assets, model_cache, ollama_files
from .launcher import inventory, verify


def payload(source, destination):
    if not source.is_dir():
        raise ValueError(f"Expected a staged application directory: {source}")
    for path in source.rglob("*"):
        if (
            path.is_symlink()
            or path.name.startswith(".")
            or path.suffix.lower() in {".pem", ".key"}
            or not (path.is_dir() or path.is_file())
        ):
            raise ValueError(
                f"Remove private, linked or special files from staging: {path}"
            )
        if path.is_file() and "__pycache__" not in path.parts:
            out = destination / path.relative_to(source)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, out)


def build(cfg, output):
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError("Choose a new bundle directory")
    options = cfg.raw["portable"]
    source = (cfg.profile_path.parent / options["source"]).resolve()
    if output.resolve().is_relative_to(source):
        raise ValueError("Output cannot be inside application source")
    targets = {}
    for system in ("linux", "windows"):
        if system not in options:
            continue
        spec = options[system]
        provider = spec.get("provider", "none")
        if provider not in {"ollama", "command", "none"}:
            raise ValueError("Unknown provider")
        for key in ["command", "service"] if provider != "none" else ["command"]:
            args = spec[key]
            if (
                not isinstance(args, list)
                or not args
                or not all(isinstance(x, str) for x in args)
            ):
                raise ValueError("Expected a nonempty argument array")
            for arg in args:
                arg.format(root="root", python="python", data="data", port="1234")
        if provider != "none" and not spec["health"].startswith("/"):
            raise ValueError("Expected a local HTTP health path")
        targets[system] = spec
    if not targets:
        raise ValueError("Select linux and/or windows")
    files = {}
    if any(t.get("provider") == "ollama" for t in targets.values()):
        files = ollama_files(
            model_cache(cfg), cfg.software.get("preload_ollama_models", [])
        )
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp) / "bundle"
        root.mkdir()
        payload(source, root / "app")
        copy_assets(files, root / "models")
        shutil.copyfile(Path(__file__).with_name("launcher.py"), root / "launch.py")
        (root / "launch.json").write_text(json.dumps(targets), encoding="utf-8")
        if "linux" in targets:
            sh = root / "Start.sh"
            sh.write_text(
                '#!/bin/sh\ncd "$(dirname "$0")" || exit 1\npy=python3\nif [ -x app/runtime/linux/bin/python3 ]; then py=./app/runtime/linux/bin/python3; fi\nexec "$py" -I -B launch.py "$@"\n'
            )
            sh.chmod(0o755)
        if "windows" in targets:
            (root / "Start.cmd").write_bytes(
                b'@echo off\r\ncd /d "%~dp0" || exit /b 1\r\nset "PY=python.exe"\r\nif exist "app\\runtime\\windows\\python.exe" set "PY=app\\runtime\\windows\\python.exe"\r\n"%PY%" -I -B launch.py %*\r\n'
                b"if errorlevel 1 (pause & exit /b 1)\r\n"
            )
        (root / "checksums.json").write_text(
            json.dumps(inventory(root)), encoding="utf-8"
        )
        count = verify(root)
        root.rename(output)
    return count
