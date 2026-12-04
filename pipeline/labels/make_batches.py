"""Prepare labeling batches for one platform's contract dataset.

    python -I pipeline/labels/make_batches.py --platform claude_code|codex [--max-kb 150 | --batches N]

Reads <workspace>/<platform>/history.sqlite (read-only) and <workspace>/labels/<platform>/annotations.json.
Every session / user message without a valid annotation (missing, or content fingerprint changed) is pending.
Writes, under <workspace>/labels/<platform>/:
  input/batch_NN.jsonl   whole sessions: a 'session' digest line (or 'context' when only its messages are pending)
                         followed by its pending 'message' lines (user messages, content up to 1,500 chars)
  prompts/batch_NN.md    prompts/labelers/session_labeller.md rendered for that batch (input, output, validator paths)
A labeller (an LLM agent) follows one prompt per batch and writes output/batch_NN.jsonl; then run apply_labels.py.
Resumable: items already queued in an input batch that has no output yet are not queued again.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from labelcore import PLATFORMS, PROMPT_TEMPLATE, VALIDATOR, fingerprint, load_annotations, load_messages, paths, session_fingerprint  # noqa: E402

MSG_CHARS = 1500


def render_prompt(inp: Path, out: Path) -> str:
    t = PROMPT_TEMPLATE.read_text(encoding="utf-8")
    q = lambda p: f'"{Path(p).as_posix()}"'  # quoted: workspace paths may contain spaces
    return t.replace("{INPUT}", q(inp)).replace("{OUTPUT}", q(out)).replace("{VALIDATOR}", q(VALIDATOR))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=PLATFORMS)
    ap.add_argument("--max-kb", type=int, default=150, help="target batch size (default 150 kB of JSONL)")
    ap.add_argument("--batches", type=int, default=None, help="fixed number of batches (overrides --max-kb)")
    ap.add_argument("--limit-sessions", type=int, default=None, help="queue at most N pending sessions (for trials)")
    a = ap.parse_args()
    P = paths(a.platform)
    if not P["db"].exists():
        sys.exit(f"{P['db']} not found: build the {a.platform} dataset first")
    for k in ("input", "output", "prompts"):
        P[k].mkdir(parents=True, exist_ok=True)
    ann = load_annotations(P["annotations"])
    done_out = {f.name for f in P["output"].glob("batch_*.jsonl")}
    queued = set()
    for f in P["input"].glob("batch_*.jsonl"):
        if f.name not in done_out:
            queued |= {json.loads(l)["id"] for l in open(f, encoding="utf-8") if l.strip() and '"context"' not in l[:30]}
    start = max([int(f.stem.split("_")[1]) for f in P["input"].glob("batch_*.jsonl")] or [0])
    db = sqlite3.connect(f"file:{P['db']}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    msgs = load_messages(db)
    tools = collections.defaultdict(collections.Counter)
    for t in db.execute("SELECT session_id, tool_category FROM tool_calls"):
        tools[t["session_id"]][t["tool_category"]] += 1
    has_prov = db.execute("SELECT count(*) FROM sqlite_master WHERE name='record_provenance'").fetchone()[0]
    env = {r[0]: r[1] for r in db.execute("SELECT entity_id, environment FROM record_provenance WHERE entity_type='session'")} if has_prov else {}
    units = []
    for s in db.execute("SELECT * FROM sessions ORDER BY started_at"):
        S = s["session_id"]
        ms = msgs.get(S, [])
        sfp = session_fingerprint(ms)
        need_s = ann["sessions"].get(S, {}).get("fingerprint") != sfp and S not in queued
        users = [m for m in ms if m["role"] == "user"]
        need_m = [m for m in users if ann["messages"].get(m["message_id"], {}).get("fingerprint") != fingerprint(m["content"])
                  and m["message_id"] not in queued]
        if not need_s and not need_m:
            continue
        assistants = [m for m in ms if m["role"] == "assistant"]
        digest = dict(
            kind="session" if need_s else "context", id=S, fingerprint=sfp, title=s["session_title"],
            project=s["project_name"], environment=env.get(S), started=s["started_at"],
            history_complete=s["history_complete"], user_messages=s["user_message_count"],
            assistant_messages=s["assistant_message_count"], tool_mix=dict(tools.get(S, {})),
            technologies=json.loads(s["technologies"] or "[]"),
            first_assistant_reply=assistants[0]["content"][:600] if assistants else None,
            last_assistant_replies=[m["content"][:700] for m in assistants[-2:]],
            subagent_tasks=[m["content"][:200] for m in ms if m["role"] == "subagent"][:5],
            automated_inputs=[m["content"][:200] for m in ms if m["role"] == "automated"][:3])
        lines = [digest] + [dict(kind="message", id=m["message_id"], session=S, fingerprint=fingerprint(m["content"]),
                                 position=users.index(m) + 1, timestamp=m["timestamp"],
                                 content=m["content"][:MSG_CHARS], truncated=len(m["content"]) > MSG_CHARS)
                            for m in need_m]
        units.append(lines)
        if a.limit_sessions and len(units) >= a.limit_sessions:
            break
    if not units:
        print("nothing pending")
        return
    size = lambda u: sum(len(json.dumps(x, ensure_ascii=False)) + 1 for x in u)
    total = sum(size(u) for u in units)
    n = a.batches or math.ceil(total / (a.max_kb * 1000))
    n = max(1, min(n, len(units)))
    bins, sizes = [[] for _ in range(n)], [0] * n
    for u in sorted(units, key=lambda u: -size(u)):  # largest first into the lightest batch
        i = sizes.index(min(sizes))
        bins[i] += u
        sizes[i] += size(u)
    for i, b in enumerate(bins, start + 1):
        name = f"batch_{i:02d}"
        inp, out = P["input"] / f"{name}.jsonl", P["output"] / f"{name}.jsonl"
        with open(inp, "w", encoding="utf-8") as f:
            for x in b:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        (P["prompts"] / f"{name}.md").write_text(render_prompt(inp, out), encoding="utf-8")
        print(f"{name}: {sum(x['kind'] == 'session' for x in b)} sessions, {sum(x['kind'] == 'message' for x in b)} messages, "
              f"{sizes[i - start - 1] // 1000} kB -> prompt {P['prompts'] / (name + '.md')}")


if __name__ == "__main__":
    main()
