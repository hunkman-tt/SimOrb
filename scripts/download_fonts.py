#!/usr/bin/env python3
"""Optional user-side downloader for Huawei HarmonyOS Sans SC fonts.

SimOrb intentionally does NOT redistribute proprietary .ttf binaries inside its Git
repository. Without HarmonyOS Sans SC, SimOrb gracefully falls back to installed
system fonts (Noto Sans SC / Microsoft YaHei / Segoe UI).

Run this script to download the official HarmonyOS Sans SC package directly from
Huawei's developer distribution into %APPDATA%\\SimOrb\\fonts\\.
"""

from __future__ import annotations

import argparse
import os
import hashlib
import stat
import time
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

OFFICIAL_ZIP_URL = "https://developer.huawei.com/images/download/next/HarmonyOS-Sans.zip"
OFFICIAL_PORTAL_URL = "https://developer.huawei.com/consumer/en/design/resource/"

REQUIRED_FILES = (
    "HarmonyOS_Sans_SC_Regular.ttf",
    "HarmonyOS_Sans_SC_Medium.ttf",
    "HarmonyOS_Sans_SC_Bold.ttf",
)


def default_fonts_dir() -> Path:
    override = os.environ.get("SIMORB_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser() / "fonts"
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", "").strip()
        if base:
            return Path(base) / "SimOrb" / "fonts"
        return Path.home() / "AppData" / "Roaming" / "SimOrb" / "fonts"
    return Path.home() / ".config" / "simorb" / "fonts"


def check_installed(dest: Path) -> bool:
    missing = [name for name in REQUIRED_FILES if not (dest / name).is_file()]
    if not missing:
        print(f"[OK] HarmonyOS Sans SC fonts are installed in: {dest}")
        return True
    print(f"[INFO] Missing in {dest}: {', '.join(missing)}")
    return False


ARCHIVE_SHA256 = "ba7ddf71fc4dee33a7170869564ad76d421a2ed5c58e5aac9a573c39945ef654"
MAX_ARCHIVE = 96 * 1024 * 1024
MAX_FONT = 16 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Unexpected redirect")


def _check_destination(path: Path) -> None:
    for part in (path, *path.parents):
        try:
            meta = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Unsafe destination")


def extract_from_zip(zip_path: Path, dest: Path) -> int:
    with zip_path.open("rb") as stream:
        data = stream.read(MAX_ARCHIVE + 1)
    if len(data) > MAX_ARCHIVE or hashlib.sha256(data).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Unverified archive")
    import io
    needed = {name.replace("Sans_SC", "SansSC").lower(): name for name in REQUIRED_FILES}
    fonts = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member in archive.infolist():
            name = needed.get(member.filename.replace("\\", "/").split("/")[-1].lower())
            if not name:
                continue
            if name in fonts or not 0 < member.file_size <= MAX_FONT:
                raise ValueError("Invalid font entry")
            with archive.open(member) as source:
                buf = source.read(MAX_FONT + 1)
            if len(buf) != member.file_size or buf[:4] not in (b"\x00\x01\x00\x00", b"OTTO"):
                raise ValueError("Invalid font data")
            fonts[name] = buf
    if set(fonts) != set(REQUIRED_FILES):
        raise ValueError("Incomplete font archive")
    dest = dest.absolute()
    _check_destination(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for name in fonts:
        _check_destination(dest / name)
    with tempfile.TemporaryDirectory(dir=dest) as stage:
        for name, buf in fonts.items():
            tmp = Path(stage) / name
            tmp.write_bytes(buf)
            _check_destination(dest / name)
            tmp.replace(dest / name)
    return len(fonts)


def download_and_install(url: str, dest: Path) -> int:
    if url != OFFICIAL_ZIP_URL:
        raise ValueError("Only the pinned official HTTPS source is supported")
    print("Use is subject to Huawei's HarmonyOS Sans Fonts License Agreement.")
    opener = urllib.request.build_opener(NoRedirect)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "fonts.zip"
        deadline = time.monotonic() + 120
        with opener.open(url, timeout=20) as resp, path.open("xb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                if out.tell() + len(chunk) > MAX_ARCHIVE or time.monotonic() > deadline:
                    raise ValueError("Download limit exceeded")
                out.write(chunk)
        extract_from_zip(path, dest)
    print("Verified and installed all font weights.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Optional downloader for HarmonyOS Sans SC fonts into %APPDATA%\\SimOrb\\fonts\\."
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=default_fonts_dir(),
        help="Destination folder (default: %APPDATA%\\SimOrb\\fonts).",
    )
    parser.add_argument(
        "--url",
        type=str,
        default=OFFICIAL_ZIP_URL,
        help="Official archive URL to download.",
    )
    parser.add_argument(
        "--from-zip",
        type=Path,
        default=None,
        help="Install from an already downloaded HarmonyOS-Sans.zip archive.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check whether HarmonyOS Sans SC fonts are installed and exit.",
    )
    args = parser.parse_args()

    if args.check:
        return 0 if check_installed(args.dest) else 1

    if args.from_zip is not None:
        if not args.from_zip.is_file():
            print(f"[ERROR] Zip archive not found: {args.from_zip}", file=sys.stderr)
            return 1
        count = extract_from_zip(args.from_zip, args.dest)
        return 0 if count == len(REQUIRED_FILES) else 2

    return download_and_install(args.url, args.dest)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, zipfile.BadZipFile):
        print("Font verification or installation failed. Check source and destination.", file=sys.stderr)
        raise SystemExit(1)
