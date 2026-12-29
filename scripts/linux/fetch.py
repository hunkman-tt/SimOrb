"""Fetch and verify a clean Linux builder's public inputs. Never run on the target desktop."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys

from build import FONT, HASHES, HERE, ROOT

EL7 = "2d473b07cdd5f0912cd6f1a703352c82b512407db6b05b43f2553732b55df3bc"
RUNTIME = "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"
FREETYPE = "93cd47eb719c325107f2d3cf087d06299e944c3b48a40b55537302304dea1dd5"
PILLOW = "cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510"
NOTO = "https://raw.githubusercontent.com/notofonts/noto-cjk/f8d157532fbfaeda587e826d4cd5b21a49186f7c/Sans"
TCL = "https://raw.githubusercontent.com/tcltk"
PYTHON = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
          "cpython-3.13.18%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz")
RPM_MIRRORS = ("https://archive.kernel.org/centos-vault",
               "https://mirror.math.princeton.edu/pub/centos-vault",
               "https://linuxsoft.cern.ch/centos-vault")


def sources():
    yield "image/el7.tar.gz", EL7, [f"https://quay.io/v2/centos/centos/blobs/sha256:{EL7}"]
    for line in (HERE / "el7.sha256").read_text("ascii").splitlines():
        digest, name = line.split()
        if not re.fullmatch(r"[\w+.-]+\.rpm", name):
            raise ValueError("Unexpected RPM name")
        yield "image/rpms/" + name, digest, [
            f"{mirror}/7.9.2009/os/x86_64/Packages/{name}" for mirror in RPM_MIRRORS]
    yield "deps/runtime.tar.gz", RUNTIME, [PYTHON]
    yield "deps/ft.tar.xz", FREETYPE, [
        "https://downloads.sourceforge.net/project/freetype/freetype2/2.15.0/freetype-2.15.0.tar.xz",
        "https://download.savannah.gnu.org/releases/freetype/freetype-2.15.0.tar.xz"]
    yield "deps/pillow.tar.gz", PILLOW, [
        "https://files.pythonhosted.org/packages/source/p/pillow/pillow-13.0.0.tar.gz"]
    for name, url in {
        FONT: f"{NOTO}/OTF/SimplifiedChinese/{FONT}", "OFL.txt": f"{NOTO}/LICENSE",
        "Tcl.txt": f"{TCL}/tcl/core-9-0-5/license.terms", "Tk.txt": f"{TCL}/tk/core-9-0-5/license.terms",
        "paramiko-source.tar.gz": "https://files.pythonhosted.org/packages/source/p/paramiko/paramiko-5.1.0.tar.gz",
    }.items():
        yield "deps/notices/" + name, HASHES[name], [url]


def fetch(folder, item):
    name, expected, urls = item
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    for url in urls:
        status = subprocess.run([
            "curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
            "--proto-redir", "=https", "--retry", "2", "--retry-all-errors", "--connect-timeout", "15",
            "--max-time", "180", "--output", str(path), url,
        ])
        if not status.returncode and sha256(path.read_bytes()).hexdigest() == expected:
            return
    raise RuntimeError("No verified download for " + name)


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=False)
    lock = (ROOT / "requirements.lock").read_text("ascii")
    for digest in (PILLOW, HASHES["paramiko-source.tar.gz"]):
        if "--hash=sha256:" + digest not in lock:
            raise ValueError("Source archive not locked")
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda item: fetch(folder, item), sources()))
    deps = folder / "deps"
    # Download for the embedded interpreter, irrespective of the host Python.
    rows = lock.replace("\\\n", "").splitlines()
    selected = [row for row in rows if not row.startswith(("pillow==", "macholib==", "colorama==",
                                                           "pefile==", "pywin32-ctypes=="))]
    selected.append("pybind11==3.1.0 --hash=sha256:b8488090f8acffbcb6b5d6a85571a6827a0a2981ffb75e5a0b27b87c4a6b7dd0")
    (deps / "linux.lock").write_text("\n".join(selected) + "\n", encoding="ascii")
    subprocess.run([
        sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--no-deps",
        "--only-binary=:all:", "--require-hashes", "--platform", "manylinux2014_x86_64",
        "--python-version", "3.13", "--implementation", "cp", "--abi", "cp313",
        "-r", str(deps / "linux.lock"), "-d", str(deps / "wheels"),
    ], check=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve())
