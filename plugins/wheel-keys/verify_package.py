#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""wheel-keys 运行包校验：条目白名单、权限、aarch64 ELF、清单身份与逐文件摘要。"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tarfile

ALLOWED = {
    "manifest.json",
    "config.json",
    "engine.args",
    "run.sh",
    "cleanup.sh",
    "manager/manager.sh",
    "README.md",
    "LICENSE-okkey",
    "build.json",
    "bin/okkey",
}
EXECUTABLE = {"bin/okkey", "run.sh", "cleanup.sh", "manager/manager.sh"}
ELF_MACHINE_AARCH64 = 0xB7


def validate(path: Path) -> dict:
    entries: dict[str, bytes] = {}
    modes: dict[str, int] = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive.getmembers():
            name = member.name
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts:
                raise ValueError("非法路径: " + name)
            if not member.isfile():
                raise ValueError("只允许普通文件: " + name)
            if name not in ALLOWED:
                raise ValueError("未知条目: " + name)
            if name in entries:
                raise ValueError("重复条目: " + name)
            entries[name] = archive.extractfile(member).read()
            modes[name] = member.mode & 0o777

    missing = sorted(ALLOWED - set(entries))
    if missing:
        raise ValueError("缺少条目: " + ", ".join(missing))

    for name, mode in modes.items():
        want = 0o755 if name in EXECUTABLE else 0o644
        if mode != want:
            raise ValueError(f"{name}: 权限 {mode:o}，应为 {want:o}")

    engine = entries["bin/okkey"]
    if engine[:4] != b"\x7fELF" or engine[16:18] != b"\x02\x01":
        raise ValueError("bin/okkey 不是 ELF64 小端")
    if int.from_bytes(engine[18:20], "little") != ELF_MACHINE_AARCH64:
        raise ValueError("bin/okkey 不是 aarch64")

    manifest = json.loads(entries["manifest.json"].decode("utf-8"))
    build = json.loads(entries["build.json"].decode("utf-8"))
    if manifest["id"] != build["plugin"]:
        raise ValueError("清单 id 与 build.json 不一致")
    if manifest["version"] != build["version"]:
        raise ValueError("清单 version 与 build.json 不一致")
    if manifest.get("autostart") is not False:
        raise ValueError("新插件必须默认关闭自启（autostart 必须为 false）")

    for name, expected in build["files"].items():
        if name not in entries:
            raise ValueError("build.json 声明的文件不在包里: " + name)
        actual = hashlib.sha256(entries[name]).hexdigest()
        if actual != expected:
            raise ValueError("摘要不一致: " + name)

    return {
        "package": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "files": sorted(entries),
        "version": manifest["version"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    try:
        report = validate(args.package.resolve())
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, "wheel-keys verify failed: " + str(error) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
