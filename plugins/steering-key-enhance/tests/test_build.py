#!/usr/bin/env python3
"""Package and rule checks for steering-key-enhance."""

import importlib.util
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
ROOT = PLUGIN.parents[1]
SCRIPTS = ("run.sh", "cleanup.sh", "manager/manager.sh",
           "daemon/ptt-phone-daemon.sh", "daemon/ok-media-daemon.sh")
FILES = ("manifest.json", "run.sh", "cleanup.sh", "manager/manager.sh",
         "daemon/ptt-phone-daemon.sh", "daemon/ok-media-daemon.sh", "README.md")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class SteeringKeyPackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = load("ske_build", PLUGIN / "build.py")
        cls.temp = tempfile.TemporaryDirectory()
        cls.output = Path(cls.temp.name) / "out"
        cls.archive = cls.build.build(cls.output)
        cls.data = cls.archive.read_bytes()
        with tarfile.open(cls.archive, mode="r:gz") as tar:
            cls.members = {member.name: member for member in tar}

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def row(self):
        catalog = ROOT / "catalog.tsv"
        if not catalog.is_file():
            self.skipTest("run inside the AGL-Apps-Public checkout")
        for line in catalog.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.split("\t")
            if fields[0] == "steering-key-enhance":
                return fields
        self.fail("steering-key-enhance is missing from catalog.tsv")

    def test_build_is_deterministic(self):
        again = Path(self.temp.name) / "again"
        self.assertEqual(self.data, self.build.build(again).read_bytes())
        sidecar = self.archive.with_name(self.archive.name + ".sha256").read_text(encoding="ascii")
        self.assertEqual(sidecar.split(), ["%s" % hashlib.sha256(self.data).hexdigest(), self.archive.name])

    def test_archive_layout_and_modes(self):
        self.assertEqual(set(self.members), set(FILES))
        for name, member in self.members.items():
            self.assertTrue(member.isfile(), name)
            self.assertFalse(Path(name).is_absolute())
            self.assertNotIn("..", Path(name).parts)
            self.assertEqual(member.mode, 0o755 if name.endswith(".sh") else 0o644, name)
        self.assertLessEqual(len(self.data), 32 << 20)

    def test_sources_use_lf_and_posix_shell_headers(self):
        for name in FILES:
            self.assertNotIn(b"\r", (PLUGIN / name).read_bytes(), name)
        for name in SCRIPTS:
            self.assertTrue((PLUGIN / name).read_bytes().startswith(b"#!/bin/sh\n"), name)

    def test_manifest_matches_descriptor_and_catalog(self):
        manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
        descriptor = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        row = self.row()
        self.assertEqual(len(row), 7)
        self.assertEqual(manifest["id"], descriptor["id"])
        self.assertEqual(descriptor["version"], row[3])
        release = load("plugin_release", ROOT / "tools/plugin-release.py")
        self.assertGreaterEqual(release.version_parts(manifest["version"]), release.version_parts(descriptor["version"]))
        if manifest["version"] == descriptor["version"]:
            self.assertEqual(set(manifest["supported_system_versions"]), set(descriptor["supportedSystemVersions"]))
        self.assertFalse(manifest["autostart"])
        self.assertEqual(manifest["entrypoint"], "run.sh")
        self.assertEqual(manifest["cleanup_entrypoint"], "cleanup.sh")
        with tarfile.open(self.archive, mode="r:gz") as archive:
            packaged = json.load(archive.extractfile("manifest.json"))
        self.assertEqual(packaged, manifest)

    def test_repository_rules_accept_the_package(self):
        tools = ROOT / "tools" / "plugin-release.py"
        if not tools.is_file():
            self.skipTest("run inside the AGL-Apps-Public checkout")
        release = load("plugin_release", tools)
        row = self.row()
        descriptor = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        package = release.Package(row, PLUGIN / "plugin.json", descriptor,
                                  json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8")))
        release.Package.validate_archive(package, self.data)

    def test_verifier_accepts_the_installable_package(self):
        verifier = load("ske_verify", PLUGIN / "verify_package.py")
        verifier.verify(self.archive)

    def test_verifier_rejects_bad_checksum_and_runtime_changes(self):
        verifier = load("ske_verify", PLUGIN / "verify_package.py")
        output = Path(self.temp.name) / "verification"
        output.mkdir(exist_ok=True)
        archive = output / self.archive.name
        archive.write_bytes(self.data)
        sidecar = archive.with_name(archive.name + ".sha256")
        sidecar.write_text("incorrect checksum\n")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verifier.verify(archive)
        for change, message in (("missing", "Unexpected package files"),
                                ("duplicate", "Unexpected package files"),
                                ("mode", "Incorrect permissions"),
                                ("content", "differs from source")):
            with self.subTest(change=change):
                with tarfile.open(archive, mode="w:gz") as tar:
                    for name in FILES:
                        if change == "missing" and name == "run.sh":
                            continue
                        raw = (PLUGIN / name).read_bytes()
                        if change == "content" and name == "run.sh":
                            raw += b"# changed\n"
                        member = tarfile.TarInfo(name)
                        member.size = len(raw)
                        member.mode = 0o755 if name.endswith(".sh") else 0o644
                        if change == "mode" and name == "run.sh":
                            member.mode = 0o644
                        tar.addfile(member, io.BytesIO(raw))
                        if change == "duplicate" and name == "run.sh":
                            tar.addfile(member, io.BytesIO(raw))
                sidecar.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
                with self.assertRaisesRegex(ValueError, message):
                    verifier.verify(archive)

    def test_next_manifest_version_keeps_the_published_catalog_valid(self):
        release = load("plugin_release", ROOT / "tools/plugin-release.py")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "plugins/steering-key-enhance"
            directory.mkdir(parents=True)
            descriptor = json.loads((PLUGIN / "plugin.json").read_text())
            manifest = json.loads((PLUGIN / "manifest.json").read_text())
            next_version = list(map(int, manifest["version"].split(".")))
            next_version[-1] += 1
            manifest["version"] = ".".join(map(str, next_version))
            (directory / "plugin.json").write_text(json.dumps(descriptor))
            (directory / "manifest.json").write_text(json.dumps(manifest))
            (root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n" + "\t".join(self.row()) + "\n")
            with patch.object(release, "ROOT", root):
                _, packages = release.catalog()
            package, = packages
            self.assertTrue(package.pending)
            self.assertEqual(package.filename, f"steering-key-enhance-{manifest['version']}.tar.gz")

    def test_ok_daemon_resolves_event_ids_at_action_time(self):
        # keyEvent UUIDs are re-allocated per service boot, so the daemon must
        # look the current play / playPause id up in the keyEvents catalog.
        source = (PLUGIN / "daemon/ok-media-daemon.sh").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
        self.assertIn("keyEvents/", source)
        self.assertIn('event_uuid playPause', source)
        self.assertIn('event_uuid play', source)
        self.assertIn("keyId", source)

    def test_switches_and_shell_syntax(self):
        if not shutil.which("sh"):
            self.skipTest("sh is not available")
        for name in SCRIPTS:
            subprocess.run(["sh", "-n", str(PLUGIN / name)], check=True)
        config = Path(self.temp.name) / "config.json"
        manager = PLUGIN / "manager" / "manager.sh"

        def switches(text):
            config.write_text(text, encoding="utf-8")
            return subprocess.check_output(["sh", str(manager), "config-test", str(config)], text=True).strip()

        self.assertEqual(switches('{"pttCall": true, "pttVoice": true, "okMedia": true}'),
                         "pttCall=true pttVoice=true okMedia=true")
        self.assertEqual(switches('{"pttCall": false, "pttVoice": false, "okMedia": false}'),
                         "pttCall=false pttVoice=false okMedia=false")
        self.assertEqual(switches('{"okMedia" : false }'), "pttCall=true pttVoice=true okMedia=false")
        self.assertEqual(switches(""), "pttCall=true pttVoice=true okMedia=true")


if __name__ == "__main__":
    unittest.main(verbosity=2)
