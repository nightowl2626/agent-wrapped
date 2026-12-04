"""Reusable helpers that turn the analysis outputs into slide payloads (see LAYOUTS.md for the shapes).

Import from a slides builder (see tools/example_build_slides.py):

    from slide_data import Ctx
    c = Ctx.load()                       # config + analysis dir + DB + findings + candidates + quotes + stories
    hourly = c.hourly()                  # [24 ints]  -> clock / versus-bars
    daily = c.daily()                    # [{d, n}] every day of the year -> calendar
    streak = c.longest_streak(daily)     # {value, start, end}
    q = c.verified_quote("some words")   # exact, sentence-bounded excerpt of a user message, or None

Everything is computed from the user's own data; nothing personal is hardcoded here. Human prompts are rows of
`messages` with role='user' inside the configured year (local calendar of cfg.tz).
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import re
import sqlite3
import statistics
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
KIT = SITE.parent
sys.path.insert(0, str(KIT))

PLATFORMS = ("claude_code", "codex")
SENTENCE_END = ".?!\n"


def _platform(row_platform, *ids) -> str:
    if row_platform:
        return "claude_code" if str(row_platform).startswith("claude") else ("codex" if str(row_platform).startswith("codex") else str(row_platform))
    for i in ids:
        if i and str(i).startswith("claude_code"):
            return "claude_code"
        if i and str(i).startswith("codex"):
            return "codex"
    return "unknown"


def stable_id(text: str, prefix: str = "M") -> str:
    """Opaque id for a quote that is not in memorable_quotes.json (never exposes message/session ids)."""
    return prefix + hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


class Ctx:
    """Loaded analysis + cached list of the year's human prompts."""

    def __init__(self, cfg, analysis: Path):
        self.cfg = cfg
        self.analysis = Path(analysis)
        self.db = sqlite3.connect(f"file:{(self.analysis / 'unified_history.sqlite').as_posix()}?mode=ro", uri=True)
        self.F = {f["id"]: f for f in self._json("findings.json", {"findings": []})["findings"]}
        self.candidates = self._json("wrapped_candidates.json", {"candidates": []}).get("candidates", [])
        self.quotes = self._json("memorable_quotes.json", [])
        self.stories = self._json("memorable_stories.json", [])
        self._msgs = None

    @classmethod
    def load(cls, analysis: str | Path | None = None):
        from kitlib.config import load_config
        cfg = load_config()
        return cls(cfg, analysis or cfg.dirs["analysis"])

    def _json(self, name, default):
        p = self.analysis / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

    # ------------------------------------------------------------------ findings
    def value(self, fid, default=None):
        return self.F[fid]["value"] if fid in self.F else default

    def sources(self, *ids) -> list[dict]:
        """`sources` entries for slides.json (unknown ids are skipped; validate_slides.py would flag them anyway)."""
        return [dict(finding=i, method=self.F[i].get("method", ""), kind=self.F[i].get("kind", "measured"),
                     n=self.F[i].get("sample_size"), limitations=self.F[i].get("limitations")) for i in ids if i in self.F]

    def top_candidates(self, n=40, categories=None) -> list[dict]:
        cs = sorted(self.candidates, key=lambda c: (c.get("rank") or 1e9))
        return [c for c in cs if not categories or c.get("category") in categories][:n]

    # ------------------------------------------------------------------ human prompts
    def messages(self) -> list[dict]:
        """The year's human prompts: dicts with session, date, hour, month, quarter, platform, project, content, ts."""
        if self._msgs is not None:
            return self._msgs
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(messages)")}
        has_s = bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone())
        scols = {r[1] for r in self.db.execute("PRAGMA table_info(sessions)")} if has_s else set()
        sel = ["m.message_id", "m.session_id", "m.timestamp", "m.content",
               "m.ts_local" if "ts_local" in cols else "NULL",
               "m.platform" if "platform" in cols else ("s.platform" if "platform" in scols else "NULL"),
               "m.project_name" if "project_name" in cols else ("s.project_name" if "project_name" in scols else "NULL")]
        join = " LEFT JOIN sessions s ON s.session_id = m.session_id" if has_s else ""
        rows = self.db.execute(f"SELECT {', '.join(sel)} FROM messages m{join} WHERE m.role='user' AND m.content IS NOT NULL")
        out = []
        tz, year = self.cfg.tz, self.cfg.year
        for mid, sid, ts, content, ts_local, plat, proj in rows:
            try:
                if ts_local:
                    t = dt.datetime.fromisoformat(str(ts_local).replace("Z", "+00:00"))
                else:
                    t = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                    t = (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).astimezone(tz)
            except (TypeError, ValueError):
                continue
            if t.year != year:
                continue
            out.append(dict(session=sid, ts=t, date=t.date().isoformat(), hour=t.hour, month=t.strftime("%Y-%m"),
                            quarter=f"Q{(t.month - 1) // 3 + 1}", platform=_platform(plat, sid, mid), project=proj or None,
                            content=content))
        out.sort(key=lambda m: m["ts"])
        self._msgs = out
        return out

    def total_prompts(self) -> int:
        return len(self.messages())

    def platform_totals(self) -> dict:
        c = collections.Counter(m["platform"] for m in self.messages())
        return {p: c.get(p, 0) for p in PLATFORMS}

    # ------------------------------------------------------------------ rhythm
    def hourly(self) -> list[int]:
        c = collections.Counter(m["hour"] for m in self.messages())
        return [c.get(h, 0) for h in range(24)]

    @staticmethod
    def quiet_window(hourly: list[int], width: int = 4) -> dict:
        """Quietest run of `width` consecutive hours (wrapping midnight): {start, end, prompts} -> clock stat.quiet = [start, end]."""
        best = min(range(24), key=lambda s: (sum(hourly[(s + k) % 24] for k in range(width)), s))
        return dict(start=best, end=(best + width) % 24, prompts=sum(hourly[(best + k) % 24] for k in range(width)))

    def daily(self) -> list[dict]:
        """[{d, n}] for every day of the year (zeros included) -> calendar stat.daily."""
        c = collections.Counter(m["date"] for m in self.messages())
        d0 = dt.date(self.cfg.year, 1, 1)
        days = (dt.date(self.cfg.year + 1, 1, 1) - d0).days
        return [dict(d=(d0 + dt.timedelta(i)).isoformat(), n=c.get((d0 + dt.timedelta(i)).isoformat(), 0)) for i in range(days)]

    @staticmethod
    def longest_streak(daily: list[dict]) -> dict:
        best, cur, start = (0, None, None), 0, None
        for x in daily:
            if x["n"] > 0:
                cur += 1
                start = start or x["d"]
                if cur > best[0]:
                    best = (cur, start, x["d"])
            else:
                cur, start = 0, None
        return dict(value=best[0], start=best[1], end=best[2])

    @staticmethod
    def busiest_days(daily: list[dict], k: int = 5) -> list[list]:
        """[[date, n], ...] most active first -> spike stat.top"""
        return [[x["d"], x["n"]] for x in sorted(daily, key=lambda x: (-x["n"], x["d"]))[:k] if x["n"]]

    def active_days(self) -> int:
        return len({m["date"] for m in self.messages()})

    def monthly_by_platform(self) -> list[dict]:
        """[{month, claude, codex}] for every month with activity -> colleagues stat.monthly"""
        c = collections.Counter((m["month"], m["platform"]) for m in self.messages())
        months = sorted({m["month"] for m in self.messages()})
        return [dict(month=mo, claude=c.get((mo, "claude_code"), 0), codex=c.get((mo, "codex"), 0)) for mo in months]

    def share_in_hours(self, start: int, end: int) -> dict:
        """Prompts with local hour in [start, end) (wrapping allowed): {value, share_pct}"""
        hs = {h % 24 for h in range(start, end if end > start else end + 24)}
        n = sum(1 for m in self.messages() if m["hour"] in hs)
        return dict(value=n, share_pct=round(100 * n / max(1, self.total_prompts()), 1))

    # ------------------------------------------------------------------ projects
    def project_stats(self) -> list[dict]:
        """Per project: name, prompts, claude, codex, active_days, first, last, max_dormant_days, resumed_on (most prompts first)."""
        by = collections.defaultdict(list)
        for m in self.messages():
            if m["project"]:
                by[m["project"]].append(m)
        out = []
        for name, ms in by.items():
            days = sorted({m["date"] for m in ms})
            gaps = [((dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days, b) for a, b in zip(days, days[1:])]
            g = max(gaps, default=(0, None))
            out.append(dict(name=name, prompts=len(ms), claude=sum(m["platform"] == "claude_code" for m in ms),
                            codex=sum(m["platform"] == "codex" for m in ms), active_days=len(days), first=days[0], last=days[-1],
                            max_dormant_days=g[0], resumed_on=g[1]))
        return sorted(out, key=lambda p: (-p["prompts"], p["name"]))

    def project_planets(self, limit: int = 40) -> list[dict]:
        """[{name, prompts, claude, codex}] -> planets stat.planets"""
        return [{k: p[k] for k in ("name", "prompts", "claude", "codex")} for p in self.project_stats()[:limit]]

    def new_projects_per_month(self) -> dict:
        c = collections.Counter(p["first"][:7] for p in self.project_stats())
        return {f"{self.cfg.year}-{m:02d}": c.get(f"{self.cfg.year}-{m:02d}", 0) for m in range(1, 13)}

    def one_day_projects(self) -> int:
        return sum(1 for p in self.project_stats() if p["active_days"] == 1)

    def longest_dormancy(self, min_prompts: int = 20) -> dict | None:
        ps = [p for p in self.project_stats() if p["prompts"] >= min_prompts and p["max_dormant_days"] > 0]
        return max(ps, key=lambda p: p["max_dormant_days"], default=None)

    # ------------------------------------------------------------------ language
    def share_by_quarter(self, pattern: str, flags=re.I) -> list[dict]:
        """[{q, pct}] share of prompts per quarter matching a regex -> trend-duo stat.a / stat.b.
        The regex is the builder's choice for THIS user (e.g. their own phrasing for 'just do it')."""
        rx = re.compile(pattern, flags)
        tot, hit = collections.Counter(), collections.Counter()
        for m in self.messages():
            tot[m["quarter"]] += 1
            hit[m["quarter"]] += bool(rx.search(m["content"]))
        return [dict(q=q, pct=round(100 * hit[q] / tot[q], 1)) for q in sorted(tot)]

    def prompt_length_by_quarter(self) -> list[dict]:
        """[{q, chars}] median prompt length -> shrinking-type stat.series"""
        by = collections.defaultdict(list)
        for m in self.messages():
            by[m["quarter"]].append(len(m["content"]))
        return [dict(q=q, chars=round(statistics.median(v))) for q, v in sorted(by.items())]

    def most_repeated_messages(self, k: int = 20, max_len: int = 40) -> list[list]:
        """[[normalized message, count]] for short whole messages (e.g. "yes", "continue") -> cover stamp, ledger."""
        c = collections.Counter(re.sub(r"[\s.!]+$", "", m["content"].strip().lower()) for m in self.messages() if len(m["content"].strip()) <= max_len)
        return [[t, n] for t, n in c.most_common(k) if t]

    def count_matching(self, pattern: str, flags=re.I) -> int:
        rx = re.compile(pattern, flags)
        return sum(1 for m in self.messages() if rx.search(m["content"]))

    def word_counts(self, words: list[str]) -> list[dict]:
        """[{word, n}] whole-word occurrences (case-insensitive), most frequent first -> bubbles / ledger items."""
        out = []
        for w in words:
            rx = re.compile(r"(?<![\w])" + re.escape(w) + r"(?![\w])", re.I)
            out.append(dict(word=w, n=sum(len(rx.findall(m["content"])) for m in self.messages())))
        return sorted([x for x in out if x["n"]], key=lambda x: -x["n"])

    # ------------------------------------------------------------------ sessions
    def longest_session(self, gap_minutes: int = 5) -> dict | None:
        """Session with most active time (sum of <= gap_minutes gaps between its prompts):
        {hours, prompts, first_quote} (first_quote is a verified quote dict of its first prompt)."""
        by = collections.defaultdict(list)
        for m in self.messages():
            by[m["session"]].append(m)
        best = None
        for sid, ms in by.items():
            secs = sum(min((b["ts"] - a["ts"]).total_seconds(), gap_minutes * 60) for a, b in zip(ms, ms[1:]))
            if not best or secs > best[0]:
                best = (secs, ms)
        if not best:
            return None
        first = best[1][0]
        return dict(hours=round(best[0] / 3600, 1), prompts=len(best[1]), first_quote=self.quote_from_message(first, max_len=80))

    # ------------------------------------------------------------------ quotes
    @staticmethod
    def excerpt(text: str, needle: str, max_len: int = 170) -> str:
        """Exact substring of `text`: whole text if short, else from the needle to the end of its sentence."""
        if len(text) <= max_len:
            return text.strip()
        i = text.lower().index(needle.lower())
        j = i + len(needle)
        while j < len(text) and j < i + max_len and text[j] not in SENTENCE_END:
            j += 1
        cut = text[i:j + 1 if j < len(text) and text[j] in ".?!" else j]
        return cut.strip()

    def quote_from_message(self, m: dict, needle: str | None = None, max_len: int = 170) -> dict:
        t = self.excerpt(m["content"], needle or m["content"][:20], max_len) if needle or len(m["content"]) > max_len else m["content"].strip()
        mq = next((q for q in self.quotes if t and t in q.get("text", "")), None)
        return dict(text=t, excerpt=len(t) < len(m["content"].strip()), when=m["ts"].strftime("%Y-%m-%d %H:%M"), platform=m["platform"],
                    project=m["project"], quote_id=(mq or {}).get("quote_id") or stable_id(t), private=True)

    def verified_quote(self, needle: str, max_len: int = 170) -> dict | None:
        """Find `needle` (case-insensitive) in the year's prompts, preferring curated memorable_quotes; return a quote dict whose
        text is an exact, sentence-bounded substring of the user's message (passes validate_slides.py), or None."""
        low = needle.lower()
        for q in self.quotes:
            if low in q.get("text", "").lower():
                for m in self.messages():
                    if q["text"] in m["content"]:
                        return self.quote_from_message(m, needle, max_len) | {"quote_id": q.get("quote_id") or stable_id(q["text"])}
        for m in self.messages():
            if low in m["content"].lower():
                return self.quote_from_message(m, needle, max_len)
        return None

    def memorable_quote(self, quote_id: str) -> dict | None:
        """slides.json quote for one curated quote (memorable_quotes.json) by its id."""
        q = next((x for x in self.quotes if x.get("quote_id") == quote_id), None)
        if not q:
            return None
        return dict(text=q["text"], when=str(q.get("timestamp_local", ""))[:16].replace("T", " "), platform=q.get("platform"),
                    project=q.get("project"), quote_id=quote_id, private=True)


if __name__ == "__main__":  # smoke test: python tools/slide_data.py [analysis_dir]
    c = Ctx.load(sys.argv[1] if len(sys.argv) > 1 else None)
    d = c.daily()
    print(json.dumps(dict(prompts=c.total_prompts(), platforms=c.platform_totals(), active_days=c.active_days(),
                          streak=c.longest_streak(d), quiet=c.quiet_window(c.hourly()), months=len(c.monthly_by_platform()),
                          projects=len(c.project_stats()), one_day_projects=c.one_day_projects(),
                          length_by_quarter=c.prompt_length_by_quarter()), indent=1))
