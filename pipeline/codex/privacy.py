"""Redaction for every string the Codex collector writes (cache and exports).

Two layers, both applied by `sanitize()`:
  1. Generic patterns: home directories of any user (Windows, macOS, Linux, WSL shares), credentials,
     known key formats, JWTs, private keys, URL credentials, e-mail addresses.
  2. Local identity, computed at runtime and never stored in the kit: the account name (also in
     mojibake / percent-encoded / slug / 8.3 short forms), the host name, the Git identity
     (kitlib.config.personal_identifiers()) and the Linux user names seen in WSL homes during discovery.

Placeholders (shared with the Claude Code collector): <HOME>, <WSL_HOME>, <user>, <host>, <git_user>,
[REDACTED], [REDACTED_KEY], [REDACTED_JWT], [REDACTED_PRIVATE_KEY], [REDACTED:email].
Pattern redaction is best-effort: it cannot recognise every arbitrary secret.
"""
from __future__ import annotations

import hashlib
import os
import re
import socket
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kitlib.config import personal_identifiers  # noqa: E402

_GENERIC = [
    # WSL home seen from Windows (\\wsl.localhost\<distro>\home\<name>, also //wsl$/...)
    (re.compile(r'(?i)(?:\\\\|//)+wsl(?:\.localhost|\$)[\\/]+[^\\/\s"<>]+[\\/]+home[\\/]+[^\\/\s"<>]+'), '<WSL_HOME>'),
    (re.compile(r'(?i)(?:\\\\\\\\)wsl(?:\.localhost|\$)(?:\\\\)+[^\\/\s"<>]+(?:\\\\)+home(?:\\\\)+[^\\/\s"<>]+'), '<WSL_HOME>'),
    # Windows profile (also JSON-escaped and forward-slash forms); keep the project suffix
    (re.compile(r'(?i)(?<![A-Za-z])[a-z]:(?:\\+|/+)(?:Users|Documents and Settings)(?:\\+|/+)[^\\/\s"<>]+'), '<HOME>'),
    # Windows profile seen from WSL (/mnt/c/Users/<name>, any case)
    (re.compile(r'(?i)/mnt/([a-z])/users/[^/\s"<>]+'), r'/mnt/\1<HOME>'),
    # macOS / Linux homes
    (re.compile(r'/(?:home|Users)/[^/\s"<>]+'), '<HOME>'),
    (re.compile(r'(?i)(authorization\s*["\']?\s*[:=]\s*["\']?)(?:bearer|basic)\s+[^\s"\',}]+'), r'\1[REDACTED]'),
    (re.compile(r'(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|secret[_-]?key|service[_-]?role[_-]?key)\s*["\']?\s*[:=]\s*)(["\'])[^"\'\r\n]*\2'), r'\1"[REDACTED]"'),
    (re.compile(r'(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|secret[_-]?key)\s*[:=]\s*)[^\s,"\';}]+'), r'\1[REDACTED]'),
    (re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}'), 'Bearer [REDACTED]'),
    (re.compile(r'\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{15,}|github_pat_[A-Za-z0-9_]{15,}|AKIA[A-Z0-9]{16}|AIza[\w-]{25,}|xox[baprs]-[\w-]{10,})\b'), '[REDACTED]'),
    (re.compile(r'\b(?:sb_(?:publishable|secret)_[A-Za-z0-9_-]{12,}|hf_[A-Za-z0-9]{15,}|(?:sk|pk|rk|whsec)_(?:live|test)_[A-Za-z0-9]{10,})\b'), '[REDACTED_KEY]'),
    (re.compile(r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b'), '[REDACTED_JWT]'),
    (re.compile(r'-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)', re.S), '[REDACTED_PRIVATE_KEY]'),
    (re.compile(r'(https?://)[^/@\s:]+:[^/@\s]+@'), r'\1[REDACTED]@'),
    (re.compile(r'(?i)((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://)[^/@\s:]+:[^/@\s]+@'), r'\1[REDACTED]@'),
    (re.compile(r'\b([A-Z][A-Z0-9_]*(?:TOKEN|KEY|SECRET|PASSWORD)\s*["\']?\s*[:=]\s*)(["\'])[^"\'\r\n]*\2'), r'\1"[REDACTED]"'),
    (re.compile(r'(?i)([?&](?:key|token|api_key|access_token|signature|sig)=)[^&\s"\']+'), r'\1[REDACTED]'),
    # e-mail addresses (but keep SSH-style git remotes such as git@host:org/repo)
    # (also regex-escaped forms such as name\.x@host\.com)
    (re.compile(r'\b(?!git@)[A-Za-z0-9._%+\-\\]+@[A-Za-z0-9\-]+(?:\\*\.[A-Za-z0-9\-]+)*\\*\.[A-Za-z]{2,}\b'), '[REDACTED:email]'),
]

_extra_users: set[str] = set()
_identity: list[tuple[re.Pattern, str]] | None = None


def register_users(names) -> None:
    """Add OS user names discovered at runtime (e.g. WSL /home/<name>) to the identity redaction."""
    global _identity, _any_leak
    new = {n for n in names if n and len(n) >= 3} - _extra_users
    if new:
        _extra_users.update(new)
        _identity = _any_leak = None


def _short_home_name() -> str | None:
    if os.name != 'nt':
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        if ctypes.windll.kernel32.GetShortPathNameW(str(Path.home()), buf, 512):
            short = Path(buf.value).name
            return short if short != Path.home().name else None
    except Exception:
        return None
    return None


def _name_pattern(v: str) -> str:
    """Literal pattern that also matches mojibake / encoded forms of non-ASCII characters."""
    return ''.join(re.escape(ch) if ord(ch) < 128 else r'[^\s/\\]{1,6}?' for ch in v)


def _build_identity() -> list[tuple[re.Pattern, str]]:
    out = []
    users, git_names, emails = set(_extra_users), set(), set()
    home = Path.home()
    try:
        idents = personal_identifiers()
    except Exception:
        idents = [str(home), home.name]
    for v in idents:
        if '@' in v:
            emails.add(v)
        elif os.sep in v or '/' in v or '\\' in v:
            continue  # full home path: covered by the generic home patterns
        elif v in (home.name, os.environ.get('USERNAME'), os.environ.get('USER')):
            users.add(v)
        else:
            try:
                import getpass
                if v == getpass.getuser():
                    users.add(v)
                    continue
            except Exception:
                pass
            git_names.add(v)
    users.add(home.name)
    short = _short_home_name()
    if short:
        users.add(short)
    for e in sorted(emails):
        out.append((re.compile(re.escape(e), re.I), '[REDACTED:email]'))
    for u in sorted((x for x in users if x and len(x) >= 3), key=lambda x: (-len(x), x)):
        if u.lower() in ('root', 'user', 'admin', 'users', 'home'):
            continue
        out.append((re.compile(re.escape(urllib.parse.quote(u)), re.I), '<user>'))
        out.append((re.compile(r'(?:AzureAD\+)?(?<![A-Za-z0-9])' + _name_pattern(u) + r'(?![A-Za-z0-9])', re.I), '<user>'))
        for slug in sorted({re.sub(r'[^a-z0-9]+', '-', u.lower()).strip('-'),
                     re.sub(r'[^a-z0-9]+', '-', u.lower().encode('ascii', 'replace').decode().replace('?', '-')).strip('-')}):
            if len(slug) >= 6:
                out.append((re.compile(re.escape(slug), re.I), '<user>'))
    hosts = {os.environ.get('COMPUTERNAME'), os.environ.get('HOSTNAME')}
    try:
        hosts.add(socket.gethostname().split('.')[0])
    except Exception:
        pass
    for h in sorted(x for x in hosts if x):
        if h and len(h) >= 4 and h.lower() not in ('localhost',):
            out.append((re.compile(r'(?<![A-Za-z0-9])' + re.escape(h) + r'(?![A-Za-z0-9])', re.I), '<host>'))
    for g in sorted(git_names, key=lambda x: (-len(x), x)):
        if len(g) >= 4:
            out.append((re.compile(r'(?<![A-Za-z0-9])' + _name_pattern(g) + r'(?![A-Za-z0-9])', re.I), '<git_user>'))
    return out


def identity_patterns() -> list[tuple[re.Pattern, str]]:
    global _identity
    if _identity is None:
        _identity = _build_identity()
    return _identity


def fingerprint() -> str:
    """Changes whenever the redaction rules change (used to invalidate the parse cache)."""
    h = hashlib.sha256()
    for rx, ph in _GENERIC + identity_patterns():
        h.update(rx.pattern.encode('utf-8', 'replace') + b'\0' + ph.encode() + b'\1')
    return h.hexdigest()[:16]


def sanitize(value):
    if value is None:
        return None
    text = str(value)
    for rx, ph in _GENERIC:
        text = rx.sub(ph, text)
    for rx, ph in identity_patterns():
        text = rx.sub(ph, text)
    return text


def sanitize_object(obj):
    if isinstance(obj, str):
        return sanitize(obj)
    if isinstance(obj, (list, tuple)):
        return [sanitize_object(x) for x in obj]
    if isinstance(obj, dict):
        return {k: sanitize_object(v) for k, v in obj.items()}
    return obj


LEAK_PATTERNS = {
    'unredacted_home': re.compile(r'(?i:\b[A-Z]:[\\/]+Users[\\/]+(?!<)[^\\/\s"<>]+)|/home/(?!<)[^/\s"<>]+|/Users/(?!<)[^/\s"<>]+|(?i:/mnt/[a-z]/users/(?!<)[^/\s"<>]+)'),
    'private_key': re.compile(r'-----BEGIN [^-]*PRIVATE KEY-----'),
    'known_key': re.compile(r'\b(?:sk-[A-Za-z0-9_-]{18,}|ghp_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|sb_(?:secret|publishable)_[A-Za-z0-9_-]{12,})\b'),
    'jwt': re.compile(r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b'),
}


_any_leak = None


def _inline(rx: re.Pattern) -> str:
    return ('(?i:' if rx.flags & re.I else '(?:') + rx.pattern + ')'


def leak_hits(text: str | None) -> list[str]:
    """Names of leak checks that match `text` (generic patterns plus runtime identity)."""
    global _any_leak
    if not text:
        return []
    if _any_leak is None:  # one combined pre-filter: most strings are clean
        _any_leak = re.compile('|'.join(_inline(rx) for rx in list(LEAK_PATTERNS.values()) + [rx for rx, _ in identity_patterns()]))
    if not _any_leak.search(text):
        return []
    hits = [n for n, rx in LEAK_PATTERNS.items() if rx.search(text)]
    if any(rx.search(text) for rx, _ in identity_patterns()):
        hits.append('local_identity')
    return hits
