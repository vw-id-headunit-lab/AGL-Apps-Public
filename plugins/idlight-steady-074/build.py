#!/usr/bin/env python3
"""Build the BetterMEB runtime package for 一抹绿 / idlight-steady-074 (deterministic tar.gz)."""

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile

PLUGIN = Path(__file__).resolve().parent
SOURCE = PLUGIN / "source"

# Packaged path -> (source path, mode)
FILES = {
    "manifest.json": (PLUGIN / "manifest.json", 0o644),
    "run.sh": (PLUGIN / "run.sh", 0o755),
    "cleanup.sh": (PLUGIN / "cleanup.sh", 0o755),
    "README.md": (PLUGIN / "README.md", 0o644),
    "LICENSE": (PLUGIN / "LICENSE", 0o644),
    "parkloop.py": (SOURCE / "parkloop.py", 0o644),
    "controller.py": (SOURCE / "controller.py", 0o644),
    "bounded.py": (SOURCE / "bounded.py", 0o644),
    "compat.py": (SOURCE / "compat.py", 0o644),
    "effect.json": (SOURCE / "effect.json", 0o644),
}


def build(output):
    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    name = "%s-%s.tar.gz" % (manifest["id"], manifest["version"])
    output.mkdir(parents=True, exist_ok=True)
    entries = []
    for arcname, (path, mode) in sorted(FILES.items()):
        data = path.read_bytes()
        if b"\r" in data:
            raise ValueError("%s: carriage returns are not allowed" % arcname)
        if arcname.endswith(".sh") and not data.startswith(b"#!/bin/sh\n"):
            raise ValueError("%s: shell entrypoints must start with #!/bin/sh" % arcname)
        entries.append((arcname, data, mode))

    archive = output / name
    with archive.open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                for arcname, data, mode in entries:
                    info = tarfile.TarInfo(arcname)
                    info.size = len(data)
                    info.mode = mode
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = 0
                    tar.addfile(info, io.BytesIO(data))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(name + ".sha256").write_text("%s  %s\n" % (digest, name), encoding="ascii")
    print("%s  %s" % (digest, archive))
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        build(args.output.resolve())
    except (ValueError, OSError) as error:
        parser.exit(1, "idlight-steady-074 build failed: %s\n" % error)


if __name__ == "__main__":
    main()
