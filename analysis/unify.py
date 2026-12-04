"""Build <workspace>/analysis/unified_history.sqlite from the aligned platform datasets (read-only on them).

Inputs (see README.md "Expected input layout"):
  <workspace>/claude_code/history.sqlite and/or <workspace>/codex/history.sqlite   (contract schema, spec/schema.sql)
  provenance (optional): table record_provenance inside history.sqlite, or <dataset>/provenance.sqlite
  project crosswalk (optional): project_crosswalk.csv anywhere under the workspace (written by pipeline/align.py)

Adds to every activity row: platform, environment, wsl_distribution, project_key (cross-platform project key),
project_name and local-time fields in the configured timezone (ts_local, local_date, local_hour, weekday, iso_week,
month). Rows outside the configured year window and sessions in exclude_session_ids are dropped.
Also writes data_issues (inconsistencies found while unifying) and unify_meta.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import PLATFORMS, cfg, db_path  # noqa: E402

CONTRACT = ["sessions", "messages", "tool_calls", "usage_events", "session_models", "session_topics",
            "session_technologies", "technologies", "projects", "project_aliases", "source_manifest"]
ACTIVITY = (("messages", "timestamp"), ("tool_calls", "timestamp"), ("usage_events", "timestamp"))


def P(ts):
    if not ts:
        return None
    try:
        d = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def uri(p: Path, ro=True) -> str:
    return "file:" + quote(p.resolve().as_posix()) + ("?mode=ro" if ro else "")


def guess_env(source_file: str | None):
    """Environment from a native source path when no provenance table exists."""
    s = (source_file or "").replace("\\", "/")
    m = re.search(r"//wsl(?:\.localhost|\$)/([^/]+)/", s, re.I)
    if m:
        return "wsl", m.group(1)
    if re.match(r"^[A-Za-z]:/", s) or s.startswith("<HOME>") and sys.platform == "win32":
        return "windows", None
    if s.startswith("/Users/"):
        return "macos", None
    if s.startswith("/"):
        return "linux", None
    return "unknown", None


def find_crosswalk(c):
    ws = Path(c.workspace)
    cands = [ws / "project_crosswalk.csv", ws / "shared" / "project_crosswalk.csv", ws / "labels" / "project_crosswalk.csv"]
    cands += [Path(c.dirs[p]) / "project_crosswalk.csv" for p in PLATFORMS]
    for p in cands:
        if p.exists():
            return p
    hits = sorted(ws.glob("*/project_crosswalk.csv")) + sorted(ws.glob("*/*/project_crosswalk.csv"))
    return hits[0] if hits else None


def norm_remote(r: str) -> str:
    r = r.strip().lower()
    r = re.sub(r"^(https?://|ssh://|git@)", "", r)
    r = r.replace(":", "/", 1) if "/" not in r.split(":")[0] else r
    return re.sub(r"\.git$", "", r).rstrip("/")


def main():
    c = cfg()
    out = db_path()
    if out.exists():
        out.unlink()
    src = {}
    for p in PLATFORMS:
        h = Path(c.dirs[p]) / "history.sqlite"
        if p in c.platforms and h.exists():
            src[p] = h
    if not src:
        raise SystemExit("No dataset found: expected <workspace>/claude_code/history.sqlite and/or <workspace>/codex/history.sqlite")
    db = sqlite3.connect(uri(out, ro=False), uri=True)
    issues = []
    start, end = c.start_utc, c.end_utc
    excl = set(c.exclude_session_ids)
    for p, path in src.items():
        db.execute(f"ATTACH DATABASE ? AS {p}", (uri(path),))
    # ---- provenance (optional)
    prov_sources = []
    for p in src:
        if db.execute(f"SELECT 1 FROM {p}.sqlite_master WHERE name='record_provenance'").fetchone():
            prov_sources.append(f"{p}.record_provenance")
        else:
            ps = Path(c.dirs[p]) / "provenance.sqlite"
            if ps.exists():
                db.execute(f"ATTACH DATABASE ? AS prov_{p}", (uri(ps),))
                prov_sources.append(f"prov_{p}.record_provenance")
    if prov_sources:
        cols = None
        for t in prov_sources:
            sch, name = t.split(".")
            tc = [r[1] for r in db.execute(f"PRAGMA {sch}.table_info({name})")]
            cols = tc if cols is None else [x for x in cols if x in tc]
        sel = ",".join(f'"{x}"' for x in cols)
        db.execute("CREATE TABLE provenance AS " + " UNION ALL ".join(f"SELECT {sel} FROM {t}" for t in prov_sources))
        db.execute("CREATE INDEX ix_prov ON provenance(entity_type, entity_id)")
    else:
        db.execute("CREATE TABLE provenance (entity_type TEXT, entity_id TEXT, session_id TEXT, platform TEXT, environment TEXT, "
                   "wsl_distribution TEXT, native_session_id TEXT)")
    # ---- contract tables, unioned by column name, with platform column where the contract lacks it
    for t in CONTRACT:
        cols = None
        for p in src:
            tc = [r[1] for r in db.execute(f"PRAGMA {p}.table_info({t})")]
            if not tc:
                continue
            cols = tc if cols is None else cols + [x for x in tc if x not in cols]
        if cols is None:
            raise SystemExit(f"Contract table {t} missing in every dataset")
        parts = []
        for p in src:
            tc = set(r[1] for r in db.execute(f"PRAGMA {p}.table_info({t})"))
            sel = ",".join((f'"{x}"' if x in tc else f'NULL AS "{x}"') for x in cols)
            if "platform" not in cols:
                sel += f", '{p}' AS platform"
            parts.append(f"SELECT {sel} FROM {p}.{t}")
        db.execute(f"CREATE TABLE raw_{t} AS " + " UNION ALL ".join(parts))
    # ---- projects: (platform, project_id) -> cross-platform key
    cw_path = find_crosswalk(c)
    rows = []
    if cw_path:
        with open(cw_path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("platform") not in src:
                    continue
                key = r["crosswalk_key"]
                name = key.rstrip("/").split("/")[-1] if key.startswith("git:") else (r.get("canonical_name") or key.rstrip("/").split("/")[-1])
                rows.append((r["platform"], r["project_id"], key, name))
    else:  # fallback: git remote, otherwise normalised working directory
        al = {}
        for p, pid, a, typ in db.execute("SELECT platform, project_id, alias, alias_type FROM raw_project_aliases"):
            al.setdefault((p, pid), {}).setdefault(typ, []).append(a)
        for p, pid, cname in db.execute("SELECT platform, project_id, canonical_name FROM raw_projects"):
            a = al.get((p, pid), {})
            if a.get("git_remote"):
                key = "git:" + norm_remote(sorted(a["git_remote"])[0])
            elif a.get("working_directory"):
                key = sorted(a["working_directory"])[0].replace("\\", "/").rstrip("/").lower()
            else:
                key = f"{p}:{pid}"
            name = key.rstrip("/").split("/")[-1] if key.startswith("git:") else (cname or key.rstrip("/").split("/")[-1])
            rows.append((p, pid, key, name))
        issues.append(("projects", None, "no project_crosswalk.csv found; keys derived from aliases", None))
    db.execute("CREATE TABLE project_map (platform TEXT, project_id TEXT, project_key TEXT, project_name TEXT, PRIMARY KEY(platform, project_id))")
    db.executemany("INSERT OR REPLACE INTO project_map VALUES (?,?,?,?)", rows)
    alias = {}
    for p, pid, a in db.execute("SELECT platform, project_id, alias FROM raw_project_aliases WHERE alias_type='working_directory'"):
        alias[(p, a)] = pid
    pmap = {(p, pid): (k, n) for p, pid, k, n in rows}
    # ---- sessions
    env = {r[0]: r[1:] for r in db.execute(
        "SELECT entity_id, environment, wsl_distribution, native_session_id FROM provenance WHERE entity_type='session'")}
    detail = {}
    for p in src:
        if db.execute(f"SELECT 1 FROM {p}.sqlite_master WHERE name='{p}_session_detail'").fetchone():
            dc = [r[1] for r in db.execute(f"PRAGMA {p}.table_info({p}_session_detail)")]
            sel = ", ".join(x if x in dc else f"NULL AS {x}" for x in ("session_id", "record_completeness", "interface"))
            detail.update({r[0]: r[1:] for r in db.execute(f"SELECT {sel} FROM {p}.{p}_session_detail")})
    scols = [r[1] for r in db.execute("PRAGMA table_info(raw_sessions)")]
    # sessions with at least one in-window activity row
    in_window = set()
    for t, tscol in ACTIVITY:
        for sid, ts in db.execute(f"SELECT session_id, {tscol} FROM raw_{t}"):
            d = P(ts)
            if d and start <= d < end:
                in_window.add(sid)
    sess, dropped = [], dict(excluded=0, out_of_window=0)
    for r in db.execute("SELECT * FROM raw_sessions"):
        d = dict(zip(scols, r))
        p = d["platform"]
        e = env.get(d["session_id"]) or (*guess_env(d.get("source_file")), None)
        native = e[2] or d["session_id"].split(":")[-1]
        if native in excl or d["session_id"] in excl or d["session_id"].split(":")[-1] in excl:
            dropped["excluded"] += 1
            continue
        sd = P(d["started_at"])
        if d["session_id"] not in in_window and not (sd and start <= sd < end):
            dropped["out_of_window"] += 1
            continue
        pid = alias.get((p, d["project_path"]))
        key, name = pmap.get((p, pid), (None, None))
        if key is None and d["project_path"]:
            issues.append(("sessions", d["session_id"], "project_path without project alias", d["project_path"]))
        det = detail.get(d["session_id"])
        if det and det[0]:
            completeness = det[0]
        elif d.get("history_complete"):
            completeness = "full_transcript"
        else:
            completeness = "partial_transcript" if d.get("assistant_message_count") else "prompt_only"
        sl = sd.astimezone(c.tz) if sd else None
        sess.append(dict(d, environment=e[0] or "unknown", wsl_distribution=e[1], native_session_id=native, project_key=key,
                         project_name=name or d["project_name"], record_completeness=completeness,
                         interface=det[1] if det else None, start_local=sl.isoformat() if sl else None,
                         local_date=sl.date().isoformat() if sl else None))
    write_table(db, "sessions", sess, scols + ["environment", "wsl_distribution", "native_session_id", "project_key",
                                               "record_completeness", "interface", "start_local", "local_date"])
    sproj = {s["session_id"]: (s["project_key"], s["project_name"], s["environment"], s["wsl_distribution"]) for s in sess}
    # ---- messages, tool_calls, usage with local time + context
    counts = {}
    for t, tscol in ACTIVITY:
        cols = [r[1] for r in db.execute(f"PRAGMA table_info(raw_{t})")]
        rows_out, skipped = [], 0
        for r in db.execute(f"SELECT * FROM raw_{t}"):
            d = dict(zip(cols, r))
            if d["session_id"] not in sproj:
                skipped += 1
                continue
            k, n, e, w = sproj[d["session_id"]]
            lt = P(d[tscol])
            if lt is not None and not (start <= lt < end):
                skipped += 1
                continue
            if lt is None:
                issues.append((t, d[cols[0]], "missing timestamp", None))
            lt = lt.astimezone(c.tz) if lt else None
            d.update(project_key=k, project_name=n, environment=e, wsl_distribution=w,
                     ts_local=lt.isoformat() if lt else None, local_date=lt.date().isoformat() if lt else None,
                     local_hour=lt.hour if lt else None, weekday=lt.strftime("%a") if lt else None,
                     iso_week=f"{lt.isocalendar()[0]}-W{lt.isocalendar()[1]:02d}" if lt else None,
                     month=lt.strftime("%Y-%m") if lt else None)
            rows_out.append(d)
        write_table(db, t, rows_out, [x for x in cols] + [x for x in ("project_key", "project_name", "environment", "wsl_distribution",
                    "ts_local", "local_date", "local_hour", "weekday", "iso_week", "month") if x not in cols])
        counts[t] = dict(kept=len(rows_out), dropped=skipped)
    for t in ("session_models", "session_topics", "session_technologies", "technologies", "source_manifest"):
        db.execute(f"CREATE TABLE {t} AS SELECT * FROM raw_{t}")
    db.execute("CREATE TABLE technology_usage_base AS SELECT st.session_id, st.platform, t.name AS technology, "
               "t.technology_type FROM raw_session_technologies st JOIN raw_technologies t "
               "ON t.technology_id=st.technology_id AND t.platform=st.platform "
               "WHERE st.session_id IN (SELECT session_id FROM sessions)")
    db.execute("""CREATE TABLE projects AS SELECT project_key, max(project_name) AS project_name,
                  group_concat(DISTINCT platform) AS platforms, count(*) AS platform_project_ids
                  FROM project_map GROUP BY project_key""")
    db.execute("CREATE TABLE project_aliases AS SELECT a.*, m.project_key FROM raw_project_aliases a "
               "LEFT JOIN project_map m ON m.platform=a.platform AND m.project_id=a.project_id")
    # platform extension tables (e.g. claude_code_*), copied as-is when present
    for p in src:
        for (t,) in db.execute(f"SELECT name FROM {p}.sqlite_master WHERE type='table' AND name LIKE '{p}\\_%' ESCAPE '\\'").fetchall():
            db.execute(f'CREATE TABLE "{t}" AS SELECT * FROM {p}."{t}"')
    for t in ("sessions", "messages", "tool_calls", "usage_events"):
        db.execute(f"DROP TABLE raw_{t}")
    # ---- duplicate checks across platforms
    dup = {}
    for name, t, col in (("shared_session_ids", "sessions", "session_id"), ("shared_message_ids", "messages", "message_id"),
                         ("shared_tool_ids", "tool_calls", "tool_call_id"), ("shared_usage_ids", "usage_events", "usage_event_id")):
        dup[name] = db.execute(f"SELECT count(*) FROM (SELECT {col} FROM {t} GROUP BY {col} HAVING count(*)>1)").fetchone()[0]
    dup["same_user_text_same_minute_cross_platform"] = db.execute(
        """SELECT count(*) FROM messages a JOIN messages b ON a.role='user' AND b.role='user' AND a.platform<b.platform
           AND a.content=b.content AND length(a.content)>=30 AND substr(a.timestamp,1,16)=substr(b.timestamp,1,16)""").fetchone()[0]
    db.execute("CREATE TABLE data_issues (table_name TEXT, record_id TEXT, issue TEXT, detail TEXT)")
    db.executemany("INSERT INTO data_issues VALUES (?,?,?,?)", issues)
    db.execute("CREATE TABLE unify_meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("INSERT INTO unify_meta VALUES (?,?)", [
        ("duplicate_checks", json.dumps(dup)), ("built_at", dt.datetime.now(dt.timezone.utc).isoformat()),
        ("timezone", c.tz_name), ("year", str(c.year)), ("platforms", json.dumps(sorted(src))),
        ("window_utc", json.dumps([start.isoformat(), end.isoformat()])), ("dropped_sessions", json.dumps(dropped)),
        ("row_counts", json.dumps(counts)), ("crosswalk", "found" if cw_path else "derived from aliases"),
        ("provenance", "found" if prov_sources else "guessed from source_file")])
    for idx in ("CREATE INDEX ix_m_s ON messages(session_id)", "CREATE INDEX ix_m_role ON messages(role, local_date)",
                "CREATE INDEX ix_m_id ON messages(message_id)", "CREATE INDEX ix_t_s ON tool_calls(session_id)",
                "CREATE INDEX ix_u_s ON usage_events(session_id)", "CREATE INDEX ix_s ON sessions(session_id)"):
        db.execute(idx)
    db.commit()
    print(json.dumps(dict(dup, issues=len(issues), sessions=len(sess), platforms=sorted(src), dropped_sessions=dropped,
                          crosswalk=bool(cw_path), provenance=bool(prov_sources)), indent=1))


def write_table(db, name, rows, cols):
    seen = []
    for x in cols:
        if x not in seen:
            seen.append(x)
    db.execute(f'CREATE TABLE {name} ({",".join(chr(34) + x + chr(34) for x in seen)})')
    db.executemany(f'INSERT INTO {name} VALUES ({",".join("?" * len(seen))})', [tuple(r.get(x) for x in seen) for r in rows])


if __name__ == "__main__":
    main()
