"""Shared configuration for every kit script.

Usage from any script in the kit:

    import sys, pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[N]))   # N = depth to the kit root
    from kitlib.config import load_config
    cfg = load_config()

`cfg` is a plain object with:
    root            Path  kit root
    workspace       Path  where every generated dataset/analysis lives (gitignored)
    year            int
    tz_name         str   IANA timezone used for all local-calendar analysis
    tz              ZoneInfo
    start_utc       datetime  first instant of the year in tz, as UTC (inclusive)
    end_utc         datetime  first instant of next year in tz, as UTC (exclusive)
    exclude_session_ids  set[str]  native session ids to skip (e.g. the session running the kit)
    include_wsl     bool
    platforms       list[str]  subset of ["claude_code", "codex"]
    dirs            dict  standard workspace sub-directories (claude_code, codex, labels, analysis, site_data)

Config file: <kit>/wrapped.config.json (copy wrapped.config.example.json). Env overrides:
    WRAPPED_CONFIG=<path>  WRAPPED_YEAR  WRAPPED_TZ  WRAPPED_WORKSPACE
"""
from __future__ import annotations

import datetime as dt
import getpass
import json
import os
import platform
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]

# Windows display timezone ids -> IANA (most common ones; set "timezone" explicitly if yours is missing)
_WIN_TZ = {
    "W. Europe Standard Time": "Europe/Berlin", "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest", "Central European Standard Time": "Europe/Warsaw",
    "GMT Standard Time": "Europe/London", "Greenwich Standard Time": "Atlantic/Reykjavik",
    "E. Europe Standard Time": "Europe/Chisinau", "FLE Standard Time": "Europe/Kiev",
    "GTB Standard Time": "Europe/Bucharest", "Russian Standard Time": "Europe/Moscow",
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver", "Pacific Standard Time": "America/Los_Angeles",
    "US Mountain Standard Time": "America/Phoenix", "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu", "Atlantic Standard Time": "America/Halifax",
    "E. South America Standard Time": "America/Sao_Paulo", "Argentina Standard Time": "America/Buenos_Aires",
    "India Standard Time": "Asia/Kolkata", "China Standard Time": "Asia/Shanghai",
    "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul",
    "Singapore Standard Time": "Asia/Singapore", "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland", "South Africa Standard Time": "Africa/Johannesburg",
    "Arabian Standard Time": "Asia/Dubai", "Israel Standard Time": "Asia/Jerusalem", "UTC": "UTC",
}


def detect_timezone() -> str | None:
    """Best-effort IANA name of the machine timezone, or None."""
    if os.environ.get("TZ") and "/" in os.environ["TZ"]:
        return os.environ["TZ"].lstrip(":")
    lt = Path("/etc/localtime")
    if lt.is_symlink():
        m = re.search(r"zoneinfo/(.+)$", str(os.readlink(lt)))
        if m:
            return m.group(1)
    tzfile = Path("/etc/timezone")
    if tzfile.exists():
        return tzfile.read_text().strip() or None
    if platform.system() == "Windows":
        try:
            win = subprocess.run(["tzutil", "/g"], capture_output=True, text=True, timeout=10).stdout.strip()
            return _WIN_TZ.get(win)
        except Exception:
            return None
    return None


def _read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def load_config(path: str | Path | None = None) -> SimpleNamespace:
    p = Path(path or os.environ.get("WRAPPED_CONFIG") or ROOT / "wrapped.config.json")
    raw = {**_read_json(ROOT / "wrapped.config.example.json"), **_read_json(p)}
    year = int(os.environ.get("WRAPPED_YEAR") or raw.get("year") or dt.date.today().year)
    tz_name = os.environ.get("WRAPPED_TZ") or raw.get("timezone") or "auto"
    if tz_name == "auto":
        tz_name = detect_timezone()
        if not tz_name:
            raise SystemExit("Could not detect your timezone: set \"timezone\" (IANA, e.g. \"Europe/Paris\") in wrapped.config.json")
    try:
        tz = ZoneInfo(tz_name)
    except Exception as e:  # Windows without tzdata
        raise SystemExit(f"Unknown timezone {tz_name!r} ({e}). On Windows run: pip install tzdata") from e
    ws = Path(os.environ.get("WRAPPED_WORKSPACE") or raw.get("workspace") or "workspace")
    if not ws.is_absolute():
        ws = ROOT / ws
    start = dt.datetime(year, 1, 1, tzinfo=tz).astimezone(dt.timezone.utc)
    end = dt.datetime(year + 1, 1, 1, tzinfo=tz).astimezone(dt.timezone.utc)
    dirs = {k: ws / k for k in ("claude_code", "codex", "labels", "analysis", "site_data")}
    return SimpleNamespace(
        root=ROOT, workspace=ws, year=year, tz_name=tz_name, tz=tz, start_utc=start, end_utc=end,
        exclude_session_ids=set(raw.get("exclude_session_ids") or []),
        include_wsl=bool(raw.get("include_wsl", True)),
        platforms=list(raw.get("platforms") or ["claude_code", "codex"]),
        dirs=dirs, raw=raw,
    )


def personal_identifiers() -> list[str]:
    """Strings that must never appear in shareable outputs: home dirs, OS user names, git identity.
    Used by sanitizers and leak checks. Computed at runtime, so nothing personal is stored in the kit."""
    out = set()
    home = Path.home()
    out.add(str(home))
    out.add(home.name)
    try:
        out.add(getpass.getuser())
    except Exception:
        pass
    for key in ("user.name", "user.email"):
        try:
            v = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True, timeout=10).stdout.strip()
            if v:
                out.add(v)
        except Exception:
            pass
    return sorted(x for x in out if x and len(x) >= 3)


if __name__ == "__main__":
    c = load_config()
    print(json.dumps({"workspace": str(c.workspace), "year": c.year, "timezone": c.tz_name,
                      "window_utc": [c.start_utc.isoformat(), c.end_utc.isoformat()],
                      "platforms": c.platforms, "include_wsl": c.include_wsl,
                      "excluded_sessions": len(c.exclude_session_ids)}, indent=2))
