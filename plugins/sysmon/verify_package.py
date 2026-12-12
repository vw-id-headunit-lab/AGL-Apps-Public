"""Verify the sysmon runtime package, Java 8 payloads and shell entrypoints."""

import argparse
import io
import json
from pathlib import Path
import tarfile
import zipfile

from build import FILES, ROOT, digest

EXPECTED = set(FILES)
PAYLOADS = {"hmi/agent.jar": ("Agent-Class", "SysMonAgent"),
            "hmi/launcher.jar": ("Main-Class", "Launcher")}


def verify(path):
    data = path.read_bytes()
    if path.with_name(path.name + ".sha256").read_text(encoding="ascii") != f"{digest(data)}  {path.name}\n":
        raise ValueError("Package checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = archive.getmembers()
        if len(members) != len(EXPECTED) or {m.name for m in members} != EXPECTED:
            raise ValueError("Unexpected package files; sources or descriptors must not ship")
        files = {}
        for member in members:
            expected_mode = 0o755 if member.name.endswith(".sh") else 0o644
            if not member.isfile() or member.mode != expected_mode:
                raise ValueError(f"Unexpected package file type or permissions: {member.name}")
            files[member.name] = archive.extractfile(member).read()
    for name in FILES:
        if files[name] != (ROOT / name).read_bytes():
            raise ValueError(f"Package file differs from source: {name}")
    for name, (attribute, entrypoint) in PAYLOADS.items():
        with zipfile.ZipFile(io.BytesIO(files[name])) as jar:
            classes = {n for n in jar.namelist() if n.endswith(".class")}
            if (f"bench/sysmon/{entrypoint}.class" not in classes
                    or any(not n.startswith("bench/sysmon/") for n in classes)
                    or set(jar.namelist()) != {"META-INF/MANIFEST.MF", *classes}):
                raise ValueError(f"Unexpected payload classes: {name}")
            if f"{attribute}: bench.sysmon.{entrypoint}\n" not in jar.read("META-INF/MANIFEST.MF").decode("ascii"):
                raise ValueError(f"Missing Java entrypoint declaration: {name}")
            for entry in classes:
                header = jar.read(entry)[:8]
                if header[:4] != b"\xca\xfe\xba\xbe" or int.from_bytes(header[6:8], "big") != 52:
                    raise ValueError(f"Expected Java 8 bytecode: {name}:{entry}")
    if b"bench.sysmon.Launcher" not in files["hmi/load.sh"]:
        raise ValueError("Load script does not use the packaged launcher")
    for script in ("hmi/collect.sh", "hmi/qnx_temp.sh", "hmi/sensors.sh"):
        if not files[script].startswith(b"#!/bin/sh"):
            raise ValueError(f"{script}: missing shell shebang")
    if not files["hmi/card-bg.png"].startswith(b"\x89PNG") or not files["hmi/detail-bg.png"].startswith(b"\x89PNG"):
        raise ValueError("Panel images are not PNG files")
    print(f"Package OK: {path.name} ({digest(data)})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    verify(parser.parse_args().archive)
