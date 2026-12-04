"""Shared helpers for the analysis scripts: config, paths, finding records, CSV writing, labels.

Every script does:
    import sys; from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # kit root (python -I drops the script dir)
    from analysis.common import ...
"""
from __future__ import annotations

import csv
import json
import sqlite3
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
if str(KIT) not in sys.path:
    sys.path.insert(0, str(KIT))
from kitlib.config import load_config  # noqa: E402

HERE = Path(__file__).resolve().parent
PLATFORMS = ("claude_code", "codex")
LABEL = {"claude_code": "Claude Code", "codex": "Codex"}
ENV_LABEL = {"windows": "Windows", "wsl": "WSL", "macos": "macOS", "linux": "Linux", "unknown": "unknown"}

_CFG = None


def cfg():
    global _CFG
    if _CFG is None:
        _CFG = load_config()
    return _CFG


def an_dir() -> Path:
    d = Path(cfg().dirs["analysis"])
    d.mkdir(parents=True, exist_ok=True)
    return d


def ck_dir(*parts) -> Path:
    d = an_dir().joinpath("checkpoints", *parts)
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return an_dir() / "unified_history.sqlite"


def connect(path: Path | None = None) -> sqlite3.Connection:
    p = Path(path or db_path())
    if not p.exists():
        raise SystemExit(f"{p} not found: run `python -I analysis/run_all.py quant` first")
    db = sqlite3.connect(p)
    db.row_factory = sqlite3.Row
    return db


def scope_text() -> str:
    c = cfg()
    return f"{c.year} ({c.tz_name} local time)"


def label(p) -> str:
    return LABEL.get(p, str(p))


def env_label(e) -> str:
    return ENV_LABEL.get(e, str(e))


def present_platforms(db) -> list[str]:
    return [r[0] for r in db.execute("SELECT DISTINCT platform FROM sessions ORDER BY platform") if r[0]]


def has_table(db, name) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


class Findings:
    """Collects finding records: id, title, value, kind (measured|estimate|semantic), method, denominator,
    sample size, filters, limitations, evidence ids, plus free extra fields. status = ok | pending | skipped."""

    def __init__(self, default_kind="measured", default_filters=None):
        self.items = []
        self.default_kind = default_kind
        self.default_filters = default_filters or f"{scope_text()}, all platforms and environments present"

    def add(self, fid, title, value, method, kind=None, denominator=None, n=None, filters=None, limitations=None,
            evidence=None, unit=None, status="ok", **extra):
        self.items.append(dict(id=fid, title=title, value=value, unit=unit, kind=kind or self.default_kind, method=method,
                               denominator=denominator, sample_size=n, filters=filters or self.default_filters,
                               limitations=limitations, evidence=evidence or [], status=status, **extra))

    def pending(self, fid, title, reason, kind="semantic"):
        self.add(fid, title, None, reason, kind=kind, status="pending", limitations=reason)

    def write(self, name):
        p = ck_dir() / name
        p.write_text(json.dumps(self.items, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        return p


def write_csv(name, rows, cols=None):
    cols = cols or (list(rows[0].keys()) if rows else [])
    with open(an_dir() / name, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            out = []
            for c in cols:
                v = r.get(c)
                out.append("" if v is None else json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
            w.writerow(out)


def read_csv(name):
    p = an_dir() / name
    if not p.exists():
        return []
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_json(path, default=None):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def render_template(template_path: Path, out_path: Path, **values) -> Path:
    """Fill {PLACEHOLDER}s in a prompt template (only the given keys; other braces are left alone)."""
    t = Path(template_path).read_text(encoding="utf-8")
    if t.lstrip().startswith("<!--"):  # drop the template's maintainer comment
        t = t.split("-->", 1)[1].lstrip("\n")
    for k, v in values.items():
        t = t.replace("{" + k + "}", str(v))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(t, encoding="utf-8")
    return out_path


def posix(p) -> str:
    return Path(p).resolve().as_posix()
