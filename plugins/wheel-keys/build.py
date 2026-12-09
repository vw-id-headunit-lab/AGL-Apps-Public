#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""wheel-keys 运行包构建：静态 ARM64 键位引擎 + 受管生命周期脚本，输出确定性 tar.gz。"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "source" / "okkey"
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
ELF_MACHINE_AARCH64 = 0xB7


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_text(name: str, data: bytes) -> None:
    if b"\r" in data:
        raise ValueError(name + ": 不允许 CRLF")
    if name.endswith(".sh") and not data.startswith(b"#!/bin/sh\n"):
        raise ValueError(name + ": 脚本必须以 #!/bin/sh 开头")


def build_engine(go: str, target: Path) -> bytes:
    env = dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="arm64")
    subprocess.run(
        [go, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w", "-o", str(target), "."],
        cwd=ENGINE,
        check=True,
        env=env,
    )
    data = target.read_bytes()
    if data[:4] != b"\x7fELF":
        raise ValueError("bin/okkey 不是 ELF")
    # EI_CLASS=2（ELF64）、EI_DATA=1（小端）在偏移 4/5；e_machine 在 18/19。
    if data[4:6] != b"\x02\x01":
        raise ValueError("bin/okkey 不是 ELF64 小端")
    if int.from_bytes(data[18:20], "little") != ELF_MACHINE_AARCH64:
        raise ValueError("bin/okkey 不是 aarch64")
    return data


def build(output: Path, go: str) -> Path:
    output = output.absolute()
    output.mkdir(parents=True, exist_ok=True)
    runtime = output / "runtime"
    if runtime.exists():
        shutil.rmtree(runtime)
    (runtime / "bin").mkdir(parents=True)

    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    manifest_version = manifest["version"]

    engine = build_engine(go, runtime / "bin" / "okkey")
    (runtime / "bin" / "okkey").chmod(0o755)

    files: dict[str, bytes] = {"bin/okkey": engine}
    for name in RUNTIME_FILES:
        data = (ROOT / name).read_bytes()
        if name.endswith((".json", ".sh", ".args", ".md")) or name == "LICENSE-okkey":
            check_text(name, data)
        (runtime / name).parent.mkdir(parents=True, exist_ok=True)
        (runtime / name).write_bytes(data)
        (runtime / name).chmod(0o755 if name.endswith(".sh") else 0o644)
        files[name] = data

    metadata = {
        "plugin": manifest["id"],
        "version": manifest_version,
        "target": "linux/arm64",
        "go": subprocess.check_output([go, "version"], text=True).strip(),
        "sources": {
            path.relative_to(ROOT).as_posix(): digest(path.read_bytes())
            for path in sorted((ROOT / "source").rglob("*"))
            if path.is_file()
        },
        "files": {name: digest(data) for name, data in sorted(files.items())},
        "vehicle_verified": False,
    }
    build_json = (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (runtime / "build.json").write_bytes(build_json)

    name = manifest["id"] + "-" + manifest_version + ".tar.gz"
    archive = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=archive, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            payload = dict(files)
            payload["build.json"] = build_json
            for entry_name in sorted(payload):
                data = payload[entry_name]
                info = tarfile.TarInfo(entry_name)
                info.size = len(data)
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o755 if entry_name.startswith("bin/") or entry_name.endswith(".sh") else 0o644
                tar.addfile(info, io.BytesIO(data))
    data = archive.getvalue()
    (output / name).write_bytes(data)
    (output / (name + ".sha256")).write_text(digest(data) + "  " + name + "\n", encoding="ascii")
    print(json.dumps({"package": str(output / name), "sha256": digest(data)}, indent=2))
    return output / name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="输出目录（不存在则新建）")
    parser.add_argument("--go", default="go")
    args = parser.parse_args()
    try:
        build(args.output, args.go)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, "wheel-keys build failed: " + str(error) + "\n")


if __name__ == "__main__":
    main()
