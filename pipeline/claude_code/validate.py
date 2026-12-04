"""Validate one internal staging DB (one environment): integrity, privacy, and agreement with a diverse sample
of raw sources. The raw-source checks re-read the original files with deliberately simple logic that is
independent from extract.py.

    python -I pipeline/claude_code/validate.py --db <internal/env.sqlite> [--claude-dir <dir>] --out <json>
"""
from __future__ import annotations

import collections
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, INTERNAL, SECRET_PATTERNS, YEAR, _HOME_RES, claude_dirs, in_year, parse_ts  # noqa: E402

TAX = json.load(open(HERE / "taxonomy_internal.json", encoding="utf-8"))


def ids(key):
    v = TAX[key]
    return {x["id"] if isinstance(x, dict) else x for x in v}


def main(db_path=None, claude_dir=None, out_path=None):
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    q = lambda s, *a: db.execute(s, a).fetchall()
    one = lambda s, *a: db.execute(s, a).fetchone()[0]
    res = dict(integrity=[], privacy=[], samples=[], summary={})

    def check(group, name, ok, detail=None):
        res[group].append(dict(check=name, passed=bool(ok), detail=detail))

    # ------------------------------------------------ integrity
    check("integrity", "foreign_key_check", not q("PRAGMA foreign_key_check"))
    for table, col in (("sessions", "session_id"), ("messages", "message_id"), ("tool_calls", "tool_call_id"),
                       ("usage_events", "usage_event_id")):
        bad = one(f"SELECT count(*) FROM {table} WHERE {col} NOT LIKE 'claude_code:%'")
        check("integrity", f"{table}.{col} prefixed 'claude_code:'", bad == 0, bad)
    check("integrity", "platform == claude_code everywhere",
          sum(one(f"SELECT count(*) FROM {t} WHERE platform!='claude_code'") for t in
              ("sessions", "messages", "tool_calls", "usage_events", "source_manifest", "project_aliases")) == 0)
    cats = ids("task_categories")
    enum_checks = [
        ("sessions", "record_completeness", ids("record_completeness")),
        ("sessions", "interface", ids("interfaces")),
        ("sessions", "primary_category", cats),
        ("sessions", "classification_method", ids("classification_methods")),
        ("messages", "message_kind", ids("message_kinds")),
        ("messages", "role", set(TAX["message_roles"])),
        ("messages", "prompt_origin", ids("prompt_origins")),
        ("messages", "category", cats),
        ("messages", "prompt_act", ids("prompt_acts")),
        ("messages", "classification_method", ids("classification_methods")),
        ("tool_calls", "tool_category", ids("tool_categories")),
        ("tool_calls", "status", set(TAX["tool_statuses"])),
        ("session_topics", "topic_id", ids("topics")),
        ("technologies", "technology_type", set(TAX["technology_types"])),
    ]
    for t, c, allowed in enum_checks:
        vals = {r[0] for r in q(f"SELECT DISTINCT {c} FROM {t} WHERE {c} IS NOT NULL")}
        check("integrity", f"{t}.{c} uses taxonomy ids", vals <= allowed, sorted(vals - allowed))
    kinds = {k["id"]: k["is_human_prompt"] for k in TAX["message_kinds"]}
    bad = sum(1 for r in q("SELECT message_kind, is_human_prompt FROM messages") if kinds[r[0]] != r[1])
    check("integrity", "is_human_prompt consistent with message_kind", bad == 0, bad)
    bad = one("SELECT count(*) FROM messages WHERE is_human_prompt=1 AND (role!='user' OR is_subagent=1)")
    check("integrity", "no tool results / subagent prompts counted as human", bad == 0, bad)
    bad = one("SELECT count(*) FROM sessions s WHERE human_prompt_count != "
              "(SELECT count(*) FROM messages m WHERE m.session_id=s.session_id AND m.is_human_prompt=1)")
    check("integrity", "sessions.human_prompt_count matches messages", bad == 0, bad)
    bad = one("SELECT count(*) FROM sessions WHERE record_completeness='prompt_only' AND "
              "(input_tokens_uncached IS NOT NULL OR output_tokens IS NOT NULL OR assistant_message_count IS NOT NULL)")
    check("integrity", "prompt-only sessions have NULL (not zero) tokens/assistant counts", bad == 0, bad)
    bad = one("SELECT count(*) FROM (SELECT message_id FROM usage_events GROUP BY message_id HAVING count(*)>1)")
    check("integrity", "at most one usage event per assistant message", bad == 0, bad)
    bad = one("SELECT count(*) FROM usage_events WHERE total_input_tokens != "
              "input_tokens_uncached + cache_read_tokens + cache_write_tokens")
    check("integrity", "total_input_tokens = uncached + cache_read + cache_write", bad == 0, bad)
    bad = one("SELECT count(*) FROM sessions s WHERE output_tokens != (SELECT sum(output_tokens) FROM usage_events u "
              "WHERE u.session_id=s.session_id)")
    check("integrity", "session output_tokens == sum(usage_events)", bad == 0, bad)
    bad = one("SELECT count(*) FROM tool_calls t WHERE NOT EXISTS (SELECT 1 FROM messages m WHERE m.message_id=t.message_id "
              "AND m.role='assistant')")
    check("integrity", "every tool call linked to an assistant message", bad == 0, bad)
    bad = one("SELECT count(*) FROM tool_calls t WHERE result_message_id IS NOT NULL AND NOT EXISTS "
              "(SELECT 1 FROM messages m WHERE m.message_id=t.result_message_id AND m.message_kind='tool_result')")
    check("integrity", "tool results linked to tool_result messages", bad == 0, bad)
    # duplicate human prompts between history and transcript within 15 min with identical text head
    dup = one("""SELECT count(*) FROM messages a JOIN messages b ON a.session_id=b.session_id
                 AND a.message_id<b.message_id AND a.is_human_prompt=1 AND b.is_human_prompt=1
                 AND a.source_type!=b.source_type AND 'prompt_history' IN (a.source_type, b.source_type)
                 AND substr(a.text,1,80)=substr(b.text,1,80)
                 AND abs(julianday(a.timestamp)-julianday(b.timestamp))*86400 < 900""")
    check("integrity", "no prompt double-counted across prompt history and transcript", dup == 0, dup)
    out_year = one("SELECT count(*) FROM messages WHERE substr(timestamp_local,1,4)!=?", str(YEAR))
    check("integrity", f"all messages inside {YEAR} (local time)", out_year == 0, out_year)
    excl = json.loads(one("SELECT value FROM _extraction_meta WHERE key='excluded_sessions'"))
    leak = sum(one("SELECT count(*) FROM sessions WHERE source_session_id=?", e) for e in excl)
    check("integrity", "excluded sessions absent", leak == 0, len(excl))
    # (semantic classification is validated at contract level: scripts/validate_contract.py)

    # ------------------------------------------------ privacy
    text_cols = [("messages", "text"), ("sessions", "title"), ("sessions", "summary"), ("tool_calls", "input_summary"),
                 ("claude_code_subagents", "description"), ("projects", "root_path"), ("project_aliases", "alias"),
                 ("source_manifest", "source_path"), ("claude_code_message_ext", "cwd")]
    for name, rx in SECRET_PATTERNS:
        if name in ("long_hex_secret",):
            continue
        n = 0
        for t, c in text_cols:
            for (v,) in q(f"SELECT {c} FROM {t} WHERE {c} IS NOT NULL"):
                if name == "assignment":
                    n += sum(1 for m in rx.finditer(v) if not m.group(2).startswith("[REDAC"))
                else:
                    n += len(rx.findall(v))
        check("privacy", f"no unredacted {name}", n == 0, n)
    n = 0
    for t, c in text_cols:
        for (v,) in q(f"SELECT {c} FROM {t} WHERE {c} IS NOT NULL"):
            n += sum(len(r.findall(v)) for r in _HOME_RES)
    check("privacy", "no absolute home-directory paths", n == 0, n)
    from common import _IDENTITY_RES
    n = 0
    for t, c in text_cols:
        for (v,) in q(f"SELECT {c} FROM {t} WHERE {c} IS NOT NULL"):
            n += sum(len(r.findall(v)) for r, _ in _IDENTITY_RES)
    check("privacy", "no local username / hostname / git identity", n == 0, n)
    thinking_cols = [r[1] for r in q("PRAGMA table_info(messages)") if "thinking" in r[1] or "reasoning_text" in r[1]]
    check("privacy", "hidden reasoning text not stored", not thinking_cols)
    big = one("SELECT count(*) FROM messages WHERE message_kind='tool_result' AND text IS NOT NULL")
    check("privacy", "tool result contents not stored", big == 0, big)

    # ------------------------------------------------ raw-source samples
    cdirs = claude_dirs()
    cdir = Path(claude_dir) if claude_dir else (cdirs[0] if cdirs else None)
    if cdir is None or not cdir.exists():
        allp = [c["passed"] for g in ("integrity", "privacy") for c in res[g]]
        res["summary"] = dict(checks=len(allp), passed=sum(allp), failed=len(allp) - sum(allp), samples="no source dir")
        Path(out_path).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        print(res["summary"])
        return
    srcs = {r["source_session_id"]: r for r in q("SELECT * FROM sessions WHERE source_session_id IS NOT NULL")}
    pick = {}

    def pick_one(label, sqlq):
        for r in db.execute(sqlq.replace(" LIMIT 1", " LIMIT 10")):
            if r[0] and r[0] not in pick.values():
                pick[label] = r[0]
                return
    pick_one("longest_session", "SELECT source_session_id FROM sessions WHERE record_completeness!='prompt_only' "
                                "ORDER BY assistant_message_count DESC LIMIT 1")
    pick_one("most_subagents", "SELECT source_session_id FROM sessions ORDER BY subagent_count DESC LIMIT 1")
    pick_one("most_tool_errors", "SELECT source_session_id FROM sessions ORDER BY tool_error_count DESC LIMIT 1")
    pick_one("compaction", "SELECT source_session_id FROM sessions WHERE compaction_count>0 ORDER BY compaction_count DESC LIMIT 1")
    pick_one("fork_child", "SELECT substr(session_id,13) FROM claude_code_session_links WHERE link_type='shared_ancestor_fork' LIMIT 1")
    pick_one("fork_parent", "SELECT substr(related_session_id,13) FROM claude_code_session_links WHERE link_type='shared_ancestor_fork' LIMIT 1")
    pick_one("desktop", "SELECT source_session_id FROM sessions WHERE interface='desktop' ORDER BY human_prompt_count DESC LIMIT 1")
    pick_one("sdk_app", "SELECT source_session_id FROM sessions WHERE interface='sdk' ORDER BY human_prompt_count DESC LIMIT 1")
    pick_one("partial", "SELECT source_session_id FROM sessions WHERE record_completeness='partial_transcript' LIMIT 1")
    pick_one("short_cli", "SELECT source_session_id FROM sessions WHERE interface='cli' AND human_prompt_count BETWEEN 1 AND 3 LIMIT 1")
    pick_one("prompt_only_largest", "SELECT source_session_id FROM sessions WHERE record_completeness='prompt_only' "
                                    "ORDER BY human_prompt_count DESC LIMIT 1")
    pick_one("prompt_only_oldest", "SELECT source_session_id FROM sessions WHERE record_completeness='prompt_only' "
                                   "ORDER BY started_at LIMIT 1")
    pick_one("prompt_only_with_missing_paste", "SELECT s.source_session_id FROM claude_code_missing_pastes p JOIN messages m "
                                               "USING(message_id) JOIN sessions s USING(session_id) LIMIT 1")
    hist = []
    if (cdir / "history.jsonl").exists():
        for l in open(cdir / "history.jsonl", encoding="utf-8", errors="replace"):
            try:
                hist.append(json.loads(l))
            except json.JSONDecodeError:
                pass
    for label, native in pick.items():
        res["samples"].append(sample_check(db, cdir, label, native, srcs.get(native), hist))
    allp = [c["passed"] for g in ("integrity", "privacy") for c in res[g]] + [s["passed"] for s in res["samples"]]
    res["summary"] = dict(checks=len(allp), passed=sum(allp), failed=len(allp) - sum(allp))
    Path(out_path or INTERNAL / "validation.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    for g in ("integrity", "privacy"):
        for c in res[g]:
            if not c["passed"]:
                print("FAIL", g, c["check"], c["detail"])
    for s in res["samples"]:
        print("PASS" if s["passed"] else "FAIL", "sample", s["label"], s["diffs"] or "")
    print(res["summary"])


def sample_check(db, cdir, label, native, srow, hist):
    """Independent recount from the raw JSONL for one session."""
    S = f"claude_code:{native}"
    files = list((cdir / "projects").glob(f"*/{native}.jsonl")) + list((cdir / "projects").glob(f"*/{native}/subagents/*.jsonl"))
    expect, got, diffs = {}, {}, {}
    one = lambda s, *a: db.execute(s, a).fetchone()[0]
    if files:
        api_ids, tool_ids, err_ids, out_tok, humans, uuids = set(), set(), set(), {}, 0, set()
        for f in files:
            sub = "subagents" in f.parts
            for line in open(f, encoding="utf-8", errors="replace"):
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("sessionId") not in (None, native):
                    continue
                if r.get("uuid") in uuids:
                    continue
                uuids.add(r.get("uuid"))
                t = r.get("type")
                if t == "assistant":
                    m = r["message"]
                    if m.get("model") == "<synthetic>":
                        continue
                    api_ids.add(m.get("id"))
                    if m.get("usage"):
                        out_tok[m.get("id")] = m["usage"].get("output_tokens")
                    for b in m.get("content") or []:
                        if b.get("type") in ("tool_use", "server_tool_use"):
                            tool_ids.add(b["id"])
                elif t == "user":
                    c = r["message"]["content"]
                    if isinstance(c, list):
                        for b in c:
                            if b.get("type") == "tool_result" and b.get("is_error"):
                                err_ids.add(b.get("tool_use_id"))
                    if not sub and (r.get("origin") or {}).get("kind") == "human" and not r.get("isMeta"):
                        humans += 1
                elif t == "attachment" and not sub:
                    a = r.get("attachment") or {}
                    if a.get("type") == "queued_command" and a.get("commandMode") == "prompt" and \
                            (a.get("origin") or {}).get("kind") == "human":
                        humans += 1
        # files owned by another session (fork) share ancestors: compare against union of both sessions
        expect.update(assistant_messages=len(api_ids), tool_calls=len(tool_ids),
                      output_tokens=sum(v for v in out_tok.values() if v))
        fork = one("SELECT count(*) FROM claude_code_session_links WHERE session_id=? AND link_type='shared_ancestor_fork'", S)
        if fork:
            parent = db.execute("SELECT related_session_id FROM claude_code_session_links WHERE session_id=?", (S,)).fetchone()[0]
            ss = (S, parent)
        else:
            ss = (S,)
        ph = ",".join("?" * len(ss))
        got.update(
            assistant_messages=one(f"SELECT count(*) FROM messages m JOIN claude_code_message_ext e USING(message_id) "
                                   f"WHERE m.session_id IN ({ph}) AND m.message_kind='assistant_response' AND "
                                   f"e.api_message_id IN ({','.join('?' * len(api_ids))})", *ss, *api_ids) if api_ids else 0,
            tool_calls=one(f"SELECT count(*) FROM tool_calls WHERE tool_call_id IN ({','.join('?' * len(tool_ids))})",
                           *[f"claude_code:{t}" for t in tool_ids]) if tool_ids else 0,
            output_tokens=one(f"SELECT coalesce(sum(output_tokens),0) FROM usage_events WHERE usage_event_id IN "
                              f"({','.join('?' * len(out_tok))})", *[f"claude_code:usage:{k}" for k in out_tok]) if out_tok else 0)
        expect["tool_errors"] = len(err_ids)
        # is_error results become 'error', or 'interrupted' when the user rejected/interrupted the call
        got["tool_errors"] = one(f"SELECT count(*) FROM tool_calls WHERE status IN ('error','interrupted') AND tool_call_id IN "
                                 f"({','.join('?' * len(err_ids))})", *[f"claude_code:{t}" for t in err_ids]) if err_ids else 0
        if humans:  # newer format records origin.kind=='human'; DB may hold more (sdk/desktop/history-only)
            expect["human_prompts_with_origin_human(min)"] = humans
            got["human_prompts_with_origin_human(min)"] = one(f"SELECT count(*) FROM messages WHERE session_id IN ({ph}) AND "
                                                               "is_human_prompt=1 AND source_type!='prompt_history'", *ss)
    else:
        n = sum(1 for h in hist if h.get("sessionId") == native and in_year(parse_ts(h.get("timestamp")))
                and not str(h.get("display", "")).strip().startswith(("/", "!")))
        nc = sum(1 for h in hist if h.get("sessionId") == native and in_year(parse_ts(h.get("timestamp"))))
        expect.update(history_entries=nc, history_non_command_entries=n)
        got.update(history_entries=one("SELECT count(*) FROM messages WHERE session_id=?", S),
                   history_non_command_entries=one("SELECT count(*) FROM messages WHERE session_id=? AND message_kind='human_prompt'", S))
        if label == "prompt_only_with_missing_paste":
            expect["missing_pastes_recorded(min)"] = 1
            got["missing_pastes_recorded(min)"] = one("SELECT count(*) FROM claude_code_missing_pastes p JOIN messages m "
                                                      "USING(message_id) WHERE m.session_id=?", S)
    for k in expect:
        e, g = expect[k], got.get(k)
        ok = (g >= e) if k.endswith("(min)") else (g == e)
        if not ok:
            diffs[k] = dict(expected=e, got=g)
    return dict(label=label, session_id=S, completeness=srow["record_completeness"] if srow else None,
                files=len(files), expected=expect, got=got, diffs=diffs, passed=not diffs)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="extraction-level validation of one internal DB against its raw sources")
    ap.add_argument("--db", required=True)
    ap.add_argument("--claude-dir")
    ap.add_argument("--out")
    a = ap.parse_args()
    main(a.db, a.claude_dir, a.out or str(Path(a.db).with_suffix(".validation.json")))
