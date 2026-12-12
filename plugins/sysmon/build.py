"""Build the sysmon BetterMEB package from checked-in runtime assets.

Same reproducible layout as the screen-off package: gzip mtime=0, USTAR,
fixed uid/gid/mtime, .sh files 0755, everything else 0644. The Java payloads
are built by the maintainer from source/bench/sysmon against the pinned SW3001
HMI/OSGi jars and committed here, so CI does not need the firmware JARs.
"""
import argparse
import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = (
    "manifest.json",
    "LICENSE",
    "run.sh",
    "cleanup.sh",
    "README.md",
    "hmi/load.sh",
    "hmi/collect.sh",
    "hmi/qnx_temp.sh",
    "hmi/sensors.sh",
    "hmi/tap.conf",
    "hmi/agent.jar",
    "hmi/launcher.jar",
    "hmi/sysmon.png",
    "hmi/card-bg.png",
    "hmi/detail-bg.png",
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(output: Path) -> None:
    if output.exists() or output.is_symlink():
        raise FileExistsError("Output must be a new directory")
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name in FILES:
                content = (ROOT / name).read_bytes()
                member = tarfile.TarInfo(name)
                member.size = len(content)
                member.mode = 0o755 if name.endswith(".sh") else 0o644
                member.mtime = 0
                member.uid = member.gid = 0
                member.uname = member.gname = "root"
                tar.addfile(member, io.BytesIO(content))
    payload = raw.getvalue()
    output.mkdir(parents=True)
    name = f"{manifest['id']}-{manifest['version']}.tar.gz"
    (output / name).write_bytes(payload)
    digest_value = digest(payload)
    (output / (name + ".sha256")).write_text(f"{digest_value}  {name}\n", encoding="utf-8")
    print(json.dumps({"package": str(output / name), "sha256": digest_value}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
