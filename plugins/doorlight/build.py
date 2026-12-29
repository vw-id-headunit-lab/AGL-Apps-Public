#!/usr/bin/env python3
"""Build the deterministic BetterMEB runtime package for doorlight."""

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile

ROOT = Path(__file__).resolve().parent
FILES = (
    "manifest.json",
    "config.json",
    "README.md",
    "LICENSE",
    "run.sh",
    "cleanup.sh",
    "payload/doorlight.sh",
)
EXECUTABLE = {"run.sh", "cleanup.sh", "payload/doorlight.sh"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def build(output):
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    runtime = output / "runtime"
    if runtime.exists():
        shutil.rmtree(runtime)
    for name in FILES:
        data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        if b"\r" in data:
            raise ValueError(f"{name}: carriage returns are not allowed")
        if name in EXECUTABLE and not data.startswith(b"#!/bin/sh\n"):
            raise ValueError(f"{name}: shell entrypoints must use #!/bin/sh")
        target = runtime / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o755 if name in EXECUTABLE else 0o644)

    archive = output / f"{manifest['id']}-{manifest['version']}.tar.gz"
    with archive.open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                for name in FILES:
                    data = (runtime / name).read_bytes()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    info.mode = 0o755 if name in EXECUTABLE else 0o644
                    info.uid = 0
                    info.gid = 0
                    info.uname = "root"
                    info.gname = "root"
                    info.mtime = 0
                    tar.addfile(info, io.BytesIO(data))
    digest = sha256(archive.read_bytes())
    archive.with_name(archive.name + ".sha256").write_bytes(
        f"{digest}  {archive.name}\n".encode("ascii"),
    )
    print(f"Built {archive}")
    print(digest)
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        build(args.output.resolve())
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"doorlight build failed: {error}\n")


if __name__ == "__main__":
    main()
