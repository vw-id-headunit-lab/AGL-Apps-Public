import io
import shutil
import sys
import tarfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN))
import build
import verify_package


def scratch(name):
    path = PLUGIN / "build" / "tests" / name
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = scratch("package")
        build.build(cls.root / "first")
        cls.archive = cls.root / "first" / "sysmon-1.0.6.tar.gz"

    def test_package_is_reproducible_and_verified(self):
        verify_package.verify(self.archive)
        build.build(self.root / "second")
        self.assertEqual(self.archive.read_bytes(),
                         (self.root / "second" / "sysmon-1.0.6.tar.gz").read_bytes())

    def test_packaged_payload_tampering_is_rejected(self):
        with tarfile.open(self.archive) as archive:
            members = [(m, archive.extractfile(m).read()) for m in archive.getmembers()]
        changed = self.root / "tampered.tar.gz"
        with tarfile.open(changed, "w:gz") as archive:
            for member, data in members:
                if member.name == "hmi/launcher.jar":
                    data = b"invalid jar"
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        changed.with_name(changed.name + ".sha256").write_text(
            f"{build.digest(changed.read_bytes())}  {changed.name}\n")
        with self.assertRaisesRegex(ValueError, "differs from source|Unexpected payload|Payload|checksum"):
            verify_package.verify(changed)

    def test_expected_runtime_files_are_present(self):
        with tarfile.open(self.archive) as archive:
            names = {m.name for m in archive.getmembers()}
        for name in ("hmi/agent.jar", "hmi/launcher.jar", "hmi/collect.sh",
                     "hmi/qnx_temp.sh", "hmi/sensors.sh", "hmi/tap.conf"):
            self.assertIn(name, names)
        self.assertNotIn("plugin.json", names)
        self.assertNotIn("source/bench/sysmon/SysMonAgent.java", names)


if __name__ == "__main__":
    unittest.main()
