#!/usr/bin/env python3
"""Package, manifest and rule checks for 一抹绿 / idlight-steady-074."""

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent
ROOT = PLUGIN.parents[1]
SCRIPTS = ("run.sh", "cleanup.sh")
FILES = (
    "manifest.json", "run.sh", "cleanup.sh", "README.md", "LICENSE",
    "parkloop.py", "controller.py", "bounded.py", "compat.py", "effect.json",
)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class IdlightPackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = load("idlight_build", PLUGIN / "build.py")
        cls.temp = tempfile.TemporaryDirectory()
        cls.output = Path(cls.temp.name) / "out"
        cls.archive = cls.build.build(cls.output)
        cls.data = cls.archive.read_bytes()
        with tarfile.open(cls.archive, mode="r:gz") as tar:
            cls.members = {member.name: member for member in tar}

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def manifest(self):
        return json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))

    def descriptor(self):
        return json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))

    def row(self):
        catalog = ROOT / "catalog.tsv"
        if not catalog.is_file():
            self.skipTest("run inside the AGL-Apps-Public checkout")
        for line in catalog.read_text(encoding="utf-8").splitlines()[1:]:
            fields = line.split("\t")
            if fields[0] == "idlight-steady-074":
                return fields
        self.fail("idlight-steady-074 is missing from catalog.tsv")

    def test_build_is_deterministic(self):
        again = Path(self.temp.name) / "again"
        self.assertEqual(self.data, self.build.build(again).read_bytes())
        sidecar = self.archive.with_name(self.archive.name + ".sha256").read_text(encoding="ascii")
        self.assertEqual(sidecar.split(), [hashlib.sha256(self.data).hexdigest(), self.archive.name])

    def test_archive_layout_and_modes(self):
        self.assertEqual(set(self.members), set(FILES))
        for name, member in self.members.items():
            self.assertTrue(member.isfile(), name)
            self.assertFalse(Path(name).is_absolute())
            self.assertNotIn("..", Path(name).parts)
            self.assertEqual(member.mode, 0o755 if name.endswith(".sh") else 0o644, name)
            self.assertEqual((member.uid, member.gid, member.mtime), (0, 0, 0), name)
        self.assertLessEqual(len(self.data), 32 << 20)

    def test_sources_use_lf_and_posix_shell_headers(self):
        for name in FILES:
            source = PLUGIN / name
            if name in ("parkloop.py", "controller.py", "bounded.py", "compat.py", "effect.json"):
                source = PLUGIN / "source" / name
            self.assertNotIn(b"\r", source.read_bytes(), name)
        for name in SCRIPTS:
            self.assertTrue((PLUGIN / name).read_bytes().startswith(b"#!/bin/sh\n"), name)

    def test_python_sources_compile(self):
        for name in ("parkloop.py", "controller.py", "bounded.py", "compat.py", "build.py", "verify_package.py"):
            path = PLUGIN / name if name in ("build.py", "verify_package.py") else PLUGIN / "source" / name
            compile(path.read_bytes(), str(path), "exec")

    def test_manifest_is_store_compliant(self):
        manifest = self.manifest()
        self.assertEqual(manifest["id"], "idlight-steady-074")
        self.assertEqual(manifest["version"], "0.7.15")
        self.assertEqual(manifest["supported_system_versions"], ["2995"])
        self.assertEqual(manifest["type"], "daemon")
        self.assertFalse(manifest["autostart"])
        self.assertEqual(manifest["entrypoint"], "run.sh")
        self.assertEqual(manifest["cleanup_entrypoint"], "cleanup.sh")
        self.assertEqual(manifest["restart"]["policy"], "never")
        self.assertEqual(manifest["name"], "一抹绿")
        self.assertIn("嘟嘟和兴兴", manifest["author"]["name"])

    def test_manifest_matches_descriptor_and_catalog(self):
        manifest = self.manifest()
        descriptor = self.descriptor()
        row = self.row()
        self.assertEqual(len(row), 7)
        self.assertEqual(row[0], manifest["id"])
        self.assertEqual(row[1], manifest["name"])
        self.assertEqual(descriptor["id"], manifest["id"])
        self.assertEqual(descriptor["manifestVersion"], 2)
        self.assertEqual(descriptor["apiVersion"], 2)
        self.assertEqual(descriptor["type"], "bettermeb")
        self.assertEqual(descriptor["version"], row[3])
        self.assertGreaterEqual(manifest["version"], descriptor["version"])
        with tarfile.open(self.archive, mode="r:gz") as archive:
            packaged = json.load(archive.extractfile("manifest.json"))
        self.assertEqual(packaged, manifest)

    def test_repository_rules_accept_the_package(self):
        tools = ROOT / "tools" / "plugin-release.py"
        if not tools.is_file():
            self.skipTest("run inside the AGL-Apps-Public checkout")
        release = load("plugin_release", tools)
        package = release.Package(
            self.row(), PLUGIN / "plugin.json", self.descriptor(), self.manifest())
        self.assertEqual(release.Package.validate_archive(package, self.data), hashlib.sha256(self.data).hexdigest())

    def test_verifier_accepts_the_installable_package(self):
        verifier = load("idlight_verify", PLUGIN / "verify_package.py")
        verifier.verify(self.archive)

    def test_verifier_rejects_bad_checksum_and_changed_archive(self):
        verifier = load("idlight_verify", PLUGIN / "verify_package.py")
        output = Path(self.temp.name) / "verification"
        output.mkdir(exist_ok=True)
        archive = output / self.archive.name
        archive.write_bytes(self.data)
        sidecar = archive.with_name(archive.name + ".sha256")
        sidecar.write_text("incorrect checksum\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verifier.verify(archive)
        sidecar.write_text("%s  %s\n" % (hashlib.sha256(self.data).hexdigest(), archive.name), encoding="ascii")
        # Extra entry must be rejected even when the sidecar digests the tampered archive.
        with tarfile.open(archive, mode="w:gz") as tar:
            for name, member in self.members.items():
                data = self.build.FILES[name][0].read_bytes()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = member.mode
                tar.addfile(info, io.BytesIO(data))
            extra = b"x"
            info = tarfile.TarInfo("extra.txt")
            info.size = len(extra)
            tar.addfile(info, io.BytesIO(extra))
        sidecar.write_text("%s  %s\n" % (hashlib.sha256(archive.read_bytes()).hexdigest(), archive.name), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "unexpected package files"):
            verifier.verify(archive)


if __name__ == "__main__":
    unittest.main()
