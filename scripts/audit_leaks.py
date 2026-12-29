"""Offline release checks. All findings are redacted, including suspicious filenames."""
import argparse
import ipaddress
import json
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
            "build", "dist", ".ruff_cache"}
BANNED = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\..*)?|settings(?:\.local)?\.json(?:\.tmp)?|\.wake_port|"
    r"id_(?:rsa|ecdsa|ed25519|dsa)(?:[._-].*)?|authorized_keys|known_hosts|"
    r".*\.(?:ttf|otf|ttc|woff2?|pem|key|p12|pfx|jks|ppk|lnk|log|pyc|kdbx|json\.tmp))$"
)
DOC_NETS = tuple(ipaddress.ip_network(prefix + ".0/24") for prefix in
                 ("192.0.2", "198.51.100", "203.0.113"))
IP = re.compile(r"(?<!\d)\d{1,3}(?:[._]\d{1,3}){3}(?!\d)")
IP6 = re.compile(r"(?<![\da-f:])(?:[\da-f]{0,4}:){2,7}[\da-f]{0,4}(?![\da-f:])", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
RULES = {
    "local-path": re.compile(r"(?i)(?<![\w])(?:[a-z]:[\\/](?!/)[\w. ()-]|/(?:home|users)/[^/\s]+/|"
                             r"\\\\[a-z0-9.-]{2,}\\[\w$]+|\.venv[\\/](?:scripts|bin|lib)[\\/]|uv[\\/]python[\\/])"),
    "private-key": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|PuTTY-User-Key-File-\d:"),
    "token": re.compile(r"(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-)[\w-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
                        r"eyJ[\w-]{10,}\.[\w-]{8,}\.[\w-]{8,}|://[^/\s:@]+:[^/\s@]+@"),
    "secret-value": re.compile(r'''(?ix)(?<!\w)["']?(?:password|passphrase|secret|token|api[_-]?key|access[_-]?key)["']?'''
                               r'''\s*[:=]\s*["'][^"'\r\n]+["']'''),
    "unquoted-secret": re.compile(r"(?i)^\s*(?:export\s+)?(?:password|passphrase|secret|token|api[_-]?key|access[_-]?key)\s*[:=]\s*[a-z0-9+/._-]{6,}\s*(?:#.*)?$"),
    "private-host": re.compile(r"(?i)\b[\w-]+\.(?:internal|corp|lan|intranet|localdomain)\b"),
    "private-ssh": re.compile(r"(?i)\bssh_config_(?!host\b|hosts\b|path\b|file\b)[\w-]+|"
                              r"(?<!\w)(?!id_)[\w-]+_(?:rsa|ed25519|ecdsa)\b"),
}
PUBLIC_DOMAINS = {"github.com", "api.github.com", "img.shields.io", "developer.huawei.com",
                  "pypi.org", "files.pythonhosted.org", "www.paramiko.org", "python-pillow.org",
                  "pyinstaller.org", "docs.python.org", "opensource.org", "www.gnu.org",
                  "docs.github.com", "raw.githubusercontent.com", "example.com"}
NOREPLY = re.compile(r"[\w.+-]+@users\.noreply\.github\.com|noreply@github\.com", re.I)


def reasons(line):
    for match in IP.finditer(line):
        try:
            addr = ipaddress.IPv4Address(bytes(int(x) for x in re.split("[._]", match.group())))
        except ValueError:
            continue
        if str(addr) != "127.0.0.1" and not any(addr in net for net in DOC_NETS):
            yield "address"
    for candidate in IP6.findall(line):
        if candidate == '::' and ('[' + candidate + ']') not in line:
            continue
        try:
            ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        yield "ipv6"
    if any(not NOREPLY.fullmatch(value) for value in EMAIL.findall(line)):
        yield "email"
    for host in re.findall(r"(?i)\b(?:https?|ssh|ftp)://([\w.-]+)", line):
        if host.lower() not in PUBLIC_DOMAINS and not host.endswith(".example.com"):
            yield "external-host"
    for host in re.findall(r"(?i)^\s*[\"']?(?:host|hostname|server|endpoint)[\"']?\s*[:=]\s*[\"']([\w-]+(?:\.[\w-]+)+)", line):
        if host.lower() not in PUBLIC_DOMAINS and not host.endswith(".example.com") and not IP.fullmatch(host):
            yield "host-setting"
    for name, pattern in RULES.items():
        if pattern.search(line):
            yield name


def png_ok(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos = 8
    chunks = []
    while pos + 12 <= len(data):
        size, tag = struct.unpack_from(">I4s", data, pos)
        stop = pos + size + 8
        if stop + 4 > len(data) or zlib.crc32(data[pos+4:stop]) != int.from_bytes(data[stop:stop+4], "big"):
            return False
        chunks.append(tag)
        pos = stop + 4
        if tag == b"IEND":
            return (pos == len(data) and size == 0 and chunks[:1] == [b"IHDR"]
                    and len(chunks) >= 3 and set(chunks[1:-1]) == {b"IDAT"})
    return False


def inspect_file(name, data, scope, words=()):
    findings = []
    label = f"{scope}:{name}"
    if not name.isprintable() or BANNED.search(name) or list(reasons(name)) or any(w in name.casefold() for w in words):
        return [f"{scope}:[redacted filename] forbidden file or identifier"]
    if name.lower().endswith(".png"):
        return [] if png_ok(data) else [label + " PNG metadata/structure"]
    try:
        if b"\0" in data:
            raise UnicodeError()
        text = data.decode("utf-8-sig")
    except UnicodeError:
        return [label + " unreviewed binary/encoding"]
    for number, line in enumerate(text.splitlines(), 1):
        hits = set(reasons(line))
        if any(w in line.casefold() for w in words):
            hits.add("private dictionary")
        for code in sorted(hits):
            findings.append(f"{label}:{number} {code} [REDACTED]")
    if name.lower().endswith(".json"):
        def secrets(obj):
            if isinstance(obj, dict):
                return any((key.lower() in {"token", "secret", "password", "passphrase", "api_key"} and value)
                           or secrets(value) for key, value in obj.items())
            return isinstance(obj, list) and any(map(secrets, obj))
        try:
            if secrets(json.loads(text)):
                findings.append(label + " credential in JSON")
        except ValueError:
            findings.append(label + " malformed JSON")
    return findings


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout


def git_objects(root, words):
    if git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        yield "history: shallow clone"
    seen = set()

    def records(output, scope):
        for row in output.split(b"\0"):
            if not row:
                continue
            header, raw = row.split(b"\t", 1)
            mode, middle, last = header.decode().split()
            oid = middle if scope == "index" else last
            name = raw.decode("utf-8")
            if mode not in {"100644", "100755"} or (scope == "index" and last != "0"):
                yield scope + ": unsupported entry or conflict"
            elif (scope.split("/")[0], name, oid) not in seen:
                seen.add((scope.split("/")[0], name, oid))
                yield from inspect_file(name, git(root, "cat-file", "blob", oid), scope, words)

    yield from records(git(root, "ls-files", "--stage", "-z"), "index")
    for ref in git(root, "for-each-ref", "--format=%(refname)").splitlines():
        yield from inspect_file("ref", ref, "history", words)
        if ref.startswith(b"refs/tags/") and git(root, "cat-file", "-t", ref.decode()).strip() == b"tag":
            yield from inspect_file("tag", git(root, "cat-file", "tag", ref.decode()), "history", words)
    for oid in git(root, "rev-list", "--all", "HEAD").decode().splitlines():
        scope = "history/" + oid[:10]
        yield from inspect_file("commit", git(root, "cat-file", "commit", oid), scope, words)
        yield from records(git(root, "ls-tree", "-rz", oid), scope)


def run_audit(root=ROOT, workspace_only=False, words=()):
    root = Path(root).resolve()
    findings = []
    def fail(error):
        raise error
    for dirname, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = [d for d in dirs if d not in EXCLUDED and not d.endswith(".egg-info")]
        for d in dirs:
            if (Path(dirname) / d).is_symlink():
                findings.append("workspace: directory link")
        for filename in files:
            path = Path(dirname) / filename
            name = path.relative_to(root).as_posix()
            if path.is_symlink():
                findings.append("workspace: symbolic link")
                continue
            if PurePosixPath(name).parent == PurePosixPath("fonts") and name.lower().endswith(".ttf"):
                if (root / ".git").exists():
                    git(root, "check-ignore", "--", name)
                continue
            findings.extend(inspect_file(name, path.read_bytes(), "workspace", words))
    rules = (root / ".gitignore").read_text("utf-8").splitlines()
    for rule in ("fonts/*.ttf", "settings.json", ".wake_port", "*.log", "*.json.tmp", ".env", "*.pem"):
        if rule not in rules:
            findings.append("missing ignore rule " + rule)
        if (root / ".git").exists():
            git(root, "check-ignore", "--no-index", "--", rule.replace("*", "sample"))
    if not workspace_only:
        if not (root / ".git").exists():
            raise ValueError("Full audit requires a repository")
        findings.extend(git_objects(root, words))
    return findings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace-only", action="store_true", help="Development check only, excludes history/index")
    parser.add_argument("--private-terms", type=Path, help="External UTF-8 dictionary, one term per line")
    args = parser.parse_args()
    try:
        words = []
        if args.private_terms:
            if args.private_terms.resolve().is_relative_to(ROOT):
                raise ValueError()
            words = [s.strip().casefold() for s in args.private_terms.read_text("utf-8-sig").splitlines() if s.strip()]
        findings = run_audit(ROOT, args.workspace_only, words)
    except Exception as exc:
        print(f"[FAIL] Incomplete scan ({type(exc).__name__}), details suppressed", file=sys.stderr)
        return 2
    for issue in findings:
        print(issue, file=sys.stderr)
    print(f"[{'FAIL' if findings else 'PASS'}] {'workspace only' if args.workspace_only else 'workspace + index + history'}: {len(findings)} findings")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
