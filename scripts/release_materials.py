"""Create license payload, rebuild sources and inventory from the locked environment."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
import re
import shutil
import sys
import tempfile
import tkinter
import urllib.request
import zipfile
from pathlib import Path

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "materials"
LOCK = (ROOT / "requirements.lock").read_text("utf-8")
DOCS = {"LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "README_EN.md", "settings.example.json"}


def fetch(url, digest):
    with urllib.request.urlopen(url, timeout=45) as response:
        data = response.read(16 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Unverified upstream material")
    return data


def prepare():
    if OUT.exists():
        if OUT.resolve() != ROOT / "build" / "materials":
            raise ValueError("Unexpected output directory")
        shutil.rmtree(OUT)
    licenses = OUT / "licenses"
    licenses.mkdir(parents=True)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(ROOT / name, licenses / name)
    inventory = []
    for raw in LOCK.replace("\\\n", "").splitlines():
        req = Requirement(raw.split("--hash")[0].strip())
        if req.marker and not req.marker.evaluate():
            continue
        dist = metadata.distribution(req.name)
        if dist.version not in req.specifier:
            raise ValueError("Dependency version mismatch: " + req.name)
        files = [p for p in dist.files if ".dist-info/" in str(p)
                 and p.name.lower().startswith(("license", "copying", "notice", "authors"))]
        if not files:
            raise ValueError("Missing license: " + req.name)
        for item in files:
            target = licenses / req.name / item.name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(dist.locate_file(item), target)
        inventory.append({"name": req.name, "version": dist.version,
                          "purl": f"pkg:pypi/{req.name}@{dist.version}"})
    prefix = Path(sys.base_prefix)
    shutil.copyfile(prefix / "LICENSE.txt", licenses / "Python.txt")
    shutil.copyfile(prefix / "tcl" / "tk8.6" / "license.terms", licenses / "Tk.txt")
    version = tkinter.Tcl().eval("info patchlevel")
    if not re.fullmatch(r"8\.6\.\d+", version):
        raise ValueError("Review Tcl/Tk license for this interpreter")
    tag = version.replace(".", "-")
    (licenses / "Tcl.txt").write_bytes(fetch(
        f"https://raw.githubusercontent.com/tcltk/tcl/core-{tag}/license.terms",
        "c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16"))
    inventory.extend([{"name": "CPython", "version": sys.version.split()[0]},
                      {"name": "Tcl/Tk", "version": version}])
    (OUT / "components.json").write_text(json.dumps(inventory, indent=2), "utf-8")
    ver = metadata.version("paramiko")
    with urllib.request.urlopen(f"https://pypi.org/pypi/paramiko/{ver}/json", timeout=30) as response:
        source = next(x for x in json.load(response)["urls"] if x["packagetype"] == "sdist")
    digest = source["digests"]["sha256"]
    if not source["url"].startswith("https://files.pythonhosted.org/") or "--hash=sha256:" + digest not in LOCK:
        raise ValueError("Source digest not locked")
    (OUT / "paramiko-source.tar.gz").write_bytes(fetch(source["url"], digest))
    paths = [ROOT / name for name in DOCS | {"requirements.lock", "requirements.txt", "pyproject.toml", ".gitignore", ".gitattributes"}]
    for folder, pattern in (("src/simorb", "*.py"), ("scripts", "*.py"), ("scripts", "*.ps1"),
                            ("tests", "*.py"), ("scripts/linux", "README.md"),
                            ("scripts/linux", "*.py"), ("scripts/linux", "fonts.conf"),
                            ("scripts/linux", "*.sh"), ("scripts/linux", "Dockerfile"),
                            ("scripts/linux", "el7.sha256"),
                            ("scripts/linux_m0", "*.py"), ("scripts/linux_m0", "*.md"),
                            ("docs/images", "*.png"), ("docs", "RELEASE.md"), (".github/workflows", "*.yml")):
        paths.extend((ROOT / folder).glob(pattern))
    with zipfile.ZipFile(OUT / "SimOrb-source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(paths):
            archive.write(path, path.relative_to(ROOT))


def pack(path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(path.parent / "SimOrb.exe", "SimOrb.exe")
        for name in sorted(DOCS):
            archive.write(ROOT / name, name)
        for file in sorted(OUT.rglob("*")):
            if file.is_file():
                archive.write(file, file.relative_to(OUT))


def verify(path):
    from PyInstaller.archive.readers import CArchiveReader
    expected = {p.relative_to(OUT).as_posix(): p for p in OUT.rglob("*") if p.is_file()}
    expected.update({name: ROOT / name for name in DOCS})
    with zipfile.ZipFile(path) as archive:
        names = [x.replace("\\", "/") for x in archive.namelist() if not x.endswith(("/", "\\"))]
        if sorted(names) != sorted([*expected, "SimOrb.exe"]) or archive.testzip():
            raise ValueError("Portable inventory mismatch")
        for entry in archive.infolist():
            name = entry.filename.replace("\\", "/")
            if name in expected and archive.read(entry) != expected[name].read_bytes():
                raise ValueError("Bundled material mismatch")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "SimOrb.exe"
            exe.write_bytes(archive.read("SimOrb.exe"))
            if exe.read_bytes() != (path.parent / exe.name).read_bytes():
                raise ValueError("Executable mismatch")
            reader = CArchiveReader(str(exe))
            toc = {key.replace("\\", "/"): key for key in reader.toc}
            parser = "simorb/spectre_parser.py"
            if parser not in toc or reader.extract(toc[parser]) != (ROOT / "src" / parser).read_bytes():
                raise ValueError("Embedded Spectre parser mismatch")
            for key in toc:
                if re.search(r"(?i)\.(ttf|otf|ttc|woff2?|pem|ppk|key|log)$|(?:^|/)(settings\.json|\.wake_port)$", key):
                    raise ValueError("Unexpected artifact entry")
            for name, file in expected.items():
                if name.startswith("licenses/") and reader.extract(toc[name]) != file.read_bytes():
                    raise ValueError("Embedded license mismatch")
    print("Portable inventory and embedded licenses verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--pack", type=Path)
    args = parser.parse_args()
    if args.verify:
        verify(args.verify)
    elif args.pack:
        pack(args.pack)
    else:
        prepare()
