"""Map one internal extraction DB (one environment) onto the shared contract (spec/schema.sql).

    python -I pipeline/claude_code/to_contract.py <ws>/claude_code/internal/windows.sqlite <ws>/claude_code/exports/windows

Output folder: history.sqlite + the eleven contract CSVs + record_provenance.csv + extensions/*.csv.
Contract tables/columns come from spec/schema.json, shared with the Codex pipeline. Semantic fields
(summary, categories, intents...) stay NULL here; pipeline/labels/apply_labels.py fills them later.
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLATFORM, SPEC_DIR, parse_ts, redact  # noqa: E402
from repo_identity import project_id  # noqa: E402
import technology as TECHNOLOGY  # noqa: E402

PARSER_VERSION = "claude_code-2.0.0"
SCHEMAS = {t: list(v["columns"]) for t, v in json.loads((SPEC_DIR / "schema.json").read_text(encoding="utf-8"))["tables"].items()}

PROVENANCE_COLS = ["entity_type", "entity_id", "session_id", "platform", "environment", "wsl_distribution",
                   "source_root", "native_session_id", "native_message_id", "source_file"]
USER_KINDS = {"human_prompt": "user", "human_command": "user", "subagent_prompt": "subagent",
              "automated_prompt": "automated"}


def fingerprint(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def session_fingerprint(msgs) -> str:
    return fingerprint("\n".join(m["message_id"] + ":" + fingerprint(m["content"]) for m in msgs))


def ts_contract(v: str | None) -> str | None:
    d = parse_ts(v)
    return d.strftime("%Y-%m-%dT%H:%M:%S.%fZ") if d else None


def native_of(internal_id: str) -> str:
    return internal_id.split(":", 1)[1] if internal_id.startswith(PLATFORM + ":") else internal_id


def cid(kind: str, internal_id: str) -> str:
    return f"{PLATFORM}:{kind}:{native_of(internal_id)}"


# ------------------------------------------------------------------ tool categories (Codex taxonomy)
SHELL_TOOLS = {"Bash", "PowerShell", "BashOutput", "Monitor", "KillShell", "KillBash"}


def tool_category(name: str, args: str) -> str:
    a = (args or "").lower()
    if name in ("Agent", "Task", "SendMessage", "Workflow"):
        return "subagent"
    if name in ("Edit", "MultiEdit", "NotebookEdit"):
        return "file_edit"
    if name == "Write":
        return "file_write"
    if name in ("Read", "NotebookRead", "View"):
        return "file_read"
    if name in ("Grep", "Glob", "LS", "ToolSearch"):
        return "search"
    if name in ("WebSearch", "WebFetch"):
        return "web_access"
    if name in SHELL_TOOLS:  # same command patterns as the Codex pipeline
        if re.search(r"\bgit\s+(status|diff|log|show|add|commit|merge|push|fetch|branch|switch|worktree|rev-parse|pull)", a):
            return "git"
        if re.search(r"\b(pytest|unittest|npm (?:run )?test|cargo test|jest|vitest)\b", a):
            return "testing"
        if re.search(r"\b(gcloud run deploy|terraform apply|eas build|vercel deploy)\b", a):
            return "deployment"
        if re.search(r"\b(rg|grep|findstr)\b", a):
            return "search"
        if re.search(r"\b(get-content|cat|head|sed -n)\b", a):
            return "file_read"
        return "shell_execution"
    if name.startswith("mcp__"):
        n = name.lower()
        if any(s in n for s in ("chrome", "browser", "playwright", "computer", "fetch")):
            return "web_access"
        if any(s in n for s in ("supabase", "neon", "sql", "database")):
            return "database"
        if "deploy" in n:
            return "deployment"
        return "external_api"
    return "other"


def tool_status(name, ext):
    if ext is None or ext["result_is_error"] is None:
        return None, None
    if ext["result_is_error"]:
        return "error", ("interrupted_or_rejected" if ext["interrupted"] else "tool_error")
    if ext["interrupted"]:
        return "error", "interrupted_or_rejected"
    # Claude Code marks a non-zero shell exit as is_error, so a clean shell result is an explicit success.
    if name in SHELL_TOOLS:
        return "success", None
    return "returned", None


def source_type_of(kind: str) -> str:
    return {"transcript": "transcript", "subagent_transcript": "subagent_transcript", "prompt_history": "prompt_history",
            "paste_cache": "paste_cache", "aggregate_stats": "aggregate_stats"}.get(kind, kind)


def build(internal: Path, out_dir: Path):
    src = sqlite3.connect(f"file:{internal}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    q = lambda s, *a: src.execute(s, a).fetchall()
    env = dict(q("SELECT key, value FROM claude_code_environment"))
    environment, distro, root = env.get("environment", "unknown"), env.get("wsl_distribution") or None, env.get("source_root")
    ext = {r["message_id"]: r for r in q("SELECT * FROM claude_code_message_ext")}
    tex = {r["tool_call_id"]: r for r in q("SELECT * FROM claude_code_tool_ext")}
    repo = {r["session_id"]: r for r in q("SELECT * FROM claude_code_session_repo")}
    sess_int = {r["session_id"]: r for r in q("SELECT * FROM sessions")}
    data = {t: [] for t in SCHEMAS}
    prov = []
    ext_tables = collections.defaultdict(list)

    def provenance(etype, eid, session_internal, native_msg, srcfile):
        prov.append(dict(entity_type=etype, entity_id=eid, session_id=cid("session", session_internal),
                         platform=PLATFORM, environment=environment, wsl_distribution=distro, source_root=root,
                         native_session_id=(sess_int[session_internal]["source_session_id"]
                                            if session_internal in sess_int else None),
                         native_message_id=native_msg, source_file=srcfile))

    # ---------------- messages (visible text only, like the Codex contract)
    msgs_by_s = collections.defaultdict(list)
    events_by_s = collections.defaultdict(list)
    exported_msg = {}
    tech_records = collections.defaultdict(list)
    for m in q("SELECT * FROM messages ORDER BY timestamp"):
        S = m["session_id"]
        events_by_s[S].append(parse_ts(m["timestamp"]))
        kind = m["message_kind"]
        e = ext.get(m["message_id"])
        srcfile = e["source_file"] if e else None
        if kind in USER_KINDS:
            role = USER_KINDS[kind]
        elif kind == "assistant_response" and m["text"]:
            role = "assistant"
        else:
            ext_tables["claude_code_nonvisible_records"].append(dict(
                message_id=m["message_id"], session_id=cid("session", S), timestamp=ts_contract(m["timestamp"]),
                message_kind=kind, is_subagent=m["is_subagent"], source_file=srcfile))
            continue
        content = m["text"] or ""
        mid = cid("message", m["message_id"])
        row = dict(message_id=mid, session_id=cid("session", S), timestamp=ts_contract(m["timestamp"]), role=role,
                   content=content, word_count=len(content.split()),
                   character_count=m["text_char_count"] if m["text_char_count"] is not None else len(content),
                   model=m["model"] if role == "assistant" else None, source_file=srcfile)
        for c in SCHEMAS["messages"]:
            row.setdefault(c, None)
        data["messages"].append(row)
        msgs_by_s[S].append(row)
        exported_msg[m["message_id"]] = mid
        provenance("message", mid, S, m["source_message_id"] or (e["api_message_id"] if e else None), srcfile)
        ext_tables["claude_code_message_detail"].append(dict(
            message_id=mid, message_kind=kind, prompt_origin=m["prompt_origin"], source_type=m["source_type"],
            is_subagent=m["is_subagent"], agent_id=m["agent_id"], text_truncated=m["text_truncated"],
            image_count=m["image_count"], pasted_content_status=m["pasted_content_status"],
            api_message_id=e["api_message_id"] if e else None))
        if role in ("user", "assistant"):
            tech_records[S].append((content, srcfile))
    # ---------------- tool calls
    tools_by_s = collections.defaultdict(list)
    for t in q("SELECT * FROM tool_calls ORDER BY timestamp"):
        S = t["session_id"]
        e = tex.get(t["tool_call_id"])
        args = e["arguments_redacted"] if e else None
        status, err = tool_status(t["tool_name"], e)
        tid = cid("tool", t["tool_call_id"])
        row = dict(tool_call_id=tid, session_id=cid("session", S), message_id=exported_msg.get(t["message_id"]),
                   timestamp=ts_contract(t["timestamp"]), tool_name=t["tool_name"],
                   tool_category=tool_category(t["tool_name"], args), arguments_redacted=args, status=status,
                   duration_ms=e["duration_ms_explicit"] if e else None,
                   file_paths=e["file_paths"] if e else "[]", error_type=err)
        data["tool_calls"].append(row)
        tools_by_s[S].append(row)
        events_by_s[S].append(parse_ts(t["timestamp"]))
        provenance("tool_call", tid, S, native_of(t["tool_call_id"]), e["source_file"] if e else None)
        if args and t["tool_name"] in SHELL_TOOLS:
            tech_records[S].append((args, e["source_file"] if e else None))
        ext_tables["claude_code_tool_detail"].append(dict(
            tool_call_id=tid, is_subagent=t["is_subagent"], agent_id=t["agent_id"], mcp_server=t["mcp_server"],
            result_char_count=t["result_char_count"], exit_code=e["exit_code"] if e else None,
            invoking_api_message=t["message_id"]))
    # ---------------- usage
    usage_by_s = collections.defaultdict(list)
    for u in q("SELECT * FROM usage_events ORDER BY timestamp"):
        parts = [u["input_tokens_uncached"], u["cache_read_tokens"], u["cache_write_tokens"]]
        total_in = sum(parts) if all(p is not None for p in parts) else None
        e = ext.get(u["message_id"])
        row = dict(usage_event_id=u["usage_event_id"], session_id=cid("session", u["session_id"]),
                   timestamp=ts_contract(u["timestamp"]), model=u["model"], input_tokens=total_in,
                   output_tokens=u["output_tokens"], cached_input_tokens=u["cache_read_tokens"],
                   cache_write_tokens=u["cache_write_tokens"], measurement_type="incremental_response",
                   source_file=e["source_file"] if e else None)
        data["usage_events"].append(row)
        usage_by_s[u["session_id"]].append(row)
        provenance("usage_event", u["usage_event_id"], u["session_id"], u["usage_event_id"].rsplit(":", 1)[-1],
                   row["source_file"])
        ext_tables["claude_code_usage_detail"].append(dict(
            usage_event_id=u["usage_event_id"], input_tokens_uncached=u["input_tokens_uncached"],
            reasoning_tokens=u["reasoning_tokens"], is_subagent=u["is_subagent"], agent_id=u["agent_id"]))
    # ---------------- sessions, projects
    projects, aliases = {}, {}
    for S, s in sess_int.items():
        sid_c = cid("session", S)
        r = repo.get(S)
        key = r["project_key"] if r else "unknown"
        pid = project_id(key)
        times = sorted(t for t in events_by_s.get(S, []) if t) or [parse_ts(s["started_at"]), parse_ts(s["ended_at"])]
        gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
        path = r["cwd"] if r else None
        pname = (r["git_root"] or r["cwd_normalized"] or "").rstrip("/").split("/")[-1] if r else None
        us = usage_by_s.get(S, [])
        ins = [u["input_tokens"] for u in us if u["input_tokens"] is not None]
        outs = [u["output_tokens"] for u in us if u["output_tokens"] is not None]
        found = TECHNOLOGY.extract(tech_records.get(S, []))
        msgs = msgs_by_s.get(S, [])
        srcs = [m["source_file"] for m in msgs if m["source_file"]] + [
            t["source_file"] for t in ext_tables["claude_code_tool_detail"][:0]]
        transcript_src = next((x.split("#")[0] for x in srcs if "/projects/" in x), None)
        row = dict(session_id=sid_c, platform=PLATFORM, started_at=ts_contract(times[0].isoformat()),
                   ended_at=ts_contract(times[-1].isoformat()),
                   duration_minutes=round((times[-1] - times[0]).total_seconds() / 60, 6),
                   active_minutes_estimated=round(sum(min(max(g, 0), 300) for g in gaps) / 60, 6),
                   project_name=pname or None, project_path=path, session_title=s["title"],
                   technologies=json.dumps([f["name"] for f in found], ensure_ascii=False),
                   user_message_count=sum(1 for m in msgs if m["role"] == "user"),
                   assistant_message_count=sum(1 for m in msgs if m["role"] == "assistant"),
                   tool_call_count=len(tools_by_s.get(S, [])),
                   input_tokens=sum(ins) if ins else None, output_tokens=sum(outs) if outs else None,
                   model=s["primary_model"], history_complete=1 if s["record_completeness"] == "full_transcript" else 0,
                   source_file=transcript_src or (srcs[0].split("#")[0] if srcs else None))
        for c in SCHEMAS["sessions"]:
            row.setdefault(c, None)
        data["sessions"].append(row)
        provenance("session", sid_c, S, None, row["source_file"])
        for tech in found:
            tid = f"{PLATFORM}:technology:" + hashlib.sha256(tech["name"].casefold().encode()).hexdigest()[:32]
            data["technologies"].append(dict(technology_id=tid, name=tech["name"], technology_type=tech["technology_type"]))
            ev = dict(tech["evidence"])
            ev["excerpt"] = redact(ev.get("excerpt"))
            data["session_technologies"].append(dict(session_id=sid_c, technology_id=tid,
                                                     evidence=json.dumps(ev, ensure_ascii=False)))
        # project
        p = projects.setdefault(pid, dict(project_id=pid, platform=PLATFORM, canonical_name=pname or key,
                                          description=None, first_seen=row["started_at"], last_seen=row["ended_at"]))
        p["first_seen"] = min(p["first_seen"], row["started_at"])
        p["last_seen"] = max(p["last_seen"], row["ended_at"])
        if r and r["git_remote"]:
            aliases[(pid, r["git_remote"], "git_remote")] = dict(
                project_id=pid, alias=r["git_remote"], alias_type="git_remote",
                evidence="explicit remote in the repository's .git/config", confidence=0.98)
        if path:
            aliases[(pid, path, "working_directory")] = dict(
                project_id=pid, alias=path, alias_type="working_directory",
                evidence=("explicit session cwd linked to Git remote" if r and r["git_remote"] else
                          "explicit session cwd; no Git remote available") + f" ({environment}"
                         + (f":{distro}" if distro else "") + f", {r['cwd_kind'] if r else 'unknown'})",
                confidence=0.98 if r and r["git_remote"] else 1.0)
        if r and r["git_root"] and r["git_root"] != path:
            aliases[(pid, r["git_root"], "working_directory")] = dict(
                project_id=pid, alias=r["git_root"], alias_type="working_directory",
                evidence=f"repository root containing the session cwd ({environment})", confidence=0.95)
        ext_tables["claude_code_session_detail"].append(dict(
            session_id=sid_c, record_completeness=s["record_completeness"], interface=s["interface"],
            parent_session_id=cid("session", s["parent_session_id"]) if s["parent_session_id"] else None,
            git_branch=s["git_branch"], input_tokens_uncached=s["input_tokens_uncached"],
            cache_read_tokens=s["cache_read_tokens"], cache_write_tokens=s["cache_write_tokens"],
            reasoning_tokens=s["reasoning_tokens"], subagent_count=s["subagent_count"],
            compaction_count=s["compaction_count"], human_prompt_count_internal=s["human_prompt_count"],
            cwd_kind=r["cwd_kind"] if r else None, project_key=key, project_resolution=r["resolution"] if r else None))
    data["projects"] = list(projects.values())
    data["project_aliases"] = list(aliases.values())
    data["technologies"] = list({t["technology_id"]: t for t in data["technologies"]}.values())
    # ---------------- session_models
    for r in q("SELECT session_id, model, first_used_at, last_used_at FROM session_models"):
        data["session_models"].append(dict(session_id=cid("session", r["session_id"]), model=r["model"],
                                           first_seen=ts_contract(r["first_used_at"]), last_seen=ts_contract(r["last_used_at"])))
    # ---------------- source manifest
    for m in q("SELECT * FROM source_manifest"):
        status = "processed" if m["included"] else ("excluded" if m["exclusion_reason"] else "not_ingested")
        if not m["included"] and (m["exclusion_reason"] or "").startswith("no records in year"):
            status = "outside_period"
        data["source_manifest"].append(dict(
            source_file=m["source_path"], source_type=source_type_of(m["source_kind"]), file_hash=m["sha256"],
            parser_version=PARSER_VERSION, ingestion_status=status, record_count=m["record_count"],
            earliest_timestamp=ts_contract(m["first_timestamp"]) if m["first_timestamp"] and "T" in m["first_timestamp"] else m["first_timestamp"],
            latest_timestamp=ts_contract(m["last_timestamp"]) if m["last_timestamp"] and "T" in m["last_timestamp"] else m["last_timestamp"],
            error_count=m["parse_error_count"],
            notes=json.dumps({k: m[k] for k in ("exclusion_reason", "completeness", "file_size_bytes", "modified_at")
                              if m[k] is not None} | {"environment": environment, "wsl_distribution": distro},
                             ensure_ascii=False)))
    # ---------------- extension passthrough
    for t, sel in (("claude_code_subagents", "SELECT * FROM claude_code_subagents"),
                   ("claude_code_session_links", "SELECT * FROM claude_code_session_links"),
                   ("claude_code_missing_pastes", "SELECT * FROM claude_code_missing_pastes"),
                   ("claude_code_daily_stats", "SELECT * FROM claude_code_daily_stats"),
                   ("claude_code_daily_model_tokens", "SELECT * FROM claude_code_daily_model_tokens")):
        for r in q(sel):
            d = dict(r)
            for k in ("session_id", "related_session_id"):
                if d.get(k):
                    d[k] = cid("session", d[k])
            if d.get("message_id"):
                d["message_id"] = exported_msg.get(d["message_id"], cid("message", d["message_id"]))
            if d.get("parent_tool_call_id"):
                d["parent_tool_call_id"] = cid("tool", d["parent_tool_call_id"])
            ext_tables[t].append(d)
    meta = dict(environment=environment, wsl_distribution=distro, source_root=root,
                extraction=dict(q("SELECT key, value FROM _extraction_meta")))
    write(out_dir, data, prov, ext_tables, meta)
    return data, prov, ext_tables, meta


CONTRACT_DDL = None


def contract_ddl() -> str:
    global CONTRACT_DDL
    if CONTRACT_DDL is None:
        CONTRACT_DDL = (SPEC_DIR / "schema.sql").read_text(encoding="utf-8")
    return CONTRACT_DDL


PROVENANCE_DDL = """CREATE TABLE record_provenance ("entity_type" TEXT,"entity_id" TEXT,"session_id" TEXT,"platform" TEXT,
"environment" TEXT,"wsl_distribution" TEXT,"source_root" TEXT,"native_session_id" TEXT,"native_message_id" TEXT,
"source_file" TEXT,PRIMARY KEY (entity_type,entity_id));
CREATE INDEX ix_record_provenance_session ON record_provenance(session_id);"""


def write(out_dir: Path, data, prov, ext_tables, meta):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "extensions").mkdir(exist_ok=True)
    dbp = out_dir / "history.sqlite"
    if dbp.exists():
        dbp.unlink()
    con = sqlite3.connect(dbp)
    con.executescript(contract_ddl())
    con.executescript(PROVENANCE_DDL)
    order = ["projects", "sessions", "messages", "tool_calls", "project_aliases", "technologies",
             "session_technologies", "session_topics", "session_models", "usage_events", "source_manifest"]
    for t in order:
        cols = SCHEMAS[t]
        con.executemany(f'INSERT OR IGNORE INTO {t} ({",".join(cols)}) VALUES ({",".join("?" * len(cols))})',
                        [tuple(r.get(c) for c in cols) for r in data[t]])
        write_csv(out_dir / f"{t}.csv", cols, data[t])
    con.executemany(f'INSERT OR IGNORE INTO record_provenance VALUES ({",".join("?" * len(PROVENANCE_COLS))})',
                    [tuple(r[c] for c in PROVENANCE_COLS) for r in prov])
    write_csv(out_dir / "record_provenance.csv", PROVENANCE_COLS, prov)
    for t, rows in ext_tables.items():
        if not rows:
            continue
        cols = list(rows[0].keys())
        con.execute(f'CREATE TABLE {t} ({",".join(chr(34) + c + chr(34) for c in cols)})')
        con.executemany(f'INSERT INTO {t} VALUES ({",".join("?" * len(cols))})', [tuple(r.get(c) for c in cols) for r in rows])
        write_csv(out_dir / "extensions" / f"{t}.csv", cols, rows)
    con.execute("CREATE TABLE _export_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO _export_meta VALUES (?,?)", [(k, json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v)
                                                             for k, v in meta.items()])
    con.commit()
    con.close()


def write_csv(path: Path, cols, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow(["" if r.get(c) is None else r.get(c) for c in cols])


if __name__ == "__main__":
    data, prov, ext, meta = build(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps({t: len(v) for t, v in data.items()} | {"record_provenance": len(prov)}, indent=1))
