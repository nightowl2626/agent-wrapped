"""Validate a narrator output: a JSON list of stories. Every quote must be an exact substring of a human message
(role='user') with that message_id, belonging to one of the story's session_ids.

    python -I analysis/validate_stories.py <out/group_X.json> [--db <unified_history.sqlite>]

Without --db the database is taken from the kit config (<workspace>/analysis/unified_history.sqlite).
"""
import json
import sqlite3
import sys
from pathlib import Path

REQ = ["candidate", "title", "kind", "session_ids", "summary", "beats", "quotes", "verified_outcome", "interest", "humor", "confidence"]


def default_db():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from analysis.common import cfg
    return Path(cfg().dirs["analysis"]) / "unified_history.sqlite"  # no mkdir: a validator must not create folders


def check(path, db_file=None):
    dbp = Path(db_file or default_db())
    if not dbp.exists():
        raise SystemExit(f"{dbp} not found: run `python -I analysis/run_all.py quant` first")
    db = sqlite3.connect(f"file:{dbp.as_posix()}?mode=ro", uri=True)
    errs = []
    try:
        stories = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        return [f"bad json: {e}"], 0
    if not isinstance(stories, list):
        return ["top level must be a list"], 0
    for i, s in enumerate(stories):
        if not isinstance(s, dict):
            errs.append(f"story {i}: not an object"); continue
        for k in REQ:
            if k not in s: errs.append(f"story {i}: missing {k}")
        for q in s.get("quotes", []):
            r = db.execute("SELECT content, session_id, role FROM messages WHERE message_id=?", (q.get("message_id"),)).fetchone()
            if not r: errs.append(f"story {i}: unknown message_id {q.get('message_id')}"); continue
            if r[2] != "user": errs.append(f"story {i}: quote {q['message_id']} is not a human message")
            if not q.get("text") or q.get("text") not in (r[0] or ""): errs.append(f"story {i}: quote text not an exact substring of {q['message_id']}")
            if r[1] not in s.get("session_ids", []): errs.append(f"story {i}: quote from session not listed in session_ids")
        for b in s.get("beats", []):
            if b.get("message_id") and not db.execute("SELECT 1 FROM messages WHERE message_id=?", (b["message_id"],)).fetchone():
                errs.append(f"story {i}: beat references unknown message_id")
        for k in ("interest", "humor"):
            if s.get(k) not in (1, 2, 3, 4, 5): errs.append(f"story {i}: {k} must be 1-5")
    return errs, len(stories)


if __name__ == "__main__":
    args = sys.argv[1:]
    dbf = None
    if "--db" in args:
        i = args.index("--db"); dbf = args[i + 1]; del args[i:i + 2]
    if len(args) != 1:
        sys.exit(__doc__)
    errs, n = check(args[0], dbf)
    print("\n".join(errs[:30]) if errs else f"OK {n} stories")
    sys.exit(1 if errs else 0)
