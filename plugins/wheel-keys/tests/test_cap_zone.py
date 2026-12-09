"""电容触摸区（MODE/PTT）行为回归：按“触点段”判定，一次按压只触发一次。

素材取自 2026-12-09 实车 raw 采集：手指按住 MODE 触摸区约 6 秒，
设备状态机在 touched ↔ pressedNormal ↔ longPressNormal1 之间循环了 4 轮，
中间还闪过约 180ms 的 noState。旧引擎逐帧判定，一次按压被切成 4 次长按。

从仓库根目录执行：
    python3 -B -m unittest discover -s plugins/wheel-keys/tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "source/okkey"
GO = shutil.which("go") or "/opt/go/bin/go"

# 实车序列（压缩）：(状态, 帧数)
CAPTURE = [
    ("nostate", 25),
    ("pressednormal", 6),   # 第一轮按下
    ("touched", 16),        # 手指没抬起，设备退回 touched
    ("pressednormal", 16),  # 第二轮
    ("longpressnormal1", 10),
    ("touched", 8),
    ("nostate", 3),         # 闪断 180ms，够不上真松手
    ("touched", 10),        # 第三轮
    ("pressednormal", 10),
    ("longpressnormal1", 10),
    ("touched", 10),
    ("nostate", 35),        # 真松手
]


def build_engine(target: Path) -> None:
    env = dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="amd64", PATH=f"{Path(GO).parent}:{os.environ.get('PATH', '')}")
    subprocess.run(
        [GO, "build", "-trimpath", "-o", str(target), "."],
        cwd=SOURCE, env=env, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


class FrameServer:
    """每收到一次轮询，就把脚本序列往前推一帧。"""

    def __init__(self, plan: list[tuple[str, int]]) -> None:
        frames: list[str] = []
        for state, count in plan:
            frames.extend([state] * count)
        self.frames = frames
        self.index = 0
        holder = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                state = holder.frames[min(holder.index, len(holder.frames) - 1)]
                if holder.index < len(holder.frames):
                    holder.index += 1
                body = json.dumps({"data": [{"name": "mflFasKeyState", "advancedState": state}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "FrameServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(GO and (Path(GO).exists() or shutil.which("go")), "需要 go 工具链才能跑行为回归")
class CapZoneTest(unittest.TestCase):
    def _run(self, plan: list[tuple[str, int]], cap_release: int) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            binary = work / "okkey"
            build_engine(binary)

            keymap = {
                "enabled": True,
                "feedback": False,
                "keys": {"fc1": {"hold": "media.playpause", "holdms": 300}},
                "sequences": {},
                "scenes": {},
            }
            (work / "keymap.json").write_text(json.dumps(keymap), encoding="utf-8")

            with FrameServer(plan) as server:
                log = work / "okkey.log"
                proc = subprocess.Popen(
                    [
                        str(binary),
                        "-keymap", str(work / "keymap.json"),
                        "-url", f"http://127.0.0.1:{server.port}/input/keyStates/",
                        "-log", str(log),
                        "-keys", "fc1=mflFasKeyState",
                        "-dry-run",
                        "-cap-release", str(cap_release),
                        "-tick-interval", "40ms",
                    ],
                    cwd=work,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                frames = len([f for _, count in plan for f in [0] * count])
                time.sleep(max(2.0, frames * 0.045 + 1.0))
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:  # pragma: no cover
                    proc.kill()
                text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        return [line for line in text.splitlines() if "fc1" in line and "长按" in line]

    def test_capacitive_hold_fires_once(self) -> None:
        """实车那一整段按压（含 4 轮循环 + 180ms 闪断）只能算一次。"""
        fired = self._run(CAPTURE, 600)
        self.assertEqual(len(fired), 1, "\n".join(fired))

    def test_legacy_mode_still_multi_fires(self) -> None:
        """关掉新判定（-cap-release 0）时保留旧行为，证明差异确实来自这次修改。"""
        fired = self._run(CAPTURE, 0)
        self.assertGreater(len(fired), 1, "\n".join(fired))


if __name__ == "__main__":
    unittest.main()
