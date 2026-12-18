"""Stage 1: Download & cache all upstream installers and git repos on the build host."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from .config import HawkConfig
from .events import EventBus


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    print(f"  $ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def _download(url: str, dest: Path, force: bool = False) -> Path:
    if dest.exists() and dest.stat().st_size > 0 and not force:
        print(f"  [cached] {dest.name} ({dest.stat().st_size / (1024**2):.1f} MiB)", flush=True)
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"  [download] {url} -> {dest.name}", flush=True)
    _run(["curl", "-fL", "--retry", "3", "--progress-bar", "-o", str(tmp), url])
    tmp.replace(dest)
    return dest


def _resolve_latest_node_tarball(major: str) -> tuple[str, str]:
    with urllib.request.urlopen("https://nodejs.org/dist/index.json", timeout=15) as resp:
        releases = json.loads(resp.read().decode("utf-8"))
    prefix = f"v{major}."
    for rel in releases:
        ver = rel.get("version", "")
        if ver.startswith(prefix) and "linux-x64" in rel.get("files", []):
            return ver, f"https://nodejs.org/dist/{ver}/node-{ver}-linux-x64.tar.xz"
    raise RuntimeError(f"Could not find Node.js v{major}.x linux-x64 release on nodejs.org")


def _clone_or_update_repo(repo_url: str, branch: str, dest: Path) -> str:
    if (dest / ".git").is_dir():
        _run(["git", "fetch", "--depth", "1", "origin", branch], cwd=dest)
        _run(["git", "checkout", "-B", branch, "FETCH_HEAD"], cwd=dest)
    else:
        if dest.exists():
            subprocess.run(["rm", "-rf", str(dest)], check=True)
        _run(["git", "clone", "--depth", "1", "--branch", branch, repo_url, str(dest)])
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()


def fetch_all(
    cfg: HawkConfig,
    force: bool = False,
    bus: EventBus | None = None,
) -> dict[str, str]:
    """Fetch and cache all enabled profile assets into cfg.cache_dir."""
    bus = bus or EventBus()
    cache = cfg.cache_dir
    sw = cfg.software
    meta: dict[str, str] = {"profile": cfg.profile_name}

    need_ssh = cfg.module_enabled("opencode") or cfg.module_enabled("rea_mcp")
    if need_ssh:
        bus.info("fetch", "Verifying GitHub SSH authentication...", percent=5)
        res = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-T", "git@github.com"],
            capture_output=True,
            text=True,
        )
        msg = (res.stdout + res.stderr).strip()
        bus.info("fetch", msg)
        if "successfully authenticated" not in msg.lower():
            raise RuntimeError(
                "GitHub SSH auth failed! Ensure your SSH key is loaded (`ssh -T git@github.com`)."
            )

    if cfg.module_enabled("opencode"):
        bus.info("fetch", f"Fetching OpenCode ({sw['opencode_branch']} branch)...", percent=18)
        meta["opencode_commit"] = _clone_or_update_repo(
            sw["opencode_repo"], sw["opencode_branch"], cache / "opencode-src"
        )

    if cfg.module_enabled("rea_mcp"):
        bus.info("fetch", f"Fetching REA MCP ({sw['rea_branch']} branch)...", percent=32)
        meta["rea_commit"] = _clone_or_update_repo(
            sw["rea_repo"], sw["rea_branch"], cache / "rea-src"
        )

    if cfg.module_enabled("miniconda"):
        bus.info("fetch", "Fetching latest Miniconda (Linux x86_64)...", percent=48)
        _download(sw["miniconda_url"], cache / "Miniconda3-latest-Linux-x86_64.sh", force=force)

    bus.info("fetch", f"Fetching latest Node.js v{sw.get('node_major', '24')}.x LTS...", percent=62)
    node_ver, node_url = _resolve_latest_node_tarball(str(sw.get("node_major", "24")))
    meta["node_version"] = node_ver
    _download(node_url, cache / "node-linux-x64.tar.xz", force=force)
    (cache / "node-version.txt").write_text(node_ver + "\n", encoding="utf-8")

    if cfg.module_enabled("opencode"):
        bus.info("fetch", "Fetching latest Bun (Linux x64)...", percent=74)
        _download(
            "https://github.com/oven-sh/bun/releases/latest/download/bun-linux-x64.zip",
            cache / "bun-linux-x64.zip",
            force=force,
        )

    if cfg.module_enabled("uv") or cfg.module_enabled("google_colab_cli"):
        bus.info("fetch", "Fetching latest uv (Linux x86_64)...", percent=84)
        _download(
            "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-unknown-linux-gnu.tar.gz",
            cache / "uv-x86_64-unknown-linux-gnu.tar.gz",
            force=force,
        )

    if cfg.module_enabled("ollama"):
        bus.info("fetch", "Fetching latest Ollama (Linux amd64)...", percent=88)
        _download(
            "https://ollama.com/download/ollama-linux-amd64.tar.zst",
            cache / "ollama-linux-amd64.tar.zst",
            force=force,
        )

        models = list(sw.get("preload_ollama_models") or [])
        if models:
            ollama_bin = shutil.which("ollama")
            if not ollama_bin:
                raise RuntimeError(
                    "preload_ollama_models is configured, but 'ollama' CLI is not installed on this host!"
                )
            from .assets import model_cache
            models_dir = model_cache(cfg)
            models_dir.mkdir(parents=True, exist_ok=True)
            bus.info(
                "fetch",
                f"Caching {len(models)} Ollama model(s) into {models_dir}: {', '.join(models)}",
                percent=92,
            )
            env = os.environ.copy()
            env["OLLAMA_MODELS"] = str(models_dir)
            env["OLLAMA_HOST"] = "127.0.0.1:11439"
            srv = subprocess.Popen(
                [ollama_bin, "serve"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                # Wait up to 15s for isolated Ollama server to accept connections
                ready = False
                for _ in range(30):
                    if srv.poll() is not None:
                        raise RuntimeError("Isolated server failed to start")
                    try:
                        with urllib.request.urlopen("http://127.0.0.1:11439/api/tags", timeout=1):
                            ready = True
                            break
                    except Exception:
                        time.sleep(0.5)
                if not ready:
                    raise RuntimeError("Isolated Ollama server on 127.0.0.1:11439 failed to start.")

                for m in models:
                    bus.info("fetch", f"Pulling Ollama model '{m}' into reusable cache...", percent=95)
                    subprocess.run([ollama_bin, "pull", m], env=env, check=True)
                meta["ollama_models"] = ",".join(models)
            finally:
                srv.terminate()
                try:
                    srv.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    srv.kill()

    meta_file = cache / "fetch_metadata.json"
    meta_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    bus.result("fetch", f"All assets cached in {cache}", meta)
    return meta
