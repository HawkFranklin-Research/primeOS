"""Stage Linux x86-64 releases from a previously built, trusted rootfs."""

import argparse
import shutil
import tempfile
from pathlib import Path


def stage(root, dest):
    if dest.exists():
        raise FileExistsError(dest)
    libs = root / "usr/local/lib/ollama"
    # Resolve release links inside the source only. exFAT has no symlinks.
    for link in libs.rglob("*"):
        if link.is_symlink() and (
            not link.resolve().is_relative_to(libs.resolve()) or not link.is_file()
        ):
            raise ValueError(f"Unsupported library link: {link}")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        app = Path(tmp) / "app"
        (app / "bin").mkdir(parents=True)
        shutil.copy(root / "usr/local/bin/ollama", app / "bin")
        shutil.copy(
            root / "opt/opencode/packages/cli/dist/cli-linux-x64/bin/opencode",
            app / "bin",
        )
        shutil.copytree(libs, app / "lib/ollama")
        app.rename(dest)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("rootfs", type=Path)
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    stage(args.rootfs, args.destination)
