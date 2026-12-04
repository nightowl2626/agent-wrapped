"""Build message-enrichment batches for LLM subagents, plus one ready-to-use prompt per batch.

Every human (role='user') message, grouped by session and in order, with the end of the agent's previous reply as
context. Resumable: messages that already have an output line, or sit in an input batch still waiting for its
output, are skipped; new batches get the next free numbers.

    python -I analysis/make_enrich_batches.py [--max-messages 300] [--batches N]

Writes into <analysis>/checkpoints/enrich/:
  input/batch_XX.jsonl     the data for one subagent
  prompts/batch_XX.md      prompts/labelers/enrich_messages.md with real paths filled in
  output/                  where each subagent writes output/batch_XX.jsonl (then validates it)
"""
import argparse
import collections
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import HERE, KIT, cfg, ck_dir, connect, posix, render_template  # noqa: E402

MSG_CHARS, CTX_CHARS = 900, 220
TEMPLATE = KIT / "prompts" / "labelers" / "enrich_messages.md"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-messages", type=int, default=300, help="target messages per batch (default 300)")
    ap.add_argument("--batches", type=int, default=0, help="force this many batches instead")
    a = ap.parse_args()
    CK = ck_dir("enrich")
    for d in ("input", "output", "prompts"):
        (CK / d).mkdir(exist_ok=True)
    done = set()
    for f in (CK / "output").glob("batch_*.jsonl"):
        for l in open(f, encoding="utf-8"):
            if l.strip():
                try:
                    done.add(json.loads(l)["id"])
                except (json.JSONDecodeError, KeyError, TypeError):
                    pass
    for f in (CK / "input").glob("batch_*.jsonl"):
        if not (CK / "output" / f.name).exists():
            done |= {x["id"] for x in map(json.loads, filter(str.strip, open(f, encoding="utf-8"))) if x["kind"] == "message"}
    start = max([int(f.stem.split("_")[1]) for f in (CK / "input").glob("batch_*.jsonl")] or [0])
    db = connect()
    sess = {r["session_id"]: dict(r) for r in db.execute("SELECT session_id, platform, environment, project_name, session_title FROM sessions")}
    msgs = collections.defaultdict(list)
    for m in db.execute("SELECT message_id, session_id, role, content, ts_local FROM messages WHERE role IN ('user','assistant') ORDER BY timestamp"):
        msgs[m["session_id"]].append(dict(m))
    units = []
    for S, ms in msgs.items():
        s = sess[S]
        last_asst, lines, n = None, [], 0
        for m in ms:
            if m["role"] == "assistant":
                last_asst = m["content"]; continue
            n += 1
            if m["message_id"] in done:
                last_asst = None; continue
            c = m["content"] or ""
            lines.append(dict(kind="message", id=m["message_id"], session=S, n=n, time=m["ts_local"],
                              prev_assistant=(last_asst or "")[-CTX_CHARS:] or None,
                              text=c if len(c) <= MSG_CHARS else c[:MSG_CHARS - 200] + " [...] " + c[-150:], chars=len(c)))
            last_asst = None
        if lines:
            units.append([dict(kind="context", session=S, platform=s["platform"], environment=s["environment"],
                               project=s["project_name"], title=s["session_title"])] + lines)
    if not units:
        print("nothing pending: every human message has an enrichment output or a pending input batch")
        return
    pending = sum(len(u) - 1 for u in units)
    n = a.batches or max(1, math.ceil(pending / max(1, a.max_messages)))
    n = max(1, min(n, len(units)))
    bins, sizes = [[] for _ in range(n)], [0] * n
    for u in sorted(units, key=lambda u: -sum(len(json.dumps(x, ensure_ascii=False)) for x in u)):
        i = sizes.index(min(sizes)); bins[i] += u; sizes[i] += sum(len(json.dumps(x, ensure_ascii=False)) for x in u)
    validator = posix(HERE / "validate_enrich_batch.py")
    for i, b in enumerate(bins, start + 1):
        name = f"batch_{i:02d}.jsonl"
        with open(CK / "input" / name, "w", encoding="utf-8") as f:
            for x in b:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        render_template(TEMPLATE, CK / "prompts" / f"batch_{i:02d}.md", INPUT=posix(CK / "input" / name),
                        OUTPUT=posix(CK / "output" / name), VALIDATOR=validator, PYTHON=Path(sys.executable).as_posix(),
                        YEAR=cfg().year)
        print(f"batch_{i:02d}: {sum(x['kind'] == 'message' for x in b)} messages, {sizes[i - start - 1] // 1000} kB")
    print(f"{n} new batch(es); prompts in {posix(CK / 'prompts')}")


if __name__ == "__main__":
    main()
