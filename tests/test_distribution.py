"""Fail closed on mismatched or unsafe release archives."""
from io import BytesIO
import zipfile

import pytest

from scripts import check_distribution as dist
from simorb import __version__


def test_documented_artifacts_match_version():
    assert dist.version() == __version__
    for path in ("README.md", "README_EN.md", "docs/RELEASE.md"):
        text = (dist.ROOT / path).read_text("utf-8")
        for suffix in ("linux-x86_64.tar.gz", "windows-x86_64.zip"):
            assert f"SimOrb-{__version__}-{suffix}" in text
        assert "SHA256SUMS.txt" in text
    linux = (dist.ROOT / "scripts/linux/README.md").read_text("utf-8")
    assert f"SimOrb-{__version__}-linux-x86_64.tar.gz" in linux
    assert f"/releases/tag/v{__version__}" in linux


@pytest.mark.parametrize("name", ["../sample", "/absolute", "a\\b", "a/.wake_port", "a/private.pem",
                                  "a/settings.json", "SimOrb.exe", "simorb.EXE", "a/notes.log"])
def test_archive_gate_rejects_unsafe_or_duplicate_names(name):
    with pytest.raises(ValueError):
        dist.safe(name, {"simorb.exe"})


def test_rejects_symlink_in_zip():
    buf = BytesIO()
    entry = zipfile.ZipInfo("link")
    entry.external_attr = 0o120777 << 16
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(entry, "target")
    with pytest.raises(ValueError):
        dist.unpack_zip(buf)


def test_linux_build_inputs_are_present():
    folder = dist.ROOT / "scripts/linux"
    for name in ("Dockerfile", "fetch.py", "ci.sh", "package.sh", "unpack.sh", "el7.sha256"):
        assert (folder / name).is_file()
    assert all(len(row.split()[0]) == 64 for row in (folder / "el7.sha256").read_text().splitlines())
