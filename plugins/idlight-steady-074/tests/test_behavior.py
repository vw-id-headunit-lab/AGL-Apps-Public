#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Behaviour regression for 一抹绿 / idlight-steady-074 (0.7.15).

Mocks the SmartLight service and the vehicledynamics userPresence and
vehicleStates (ignition) endpoints over local HTTP. Only service URLs and the
timing/clock shims are replaced; the shipped parkloop code is used unmodified.
Proves control flow, not real hardware or real light output.
"""
import json
import os
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SOURCE = os.path.join(PLUGIN, "source")

UUID38 = "ed908b2c-4d20-5b22-8609-0389ca7047f6"
PLUGIN_ID = "idlight-steady-074"
OWNER = "id38-steady-0.7.4"


if SOURCE not in sys.path:
    sys.path.insert(0, SOURCE)
import bounded      # noqa: E402
import compat       # noqa: E402
import controller   # noqa: E402
import parkloop     # noqa: E402


def _nbpipe_portable():
    r, w = os.pipe()
    os.set_blocking(r, False)
    return r, w


compat.nbpipe = _nbpipe_portable
# macOS has neither CLOCK_BOOTTIME nor /proc/uptime. The CI runner (Linux)
# exercises the real sources; here a monotonic stamp keeps the control-flow
# checks portable.
parkloop.continuity_clock = lambda source: time.monotonic()


class State(object):
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.queue = []
            self.presence = ["DriverPresent"]
            self.presence_fail = False
            self.ignition = "OFF"
            self.ignition_extra = []
            self.delay = 0.0
            self.seq = 0
            self.counts = {"GET": 0, "POST": 0, "DELETE": 0}
            self.post_names = []
            self.deleted = []
            self.presence_reads = 0


ST = State()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj=None, headers=None):
        body = b"" if obj is None else json.dumps(obj).encode("utf-8")
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        if ST.delay:
            time.sleep(ST.delay)
        with ST.lock:
            ST.counts["GET"] += 1
            path = self.path
            if path == "/smartlight/purposes/" + UUID38:
                return self._send(200, {"id": UUID38, "name": "38",
                                        "uri": "/smartlight/purposes/" + UUID38})
            if path == "/smartlight/queuedpurposes/":
                return self._send(200, {"data": [{"id": i} for i in list(ST.queue)]})
            if path == "/smartlight/players/":
                return self._send(200, {"data": [{
                    "id": "player-1", "name": "default",
                    "uri": "/smartlight/players/player-1", "isDefault": True}]})
            if path == "/vehicledynamics/vehicleStates/":
                rows = [{"name": "ignition", "switchValue": ST.ignition}]
                rows.extend(ST.ignition_extra)
                return self._send(200, {"data": rows})
            if path == "/vehicledynamics/userPresence/":
                ST.presence_reads += 1
                if ST.presence_fail:
                    return self._send(503, {"error": "presence unavailable"})
                rows = [{"id": "pres-%d" % i, "name": "user%d" % i, "userState": s}
                        for i, s in enumerate(ST.presence)]
                return self._send(200, {"data": rows})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if ST.delay:
            time.sleep(ST.delay)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        with ST.lock:
            ST.counts["POST"] += 1
            if self.path != "/smartlight/queuedpurposes/":
                return self._send(404, {"error": "not found"})
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception:
                return self._send(400, {"error": "bad json"})
            ST.post_names.append(obj.get("name"))
            if obj.get("name") != "38":
                return self._send(400, {"error": "invalid purpose name"})
            ST.seq += 1
            rid = "10000000-0000-4000-8000-%012d" % ST.seq
            ST.queue.append(rid)
            return self._send(201, {}, {"Location": "/smartlight/queuedpurposes/" + rid})

    def do_DELETE(self):
        with ST.lock:
            ST.counts["DELETE"] += 1
            prefix = "/smartlight/queuedpurposes/"
            if not self.path.startswith(prefix):
                return self._send(404, {"error": "not found"})
            rid = self.path[len(prefix):].strip("/")
            ST.deleted.append(rid)
            if rid in ST.queue:
                ST.queue.remove(rid)
                return self._send(204)
            return self._send(404, {"error": "gone"})


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PORT = _free_port()
SERVER = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
SERVER.daemon_threads = True
threading.Thread(target=SERVER.serve_forever, daemon=True).start()

controller.BASE = "http://127.0.0.1:%d/smartlight/" % PORT
parkloop.IGNITION_URL = "http://127.0.0.1:%d/vehicledynamics/vehicleStates/" % PORT
parkloop.PRESENCE_URL = "http://127.0.0.1:%d/vehicledynamics/userPresence/" % PORT


class Env(object):
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="idlight-store-")
        self.plugin_dir = os.path.join(self.root, "plugin")
        self.data_dir = os.path.join(self.root, "data")
        self.tmp_dir = os.path.join(self.root, "tmp")
        for d in (self.plugin_dir, self.data_dir, self.tmp_dir):
            os.mkdir(d)
        for name in ("parkloop.py", "controller.py", "bounded.py", "compat.py", "effect.json"):
            shutil.copy(os.path.join(SOURCE, name), os.path.join(self.plugin_dir, name))

    def status(self):
        path = os.path.join(self.tmp_dir, "cleanup.status")
        if not os.path.exists(path):
            return None
        with open(path) as fh:
            return fh.read().strip()

    def apply_env(self):
        os.environ["PLUGIN_DIR"] = self.plugin_dir
        os.environ["PLUGIN_ID"] = PLUGIN_ID
        os.environ["PLUGIN_DATA_DIR"] = self.data_dir
        os.environ["PLUGIN_TMP_DIR"] = self.tmp_dir

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


def run(env, args=("start",), stop_after=8.0, scenario=None):
    env.apply_env()
    done = threading.Event()
    threads = []

    def stopper():
        if not done.wait(stop_after):
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            except Exception:
                pass

    if args == ("start",):
        threads.append(threading.Thread(target=stopper, daemon=True))
    if scenario is not None:
        threads.append(threading.Thread(target=scenario, daemon=True))
    for t in threads:
        t.start()
    t0 = time.time()
    try:
        rc = parkloop.main(list(args))
    except KeyboardInterrupt:
        rc = -1
    elapsed = time.time() - t0
    done.set()
    for t in threads:
        t.join(timeout=5.0)
    return rc, elapsed


def wait_for(predicate, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with ST.lock:
            if predicate():
                return True
        time.sleep(0.2)
    return False


class BehaviorTest(unittest.TestCase):
    def setUp(self):
        ST.reset()
        self.env = Env()

    def tearDown(self):
        self.env.cleanup()

    def test_present_applies_38_and_stop_revokes_only_own(self):
        ST.presence = ["DriverPresent"]
        rc, elapsed = run(self.env, stop_after=9.0)
        self.assertEqual(ST.post_names, ["38"])
        self.assertGreaterEqual(ST.counts["POST"], 1)
        self.assertGreaterEqual(ST.counts["DELETE"], 1)
        self.assertEqual(ST.queue, [])
        self.assertEqual(rc, 0)
        self.assertTrue((self.env.status() or "").startswith("CLEAN"), self.env.status())
        self.assertLess(elapsed, 9.0 + 4.0)

    def test_ignition_on_keeps_light_even_when_driver_absent(self):
        ST.ignition = "ON"
        ST.presence = ["DriverAbsent"]
        rc, _ = run(self.env, stop_after=9.0)
        self.assertGreaterEqual(ST.counts["POST"], 1)
        self.assertEqual(ST.post_names, ["38"])
        self.assertEqual(rc, 0)

    def test_driver_exit_withdraws_then_entry_restores(self):
        ST.presence = ["DriverPresent"]
        mark = {}

        def scenario():
            if not wait_for(lambda: ST.counts["POST"] >= 1, timeout=20.0):
                mark["error"] = "no first post"
                return
            time.sleep(0.5)
            with ST.lock:
                ST.presence = ["DriverExit"]
            mark["exit"] = wait_for(lambda: ST.counts["DELETE"] >= 1, timeout=15.0)
            time.sleep(0.5)
            with ST.lock:
                ST.presence = ["DriverEntry"]
            mark["return"] = wait_for(lambda: ST.counts["POST"] >= 2, timeout=25.0)

        rc, _ = run(self.env, stop_after=45.0, scenario=scenario)
        self.assertTrue(mark.get("exit"), mark)
        self.assertTrue(mark.get("return"), mark)
        self.assertEqual(ST.post_names, ["38", "38"])
        self.assertEqual(rc, 0)

    def test_foreign_queue_yields_without_deleting_foreign(self):
        ST.presence = ["DriverPresent"]
        foreign = "20000000-0000-4000-8000-000000000001"
        mark = {}

        def scenario():
            if not wait_for(lambda: ST.counts["POST"] >= 1, timeout=20.0):
                mark["error"] = "no first post"
                return
            with ST.lock:
                ST.queue.append(foreign)
            mark["yielded"] = wait_for(lambda: ST.counts["DELETE"] >= 1, timeout=15.0)

        rc, _ = run(self.env, stop_after=20.0, scenario=scenario)
        self.assertTrue(mark.get("yielded"), mark)
        self.assertIn(foreign, ST.queue)
        self.assertNotIn(foreign, ST.deleted)

    def test_cleanup_without_receipt_is_clean_and_never_posts(self):
        rc, _ = run(self.env, args=("cleanup",))
        self.assertEqual(rc, 0)
        self.assertEqual(ST.counts["POST"], 0)
        self.assertTrue((self.env.status() or "").startswith("CLEAN"), self.env.status())


if __name__ == "__main__":
    unittest.main()
