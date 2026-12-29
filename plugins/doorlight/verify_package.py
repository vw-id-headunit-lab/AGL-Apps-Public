#!/usr/bin/env python3
"""Verify the doorlight runtime package, permissions, checksum and manifest limits."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parent
EXPECTED = {
    "manifest.json": 0o644,
    "config.json": 0o644,
    "README.md": 0o644,
    "LICENSE": 0o644,
    "run.sh": 0o755,
    "cleanup.sh": 0o755,
    "payload/doorlight.sh": 0o755,
}
SCRIPTS = ("run.sh", "cleanup.sh", "payload/doorlight.sh")
SETTING_KEYS = ("left-enabled", "right-enabled", "both-enabled")


def check_manifest(manifest, config):
    if manifest.get("id") != "doorlight":
        raise ValueError("Unexpected plugin id")
    if manifest.get("autostart") is not False:
        raise ValueError("Default autostart must be false")
    settings = manifest.get("settings", [])
    if not 0 < len(settings) <= 8:
        raise ValueError("settings must contain 1..8 items")
    keys = [item.get("key") for item in settings]
    if keys != list(SETTING_KEYS):
        raise ValueError(f"Unexpected setting keys: {keys!r}")
    for item in settings:
        if item.get("type") != "boolean":
            raise ValueError(f"Setting {item.get('key')!r} must be boolean")
        if not isinstance(item.get("default"), bool) or not isinstance(item.get("label"), str):
            raise ValueError(f"Setting {item.get('key')!r} has an invalid default/label")
        if config.get(item["key"]) is not item["default"]:
            raise ValueError(f"config.json differs from default for {item['key']!r}")


def verify(path):
    path = Path(path)
    data = path.read_bytes()
    if not 0 < len(data) <= 32 << 20:
        raise ValueError("Package exceeds the download limit")
    digest = hashlib.sha256(data).hexdigest()
    sidecar = path.with_name(path.name + ".sha256")
    if sidecar.read_text(encoding="ascii") != f"{digest}  {path.name}\n":
        raise ValueError("Package checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate package entries")
        if {member.name for member in members} != set(EXPECTED):
            raise ValueError("Unexpected package files")
        if not all(member.isfile() for member in members):
            raise ValueError("Package contains non-regular entries")
        if sum(member.size for member in members) > 64 << 20:
            raise ValueError("Package exceeds the extraction limit")
        for member in members:
            if member.mode != EXPECTED[member.name]:
                raise ValueError(f"Incorrect permissions: {member.name}")
            content = archive.extractfile(member).read()
            if b"\r" in content:
                raise ValueError(f"Carriage returns found: {member.name}")
            if member.name in SCRIPTS and not content.startswith(b"#!/bin/sh\n"):
                raise ValueError(f"Invalid shell entrypoint: {member.name}")
            source = (ROOT / member.name).read_bytes().replace(b"\r\n", b"\n")
            if content != source:
                raise ValueError(f"Package file differs from source: {member.name}")
        manifest = json.loads(archive.extractfile("manifest.json").read().decode("utf-8"))
        config = json.loads(archive.extractfile("config.json").read().decode("utf-8"))
    source_manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    if manifest != source_manifest:
        raise ValueError("Package manifest differs from source manifest.json")
    check_manifest(manifest, config)
    print(f"Package OK: {path.name} ({digest})")
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        verify(args.archive)
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        parser.exit(1, f"doorlight verification failed: {error}\n")
