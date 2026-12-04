"""Write ingestion_report.json and the schema copies (schema.sql, schema.json, taxonomy.json) for the merged
Claude Code dataset. Everything in the report is computed from the data; nothing is hard-coded per machine."""
from __future__ import annotations

import collections
import datetime as dt
import json
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import INTERNAL, OUT_DIR, SPEC_DIR, TZ_NAME, YEAR, YEAR_END, YEAR_START, iso, native_environment  # noqa: E402
from to_contract import PROVENANCE_DDL  # noqa: E402


def env_label(r):
    return r["environment"] + (f":{r['wsl_distribution']}" if r["wsl_distribution"] else "")


def main():
    db = sqlite3.connect(f"file:{OUT_DIR / 'history.sqlite'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    q = lambda s, *a: db.execute(s, a).fetchall()
    disc_p = OUT_DIR / "environment_discovery.json"
    disc = json.loads(disc_p.read_text(encoding="utf-8")) if disc_p.exists() else {"native": {}, "wsl_distributions": []}
    native_env = native_environment()[0]
    sess_env = {r["entity_id"]: env_label(r) for r in q("SELECT * FROM record_provenance WHERE entity_type='session'")}
    msg_env = {r["entity_id"]: env_label(r) for r in q("SELECT * FROM record_provenance WHERE entity_type='message'")}
    detail = {r["session_id"]: dict(r) for r in q("SELECT * FROM claude_code_session_detail")}
    mdetail = {r["message_id"]: dict(r) for r in q("SELECT * FROM claude_code_message_detail")}
    per_env = collections.defaultdict(collections.Counter)
    cover = collections.defaultdict(lambda: dict(transcript=[], prompt=[], prompt_only=[]))
    months = collections.defaultdict(collections.Counter)
    for s in q("SELECT * FROM sessions"):
        e = sess_env.get(s["session_id"], "unknown")
        per_env[e]["sessions"] += 1
        per_env[e][f"sessions_{detail.get(s['session_id'], {}).get('record_completeness')}"] += 1
        per_env[e]["tool_calls"] += s["tool_call_count"] or 0
    for m in q("SELECT message_id, role, timestamp FROM messages"):
        e = msg_env.get(m["message_id"], "unknown")
        per_env[e][f"messages_{m['role']}"] += 1
        st = mdetail.get(m["message_id"], {}).get("source_type")
        if st != "prompt_history":
            cover[e]["transcript"].append(m["timestamp"])
        if m["role"] == "user":
            cover[e]["prompt"].append(m["timestamp"])
            months[e][m["timestamp"][:7]] += 1
            if st == "prompt_history":
                cover[e]["prompt_only"].append(m["timestamp"])
    for u in q("SELECT session_id FROM usage_events"):
        per_env[sess_env.get(u["session_id"], "unknown")]["usage_events"] += 1
    span = lambda v: dict(oldest=min(v, default=None), newest=max(v, default=None))
    date_cov = {e: dict(transcripts=span(c["transcript"]), prompts=span(c["prompt"]),
                        prompt_history_only=span(c["prompt_only"]), user_messages_by_month=dict(sorted(months[e].items())))
                for e, c in cover.items()}
    native_months = set(months.get(native_env, {}))
    filled = sorted({m for e in months if e != native_env for m in months[e]} - native_months)
    dups = [dict(r) for r in q("SELECT * FROM cross_environment_duplicates")]
    meta = {r["key"]: r["value"] for r in q("SELECT key, value FROM _export_meta")}
    dup_summary = json.loads(meta.get("duplicate_summary") or "{}")
    shared = [dict(r) for r in q("SELECT * FROM claude_code_projects_by_environment") if len(json.loads(r["environments"])) > 1]
    # same folder name in several environments without a shared identity: reported, never merged
    by_name = collections.defaultdict(lambda: (set(), set()))
    for s in q("SELECT session_id, project_name FROM sessions WHERE project_name IS NOT NULL"):
        envs, keys = by_name[s["project_name"].casefold()]
        envs.add(sess_env.get(s["session_id"], "unknown"))
        keys.add(detail.get(s["session_id"], {}).get("project_key"))
    shared_keys = {p["project_key"] for p in shared}
    name_candidates = [dict(project_name=n, environments=sorted(envs), distinct_identities=len(keys), merged=False,
                            reason="same folder name but no shared git remote; kept separate")
                       for n, (envs, keys) in by_name.items() if len(envs) > 1 and (not keys & shared_keys or len(keys) > 1)]
    val_p = OUT_DIR / "contract_validation.json"
    val = json.loads(val_p.read_text(encoding="utf-8")) if val_p.exists() else {}
    ext_val = {p.name.replace("validation_", "").replace(".json", ""): json.loads(p.read_text(encoding="utf-8")).get("summary")
               for p in sorted(INTERNAL.glob("validation_*.json"))}
    # retention (read-only) and symlink evidence per history root
    roots = []
    for c in disc.get("native", {}).get("claude", []):
        roots.append(dict(environment=native_env, **{k: c.get(k) for k in ("path", "is_symlink", "cleanupPeriodDays", "transcript_files")}))
    for d in disc.get("wsl_distributions", []):
        for h in d.get("homes", []):
            for c in h.get("claude", []):
                if c.get("exists"):
                    roots.append(dict(environment=f"wsl:{d['name']}", **{k: c.get(k) for k in ("path", "is_symlink", "cleanupPeriodDays", "transcript_files")}))
    symlinked = [r["path"] for r in roots if r.get("is_symlink")]
    verdict = "independent" if not symlinked and not dup_summary.get("duplicate_sessions") else "overlapping (deduplicated)"
    limitations = []
    for e, c in sorted(per_env.items()):
        po = c.get("sessions_prompt_only", 0)
        if po:
            oldest_t = date_cov.get(e, {}).get("transcripts", {}).get("oldest")
            limitations.append(f"{e}: {po} of {c['sessions']} sessions are prompt-only (history.jsonl survives, transcripts were "
                               f"removed by Claude Code's cleanup); oldest surviving transcript record: {oldest_t}.")
    for r in roots:
        if r.get("cleanupPeriodDays") is None:
            limitations.append(f"{r['environment']}: cleanupPeriodDays not set, so Claude Code keeps transcripts ~30 days "
                               "(setting reported only, never modified).")
    for d in disc.get("wsl_distributions", []):
        for n in d.get("notes", []):
            limitations.append(f"wsl:{d['name']}: {n}")
    limitations += [
        "Project identities merge only on an explicit shared git remote; same-named folders without one stay separate "
        "(see project_name_matches_not_merged).",
        "Semantic fields stay NULL until pipeline/labels/apply_labels.py merges reviewed labels.",
        "History stores that are live during extraction (other running sessions) may change after the snapshot."]
    report = dict(
        dataset=f"Agent Wrapped {YEAR} - Claude Code", platform="claude_code",
        contract="spec/schema.sql + spec/taxonomy.json (shared with Codex) + record_provenance + claude_code_* extensions",
        generated_at=iso(dt.datetime.now(dt.timezone.utc)), timezone=TZ_NAME,
        window=dict(start_inclusive=iso(YEAR_START), end_exclusive=iso(YEAR_END)),
        environments=meta.get("environments"), history_roots=roots,
        wsl_discovery=dict(command="wsl.exe -l -q", distributions=[
            dict(name=d["name"], accessible=d.get("accessible"), users_with_history=len(d.get("users", [])), notes=d.get("notes"),
                 custom_config_env=[x for h in d.get("homes", []) for x in h.get("rc_overrides", [])])
            for d in disc.get("wsl_distributions", [])]),
        sharing_assessment=dict(verdict=verdict, symlinked_roots=symlinked, duplicate_summary=dup_summary),
        records_by_environment={e: dict(c) for e, c in per_env.items()},
        months_with_prompts_only_outside_native=filled,
        date_coverage_by_environment=date_cov,
        cross_environment_duplicates=dict(count=len(dups), records=dups[:50], summary=dup_summary,
                                          policy="native ids first; then same native session + identical content + timestamp <=2 s; "
                                                 "identical text at other times is never merged"),
        projects_used_in_multiple_environments=shared,
        project_name_matches_not_merged=name_candidates,
        project_identity_policy=("explicit git remote from the repository's .git/config (/mnt/<drive> paths translated to Windows "
                                 "form) > repository root > working directory; WSL-native paths without remote are keyed "
                                 "'wsl:<distro>:<path>'; a repository at an unscoped folder (home, Downloads, ...) is ignored"),
        classification=val.get("classification_coverage"),
        validation=dict(contract=val.get("summary"), extraction_by_environment=ext_val),
        privacy=["sources opened read-only (SQLite mode=ro; files only read); WSL read through \\\\wsl.localhost",
                 "credential files (.credentials.json, backups) never read; settings only read for cleanupPeriodDays",
                 "home paths -> <HOME>/<WSL_HOME>; user names, hostname, git identity -> placeholders; secrets pattern-redacted",
                 "hidden reasoning and tool outputs never stored"],
        limitations=limitations,
    )
    (OUT_DIR / "ingestion_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    # schema copies: shared contract + provenance + this dataset's extension tables
    ext_tables = [r[0] for r in q("SELECT name FROM sqlite_master WHERE type='table' AND (name LIKE 'claude_code_%' "
                                  "OR name='cross_environment_duplicates') ORDER BY name")]
    ddl = q("SELECT name, sql FROM sqlite_master WHERE type='table' AND name IN (%s)" % ",".join("?" * len(ext_tables)), *ext_tables)
    (OUT_DIR / "schema.sql").write_text(
        "-- Shared contract: copied verbatim from spec/schema.sql\n" + (SPEC_DIR / "schema.sql").read_text(encoding="utf-8") +
        "\n-- Provenance\n" + PROVENANCE_DDL + "\n" + "".join(f"-- extension: {n}\n{s};\n" for n, s in ddl), encoding="utf-8")
    schema = json.loads((SPEC_DIR / "schema.json").read_text(encoding="utf-8"))
    schema["provenance_table"] = dict(record_provenance=dict(columns=[r[1] for r in q("PRAGMA table_info(record_provenance)")],
                                                             primary_key=["entity_type", "entity_id"],
                                                             environment_values=["windows", "wsl", "macos", "linux", "unknown"]))
    schema["extension_tables"] = {t: [r[1] for r in q(f"PRAGMA table_info({t})")] for t in ext_tables}
    (OUT_DIR / "schema.json").write_text(json.dumps(schema, indent=1), encoding="utf-8")
    shutil.copyfile(SPEC_DIR / "taxonomy.json", OUT_DIR / "taxonomy.json")
    print(json.dumps(dict(records_by_environment=report["records_by_environment"], sharing=verdict,
                          duplicates=dup_summary, shared_projects=len(shared), name_candidates=len(name_candidates)),
                     indent=1, default=str))


if __name__ == "__main__":
    main()
