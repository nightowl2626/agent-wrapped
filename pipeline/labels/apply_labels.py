"""Merge reviewed labels into one platform's dataset (history.sqlite + CSVs). Idempotent and checkpointed.

    python -I pipeline/labels/apply_labels.py --platform claude_code|codex [--if-present]

1. Every output/batch_NN.jsonl that passes validate_batch.py against its input is merged into
   <workspace>/labels/<platform>/annotations.json (the checkpoint; survives dataset rebuilds). Rejected files are
   listed in apply_log.json and left untouched.
2. Each annotation is written into history.sqlite only while its fingerprint still matches the current content
   (edited / extended sessions fall back to pending). sessions.{summary, primary_category, ...}, session_topics and
   messages.{language, intent, topics, is_*} are updated; nothing else changes.
3. sessions.csv, messages.csv and session_topics.csv are rewritten from the DB; coverage is printed.
Re-running with the same files gives the same result. --if-present: do nothing (exit 0) when no labels exist.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from labelcore import (MESSAGE_FIELDS, PLATFORMS, SESSION_FIELDS, fingerprint, load_annotations, load_messages,  # noqa: E402
                       paths, scrub, session_fingerprint)
from validate_batch import check  # noqa: E402


def merge_outputs(P, ann, log):
    for out in sorted(P["output"].glob("batch_*.jsonl")):
        inp = P["input"] / out.name
        errs, _ = check(inp, out) if inp.exists() else (["missing input file"], 0)
        if errs:
            log["rejected_files"][out.name] = errs[:5]
            continue
        log["merged_files"].append(out.name)
        for line in open(out, encoding="utf-8"):
            if not line.strip():
                continue
            o = json.loads(line)
            f = dict(o["fields"])
            table = "sessions" if o["kind"] == "session" else "messages"
            if table == "sessions":
                for k in ("summary", "outcome_evidence"):
                    f[k] = scrub(f.get(k))
                f["classification_confidence"] = round(float(f["classification_confidence"]), 2)
            ann[table][o["id"]] = dict(fingerprint=o["fingerprint"], fields=f, source=out.name, method="llm_content_review")


def write_csv(path: Path, db, table):
    cur = db.execute(f"SELECT * FROM {table}")
    cols = [d[0] for d in cur.description]
    tmp = path.with_suffix(".csv.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in cur:
            w.writerow(["" if v is None else v for v in r])
    tmp.replace(path)


def apply(P, ann, log):
    db = sqlite3.connect(P["db"])
    db.row_factory = sqlite3.Row
    msgs = load_messages(db)
    n_s = n_m = stale = 0
    with db:
        for (S,) in db.execute("SELECT session_id FROM sessions").fetchall():
            ms = msgs.get(S, [])
            a = ann["sessions"].get(S)
            if a:
                if a["fingerprint"] != session_fingerprint(ms):
                    stale += 1
                else:
                    f = a["fields"]
                    vals = {k: (json.dumps(f.get(k) or [], ensure_ascii=False) if k in ("secondary_categories", "topics") else f.get(k))
                            for k in SESSION_FIELDS}
                    db.execute(f"UPDATE sessions SET {', '.join(k + '=?' for k in SESSION_FIELDS)} WHERE session_id=?",
                               [vals[k] for k in SESSION_FIELDS] + [S])
                    db.execute("DELETE FROM session_topics WHERE session_id=?", (S,))
                    db.executemany("INSERT OR IGNORE INTO session_topics (session_id, topic) VALUES (?, ?)",
                                   [(S, t) for t in f.get("topics") or []])
                    n_s += 1
            for m in ms:
                if m["role"] != "user":
                    continue
                ma = ann["messages"].get(m["message_id"])
                if not ma:
                    continue
                if ma["fingerprint"] != fingerprint(m["content"]):
                    stale += 1
                    continue
                f = ma["fields"]
                vals = [json.dumps(f.get(k) or [], ensure_ascii=False) if k == "topics" else
                        (int(f[k]) if isinstance(f.get(k), bool) else f.get(k)) for k in MESSAGE_FIELDS]
                db.execute(f"UPDATE messages SET {', '.join(k + '=?' for k in MESSAGE_FIELDS)} WHERE message_id=?",
                           vals + [m["message_id"]])
                n_m += 1
    for t in ("sessions", "messages", "session_topics"):
        if (P["data"] / f"{t}.csv").exists():
            write_csv(P["data"] / f"{t}.csv", db, t)
    cov = dict(
        sessions=db.execute("SELECT count(*) FROM sessions").fetchone()[0],
        sessions_labeled=db.execute("SELECT count(*) FROM sessions WHERE primary_category IS NOT NULL").fetchone()[0],
        user_messages=db.execute("SELECT count(*) FROM messages WHERE role='user'").fetchone()[0],
        user_messages_labeled=db.execute("SELECT count(*) FROM messages WHERE role='user' AND intent IS NOT NULL").fetchone()[0])
    db.close()
    log.update(applied_sessions=n_s, applied_messages=n_m, stale_annotations_skipped=stale, coverage=cov)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=PLATFORMS)
    ap.add_argument("--if-present", action="store_true")
    a = ap.parse_args()
    P = paths(a.platform)
    has_outputs = P["output"].exists() and any(P["output"].glob("batch_*.jsonl"))
    if a.if_present and not (P["annotations"].exists() or has_outputs):
        print(f"no labels for {a.platform} yet")
        return
    if not P["db"].exists():
        sys.exit(f"{P['db']} not found: build the {a.platform} dataset first")
    P["base"].mkdir(parents=True, exist_ok=True)
    ann = load_annotations(P["annotations"])
    log = dict(at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), merged_files=[], rejected_files={})
    if has_outputs:
        merge_outputs(P, ann, log)
        tmp = P["annotations"].with_suffix(".json.tmp")
        tmp.write_text(json.dumps(ann, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
        tmp.replace(P["annotations"])
    apply(P, ann, log)
    P["log"].write_text(json.dumps(log, indent=1), encoding="utf-8")
    c = log["coverage"]
    print(json.dumps(dict(merged=len(log["merged_files"]), rejected=log["rejected_files"], applied_sessions=log["applied_sessions"],
                          applied_messages=log["applied_messages"], stale=log["stale_annotations_skipped"]), ensure_ascii=False))
    print(f"coverage {a.platform}: sessions {c['sessions_labeled']}/{c['sessions']}, "
          f"user messages {c['user_messages_labeled']}/{c['user_messages']}")


if __name__ == "__main__":
    main()
