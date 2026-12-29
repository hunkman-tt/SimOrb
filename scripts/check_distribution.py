"""Validate and stage one built archive without loading code from it."""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def version():
    project = (ROOT / "pyproject.toml").read_text("utf-8")
    value = re.search(r'^version = "(\d+\.\d+\.\d+(?:rc\d+)?)"$', project, re.M)[1]
    init = (ROOT / "src/simorb/__init__.py").read_text("utf-8")
    require(f'__version__ = "{value}"' in init, "Inconsistent application version")
    return value


def safe(name, seen):
    path = PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts and name.isprintable()
            and not any(c in name for c in "\\:") and name.casefold() not in seen, "Unsafe archive entry")
    require(path.name.lower() not in {"settings.json", ".wake_port", "known_hosts", "authorized_keys", ".env"}
            and path.suffix.lower() not in {".key", ".pem", ".pfx", ".ppk", ".log", ".ttf"}
            and "harmonyos" not in name.lower() and "_imagingmath" not in name.lower(), "Unexpected file")
    seen.add(name.casefold())


def unpack_zip(path):
    seen = set()
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            safe(entry.filename, seen)
            require(entry.external_attr >> 28 != 10, "Unexpected link")
        return {name: archive.read(name) for name in archive.namelist()}


def unpack_linux(path):
    seen, files = set(), {}
    with tarfile.open(path) as archive:
        for entry in archive:
            safe(entry.name, seen)
            require(entry.name.split("/")[0] == "SimOrb" and (entry.isfile() or entry.isdir())
                    and not (entry.mode & 0o7022) and not (entry.uid or entry.gid or entry.uname or entry.gname),
                    "Unexpected TAR metadata")
            if entry.isfile():
                files[entry.name.split("/", 1)[1]] = archive.extractfile(entry).read()
    require(files["SimOrb"].startswith(b"\x7fELF"), "Missing executable")
    inventory = json.loads(files["inventory.json"])
    require(tuple(map(int, inventory["highest_glibc"].split("."))) <= (2, 17), "Unsupported glibc baseline")
    elf = {n: sha256(v).hexdigest() for n, v in files.items() if v.startswith(b"\x7fELF")}
    require(elf == inventory["elf"], "ELF digest mismatch")
    for name in ("OFL.txt", "FTL.TXT", "COPYING.RUNTIME", "COPYING3", "README-turbo.txt", "zlib.txt"):
        require(files["licenses/" + name], "Missing Linux notices")
    return files


def stage(platform, source, output):
    v = version()
    if platform == "linux":
        target = f"SimOrb-{v}-linux-x86_64.tar.gz"
        require(source.name == target, "Linux package version mismatch")
        files = unpack_linux(source)
        sources = {n[7:]: data for n, data in files.items() if n.startswith("source/")}
    else:
        target = f"SimOrb-{v}-windows-x86_64.zip"
        files = unpack_zip(source)
        require(files["SimOrb.exe"].startswith(b"MZ") and json.loads(files["components.json"]),
                "Missing Windows executable or inventory")
        sources = unpack_zip(BytesIO(files["SimOrb-source.zip"]))
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        require(files[name] == (ROOT / name).read_bytes(), "Inconsistent distribution notice")
    for name in ("Python.txt", "Tk.txt", "Tcl.txt", "paramiko/LICENSE", "pillow/LICENSE"):
        require(files["licenses/" + name], "Missing license")
    digest = sha256(files["paramiko-source.tar.gz"]).hexdigest()
    require("--hash=sha256:" + digest in (ROOT / "requirements.lock").read_text("ascii"),
            "Unexpected Paramiko source")
    for path in (ROOT / "src/simorb").glob("*.py"):
        require(sources[path.relative_to(ROOT).as_posix()] == path.read_bytes(), "Mismatched source")
    for name, data in sources.items():
        require((ROOT / name).read_bytes() == data, "Stale source archive")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, output / target)
    line = sha256((output / target).read_bytes()).hexdigest() + "  " + target + "\n"
    (output / f"{platform}.sha256").write_bytes(line.encode("ascii"))
    print(line, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=("linux", "windows"))
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.platform, args.source, args.output)
