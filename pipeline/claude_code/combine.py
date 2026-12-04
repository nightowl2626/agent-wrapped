"""Merge per-environment contract exports into one deduplicated Claude Code dataset.

    python -I pipeline/claude_code/combine.py <ws>/claude_code/exports/windows <ws>/claude_code/exports/wsl-<distro> ...

Duplicate policy (identical prompts are NOT assumed to be duplicates):
  * same native session id in two environments  -> same session; keep the copy with the most records,
    then merge records the other copy has and this one lacks (by native message id)
  * same native message / tool-use / API-response id -> duplicate record, kept once
  * user messages with identical content hash AND timestamp within 2 s AND same native session id
    -> duplicate representation, kept once
  * identical content at other times, or in different sessions -> distinct, reported as
    'same_content_distinct_records' only
Every decision is written to cross_environment_duplicates.
"""
from __future__ import annotations

import collections
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import OUT_DIR, parse_ts  # noqa: E402
from to_contract import PROVENANCE_COLS, SCHEMAS, write  # noqa: E402

DUP_COLS = ["entity_type", "kept_id", "kept_environment", "dropped_id", "dropped_environment", "match_basis", "action"]


def load(d: Path):
    con = sqlite3.connect(f"file:{d / 'history.sqlite'}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    tables = {t: [dict(r) for r in con.execute(f"SELECT * FROM {t}")] for t in list(SCHEMAS) + ["record_provenance"]}
    ext = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'claude_code_%'"):
        ext[t] = [dict(r) for r in con.execute(f"SELECT * FROM {t}")]
    meta = {k: v for k, v in con.execute("SELECT key, value FROM _export_meta")}
    env = (meta.get("environment") or "unknown") + (f"-{meta['wsl_distribution']}" if meta.get("wsl_distribution") not in (None, "null", "") else "")
    return env, tables, ext, meta


def h(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def main(dirs):
    envs = [load(Path(d)) for d in dirs]
    # richest environment first so it wins ties
    envs.sort(key=lambda e: -len(e[1]["messages"]))
    out = {t: [] for t in SCHEMAS}
    prov, dups = [], []
    ext = collections.defaultdict(list)
    seen = {k: {} for k in ("session", "message", "tool_call", "usage_event")}
    native_seen = {k: {} for k in ("session", "message", "tool_call", "usage_event")}
    user_keys = {}  # (native_session, content hash) -> [(ts, message_id, env)]
    content_only = collections.defaultdict(set)
    dropped = set()
    summary = collections.Counter()
    for env, t, e, meta in envs:
        pv = {(r["entity_type"], r["entity_id"]): r for r in t["record_provenance"]}

        def native(etype, eid):
            r = pv.get((etype, eid))
            if not r:
                return None
            return r["native_session_id"] if etype == "session" else r["native_message_id"]

        # sessions: identical native id in another environment = same conversation
        for s in t["sessions"]:
            n = native("session", s["session_id"])
            if n and n in native_seen["session"]:
                kept_id, kept_env = native_seen["session"][n]
                dups.append(dict(entity_type="session", kept_id=kept_id, kept_environment=kept_env, dropped_id=s["session_id"],
                                 dropped_environment=env, match_basis="native_session_id", action="merged_records"))
                summary["duplicate_sessions"] += 1
                continue
            if s["session_id"] in seen["session"]:
                dups.append(dict(entity_type="session", kept_id=s["session_id"], kept_environment=seen["session"][s["session_id"]],
                                 dropped_id=s["session_id"], dropped_environment=env, match_basis="identical_session_id",
                                 action="merged_records"))
                continue
            seen["session"][s["session_id"]] = env
            if n:
                native_seen["session"][n] = (s["session_id"], env)
            out["sessions"].append(s)
        for m in t["messages"]:
            n = native("message", m["message_id"])
            key = n or m["message_id"]
            if key in native_seen["message"] or m["message_id"] in seen["message"]:
                kept_id, kept_env = native_seen["message"].get(key, (m["message_id"], seen["message"].get(m["message_id"])))
                dups.append(dict(entity_type="message", kept_id=kept_id, kept_environment=kept_env, dropped_id=m["message_id"],
                                 dropped_environment=env, match_basis="native_message_id", action="dropped_duplicate"))
                dropped.add(("message", m["message_id"]))
                summary["duplicate_messages_native_id"] += 1
                continue
            if m["role"] == "user":
                ns = (pv.get(("message", m["message_id"])) or {}).get("native_session_id")
                ch = h(m["content"])
                ts = parse_ts(m["timestamp"])
                hit = None
                for (ots, oid, oenv) in user_keys.get((ns, ch), []):
                    if ns and oenv != env and ts and ots and abs((ts - ots).total_seconds()) <= 2:
                        hit = (oid, oenv)
                        break
                if hit:
                    dups.append(dict(entity_type="message", kept_id=hit[0], kept_environment=hit[1], dropped_id=m["message_id"],
                                     dropped_environment=env, match_basis="same_native_session+content_sha256+timestamp<=2s",
                                     action="dropped_duplicate"))
                    dropped.add(("message", m["message_id"]))
                    summary["duplicate_messages_content_time"] += 1
                    continue
                user_keys.setdefault((ns, ch), []).append((ts, m["message_id"], env))
                if len(m["content"] or "") >= 20:
                    content_only[ch].add(env)
            seen["message"][m["message_id"]] = env
            native_seen["message"][key] = (m["message_id"], env)
            out["messages"].append(m)
        for etype, table, idcol in (("tool_call", "tool_calls", "tool_call_id"), ("usage_event", "usage_events", "usage_event_id")):
            for r in t[table]:
                if r[idcol] in seen[etype]:
                    dups.append(dict(entity_type=etype, kept_id=r[idcol], kept_environment=seen[etype][r[idcol]],
                                     dropped_id=r[idcol], dropped_environment=env, match_basis=f"native_{etype}_id",
                                     action="dropped_duplicate"))
                    dropped.add((etype, r[idcol]))
                    summary[f"duplicate_{table}"] += 1
                    continue
                seen[etype][r[idcol]] = env
                out[table].append(r)
        for r in t["record_provenance"]:
            if (r["entity_type"], r["entity_id"]) in dropped:
                continue
            if r["entity_type"] == "session" and r["entity_id"] in seen["session"] and seen["session"][r["entity_id"]] != env:
                continue
            prov.append(r)
        for tname in ("session_technologies", "session_topics", "session_models"):
            out[tname] += t[tname]
        for tname, rows in e.items():
            ext[tname] += rows
        out["source_manifest"] += t["source_manifest"]
        out["technologies"] += t["technologies"]
        out["projects"] += t["projects"]
        out["project_aliases"] += t["project_aliases"]
    # identical content seen in more than one environment but not a duplicate under the policy
    same_text = sum(1 for envset in content_only.values() if len(envset) > 1)
    summary["same_content_distinct_records_across_environments"] = same_text
    # projects: same project_id (same git remote / canonical path) from several environments merge
    projects = {}
    for p in out["projects"]:
        q = projects.get(p["project_id"])
        if q is None:
            projects[p["project_id"]] = dict(p)
        else:
            q["first_seen"] = min(q["first_seen"], p["first_seen"])
            q["last_seen"] = max(q["last_seen"], p["last_seen"])
    out["projects"] = list(projects.values())
    out["project_aliases"] = list({(a["project_id"], a["alias"], a["alias_type"]): a for a in out["project_aliases"]}.values())
    out["technologies"] = list({x["technology_id"]: x for x in out["technologies"]}.values())
    for tname, keyf in (("session_technologies", lambda r: (r["session_id"], r["technology_id"])),
                        ("session_topics", lambda r: (r["session_id"], r["topic"])),
                        ("session_models", lambda r: (r["session_id"], r["model"])),
                        ("source_manifest", lambda r: r["source_file"])):
        out[tname] = list({keyf(r): r for r in out[tname] if r["session_id" if "session_id" in r else "source_file"]}.values())
    # keep child rows only for surviving sessions
    keep_s = {s["session_id"] for s in out["sessions"]}
    for tname in ("messages", "tool_calls", "usage_events", "session_technologies", "session_topics", "session_models"):
        out[tname] = [r for r in out[tname] if r["session_id"] in keep_s]
    # projects used in both environments
    env_by_session = {r["entity_id"]: r["environment"] + (f":{r['wsl_distribution']}" if r["wsl_distribution"] else "")
                      for r in prov if r["entity_type"] == "session"}
    session_project = {}
    for env, t, e, meta in envs:
        for d in e.get("claude_code_session_detail", []):
            session_project[d["session_id"]] = d["project_key"]
    proj_envs = collections.defaultdict(set)
    for s in out["sessions"]:
        k = session_project.get(s["session_id"])
        if k:
            proj_envs[k].add(env_by_session.get(s["session_id"], "unknown"))
    shared = sorted(k for k, v in proj_envs.items() if len(v) > 1)
    ext["cross_environment_duplicates"] = dups
    ext["claude_code_projects_by_environment"] = [dict(project_key=k, environments=json.dumps(sorted(v)))
                                                  for k, v in sorted(proj_envs.items())]
    meta = dict(environments=[e[0] for e in envs], duplicate_summary=dict(summary), projects_in_multiple_environments=shared)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write(OUT_DIR, out, prov, ext, meta)
    if not dups:  # keep an (empty) duplicates table so consumers can rely on it
        con = sqlite3.connect(OUT_DIR / "history.sqlite")
        con.execute(f'CREATE TABLE cross_environment_duplicates ({",".join(DUP_COLS)})')
        con.commit()
        con.close()
        (OUT_DIR / "extensions" / "cross_environment_duplicates.csv").write_text(",".join(DUP_COLS) + chr(10), encoding="utf-8")
    print(json.dumps(dict(meta, counts={t: len(v) for t, v in out.items()}), indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
