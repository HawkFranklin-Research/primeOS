import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hawk_os.assets import ollama_files
from hawk_os.config import load_config
from hawk_os.flasher import populate_partitioned_disk
from hawk_os.portable import build, verify


class Modes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load_config()
        self.cfg.dist_dir = self.root
        self.cfg.cache_dir = self.root
        self.out = self.root / "portable test"
        self.app = self.root / "app"
        self.app.mkdir()

    def test_relocate_and_verify(self):
        build(self.cfg, self.out)
        with self.assertRaises(FileExistsError):
            build(self.cfg, self.out)
        moved = self.out.rename(self.root / "new name")
        subprocess.run(["sh", moved / "Start.sh", "saved"], check=True)
        self.assertEqual((moved / "data/notes.txt").read_text(), "saved\n")
        verify(moved)
        (moved / "app/notes.py").write_text("bad")
        with self.assertRaises(ValueError):
            verify(moved)

    def test_reject_link(self):
        self.cfg.raw["portable"]["source"] = str(self.app)
        (self.app / "link").symlink_to(self.root)
        with self.assertRaises(ValueError):
            build(self.cfg, self.out)
        self.assertFalse(self.out.exists())

    def test_local_service(self):
        self.cfg.raw["portable"] = {
            "source": str(self.app),
            "linux": {
                "provider": "command",
                "health": "/",
                "timeout": 5,
                "service": [
                    "{python}",
                    "-m",
                    "http.server",
                    "{port}",
                    "--bind",
                    "127.0.0.1",
                ],
                "command": [
                    "{python}",
                    "-c",
                    "import os; print(os.environ['PRIME_ENDPOINT'])",
                ],
            },
        }
        build(self.cfg, self.out)
        result = subprocess.check_output(["sh", self.out / "Start.sh"], timeout=10)
        self.assertIn(b"http://127.0.0.1:", result)

    def test_allowlist_and_corruption(self):
        data = b"abcd"
        key = hashlib.sha256(data).hexdigest()
        item = {"digest": "sha256:" + key, "size": 4}
        manifest = self.root / "manifests/registry.ollama.ai/demo/test/latest"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"config": item, "layers": [item]}))
        blob = self.root / "blobs" / ("sha256-" + key)
        blob.parent.mkdir()
        blob.write_bytes(data)
        (blob.parent / "extra-partial").write_bytes(data)
        self.assertEqual(
            set(ollama_files(self.root, ["demo/test"]).values()), {manifest, blob}
        )
        blob.write_bytes(b"fake")
        with self.assertRaises(ValueError):
            ollama_files(self.root, ["demo/test"])

    @patch("hawk_os.flasher.unmount_device_partitions", side_effect=AssertionError)
    @patch("hawk_os.flasher._run", side_effect=AssertionError)
    def test_preflight_before_writes(self, run, unmount):
        self.cfg.golden_archive.write_bytes(b"test")
        self.cfg.software["preload_ollama_models"] = ["missing"]
        for sha, error in [
            ("wrong", "archive"),
            (hashlib.sha256(b"test").hexdigest(), "manifest"),
        ]:
            self.cfg.golden_manifest.write_text(
                json.dumps(
                    {
                        "profile": self.cfg.profile_name,
                        "default_user": self.cfg.os["default_user"],
                        "sha256": sha,
                    }
                )
            )
            with self.assertRaisesRegex(ValueError, error):
                populate_partitioned_disk(self.cfg, "invalid", "demo", "test")
        run.assert_not_called()
        unmount.assert_not_called()

    @patch("hawk_os.flasher.unmount_device_partitions", side_effect=AssertionError)
    @patch("hawk_os.flasher.validate_target_device")
    def test_swapped_disk_refused(self, validate, unmount):
        self.cfg.golden_archive.write_bytes(b"test")
        self.cfg.golden_manifest.write_text(
            json.dumps(
                {
                    "profile": self.cfg.profile_name,
                    "default_user": self.cfg.os["default_user"],
                    "sha256": hashlib.sha256(b"test").hexdigest(),
                }
            )
        )
        with self.assertRaisesRegex(RuntimeError, "identity"):
            populate_partitioned_disk(
                self.cfg, "invalid", "demo", "test", expected_device=object()
            )
        validate.assert_called_once()
        unmount.assert_not_called()

    def test_bundled_interpreter(self):
        self.cfg.raw["portable"]["source"] = str(self.app)
        binary = self.app / "runtime/linux/bin/python3"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\necho selected\n")
        binary.chmod(0o755)
        build(self.cfg, self.out)
        self.assertEqual(
            subprocess.check_output(["sh", self.out / "Start.sh"]), b"selected\n"
        )

    def test_ollama_runtime_metadata(self):
        from hawk_os.portable.launcher import inventory

        blobs = self.root / "models/blobs"
        meta = self.root / "models/metadata"
        blobs.mkdir(parents=True)
        meta.mkdir()
        key = "sha256-" + "a" * 64
        (blobs / key).write_bytes(b"model")
        expected = inventory(self.root)
        (meta / (key + ".json")).write_text("{}")
        self.assertEqual(inventory(self.root), expected)
        (meta / "unexpected.json").write_text("{}")
        self.assertNotEqual(inventory(self.root), expected)

    def test_hybrid(self):
        import shutil

        from hawk_os import hybrid

        self.cfg.raw["hybrid"] = {"enabled": True, "bundle": str(self.root / "release")}
        self.cfg.partitions["share_size_mib"] = 20480
        build(self.cfg, self.out)
        release = self.out.rename(self.root / "release")
        with self.assertRaisesRegex(ValueError, "provider"):
            hybrid.prepare(self.cfg, ["test"])
        config = release / "launch.json"
        config.write_text(json.dumps({"linux": {"provider": "ollama"}}))
        cache = release / "models"
        item = {"digest": "sha256:" + hashlib.sha256(b"demo").hexdigest(), "size": 4}
        manifest = cache / "manifests/registry.ollama.ai/library/test/latest"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"config": item, "layers": [item]}))
        (cache / "blobs").mkdir()
        (cache / "blobs" / item["digest"].replace(":", "-")).write_bytes(b"demo")
        from hawk_os.portable.launcher import inventory

        (release / "checksums.json").write_text(json.dumps(inventory(release)))
        self.assertEqual(hybrid.prepare(self.cfg, ["test"]), release)
        (self.root / "etc").mkdir()
        (self.root / "etc/passwd").write_text("dev:x:1000:1000:\nollama:x:900:901:\n")
        opts = hybrid.configure(self.root, release, "dev")
        self.assertIn("uid=1000,gid=901", opts)
        dropin = self.root / "etc/systemd/system/ollama.service.d/shared.conf"
        self.assertIn(
            "OLLAMA_MODELS=/mnt/hawk-drive/release/models", dropin.read_text()
        )
        hybrid.install(release, self.root / "share")
        self.assertEqual(inventory(release), inventory(self.root / "share/release"))
        shutil.rmtree(release / "models")
        with self.assertRaises(ValueError):
            hybrid.prepare(self.cfg, ["test"])

    def test_pin_coder(self):
        from hawk_os.hybrid import pin_local_coder

        build(self.cfg, self.out)
        boot = self.root / "usr/local/bin/hawk-opencode-boot"
        boot.parent.mkdir(parents=True)
        boot.write_text("#!/bin/bash\nollama launch opencode --model test || opencode\n")
        for _ in range(2):
            pin_local_coder(self.root, self.out, "test:latest")
        self.assertEqual(boot.read_text().count("local_coder.py"), 1)
        self.assertNotIn("|| opencode", boot.read_text())
        command = json.loads((self.out / "launch.json").read_text())["linux"]["command"]
        self.assertEqual(command[-1], "test:latest")
        verify(self.out)
