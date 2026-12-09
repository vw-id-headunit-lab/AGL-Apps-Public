"""wheel-keys 结构与构建回归（只用标准库）。

从仓库根目录执行：
    python3 -B -m unittest discover -s plugins/wheel-keys/tests -v
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import verify_package  # noqa: E402

RUNTIME_FILES = (
    "manifest.json",
    "config.json",
    "engine.args",
    "run.sh",
    "cleanup.sh",
    "manager/manager.sh",
    "README.md",
    "LICENSE-okkey",
)


def engine_actions() -> set[str]:
    """从 actions.go 的 switch 分支抽出引擎真正认得动作。"""
    text = (ROOT / "source/okkey/actions.go").read_text(encoding="utf-8")
    names: set[str] = set()
    for block in re.findall(r'case (.*?):\n', text):
        for literal in re.findall(r'"([a-z.]+)"', block):
            names.add(literal)
    return names


class ManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))

    def test_identity(self) -> None:
        self.assertEqual(self.manifest["schema_version"], 1)
        self.assertEqual(self.manifest["id"], "wheel-keys")
        self.assertEqual(self.manifest["type"], "daemon")
        self.assertEqual(self.manifest["supported_system_versions"], ["2995"])
        self.assertRegex(self.manifest["version"], r"^\d+\.\d+\.\d+$")

    def test_autostart_off_before_vehicle_verification(self) -> None:
        self.assertIs(self.manifest["autostart"], False)

    def test_entrypoints(self) -> None:
        for key in ("entrypoint", "cleanup_entrypoint"):
            name = self.manifest[key]
            data = (ROOT / name).read_bytes()
            self.assertTrue(data.startswith(b"#!/bin/sh\n"), name)
            self.assertIn("manager/manager.sh", data.decode(), name)

    def test_runtime_files_and_line_endings(self) -> None:
        for name in RUNTIME_FILES:
            path = ROOT / name
            self.assertTrue(path.is_file(), name)
            self.assertNotIn(b"\r", path.read_bytes(), name)

    def test_run_and_cleanup_use_different_subcommands(self) -> None:
        self.assertIn(" serve", (ROOT / "run.sh").read_text(encoding="utf-8"))
        self.assertIn(" cleanup", (ROOT / "cleanup.sh").read_text(encoding="utf-8"))


class KeymapTest(unittest.TestCase):
    def setUp(self) -> None:
        self.keymap = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.actions = engine_actions()

    def test_default_actions_are_implemented(self) -> None:
        allowed = self.actions | {"none"}
        for key, binding in self.keymap["keys"].items():
            for slot in ("hold", "double", "short"):
                action = binding.get(slot, "none")
                self.assertIn(action, allowed, f"{key}.{slot} = {action}")
            self.assertGreaterEqual(binding.get("holdms", 0), 0)

    def test_sequences_and_scenes(self) -> None:
        allowed = self.actions | {"none"}
        for code, action in self.keymap["sequences"].items():
            self.assertEqual(len(code), 2)
            self.assertIn(action, allowed, code)
        for name, scene in self.keymap["scenes"].items():
            self.assertTrue(scene["actions"], name)
            for action in scene["actions"]:
                self.assertTrue(action in allowed or action.startswith("scene."), action)

    def test_engine_args_is_one_line_flags(self) -> None:
        args = (ROOT / "engine.args").read_text(encoding="utf-8").split()
        self.assertEqual(args[0], "-keys")
        pairs = args[1].split(",")
        for pair in pairs:
            self.assertRegex(pair, r"^[a-z]+=[A-Za-z0-9_]+$")


class ManagerTest(unittest.TestCase):
    def test_posix_syntax(self) -> None:
        shell = shutil.which("sh")
        if not shell:
            self.skipTest("没有 sh")
        for name in ("run.sh", "cleanup.sh", "manager/manager.sh"):
            subprocess.run([shell, "-n", str(ROOT / name)], check=True)

    def test_manager_contract(self) -> None:
        text = (ROOT / "manager/manager.sh").read_text(encoding="utf-8")
        self.assertIn("trap 'shutdown' TERM INT", text)
        self.assertIn("cleanup.status", text)
        self.assertIn("instance.lock", text)
        self.assertIn("ready", text)
        self.assertNotIn("audiomgnt", text)
        self.assertNotIn("amixer", text)


class PackageTest(unittest.TestCase):
    def test_build_and_verify(self) -> None:
        go = shutil.which("go")
        if not go:
            self.skipTest("没有 go，构建回归交给 CI")
        python = sys.executable
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "build"
            subprocess.run(
                [python, "-B", str(ROOT / "build.py"), "--output", str(output), "--go", go],
                check=True,
                cwd=ROOT,
            )
            package = next(output.glob("*.tar.gz"))
            report = verify_package.validate(package)
            self.assertEqual(report["version"], json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["version"])
            self.assertIn("bin/okkey", report["files"])


if __name__ == "__main__":
    unittest.main()
