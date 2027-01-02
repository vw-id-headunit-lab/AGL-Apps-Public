#!/usr/bin/env python3
"""Verify the 一抹绿 runtime package: manifest, files, modes, determinism fields and checksum."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile

PLUGIN = Path(__file__).resolve().parent
SOURCE = PLUGIN / "source"

EXPECTED = {
    "manifest.json": PLUGIN / "manifest.json",
    "run.sh": PLUGIN / "run.sh",
    "cleanup.sh": PLUGIN / "cleanup.sh",
    "README.md": PLUGIN / "README.md",
    "LICENSE": PLUGIN / "LICENSE",
    "parkloop.py": SOURCE / "parkloop.py",
    "controller.py": SOURCE / "controller.py",
    "bounded.py": SOURCE / "bounded.py",
    "compat.py": SOURCE / "compat.py",
    "effect.json": SOURCE / "effect.json",
}


def verify(path):
    data = path.read_bytes()
    if not 0 < len(data) <= 32 << 20:
        raise ValueError("package exceeds BetterMEB's download limit")
    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    expected_name = "%s-%s.tar.gz" % (manifest["id"], manifest["version"])
    if path.name != expected_name:
        raise ValueError("package name %s does not match manifest (%s)" % (path.name, expected_name))
    digest = hashlib.sha256(data).hexdigest()
    sidecar = path.with_name(path.name + ".sha256")
    if not sidecar.is_file() or sidecar.read_text(encoding="ascii") != "%s  %s\n" % (digest, path.name):
        raise ValueError("package checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = archive.getmembers()
        if len(members) != len(EXPECTED) or {m.name for m in members} != set(EXPECTED):
            raise ValueError("unexpected package files")
        if sum(m.size for m in members) > 64 << 20:
            raise ValueError("package exceeds BetterMEB's extraction limit")
        for member in members:
            if not member.isfile() or member.name.startswith("/") or ".." in Path(member.name).parts:
                raise ValueError("invalid archive entry: %s" % member.name)
            expected_mode = 0o755 if member.name.endswith(".sh") else 0o644
            if member.mode != expected_mode:
                raise ValueError("incorrect permissions: %s" % member.name)
            if member.uid != 0 or member.gid != 0 or member.mtime != 0:
                raise ValueError("non-reproducible metadata: %s" % member.name)
            if archive.extractfile(member).read() != EXPECTED[member.name].read_bytes():
                raise ValueError("package file differs from source: %s" % member.name)
        packaged = json.loads(archive.extractfile("manifest.json").read())
    if packaged != manifest:
        raise ValueError("packaged manifest differs from source manifest")
    if packaged.get("autostart") is not False:
        raise ValueError("store packages must default to autostart=false")
    if packaged.get("entrypoint") != "run.sh" or packaged.get("cleanup_entrypoint") != "cleanup.sh":
        raise ValueError("unexpected entrypoints")
    print("Package OK: %s (%s)" % (path.name, digest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        verify(args.archive)
    except (OSError, ValueError, tarfile.TarError, KeyError) as error:
        parser.exit(1, "idlight-steady-074 verification failed: %s\n" % error)
