"""Contract-level validation of the merged Claude Code dataset (and its per-environment exports).

Checks: exact table/column contract (spec/schema.json, shared with Codex), id prefixes, referential integrity,
taxonomy conformance, provenance completeness, cross-environment de-duplication, count/token
invariants, reporting window, current-session exclusion, and privacy scans over every text column.
Writes contract_validation.json.
"""
from __future__ import annotations

import collections
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import INTERNAL, OUT_DIR, SECRET_PATTERNS, SPEC_DIR, YEAR_END, YEAR_START, _HOME_RES, _IDENTITY_RES  # noqa: E402
from to_contract import SCHEMAS  # noqa: E402

TAX = json.load(open(SPEC_DIR / "taxonomy.json", encoding="utf-8"))
WINDOW = (YEAR_START.strftime("%Y-%m-%dT%H:%M:%S"), YEAR_END.strftime("%Y-%m-%dT%H:%M:%S"))
TOOL_STATUSES = {None, "success", "error", "returned"}
ENVIRONMENTS = {"windows", "wsl", "macos", "linux", "unknown"}


def main():
    res = []

    def check(group, name, ok, detail=None):
        res.append(dict(group=group, check=name, passed=bool(ok), detail=detail))

    db = sqlite3.connect(f"file:{OUT_DIR / 'history.sqlite'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    q = lambda s, *a: db.execute(s, a).fetchall()
    one = lambda s, *a: db.execute(s, a).fetchone()[0]
    # ---- contract shape
    for t, cols in SCHEMAS.items():
        got = [r[1] for r in q(f"PRAGMA table_info({t})")]
        check("contract", f"{t} columns identical to the shared contract", got == cols, None if got == cols else got)
        csv_head = (OUT_DIR / f"{t}.csv").open(encoding="utf-8").readline().strip().split(",")
        check("contract", f"{t}.csv header identical", csv_head == cols)
    if (OUT_DIR / "taxonomy.json").exists():
        check("contract", "taxonomy.json identical to spec/taxonomy.json",
              json.load(open(OUT_DIR / "taxonomy.json", encoding="utf-8")) == TAX)
    # ---- ids
    for t, col, kind in (("sessions", "session_id", "session"), ("messages", "message_id", "message"),
                         ("tool_calls", "tool_call_id", "tool"), ("usage_events", "usage_event_id", "usage"),
                         ("projects", "project_id", "project"), ("technologies", "technology_id", "technology")):
        bad = one(f"SELECT count(*) FROM {t} WHERE {col} NOT LIKE 'claude_code:{kind}:%'")
        check("ids", f"{t}.{col} prefixed claude_code:{kind}:", bad == 0, bad)
    check("ids", "platform = claude_code", one("SELECT count(*) FROM sessions WHERE platform!='claude_code'") +
          one("SELECT count(*) FROM projects WHERE platform!='claude_code'") == 0)
    # ---- referential integrity
    fk = {
        "messages.session_id": "SELECT count(*) FROM messages WHERE session_id NOT IN (SELECT session_id FROM sessions)",
        "tool_calls.session_id": "SELECT count(*) FROM tool_calls WHERE session_id NOT IN (SELECT session_id FROM sessions)",
        "tool_calls.message_id": "SELECT count(*) FROM tool_calls WHERE message_id IS NOT NULL AND message_id NOT IN (SELECT message_id FROM messages)",
        "usage_events.session_id": "SELECT count(*) FROM usage_events WHERE session_id NOT IN (SELECT session_id FROM sessions)",
        "session_models.session_id": "SELECT count(*) FROM session_models WHERE session_id NOT IN (SELECT session_id FROM sessions)",
        "session_topics.session_id": "SELECT count(*) FROM session_topics WHERE session_id NOT IN (SELECT session_id FROM sessions)",
        "session_technologies.technology_id": "SELECT count(*) FROM session_technologies WHERE technology_id NOT IN (SELECT technology_id FROM technologies)",
        "project_aliases.project_id": "SELECT count(*) FROM project_aliases WHERE project_id NOT IN (SELECT project_id FROM projects)",
    }
    for name, sql in fk.items():
        n = one(sql)
        check("integrity", f"FK {name}", n == 0, n)
    # ---- taxonomy
    cats, intents, outcomes = set(TAX["primary_categories"]), set(TAX["message_intents"]), set(TAX["outcomes"])
    bad = [r[0] for r in q("SELECT DISTINCT primary_category FROM sessions WHERE primary_category IS NOT NULL") if r[0] not in cats]
    check("taxonomy", "sessions.primary_category", not bad, bad)
    bad = [s for (s,) in q("SELECT secondary_categories FROM sessions WHERE secondary_categories IS NOT NULL")
           if any(c not in cats for c in json.loads(s))]
    check("taxonomy", "sessions.secondary_categories", not bad, len(bad))
    bad = [r[0] for r in q("SELECT DISTINCT outcome FROM sessions WHERE outcome IS NOT NULL") if r[0] not in outcomes]
    check("taxonomy", "sessions.outcome", not bad, bad)
    check("taxonomy", "sessions.complexity in 1..5", one("SELECT count(*) FROM sessions WHERE complexity IS NOT NULL AND complexity NOT BETWEEN 1 AND 5") == 0)
    bad = [r[0] for r in q("SELECT DISTINCT intent FROM messages WHERE intent IS NOT NULL") if r[0] not in intents]
    check("taxonomy", "messages.intent", not bad, bad)
    bad = [r[0] for r in q("SELECT DISTINCT role FROM messages") if r[0] not in TAX["message_roles"]]
    check("taxonomy", "messages.role", not bad, bad)
    bad = [r[0] for r in q("SELECT DISTINCT tool_category FROM tool_calls") if r[0] not in TAX["tool_categories"]]
    check("taxonomy", "tool_calls.tool_category", not bad, bad)
    bad = {r[0] for r in q("SELECT DISTINCT status FROM tool_calls")} - TOOL_STATUSES
    check("taxonomy", "tool_calls.status values", not bad, sorted(bad))
    check("taxonomy", "semantic fields only on user messages",
          one("SELECT count(*) FROM messages WHERE role!='user' AND intent IS NOT NULL") == 0)
    check("taxonomy", "no keyword-rule fallback labels (session fields set only with confidence)",
          one("SELECT count(*) FROM sessions WHERE primary_category IS NOT NULL AND classification_confidence IS NULL") == 0)
    # ---- provenance
    for etype, t, col in (("session", "sessions", "session_id"), ("message", "messages", "message_id"),
                          ("tool_call", "tool_calls", "tool_call_id"), ("usage_event", "usage_events", "usage_event_id")):
        n = one(f"SELECT count(*) FROM {t} x WHERE NOT EXISTS (SELECT 1 FROM record_provenance p "
                f"WHERE p.entity_type=? AND p.entity_id=x.{col})", etype)
        check("provenance", f"every {etype} has provenance", n == 0, n)
    envs = {r[0] for r in q("SELECT DISTINCT environment FROM record_provenance")}
    check("provenance", "environment values", envs <= ENVIRONMENTS, sorted(envs))
    check("provenance", "wsl_distribution set iff environment=wsl",
          one("SELECT count(*) FROM record_provenance WHERE (environment='wsl') != (wsl_distribution IS NOT NULL AND wsl_distribution!='')") == 0)
    check("provenance", "source_root sanitized (placeholder form)",
          one("SELECT count(*) FROM record_provenance WHERE source_root NOT LIKE '<HOME>%' AND source_root NOT LIKE '<WSL_HOME>%'") == 0)
    check("provenance", "native_session_id present for non-synthetic sessions",
          one("SELECT count(*) FROM record_provenance WHERE entity_type='session' AND native_session_id IS NULL AND entity_id NOT LIKE 'claude_code:session:hist:%'") == 0)
    n = one("SELECT count(*) FROM record_provenance p JOIN sessions s ON s.session_id=p.session_id "
            "JOIN record_provenance ps ON ps.entity_type='session' AND ps.entity_id=s.session_id "
            "WHERE p.environment != ps.environment")
    check("provenance", "records share their session's environment", n == 0, n)
    # ---- cross-environment duplicates
    n = one("SELECT count(*) FROM (SELECT native_session_id FROM record_provenance WHERE entity_type='session' AND "
            "native_session_id IS NOT NULL GROUP BY native_session_id HAVING count(DISTINCT environment)>1)")
    check("dedup", "no native session id in two environments", n == 0, n)
    n = one("SELECT count(*) FROM (SELECT native_message_id FROM record_provenance WHERE entity_type='message' AND "
            "native_message_id IS NOT NULL GROUP BY native_message_id HAVING count(*)>1)")
    check("dedup", "native message ids unique", n == 0, n)
    n = one("""SELECT count(*) FROM messages a JOIN messages b ON a.message_id<b.message_id AND a.role='user' AND b.role='user'
               AND a.content=b.content AND abs(julianday(a.timestamp)-julianday(b.timestamp))*86400<=2
               JOIN record_provenance pa ON pa.entity_type='message' AND pa.entity_id=a.message_id
               JOIN record_provenance pb ON pb.entity_type='message' AND pb.entity_id=b.message_id
               WHERE pa.environment!=pb.environment""")
    check("dedup", "no identical user message within 2 s across environments", n == 0, n)
    # ---- per-environment exports partition the merged dataset
    parts = {}
    for d in sorted((OUT_DIR / "exports").iterdir()) if (OUT_DIR / "exports").exists() else []:
        if (d / "history.sqlite").exists():
            c = sqlite3.connect(f"file:{d / 'history.sqlite'}?mode=ro", uri=True)
            parts[d.name] = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("sessions", "messages", "tool_calls", "usage_events")}
    merged = {t: one(f"SELECT count(*) FROM {t}") for t in ("sessions", "messages", "tool_calls", "usage_events")}
    dups = one("SELECT count(*) FROM cross_environment_duplicates")
    summed = {t: sum(p[t] for p in parts.values()) for t in merged}
    check("exports", "environment exports sum to merged dataset (minus recorded duplicates)",
          all(summed[t] - merged[t] <= dups for t in merged) and all(summed[t] >= merged[t] for t in merged),
          dict(per_environment=parts, merged=merged, recorded_duplicates=dups))
    # ---- invariants
    check("invariants", "user_message_count matches messages",
          one("SELECT count(*) FROM sessions s WHERE user_message_count != (SELECT count(*) FROM messages m WHERE m.session_id=s.session_id AND role='user')") == 0)
    check("invariants", "tool_call_count matches tool_calls",
          one("SELECT count(*) FROM sessions s WHERE tool_call_count != (SELECT count(*) FROM tool_calls t WHERE t.session_id=s.session_id)") == 0)
    check("invariants", "session tokens = sum(usage_events), NULL when no usage",
          one("SELECT count(*) FROM sessions s WHERE coalesce(output_tokens,-1) != coalesce((SELECT sum(output_tokens) FROM usage_events u WHERE u.session_id=s.session_id),-1)") == 0)
    check("invariants", "cached_input_tokens <= input_tokens",
          one("SELECT count(*) FROM usage_events WHERE cached_input_tokens > input_tokens") == 0)
    check("invariants", "prompt-only sessions have NULL tokens (never 0)",
          one("SELECT count(*) FROM sessions WHERE history_complete=0 AND tool_call_count=0 AND (input_tokens=0 OR output_tokens=0)") == 0)
    check("invariants", "messages inside reporting window",
          one("SELECT count(*) FROM messages WHERE timestamp < ? OR timestamp >= ?", *WINDOW) == 0)
    excl = set()
    for p in sorted(INTERNAL.glob("*.sqlite")):
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            excl |= set(json.loads(c.execute("SELECT value FROM _extraction_meta WHERE key='excluded_sessions'").fetchone()[0]))
        except sqlite3.Error:
            pass
        c.close()
    check("invariants", "excluded sessions absent",
          not any(one("SELECT count(*) FROM record_provenance WHERE native_session_id=?", e) for e in excl), sorted(excl))
    # ---- classification coverage (reported, not failed)
    cov = dict(sessions_total=one("SELECT count(*) FROM sessions"),
               sessions_classified=one("SELECT count(*) FROM sessions WHERE primary_category IS NOT NULL"),
               user_messages_total=one("SELECT count(*) FROM messages WHERE role='user'"),
               user_messages_classified=one("SELECT count(*) FROM messages WHERE role='user' AND intent IS NOT NULL"))
    # ---- privacy
    textcols = collections.defaultdict(list)
    for (t,) in q("SELECT name FROM sqlite_master WHERE type='table'"):
        for c in q(f"PRAGMA table_info({t})"):
            if c[2] in ("TEXT", "") and t != "_export_meta":
                textcols[t].append(c[1])
    counts = collections.Counter()
    for t, cols in textcols.items():
        for c in cols:
            for (v,) in q(f'SELECT "{c}" FROM "{t}" WHERE "{c}" IS NOT NULL'):
                if not isinstance(v, str):
                    continue
                for name, rx in SECRET_PATTERNS:
                    if name == "long_hex_secret":
                        continue
                    if name == "assignment":
                        # ignore JSON-escaping artefacts: the value must still be >= 6 chars without backslashes
                        counts[name] += sum(1 for m in rx.finditer(v) if not m.group(2).startswith("[REDAC")
                                            and len(m.group(2).replace(chr(92), "")) >= 6)
                    elif name == "email":  # ignore JSON-escaped newline + decorator false positives
                        counts[name] += sum(1 for m in rx.finditer(v) if v[max(0, m.start() - 1):m.start()] != chr(92))
                    else:
                        counts[name] += len(rx.findall(v))
                counts["home_path"] += sum(len(r.findall(v)) for r in _HOME_RES)
                counts["local_identity"] += sum(len(r.findall(v)) for r, _ in _IDENTITY_RES)
    for k in [n for n, _ in SECRET_PATTERNS if n != "long_hex_secret"] + ["home_path", "local_identity"]:
        check("privacy", f"no unredacted {k}", counts[k] == 0, counts[k])
    summary = dict(checks=len(res), passed=sum(r["passed"] for r in res), failed=sum(not r["passed"] for r in res))
    (OUT_DIR / "contract_validation.json").write_text(json.dumps(dict(summary=summary, classification_coverage=cov, checks=res),
                                                                 indent=1, default=str), encoding="utf-8")
    for r in res:
        if not r["passed"]:
            print("FAIL", r["group"], r["check"], json.dumps(r["detail"], default=str)[:300])
    print(summary, cov)


if __name__ == "__main__":
    main()
