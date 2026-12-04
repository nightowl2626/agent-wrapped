"""Leak check for the built site (site/dist by default) before you host or share it.

    python qa/check_bundle.py                 # scans site/dist
    python qa/check_bundle.py path/to/dist    # scans another build

Flags, in any text file of the bundle (.js .html .css .json .map .txt .svg):
  * the OpenRouter key (read at runtime from OPENROUTER_API_KEY or the nearest .env; never printed)
  * session / message evidence ids (claude_code:session:..., codex:session:..., ...:message:...)
  * personal identifiers from kitlib.config.personal_identifiers() (home dir, OS user, git name/email)
  * e-mail addresses and home-directory paths (C:\\Users\\..., /Users/..., /home/...)
Also scans generated PNG metadata text chunks for the same identifiers. Exits 1 on any finding.
Matches are reported by file and category only; the matching secret itself is never printed.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE.parent
sys.path.insert(0, str(KIT))

TEXT = {".js", ".mjs", ".html", ".css", ".json", ".map", ".txt", ".svg", ".webmanifest"}
EVIDENCE = re.compile(r"\b(?:claude_code|codex):(?:session|message|tool|usage)[:/][A-Za-z0-9]")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
HOME = re.compile(r"[A-Za-z]:\\\\?Users\\\\?[^\\\s\"']+|/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+")
EMAIL_OK = {"example.com", "example.org", "test.com"}


def openrouter_key() -> str:
    k = os.environ.get("OPENROUTER_API_KEY", "")
    if k:
        return k
    for d in (KIT / "site", KIT):
        f = d / ".env"
        if f.exists():
            for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("OPENROUTER_API_KEY") and "=" in line:
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def identifiers() -> list[str]:
    try:
        from kitlib.config import personal_identifiers
        return [x for x in personal_identifiers() if len(x) >= 4]
    except Exception as e:  # kitlib missing: still run the generic checks
        print(f"note: personal_identifiers() unavailable ({e}); generic checks only")
        return []


def png_text(b: bytes) -> str:
    """Concatenated tEXt/iTXt/zTXt/eXIf chunk payloads (where generators put metadata)."""
    import struct, zlib
    out, i = [], 8
    while i + 8 <= len(b):
        n = struct.unpack(">I", b[i:i + 4])[0]; t = b[i + 4:i + 8]; data = b[i + 8:i + 8 + n]
        if t in (b"tEXt", b"iTXt", b"eXIf"):
            out.append(data.decode("latin-1", "ignore"))
        elif t == b"zTXt":
            try:
                out.append(zlib.decompress(data.split(b"\0", 1)[1][1:]).decode("latin-1", "ignore"))
            except Exception:
                pass
        i += 12 + n
    return "\n".join(out)


def main() -> int:
    dist = Path(sys.argv[1]) if len(sys.argv) > 1 else KIT / "site" / "dist"
    if not dist.exists():
        print(f"{dist} not found: run `npm run build` in site/ first")
        return 2
    key = openrouter_key()
    ids = identifiers()
    problems: list[str] = []
    n = 0
    for f in sorted(dist.rglob("*")):
        if not f.is_file():
            continue
        if f.suffix.lower() in TEXT:
            t = f.read_text(encoding="utf-8", errors="ignore")
        elif f.suffix.lower() == ".png":
            t = png_text(f.read_bytes())
        else:
            continue
        n += 1
        rel = f.relative_to(dist)
        if key and len(key) >= 12 and key in t:
            problems.append(f"{rel}: OpenRouter API key")
        if EVIDENCE.search(t):
            problems.append(f"{rel}: session/message evidence id")
        for e in {m.group(0) for m in EMAIL.finditer(t)}:
            dom = e.split("@", 1)[1].lower()
            if dom not in EMAIL_OK and not re.search(r"\.(png|jpe?g|svg|webp|woff2?|js|css)$", dom):
                problems.append(f"{rel}: e-mail address")
                break
        if HOME.search(t):
            problems.append(f"{rel}: home-directory path")
        low = t.lower()
        for x in ids:
            if x.lower() in low:
                problems.append(f"{rel}: personal identifier (from personal_identifiers(), {len(x)} chars)")
                break
    if problems:
        print("LEAKS FOUND:\n  " + "\n  ".join(sorted(set(problems))))
        return 1
    print(f"OK: {n} files scanned in {dist.name}/ (key check {'on' if key else 'skipped: no key configured'}, "
          f"{len(ids)} personal identifiers checked) - no key, evidence ids, e-mails, home paths or identifiers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
