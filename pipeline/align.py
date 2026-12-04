"""Cross-platform alignment of the Claude Code and Codex contract datasets (read-only on both).

    python -I pipeline/align.py

Reads <workspace>/claude_code/history.sqlite and <workspace>/codex/history.sqlite (either may be absent).
Provenance is read from the dataset's record_provenance table, else <dir>/provenance.sqlite, else
<dir>/record_provenance.csv. Writes to <workspace>/shared/:
  project_crosswalk.csv  every (platform, project_id) with a platform-neutral crosswalk_key: 'git:<remote>' when an
                         alias is a Git remote, else the normalized working directory ('wsl:<distro>:<path>' for
                         WSL-native paths). Projects of both platforms sharing a key are the same project.
  alignment_report.json  conformance checks (identical contract columns, taxonomy, vocabularies, id prefixes,
                         timestamps, provenance completeness, privacy), environments per platform, shared projects.
No data is merged: the datasets stay separate and are UNION ALL-compatible table by table.
"""
from __future__ import annotations

import collections
import csv
import json
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "claude_code"))
from common import CFG, SECRET_PATTERNS, SPEC_DIR, _HOME_RES, _IDENTITY_RES  # noqa: E402,F401

TABLES = list(json.loads((SPEC_DIR / "schema.json").read_text(encoding="utf-8"))["tables"])
TAX = json.loads((SPEC_DIR / "taxonomy.json").read_text(encoding="utf-8"))
PROV_COLS = ["entity_type", "entity_id", "session_id", "platform", "environment", "wsl_distribution", "source_root",
             "native_session_id", "native_message_id", "source_file"]
ENVIRONMENTS = {"windows", "wsl", "macos", "linux", "unknown"}
VOCAB = {
    ("messages", "role"): set(TAX["message_roles"]),
    ("tool_calls", "status"): {None, "success", "error", "returned"},
    ("usage_events", "measurement_type"): {"incremental_response", "cumulative_delta", "cumulative_initial",
                                           "incremental_after_counter_reset"},
    ("project_aliases", "alias_type"): {"git_remote", "working_directory"},
}
TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z$")


def norm_path(p):
    p = (p or "").replace("\\", "/").rstrip("/")
    return p.casefold() if re.match(r"^[A-Za-z]:|^<HOME>", p) else p


def load_provenance(ddir: Path, db) -> list[dict] | None:
    if db.execute("SELECT count(*) FROM sqlite_master WHERE name='record_provenance'").fetchone()[0]:
        cur = db.execute("SELECT * FROM record_provenance")
    elif (ddir / "provenance.sqlite").exists():
        cur = sqlite3.connect(f"file:{ddir / 'provenance.sqlite'}?mode=ro", uri=True).execute("SELECT * FROM record_provenance")
    elif (ddir / "record_provenance.csv").exists():
        with open(ddir / "record_provenance.csv", encoding="utf-8") as f:
            return [{k: (v if v != "" else None) for k, v in r.items()} for r in csv.DictReader(f)]
    else:
        return None
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur]


def main():
    res, cw = [], []

    def check(name, ok, detail=None):
        res.append(dict(check=name, passed=bool(ok), detail=detail))

    dbs, provs = {}, {}
    for p in ("claude_code", "codex"):
        f = Path(CFG.dirs[p]) / "history.sqlite"
        if f.exists():
            dbs[p] = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
            provs[p] = load_provenance(f.parent, dbs[p])
    absent = [p for p in ("claude_code", "codex") if p not in dbs]
    if not dbs:
        sys.exit("no dataset found: build pipeline/claude_code and/or pipeline/codex first")
    for p, db in dbs.items():
        tf = Path(CFG.dirs[p]) / "taxonomy.json"
        if tf.exists():
            check(f"{p}: taxonomy.json identical to spec", json.loads(tf.read_text(encoding="utf-8")) == TAX)
    spec_cols = {t: v["columns"] for t, v in json.loads((SPEC_DIR / "schema.json").read_text(encoding="utf-8"))["tables"].items()}
    for t in TABLES:
        for p, db in dbs.items():
            got = [r[1] for r in db.execute(f"PRAGMA table_info({t})")]
            check(f"{p}: {t} columns = spec", got == spec_cols[t], None if got == spec_cols[t] else got)
    for (t, c), allowed in VOCAB.items():
        for p, db in dbs.items():
            vals = {r[0] for r in db.execute(f"SELECT DISTINCT {c} FROM {t}")}
            check(f"{p}: {t}.{c} in shared vocabulary", vals <= allowed, sorted(map(str, vals - allowed)))
    env_counts = {}
    wsl_distros_seen = set()
    session_env = {}
    for p, db in dbs.items():
        tc = {r[0] for r in db.execute("SELECT DISTINCT tool_category FROM tool_calls")}
        check(f"{p}: tool_category in taxonomy", tc <= set(TAX["tool_categories"]), sorted(map(str, tc - set(TAX["tool_categories"]))))
        for t, col, kind in (("sessions", "session_id", "session"), ("messages", "message_id", "message"),
                             ("tool_calls", "tool_call_id", "tool"), ("usage_events", "usage_event_id", "usage"),
                             ("projects", "project_id", "project"), ("technologies", "technology_id", "technology")):
            bad = db.execute(f"SELECT count(*) FROM {t} WHERE {col} NOT LIKE ?", (f"{p}:{kind}:%",)).fetchone()[0]
            check(f"{p}: {t}.{col} = '{p}:{kind}:...'", bad == 0, bad)
        bad = sum(1 for t, c in (("sessions", "started_at"), ("sessions", "ended_at"), ("messages", "timestamp"),
                                 ("tool_calls", "timestamp"), ("usage_events", "timestamp"))
                  for (v,) in db.execute(f"SELECT {c} FROM {t} WHERE {c} IS NOT NULL") if not TS_RE.match(v))
        check(f"{p}: timestamps ISO-8601 UTC 'Z'", bad == 0, bad)
        bad = db.execute("SELECT count(*) FROM sessions WHERE project_path LIKE '%\\%' OR project_path LIKE '/mnt/%'").fetchone()[0]
        check(f"{p}: project_path uses '/' and Windows form for /mnt paths", bad == 0, bad)
        cov = db.execute("SELECT count(*), coalesce(sum(primary_category IS NOT NULL),0) FROM sessions").fetchone()
        mcov = db.execute("SELECT count(*), coalesce(sum(intent IS NOT NULL),0) FROM messages WHERE role='user'").fetchone()
        res.append(dict(check=f"{p}: label coverage (sessions {cov[1]}/{cov[0]}, user messages {mcov[1]}/{mcov[0]})",
                        passed=True, detail="informational"))
        prov = provs.get(p)
        if prov is None:
            check(f"{p}: record_provenance available", False, "no record_provenance table, provenance.sqlite or record_provenance.csv")
        else:
            keys = {(r["entity_type"], r["entity_id"]) for r in prov}
            missing = sum(1 for (x,) in db.execute("SELECT session_id FROM sessions") if ("session", x) not in keys) + \
                sum(1 for (x,) in db.execute("SELECT message_id FROM messages") if ("message", x) not in keys)
            check(f"{p}: every session/message has record_provenance", missing == 0, missing)
            envs = collections.Counter(r["environment"] for r in prov if r["entity_type"] == "session")
            check(f"{p}: environment vocabulary", set(envs) <= ENVIRONMENTS, sorted(map(str, set(envs) - ENVIRONMENTS)))
            check(f"{p}: record_provenance columns", list(prov[0].keys()) == PROV_COLS if prov else True,
                  list(prov[0].keys()) if prov else None)
            env_counts[p] = {}
            for r in prov:
                if r["entity_type"] == "session":
                    lab = r["environment"] + (f":{r['wsl_distribution']}" if r.get("wsl_distribution") else "")
                    env_counts[p][lab] = env_counts[p].get(lab, 0) + 1
                    session_env[(p, r["entity_id"])] = (r["environment"], r.get("wsl_distribution"))
                    if r["environment"] == "wsl" and r.get("wsl_distribution"):
                        wsl_distros_seen.add(r["wsl_distribution"])
        n_id = n_home = 0
        for t in TABLES:
            for c in [r[1] for r in db.execute(f"PRAGMA table_info({t})")]:
                for (v,) in db.execute(f'SELECT "{c}" FROM {t} WHERE typeof("{c}")=\'text\''):
                    n_id += sum(len(r.findall(v)) for r, _ in _IDENTITY_RES)
                    n_home += sum(len(r.findall(v)) for r in _HOME_RES)
        check(f"{p}: no local identity strings", n_id == 0, n_id)
        check(f"{p}: no raw home-directory paths", n_home == 0, n_home)
    only_distro = next(iter(wsl_distros_seen)) if len(wsl_distros_seen) == 1 else "unknown"
    # ---- crosswalk
    for p, db in dbs.items():
        aliases = collections.defaultdict(list)
        for pid, alias, atype in db.execute("SELECT project_id, alias, alias_type FROM project_aliases"):
            aliases[pid].append((atype, alias))
        # working directories used by WSL-native sessions (Linux paths), with their distribution
        wsl_dirs = {}
        for sid, path, src in db.execute("SELECT session_id, project_path, source_file FROM sessions WHERE project_path IS NOT NULL"):
            env, distro = session_env.get((p, sid), (None, None))
            if env is None and (src or "").startswith("<WSL_HOME>"):
                env = "wsl"
            if env == "wsl" and not re.match(r"^[A-Za-z]:", path):
                wsl_dirs[path] = distro or only_distro
        claude_keys = {}
        if p == "claude_code" and db.execute("SELECT count(*) FROM sqlite_master WHERE name='claude_code_session_detail'").fetchone()[0]:
            claude_keys = {r[0]: r[1] for r in db.execute(
                "SELECT s.project_path, d.project_key FROM sessions s JOIN claude_code_session_detail d USING(session_id) "
                "WHERE d.project_key LIKE 'wsl:%'")}
        for pid, name in db.execute("SELECT project_id, canonical_name FROM projects"):
            al = aliases.get(pid, [])
            remotes = sorted(a for t, a in al if t == "git_remote")
            dirs = sorted(a for t, a in al if t == "working_directory")
            if remotes:
                key = "git:" + remotes[0]
            elif dirs:
                d = min(dirs, key=len)
                key = norm_path(d)
                wd = next((x for x in dirs if x in claude_keys), None)
                if wd:
                    key = claude_keys[wd]
                elif d in wsl_dirs and not re.match(r"^[A-Za-z]:", d):
                    key = f"wsl:{wsl_dirs[d]}:{d}"
            else:
                key = f"{p}:unresolved:{pid}"
            cw.append(dict(platform=p, project_id=pid, canonical_name=name, crosswalk_key=key,
                           git_remotes=json.dumps(remotes), working_directories=json.dumps(dirs[:5])))
    by_key = collections.defaultdict(set)
    for r in cw:
        by_key[r["crosswalk_key"]].add(r["platform"])
    for r in cw:
        r["platforms_sharing_key"] = json.dumps(sorted(by_key[r["crosswalk_key"]]))
    out_dir = Path(CFG.workspace) / "shared"
    out_dir.mkdir(parents=True, exist_ok=True)
    cols = ["crosswalk_key", "platform", "project_id", "canonical_name", "platforms_sharing_key", "git_remotes", "working_directories"]
    with open(out_dir / "project_crosswalk.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in sorted(cw, key=lambda x: (x["crosswalk_key"], x["platform"])):
            w.writerow([r[c] for c in cols])
    shared = sorted(k for k, v in by_key.items() if len(v) > 1)
    summary = dict(checks=len(res), passed=sum(r["passed"] for r in res), failed=sum(not r["passed"] for r in res))
    report = dict(summary=summary, platforms_present=sorted(dbs), platforms_absent=absent,
                  sessions_by_environment=env_counts, projects_on_both_platforms=len(shared), crosswalk_rows=len(cw),
                  checks=res, conventions={
                      "contract": "spec/schema.sql + spec/taxonomy.json (identical columns and vocabularies in both datasets)",
                      "provenance": "record_provenance(" + ", ".join(PROV_COLS) + ")",
                      "environments": "windows | wsl (+ wsl_distribution) | macos | linux | unknown",
                      "tool_status": "success | error | returned | NULL",
                      "paths": "'/' separators; <HOME> = account home, <WSL_HOME> = Linux home seen from Windows; /mnt/<drive> in Windows form",
                      "identity_placeholders": "<user>, <host>, <git_user>, [REDACTED:email]",
                      "project_identity": "git:<remote> > repository root / working directory > path; WSL-native without remote: "
                                          "wsl:<distro>:<path>; crosswalk_key unifies both platforms",
                      "tokens": "input_tokens includes cached input; cached_input_tokens is a subset; output includes reasoning",
                      "classification": "same labeller prompt and toolkit for both platforms; fingerprinted annotations; NULL = pending",
                  })
    (out_dir / "alignment_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    for r in res:
        if not r["passed"]:
            print("FAIL", r["check"], json.dumps(r["detail"], default=str)[:300])
    print(summary, "| platforms:", sorted(dbs), "absent:", absent, "| sessions by environment:", env_counts,
          "| projects on both platforms:", len(shared), "| out:", out_dir)


if __name__ == "__main__":
    main()
