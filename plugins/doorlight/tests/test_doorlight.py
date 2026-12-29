#!/usr/bin/env python3
"""Regression tests for the doorlight BetterMEB plugin."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = PLUGIN_ROOT / "payload" / "doorlight.sh"
RUN = PLUGIN_ROOT / "run.sh"
CLEANUP = PLUGIN_ROOT / "cleanup.sh"
SETTING_KEYS = ["left-enabled", "right-enabled", "both-enabled"]

P_LEFT = "b71063bf-ca21-5481-a41a-a7f02c175adb"
P_RIGHT = "def37efe-ef9a-5bf8-a54c-a2ccdb043e0b"
P_MID = "dc8c29b9-6536-54e0-93ad-fdfe888da798"
P_OTHER = "dc9df7a3-174e-5a0d-a513-25e5270cfdc9"  # 乌龟红 54：别的插件用，不能动


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def doors_json(open_names=()):
    opened = set(open_names)
    items = []
    for name in ("backLeft", "backRight", "bonnet", "frontLeft", "frontRight", "trunkLid"):
        items.append(
            '{"elementId":0,"id":"id-%s","isOpen":%s,"name":"%s",'
            '"uri":"/vehicledynamics/doorsStatus/%s"}'
            % (name, "true" if name in opened else "false", name, name)
        )
    return "[" + ",".join(items) + "]"


STUB_CURL = r"""#!/bin/sh
ST="$STUB_STATE"
printf '%s\n' "$*" >> "$ST/calls.log"
last=""
prev=""
data=""
for a in "$@"; do
  [ "$prev" = "-d" ] && data=$a
  last=$a
  prev=$a
done
case "$*" in
  *"-X POST"*)
    name=$(printf '%s' "$data" | sed -n 's/.*"name":"\([^"]*\)".*/\1/p')
    pu=$(printf '%s' "$data" | sed -n 's#.*"purpose":"/smartlight/purposes/\([^"]*\)".*#\1#p')
    n=$(cat "$ST/seq" 2>/dev/null || echo 0)
    n=$((n + 1))
    echo "$n" > "$ST/seq"
    id=$(printf 'aaaaaaaa-0000-0000-0000-%012d' "$n")
    printf '%s|%s|%s\n' "$id" "$name" "$pu" >> "$ST/active"
    printf 'HTTP/1.1 201 Created\r\nLocation: http://test/smartlight/queuedpurposes/%s\r\n\r\n' "$id"
    ;;
  *"-X DELETE"*)
    did=${last##*/}
    grep -v "^$did|" "$ST/active" > "$ST/active.tmp" 2>/dev/null || true
    mv -f "$ST/active.tmp" "$ST/active"
    printf '204'
    ;;
  *doorsStatus*)
    cat "$ST/doors" 2>/dev/null || true
    ;;
  *)
    first=1
    printf '['
    while IFS='|' read -r id name pu; do
      [ -z "$id" ] && continue
      [ "$first" = "0" ] && printf ','
      first=0
      printf '{"id":"%s","name":"%s","purpose":{"id":"%s"}}' "$id" "$name" "$pu"
    done < "$ST/active" 2>/dev/null
    printf ']'
    ;;
esac
"""

STUB_SLEEP = r"""#!/bin/sh
n=$(cat "$STUB_STATE/sleeps" 2>/dev/null || echo 0)
n=$((n + 1))
echo "$n" > "$STUB_STATE/sleeps"
if [ -f "$STUB_STATE/doors.$n" ]; then
  cp "$STUB_STATE/doors.$n" "$STUB_STATE/doors"
fi
if [ -n "${STUB_CONFIG:-}" ] && [ -f "$STUB_STATE/config.$n" ]; then
  cp "$STUB_STATE/config.$n" "$STUB_CONFIG"
fi
command -p sleep "${STUB_SLEEP_SEC:-0.02}"
"""


class Harness:
    def __init__(self, base):
        self.base = Path(base)
        self.data = self.base / "data"
        self.tmp = self.base / "tmp"
        self.bin = self.base / "bin"
        self.state = self.base / "state"
        for directory in (self.data, self.tmp, self.bin, self.state):
            directory.mkdir(parents=True)
        self.config = self.base / "config.json"
        self.set_config()
        self.set_doors(doors_json())
        (self.state / "active").write_text("", encoding="utf-8", newline="\n")
        (self.state / "seq").write_text("0", encoding="utf-8", newline="\n")
        (self.state / "sleeps").write_text("0", encoding="utf-8", newline="\n")
        for name, content in (("curl", STUB_CURL), ("sleep", STUB_SLEEP)):
            tool = self.bin / name
            tool.write_text(content, encoding="utf-8", newline="\n")
            tool.chmod(0o755)

    def set_config(self, **overrides):
        cfg = {key: True for key in SETTING_KEYS}
        cfg.update(overrides)
        self.config.write_text(json.dumps(cfg), encoding="utf-8", newline="\n")

    def plan_config(self, step, **overrides):
        cfg = {key: True for key in SETTING_KEYS}
        cfg.update(overrides)
        (self.state / ("config.%d" % step)).write_text(
            json.dumps(cfg), encoding="utf-8", newline="\n")

    def set_doors(self, text):
        (self.state / "doors").write_text(text, encoding="utf-8", newline="\n")

    def plan_doors(self, step, text):
        (self.state / ("doors.%d" % step)).write_text(text, encoding="utf-8", newline="\n")

    def seed(self, *items):
        (self.state / "active").write_text(
            "".join("%s|%s|%s\n" % item for item in items), encoding="utf-8", newline="\n")

    def env(self, ticks, extra=None, swap_config=False):
        env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "PLUGIN_DIR": str(PLUGIN_ROOT),
            "PLUGIN_DATA_DIR": str(self.data),
            "PLUGIN_TMP_DIR": str(self.tmp),
            "PLUGIN_CONFIG": str(self.config),
            "DL_MAXTICKS": str(ticks),
            "STUB_STATE": str(self.state),
            "STUB_SLEEP_SEC": "0.02",
        }
        if not swap_config:
            env["STUB_CONFIG"] = str(self.config)
        if extra:
            env.update(extra)
        return env

    def run_serve(self, ticks=2, extra=None, entry=None):
        command = ["sh", str(entry or PAYLOAD), "serve"]
        return subprocess.run(
            command, env=self.env(ticks, extra), capture_output=True, text=True, timeout=120)

    def run_cleanup(self, extra=None):
        command = ["sh", str(PAYLOAD), "cleanup"]
        return subprocess.run(
            command, env=self.env(0, extra), capture_output=True, text=True, timeout=120)

    def active(self):
        raw = (self.state / "active").read_text(encoding="utf-8")
        return [tuple(line.split("|")) for line in raw.splitlines() if line.strip()]

    def calls(self):
        path = self.state / "calls.log"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def posts(self):
        return [call for call in self.calls() if "-X POST" in call]

    def deletes(self):
        return [call for call in self.calls() if "-X DELETE" in call]

    def log(self):
        path = self.data / "doorlight.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def ready(self):
        return self.tmp / "ready"

    def cleanup_status(self):
        path = self.tmp / "cleanup.status"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class ManifestAndDescriptorTest(unittest.TestCase):
    def test_manifest_and_descriptor(self):
        manifest = json.loads((PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))
        descriptor = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        config = json.loads((PLUGIN_ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "doorlight")
        self.assertEqual(manifest["name"], "门开灯效联动")
        self.assertRegex(manifest["version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(manifest["type"], "daemon")
        self.assertFalse(manifest["autostart"])
        self.assertEqual(manifest["entrypoint"], "run.sh")
        self.assertEqual(manifest["cleanup_entrypoint"], "cleanup.sh")
        self.assertEqual(manifest["supported_system_versions"], ["2995", "3001"])
        self.assertEqual(manifest["author"]["name"], "qdlrc")
        self.assertEqual(manifest["settings_apply"], "live")
        self.assertEqual(manifest["sponsor"]["developer"], "qdlrc")
        self.assertEqual(
            manifest["sponsor"]["qr_code_url"],
            "https://raw.githubusercontent.com/qdlrc/agl-apps-assets/main/sponsor.png",
        )
        keys = [item["key"] for item in manifest["settings"]]
        self.assertEqual(keys, SETTING_KEYS)
        self.assertLessEqual(len(keys), 8)
        self.assertEqual(list(config), SETTING_KEYS)
        for item in manifest["settings"]:
            self.assertEqual(item["type"], "boolean")
            self.assertIs(item["default"], True)
            self.assertIs(config[item["key"]], True)
            self.assertTrue(item["label"] and item["description"])
        self.assertEqual(descriptor["id"], "doorlight")
        # 发布新版本期间运行清单可以先升版，商店描述仍指向上一个已发布版本
        self.assertEqual(descriptor["version"].split(".")[:2], manifest["version"].split(".")[:2])
        self.assertEqual(descriptor["type"], "bettermeb")
        self.assertEqual(descriptor["supportedSystemVersions"], manifest["supported_system_versions"])
        self.assertEqual(descriptor["author"]["name"], "qdlrc")
        self.assertEqual(descriptor["sponsor"]["qr_code_url"], manifest["sponsor"]["qr_code_url"])
        for key in ("sha256", "downloadUrl", "releaseAssetId"):
            self.assertIn(key, descriptor)


class PackageBuildTest(unittest.TestCase):
    def test_build_and_verify_package(self):
        build = load_module("doorlight_build", PLUGIN_ROOT / "build.py")
        verify = load_module("doorlight_verify", PLUGIN_ROOT / "verify_package.py")
        version = json.loads((PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))["version"]
        with tempfile.TemporaryDirectory() as temporary:
            archive = build.build(Path(temporary))
            self.assertEqual(archive.name, f"doorlight-{version}.tar.gz")
            digest = verify.verify(archive)
            self.assertEqual(
                archive.with_name(archive.name + ".sha256").read_text(encoding="ascii"),
                f"{digest}  {archive.name}\n",
            )
            with tarfile.open(archive, mode="r:gz") as tar:
                names = sorted(member.name for member in tar.getmembers())
                self.assertEqual(names, sorted(verify.EXPECTED))
                manifest = json.loads(tar.extractfile("manifest.json").read().decode("utf-8"))
                self.assertEqual(manifest["id"], "doorlight")
                self.assertEqual(manifest["version"], version)
                modes = {member.name: member.mode for member in tar.getmembers()}
                for name in ("run.sh", "cleanup.sh", "payload/doorlight.sh"):
                    self.assertEqual(modes[name], 0o755)
                for name in ("manifest.json", "config.json", "README.md", "LICENSE"):
                    self.assertEqual(modes[name], 0o644)
                for member in tar.getmembers():
                    self.assertFalse(member.name.startswith("/"))
                    self.assertNotIn("..", member.name.split("/"))
                    self.assertNotIn(b"\r", tar.extractfile(member).read())
            second = build.build(Path(temporary) / "again")
            self.assertEqual(
                hashlib.sha256(archive.read_bytes()).hexdigest(),
                hashlib.sha256(second.read_bytes()).hexdigest(),
            )


class ShellScriptsTest(unittest.TestCase):
    def test_shell_syntax_and_entry_points(self):
        for name in ("run.sh", "cleanup.sh", "payload/doorlight.sh"):
            path = PLUGIN_ROOT / name
            data = path.read_bytes()
            self.assertTrue(data.startswith(b"#!/bin/sh\n"), name)
            self.assertNotIn(b"\r", data, name)
            subprocess.run(["sh", "-n", str(path)], check=True, capture_output=True)


class DoorlightBehaviorTest(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self._counter = 0

    def harness(self):
        self._counter += 1
        directory = Path(self._temporary.name) / ("h%d" % self._counter)
        directory.mkdir()
        return Harness(directory)

    def test_all_closed_keeps_dark_and_writes_ready(self):
        harness = self.harness()
        result = harness.run_serve(ticks=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(harness.active(), [])
        self.assertEqual(harness.posts(), [])
        self.assertTrue(harness.ready().exists())
        self.assertIn("READY", harness.log())
        door_calls = [call for call in harness.calls() if "doorsStatus" in call]
        self.assertEqual(len(door_calls), 2)

    def test_left_front_and_back_open_light_left_red_60(self):
        for name in ("frontLeft", "backLeft"):
            harness = self.harness()
            harness.set_doors(doors_json([name]))
            result = harness.run_serve(ticks=1)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                [(n, p) for _, n, p in harness.active()], [("60", P_LEFT)], name)
            self.assertIn("POST left(60)", harness.log())

    def test_right_front_and_back_open_light_right_red_62(self):
        for name in ("frontRight", "backRight"):
            harness = self.harness()
            harness.set_doors(doors_json([name]))
            result = harness.run_serve(ticks=1)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                [(n, p) for _, n, p in harness.active()], [("62", P_RIGHT)], name)
            self.assertIn("POST right(62)", harness.log())

    def test_both_sides_open_light_middle_red_64(self):
        for opened in (["frontLeft", "frontRight"], ["backLeft", "backRight"],
                       ["frontLeft", "backRight"]):
            harness = self.harness()
            harness.set_doors(doors_json(opened))
            result = harness.run_serve(ticks=1)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                [(n, p) for _, n, p in harness.active()], [("64", P_MID)], opened)
            self.assertIn("POST mid(64)", harness.log())

    def test_bonnet_and_trunk_lid_are_ignored(self):
        harness = self.harness()
        harness.set_doors(doors_json(["bonnet", "trunkLid"]))
        result = harness.run_serve(ticks=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(harness.active(), [])
        self.assertEqual(harness.posts(), [])

    def test_state_sequence_switches_and_clears(self):
        harness = self.harness()
        harness.plan_doors(1, doors_json(["frontLeft"]))
        harness.plan_doors(2, doors_json(["backRight"]))
        harness.plan_doors(3, doors_json())
        result = harness.run_serve(ticks=4)
        self.assertEqual(result.returncode, 0, result.stderr)
        # tick2: 左开 -> POST 60；tick3: 右开 -> POST 62 后 DELETE 60；tick4: 全关 -> DELETE 62
        self.assertEqual(len(harness.posts()), 2)
        self.assertEqual(len(harness.deletes()), 2)
        self.assertEqual(harness.active(), [])
        self.assertIn("POST left(60)", harness.log())
        self.assertIn("POST right(62)", harness.log())
        calls = harness.calls()
        index_post_62 = next(
            i for i, call in enumerate(calls)
            if "-X POST" in call and '"name":"62"' in call
        )
        index_delete_60 = next(
            i for i, call in enumerate(calls)
            if "-X DELETE" in call and call.endswith("000000000001")
        )
        self.assertLess(index_post_62, index_delete_60)

    def test_switch_off_left_stays_dark(self):
        harness = self.harness()
        harness.set_config(**{"left-enabled": False})
        harness.set_doors(doors_json(["frontLeft"]))
        harness.run_serve(ticks=2)
        self.assertEqual(harness.active(), [])
        self.assertEqual(harness.posts(), [])

    def test_switch_off_right_stays_dark(self):
        harness = self.harness()
        harness.set_config(**{"right-enabled": False})
        harness.set_doors(doors_json(["backRight"]))
        harness.run_serve(ticks=2)
        self.assertEqual(harness.active(), [])
        self.assertEqual(harness.posts(), [])

    def test_switch_off_both_stays_dark_but_single_side_still_works(self):
        harness = self.harness()
        harness.set_config(**{"both-enabled": False})
        harness.set_doors(doors_json(["frontLeft", "frontRight"]))
        harness.run_serve(ticks=2)
        self.assertEqual(harness.active(), [])
        self.assertEqual(harness.posts(), [])
        single = self.harness()
        single.set_config(**{"both-enabled": False})
        single.set_doors(doors_json(["frontLeft"]))
        single.run_serve(ticks=1)
        self.assertEqual([(n, p) for _, n, p in single.active()], [("60", P_LEFT)])

    def test_config_change_applies_live_and_clears_light(self):
        harness = self.harness()
        harness.set_doors(doors_json(["frontLeft"]))
        harness.plan_config(1, **{"left-enabled": False})
        result = harness.run_serve(ticks=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        # tick1 亮左红；sleep 中改配置；tick2 读配置 -> want=none -> DELETE
        self.assertEqual(len(harness.posts()), 1)
        self.assertGreaterEqual(len(harness.deletes()), 1)
        self.assertEqual(harness.active(), [])
        self.assertIn("want=none", harness.log())

    def test_startup_purges_only_own_purposes(self):
        harness = self.harness()
        harness.seed(
            ("seed-60", "60", P_LEFT),
            ("seed-62", "62", P_RIGHT),
            ("seed-64", "64", P_MID),
            ("keep-54", "54", P_OTHER),
        )
        result = harness.run_serve(ticks=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(harness.active(), [("keep-54", "54", P_OTHER)])
        self.assertIn("PURGE cleared=3", harness.log())

    def test_cleanup_mode_is_idempotent_and_writes_status(self):
        harness = self.harness()
        harness.seed(
            ("seed-60", "60", P_LEFT),
            ("keep-54", "54", P_OTHER),
        )
        harness.ready().write_text("READY\n", encoding="utf-8")
        first = harness.run_cleanup()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(harness.active(), [("keep-54", "54", P_OTHER)])
        self.assertEqual(harness.cleanup_status(), "CLEAN\n")
        self.assertFalse(harness.ready().exists())
        harness.seed(("keep-54", "54", P_OTHER))
        second = harness.run_cleanup()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(harness.active(), [("keep-54", "54", P_OTHER)])
        self.assertEqual(harness.cleanup_status(), "CLEAN\n")

    def test_read_error_holds_state_and_does_not_write_ready(self):
        harness = self.harness()
        harness.set_doors("")
        result = harness.run_serve(ticks=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(harness.ready().exists())
        self.assertIn("read error, hold", harness.log())
        self.assertEqual(harness.active(), [])
        self.assertEqual(harness.posts(), [])

    def test_read_error_holds_current_light_then_recovers(self):
        harness = self.harness()
        harness.set_doors(doors_json(["frontLeft"]))
        harness.plan_doors(2, "")  # sleep2 后（tick3）读失败
        harness.plan_doors(3, doors_json(["frontLeft"]))
        result = harness.run_serve(ticks=4)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([(n, p) for _, n, p in harness.active()], [("60", P_LEFT)])
        self.assertEqual(len(harness.posts()), 1)
        self.assertEqual(harness.deletes(), [])
        self.assertIn("read error, hold", harness.log())
        self.assertIn("read recovered", harness.log())

    def test_run_sh_entrypoint_execs_payload(self):
        harness = self.harness()
        harness.set_doors(doors_json(["backRight"]))
        result = harness.run_serve(ticks=2, entry=RUN)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([(n, p) for _, n, p in harness.active()], [("62", P_RIGHT)])
        self.assertTrue(harness.ready().exists())


if __name__ == "__main__":
    unittest.main()
