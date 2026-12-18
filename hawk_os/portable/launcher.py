"""Standalone Python 3.11+ launcher copied onto portable media."""

import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def inventory(root):
    records = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] == "data" or str(rel) == "checksums.json":
            continue
        if path.is_symlink():
            raise ValueError(f"Unexpected link: {rel}")
        # Ollama generates per-blob inspection metadata on first use.
        if (rel.parts[:-1] == ("models", "metadata")
                and re.fullmatch(r"sha256-[a-f0-9]{64}\.json", path.name)
                and (root / "models/blobs" / path.stem).is_file()):
            continue
        if path.is_file():
            with path.open("rb") as stream:
                records[rel.as_posix()] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
    return records


def verify(root):
    actual = inventory(root)
    if actual != json.loads((root / "checksums.json").read_text(encoding="utf-8")):
        raise ValueError("Portable bundle changed or incomplete")
    return len(actual)


def launch():
    verify(ROOT)
    if sys.argv[1:] == ["--verify"]:
        print("Portable bundle verified")
        return 0
    config = json.loads((ROOT / "launch.json").read_text(encoding="utf-8"))
    target = platform.system().lower()
    if target not in config:
        raise RuntimeError(f"No application for {target}")
    spec = config[target]
    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    env = dict(os.environ, PRIME_DATA=str(data), PYTHONDONTWRITEBYTECODE="1")
    if spec.get("private_home", False):
        home = data / "home"
        home.mkdir(exist_ok=True)
        env.update(
            HOME=str(home),
            USERPROFILE=str(home),
            XDG_CONFIG_HOME=str(home / "config"),
            XDG_DATA_HOME=str(home / "share"),
            XDG_STATE_HOME=str(home / "state"),
            XDG_CACHE_HOME=str(home / "cache"),
        )
    env["PATH"] = str(ROOT / "app/bin") + os.pathsep + env.get("PATH", "")
    values = {"root": str(ROOT), "data": str(data), "python": sys.executable}
    provider = spec.get("provider", "none")
    server = None
    try:
        if provider != "none":
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            values["port"] = str(port)
            address = f"127.0.0.1:{port}"
            env["PRIME_ENDPOINT"] = "http://" + address
            if provider == "ollama":
                env.update(
                    OLLAMA_HOST=address,
                    OLLAMA_MODELS=str(ROOT / "models"),
                    OLLAMA_NOPRUNE="1",
                )
            server = subprocess.Popen(
                [s.format_map(values) for s in spec["service"]], cwd=data, env=env
            )
            deadline = time.monotonic() + spec.get("timeout", 45)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            while True:
                if server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Backend exited or failed readiness check")
                try:
                    with opener.open(env["PRIME_ENDPOINT"] + spec["health"], timeout=1):
                        break
                except OSError:
                    time.sleep(0.25)
        command = [s.format_map(values) for s in spec["command"]]
        return subprocess.call(command + sys.argv[1:], cwd=data, env=env)
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    sys.exit(launch())
