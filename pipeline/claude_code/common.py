"""Shared helpers for the Claude Code extraction (read-only with respect to every history source).

Everything user-specific (year, timezone, workspace, excluded sessions, home directory, user names) comes from
kitlib.config at runtime; nothing personal is stored in this file.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import platform
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT_ROOT = HERE.parents[1]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))
from kitlib.config import load_config, personal_identifiers  # noqa: E402

CFG = load_config()
PLATFORM = "claude_code"
SCHEMA_VERSION = "internal-1"
YEAR = CFG.year
TZ_NAME = CFG.tz_name
TZ = CFG.tz
YEAR_START = CFG.start_utc          # inclusive, UTC
YEAR_END = CFG.end_utc              # exclusive, UTC
EXCLUDE_SESSIONS = set(CFG.exclude_session_ids)
SPEC_DIR = KIT_ROOT / "spec"

OUT_DIR = Path(CFG.dirs["claude_code"])
INTERNAL = OUT_DIR / "internal"
HOME = Path.home()
CC_CFG = (CFG.raw.get("claude_code") or {}) if isinstance(CFG.raw, dict) else {}


def native_environment() -> tuple[str, str | None, str]:
    """(environment, wsl_distribution, label) of the machine running the kit."""
    if os.name == "nt":
        return "windows", None, "windows"
    if os.environ.get("WSL_DISTRO_NAME"):
        d = os.environ["WSL_DISTRO_NAME"]
        return "wsl", d, f"wsl-{d}"
    try:
        if "microsoft" in Path("/proc/version").read_text(errors="replace").lower():
            return "wsl", "unknown", "wsl-unknown"
    except OSError:
        pass
    # provenance vocabulary (shared with the Codex pipeline): windows | wsl | macos | linux | unknown
    return ("macos", None, "macos") if sys.platform == "darwin" else ("linux", None, "linux")


def claude_dirs() -> list[Path]:
    """Candidate Claude Code config directories of this account (CLAUDE_CONFIG_DIR first)."""
    cands = []
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        cands.append(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser())
    cands += [HOME / ".claude", HOME / ".config" / "claude"]
    if os.environ.get("XDG_CONFIG_HOME"):
        cands.append(Path(os.environ["XDG_CONFIG_HOME"]) / "claude")
    seen, out = set(), []
    for c in cands:
        try:
            r = c.resolve()
            if r not in seen and r.exists():
                seen.add(r)
                out.append(r)
        except OSError:
            continue
    return out


# ---------------------------------------------------------------- time
def parse_ts(v) -> dt.datetime | None:
    if v is None:
        return None
    try:
        if isinstance(v, (int, float)):
            return dt.datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=dt.timezone.utc)
        s = str(v)
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def iso(d: dt.datetime | None) -> str | None:
    if d is None:
        return None
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def iso_local(d: dt.datetime | None) -> str | None:
    return None if d is None else d.astimezone(TZ).isoformat(timespec="seconds")


def in_year(d: dt.datetime | None) -> bool:
    return d is not None and YEAR_START <= d < YEAR_END


# ---------------------------------------------------------------- ids
def sid(native: str) -> str:
    return f"{PLATFORM}:{native}"


def short_hash(*parts, n=16) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:n]


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "unnamed"


# ---------------------------------------------------------------- privacy
# Placeholders: a home directory (Windows, macOS or Linux) -> <HOME>; a WSL Linux home reached from Windows
# through \\wsl.localhost -> <WSL_HOME>; user / host / git identity -> <user>, <host>, <git_user>, [REDACTED:email].
_user = HOME.name
DISCOVERY_FILE = INTERNAL / "environment_discovery.json"


def _wsl_users() -> list[str]:
    try:
        d = json.loads(DISCOVERY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return sorted({u for dist in d.get("wsl_distributions", []) for u in dist.get("users", []) if u != "root"})


def _fuzzy(name: str) -> str:
    """Regex for a name whose non-ASCII letters may have been mangled (encoding round-trips, 8.3 names...)."""
    return "".join(re.escape(ch) if ord(ch) < 128 else r"\S{0,4}" for ch in name)


WSL_USERS = _wsl_users()
_home_variants = {str(HOME), str(HOME).replace("\\", "/"), str(HOME).replace("\\", "\\\\")}
_HOME_RES = [re.compile(r"(?:\\\\|//|\\)wsl(?:\.localhost|\$)[\\/]+[^\\/\s\"<>]+[\\/]+(?:home[\\/]+[^\\/\s\"<>]+|root)(?![^\\/\s\"<>])", re.I)]
_HOME_RES += [re.compile(re.escape(v), re.I) for v in sorted(_home_variants, key=len, reverse=True)]
_HOME_RES += [
    re.compile(r"[A-Za-z]:(?:\\\\|[\\/])+Users(?:\\\\|[\\/])+" + _fuzzy(_user), re.I),
    re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[A-Z0-9]{1,6}~\d", re.I),               # 8.3 short home names
    re.compile(r"/mnt/[a-z]/Users/" + _fuzzy(_user), re.I),
    re.compile(r"/(?:home|Users)/[^/\s\"'<>]+"),
]
_HOME_PH = ["<WSL_HOME>"] + ["<HOME>"] * (len(_HOME_RES) - 1)
# Claude Code names project folders after the cwd with every non-alphanumeric character replaced by '-'.
_enc_home = re.sub(r"[^A-Za-z0-9]", "-", str(HOME))
_ENC_HOME = re.compile("|".join([re.escape(_enc_home), r"(?<![A-Za-z0-9])[A-Za-z]--Users-[A-Z0-9]{1,6}-\d(?![0-9])",
                                 r"-home-[a-z_][a-z0-9_-]*?(?=-|$)"]), re.I)


def _sub_home(t: str) -> str:
    for rx, ph in zip(_HOME_RES, _HOME_PH):
        t = rx.sub(ph, t)
    return _ENC_HOME.sub("<HOME>", t)


SECRET_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")),
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}")),
    ("openai_key", re.compile(r"sk-(?:proj-|live_|test_)?[A-Za-z0-9_\-]{20,}")),
    ("stripe_key", re.compile(r"(?:sk|pk|rk|whsec)_(?:live|test)_[A-Za-z0-9]{10,}")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("google_key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("slack_token", re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}")),
    ("bearer", re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}")),
    ("conn_string", re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s'\"]+")),
    ("assignment", re.compile(
        r"(?i)\b([A-Z0-9_]*(?:API_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*)\s*[:=]\s*['\"]?([^\s'\"]{6,})")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("long_hex_secret", re.compile(r"\b[a-f0-9]{40,}\b")),
]


def _os_identity() -> set[str]:
    """Account display name (e.g. 'First Last', which appears in OneDrive folder names) and, on Windows, the 8.3
    short name of the home folder (e.g. 'ABCDEF~1'). Best effort, read at runtime, never stored in the kit."""
    out = set()
    try:
        if os.name == "nt":
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.kernel32.GetShortPathNameW(str(HOME), buf, 1024):
                out.add(Path(buf.value).name)
            size = ctypes.c_ulong(1024)
            buf2 = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.secur32.GetUserNameExW(3, buf2, ctypes.byref(size)):  # NameDisplay
                out.add(buf2.value)
        else:
            import pwd
            gecos = pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0]
            if gecos:
                out.add(gecos)
    except Exception:
        pass
    return {x.strip() for x in out if x and x.strip()}


def _identity_res():
    """Local identity strings (account names, hostname, git identity) -> placeholders. Read at runtime."""
    import urllib.parse
    out = []
    names = {_user} | _os_identity()
    for v in personal_identifiers():
        if "@" in v or "/" in v or "\\" in v:
            continue  # paths are handled by _HOME_RES, emails by the email pattern below
        names.add(v)
    git_email = git_name = ""
    try:
        import subprocess
        for key in ("user.email", "user.name"):
            v = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True, timeout=5).stdout.strip()
            if key == "user.email":
                git_email = v
            else:
                git_name = v
    except (OSError, Exception):
        pass
    names.discard(git_name)
    for u in sorted(names, key=len, reverse=True):
        if len(u) < 4:
            continue
        q = urllib.parse.quote(u)
        if q != u:
            out.append((re.compile(r"[A-Za-z]:/+Users/+" + re.escape(q), re.I), "<HOME>"))
            out.append((re.compile(re.escape(q), re.I), "<user>"))
        out.append((re.compile(r"(?:AzureAD\+)?" + _fuzzy(u), re.I), "<user>"))
        for v in {slug(u), slug(u.encode("ascii", "replace").decode().replace("?", "-"))}:
            if len(v) >= 6:
                out.append((re.compile(re.escape(v), re.I), "<user>"))
    for wu in WSL_USERS:
        if len(wu) >= 4:
            out.append((re.compile(r"(?<![A-Za-z0-9])" + re.escape(wu) + r"(?![A-Za-z0-9])", re.I), "<user>"))
    host = os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or platform.node().split(".")[0]
    if host and len(host) >= 4:
        out.append((re.compile(r"(?<![A-Za-z0-9])" + re.escape(host) + r"(?![A-Za-z0-9])", re.I), "<host>"))
    if len(git_email) >= 4:
        out.append((re.compile(re.escape(git_email), re.I), "[REDACTED:email]"))
    if len(git_name) >= 4:
        out.append((re.compile(r"(?<![A-Za-z0-9])" + re.escape(git_name) + r"(?![A-Za-z0-9])", re.I), "<git_user>"))
    return out


_IDENTITY_RES = _identity_res()


def redact(text: str | None) -> str | None:
    if text is None:
        return None
    t = _sub_home(text)
    for rx, ph in _IDENTITY_RES:
        t = rx.sub(ph, t)
    for name, rx in SECRET_PATTERNS:
        if name == "assignment":
            t = rx.sub(lambda m: f"{m.group(1)}=[REDACTED:secret]", t)
        else:
            t = rx.sub(f"[REDACTED:{name}]", t)
    return t


def redact_path(p: str | None) -> str | None:
    if p is None:
        return None
    t = _sub_home(p)
    for rx, ph in _IDENTITY_RES:
        t = rx.sub(ph, t)
    return t.replace("\\", "/")


def clip(text: str | None, n: int) -> tuple[str | None, int | None, int]:
    if text is None:
        return None, None, 0
    return (text, len(text), 0) if len(text) <= n else (text[:n], len(text), 1)


# ---------------------------------------------------------------- tools (internal staging categories)
TOOL_CATEGORY = {
    "Read": "file_read", "NotebookRead": "file_read", "View": "file_read",
    "Write": "file_write", "Edit": "file_write", "MultiEdit": "file_write", "NotebookEdit": "notebook",
    "Bash": "shell", "PowerShell": "shell", "BashOutput": "shell", "KillShell": "shell", "KillBash": "shell",
    "Monitor": "shell", "TaskStop": "shell",
    "Grep": "search", "Glob": "search", "LS": "search", "ToolSearch": "search",
    "WebSearch": "web", "WebFetch": "web",
    "Task": "subagent", "Agent": "subagent", "SendMessage": "subagent", "Workflow": "subagent",
    "TodoWrite": "planning", "TodoRead": "planning", "ExitPlanMode": "planning", "EnterPlanMode": "planning",
    "AskUserQuestion": "planning", "TaskCreate": "planning", "TaskUpdate": "planning", "TaskList": "planning",
    "Skill": "other", "SlashCommand": "other", "Yield": "other", "ScheduleWakeup": "other",
}


def tool_category(name: str) -> tuple[str, str | None]:
    if name.startswith("mcp__"):
        parts = name.split("__")
        server = parts[1] if len(parts) > 1 else None
        if server and any(k in server for k in ("chrome", "browser", "playwright", "computer")):
            return "browser", server
        return "mcp", server
    return TOOL_CATEGORY.get(name, "other"), None


def tool_input_summary(name: str, inp) -> str | None:
    if not isinstance(inp, dict):
        return None
    for k in ("description", "command", "file_path", "path", "pattern", "url", "query", "prompt", "skill", "subagent_type"):
        v = inp.get(k)
        if isinstance(v, str) and v.strip():
            s = f"{k}: {v.strip()}"
            if k == "description" and isinstance(inp.get("command"), str):
                s = f"command: {inp['command'].strip()}"
            return (redact(s) or "")[:200]
    return None


# ---------------------------------------------------------------- technologies (internal staging evidence)
# (technology_id, name, type, file-path regex, shell-command regex, prompt-text regex). The contract export uses
# technology.py instead; this list only feeds the internal staging DB.
TECH = [
    ("python", "Python", "language", r"\.py$|requirements\.txt$|pyproject\.toml$", r"\b(?:python3?|pip3?|uv|poetry|pytest)\b", r"\bpython\b"),
    ("typescript", "TypeScript", "language", r"\.tsx?$|tsconfig\.json$", r"\btsc\b", r"\btypescript\b"),
    ("javascript", "JavaScript", "language", r"\.(?:m|c)?jsx?$", r"\bnode\b", r"\bjavascript\b"),
    ("html_css", "HTML/CSS", "language", r"\.(?:html?|css|scss)$", None, r"\b(?:html|css)\b"),
    ("sql", "SQL", "language", r"\.sql$", r"\bpsql\b|\bsqlite3\b", r"\bsql\b"),
    ("shell", "Shell", "language", r"\.(?:sh|bash|ps1)$", None, None),
    ("rust", "Rust", "language", r"\.rs$|Cargo\.toml$", r"\bcargo\b", r"\brust\b"),
    ("go", "Go", "language", r"\.go$|go\.mod$", r"\bgo (?:run|build|test|mod)\b", r"\bgolang\b"),
    ("swift", "Swift", "language", r"\.swift$", r"\bxcodebuild\b", r"\bswift(?:ui)?\b"),
    ("kotlin_java", "Kotlin/Java", "language", r"\.(?:kt|java|gradle)$", r"\bgradlew?\b", r"\bkotlin\b|\bandroid\b"),
    ("nodejs", "Node.js", "runtime", r"package\.json$", r"\b(?:npm|npx|pnpm|yarn|bun)\b", r"\bnode\.?js\b"),
    ("react", "React", "framework", r"\.jsx$|\.tsx$", None, r"\breact\b"),
    ("nextjs", "Next.js", "framework", r"next\.config\.", r"\bnext (?:dev|build|start)\b", r"\bnext\.?js\b"),
    ("docker", "Docker", "devtool", r"Dockerfile$|docker-compose", r"\bdocker\b", r"\bdocker\b"),
    ("git", "Git", "devtool", None, r"\bgit\b", None),
    ("github", "GitHub", "service", r"\.github/", r"\bgh\b", r"\bgithub\b"),
    ("sqlite", "SQLite", "database", r"\.(?:sqlite|db)$", r"\bsqlite3?\b", r"\bsqlite\b"),
    ("postgres", "PostgreSQL", "database", None, r"\bpsql\b", r"\bpostgres(?:ql)?\b"),
    ("markdown", "Markdown", "file_format", r"\.mdx?$", None, None),
]
TECH_RX = [(tid, name, ttype, re.compile(f, re.I) if f else None, re.compile(c, re.I) if c else None,
            re.compile(t, re.I) if t else None) for tid, name, ttype, f, c, t in TECH]


def jdump(o) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True)
