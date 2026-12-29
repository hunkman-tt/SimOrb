"""Create a portable Linux archive from prepared, offline Linux inputs."""
from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import tomllib
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FONT = "NotoSansCJKsc-Regular.otf"
HASHES = {
    FONT: "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b",
    "OFL.txt": "6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2",
    "Tcl.txt": "c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16",
    "Tk.txt": "2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198",
    "FTL.TXT": "5a5ee54c5001bbad1cdc1a57cc3dd4c42199b2da09d39c7ee41fab002d02967f",
    "COPYING3": "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
    "COPYING.RUNTIME": "9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74",
    "README": "5fb6fb9283afadef4462aa952267de89a65a72f3f38e1d45ac56b407c48fafeb",
    "README-turbo.txt": "27e84ba1fb77adf4ddacbe02f93724cb1bbed863e6c5c609e97448c07c25c84d",
    "zlib.txt": "a4dfc7f4225a68315763aafb536428852aff6dd3135ab4e0cdc9e3e6a65fd796",
    "paramiko-source.tar.gz": "239b5f9b2a53006cd54f83cf8495ee742083708ead947882c8dd2786de79f39b",
}
PACKAGES = ("PyInstaller", "pillow", "paramiko", "cryptography", "bcrypt",
            "pynacl", "cffi", "pycparser", "invoke")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_elf(folder, name):
    maximum = (0, 0)
    inventory = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            path.resolve(strict=True).relative_to(folder.resolve())
            if path.readlink().is_absolute():
                raise ValueError("Absolute link in portable directory")
            continue
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        if path.name.startswith(("libc.so", "ld-linux", "libc-2.")):
            raise ValueError("Unexpected bundled system C library")
        info = subprocess.check_output(
            ["readelf", "-W", "--version-info", str(path)], text=True,
            env=dict(os.environ, LC_ALL="C"),
        )
        versions = re.findall(r"\bGLIBC_(\d+(?:\.\d+)+)", info)
        for version in versions:
            maximum = max(maximum, tuple(map(int, version.split("."))))
        if maximum > (2, 17) or "GLIBC_PRIVATE" in info or "GLIBC_ABI_" in info:
            raise ValueError("Unsupported C library requirement: " + path.name)
        inventory[path.relative_to(folder).as_posix()] = sha(path)
    if name not in inventory or not any("libpython" in key for key in inventory):
        raise ValueError("Executable or CPython runtime missing")
    return {"highest_glibc": ".".join(map(str, maximum)), "elf": inventory}


def add_materials(folder, inputs, report, docs):
    licenses = folder / "licenses"
    licenses.mkdir()
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE")
    shutil.copyfile(Path(sys.base_prefix) / "lib/python3.13/LICENSE.txt", licenses / "Python.txt")
    shutil.copyfile(ROOT / "THIRD_PARTY_NOTICES.md", folder / "THIRD_PARTY_NOTICES.md")
    for name in ("Tcl.txt", "Tk.txt", "FTL.TXT", "OFL.txt", "zlib.txt", "README", "README-turbo.txt",
                 "COPYING3", "COPYING.RUNTIME"):
        shutil.copyfile(inputs / name, licenses / name)
    shutil.copyfile(inputs / "paramiko-source.tar.gz", folder / "paramiko-source.tar.gz")
    required = (ROOT / "requirements.lock").read_text("utf-8").lower()
    report["packages"] = {"CPython": platform.python_version()}
    for name in PACKAGES:
        dist = metadata.distribution(name)
        if not re.search(rf"^{re.escape(name.lower())}=={re.escape(dist.version)}(?=[;\s]|$)", required, re.M):
            raise ValueError("Unexpected package version: " + name)
        report["packages"][name] = dist.version
        notices = [item for item in dist.files or ()
                   if item.name.lower().startswith(("license", "copying", "notice"))]
        if not notices:
            raise ValueError("Missing license: " + name)
        (licenses / name).mkdir()
        for item in notices:
            shutil.copyfile(dist.locate_file(item), licenses / name / item.name)
    sources = {ROOT / "LICENSE", ROOT / "THIRD_PARTY_NOTICES.md", ROOT / "requirements.lock", ROOT / "pyproject.toml",
               *(ROOT / "src/simorb").glob("*.py"), *HERE.glob("*.py"), *docs.glob("*.py"),
               HERE / "fonts.conf", HERE / "README.md", HERE / "Dockerfile", HERE / "el7.sha256",
               *HERE.glob("*.sh"), HERE.parent / "linux_m0/README.md"}
    for item in sorted(sources):
        dst = folder / "source" / item.relative_to(ROOT)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, dst)
    shutil.copyfile(docs / "README.md", folder / "README.md")
    (folder / "inventory.json").write_text(json.dumps(report, indent=2) + "\n", "utf-8")


def clean_metadata(member):
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    member.mode &= 0o755
    return member


def build(inputs, output, ft_hash, *, m0=False):
    name = "SimOrb-M0" if m0 else "SimOrb"
    docs = HERE.parent / "linux_m0" if m0 else HERE
    entry = docs / "desktop.py" if m0 else ROOT / "src/simorb/__main__.py"
    if sys.platform != "linux" or platform.machine() != "x86_64" or os.geteuid() == 0:
        raise RuntimeError("Build under a non-root x86-64 Linux account")
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Use CPython 3.13")
    for filename, digest in {**HASHES, "libfreetype.so.6": ft_hash}.items():
        if sha(inputs / filename) != digest:
            raise ValueError("Unverified input: " + filename)
    output.mkdir(parents=True, exist_ok=True)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:rc\d+)?", version):
        raise ValueError("Unsupported version")
    stem = "SimOrb-M0" if m0 else f"SimOrb-{version}"
    archive = output / f"{stem}-linux-x86_64.tar.gz"
    if archive.exists() or (output / "SHA256SUMS.txt").exists():
        raise FileExistsError("Select a fresh output directory")
    with tempfile.TemporaryDirectory(prefix="simorb-build-", dir=output) as tmp:
        folder = Path(tmp) / name
        subprocess.run([
            sys.executable, "-IB", "-m", "PyInstaller", "--onedir", "--name", name,
            "--paths", str(ROOT / "src"), "--add-data", f"{inputs / FONT}:resources",
            "--add-binary", f"{inputs / 'libfreetype.so.6'}:.",
            "--hidden-import", "PIL._tkinter_finder", "--distpath", tmp,
            "--specpath", tmp, "--workpath", str(Path(tmp) / "work"),
            "--add-data", f"{ROOT / 'src/simorb/spectre_parser.py'}:simorb",
            "--add-data", f"{HERE / 'fonts.conf'}:resources",
            str(entry),
        ], cwd=tmp, env=dict(os.environ, LD_LIBRARY_PATH=str(inputs)), check=True)
        if sha(folder / "_internal/libfreetype.so.6") != ft_hash:
            raise ValueError("Wrong FreeType selected")
        if sha(folder / "_internal/resources" / FONT) != HASHES[FONT]:
            raise ValueError("Font was not collected")
        if sha(folder / "_internal/simorb/spectre_parser.py") != sha(ROOT / "src/simorb/spectre_parser.py"):
            raise ValueError("Wrong shared probe parser")
        report = inspect_elf(folder, name)
        add_materials(folder, inputs, report, docs)
        candidate = Path(tmp) / archive.name
        with tarfile.open(candidate, "w:gz") as bundle:
            bundle.add(folder, arcname=name, filter=clean_metadata)
        candidate.rename(archive)
    checksum = f"{sha(archive)}  {archive.name}\n"
    (output / "SHA256SUMS.txt").write_text(checksum, "ascii")
    print(f"ELF count {len(report['elf'])}, GLIBC {report['highest_glibc']}")
    print(checksum.strip())


def main(*, m0=False):
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--freetype-sha256", required=True)
    args = parser.parse_args()
    build(args.inputs.resolve(), args.output.resolve(), args.freetype_sha256, m0=m0)


if __name__ == "__main__":
    main()
