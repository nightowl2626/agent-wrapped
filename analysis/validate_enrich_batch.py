"""Validate one enrichment output file against its input batch.

    python -I analysis/validate_enrich_batch.py <input batch_XX.jsonl> <output batch_XX.jsonl>

Fixed vocabularies; evidence, nicknames and swear words must be exact substrings of the message text.
Prints OK <n> records (exit 0) or the problems (exit 1). Needs no config: it only reads the two files.
"""
import json
import sys

TONES = {"neutral", "frustrated", "impatient", "angry", "excited", "satisfied", "affectionate", "playful", "anxious",
         "confused", "curious", "determined", "relieved", "disappointed", "sarcastic", "apologetic"}
REQ = {"plan", "implement", "verify", "autonomy", "explain", "review", "debug", "design", "write", "research", "ops", "none"}
QTAG = {None, "funny", "frustrated", "ambitious", "wholesome", "memorable", "chaotic", "dramatic"}
BIN = ["polite", "thanks", "praise", "sorry", "insult", "sarcasm", "humor", "corr", "reject", "repeat", "undo",
       "blame", "scope", "idea", "tangent", "tech_error_paste"]


def check(inp, out):
    want = {}
    for l in open(inp, encoding="utf-8"):
        if not l.strip():
            continue
        x = json.loads(l)
        if x["kind"] == "message":
            want[x["id"]] = x
    errs, got = [], set()
    for i, l in enumerate(open(out, encoding="utf-8"), 1):
        if not l.strip():
            continue
        try:
            o = json.loads(l)
        except json.JSONDecodeError as e:
            errs.append(f"line {i}: bad json {e}"); continue
        if not isinstance(o, dict):
            errs.append(f"line {i}: not an object"); continue
        mid = o.get("id")
        if mid not in want:
            errs.append(f"line {i}: unknown id"); continue
        got.add(mid)
        if o.get("sent") not in (-2, -1, 0, 1, 2): errs.append(f"line {i}: sent")
        if o.get("tone") not in TONES: errs.append(f"line {i}: tone {o.get('tone')}")
        if o.get("frus") not in (0, 1, 2, 3): errs.append(f"line {i}: frus")
        if not isinstance(o.get("emo"), list) or any(e not in TONES for e in o["emo"]): errs.append(f"line {i}: emo")
        for b in BIN:
            if o.get(b) not in (0, 1): errs.append(f"line {i}: {b}")
        if o.get("nick") is not None and not isinstance(o["nick"], str): errs.append(f"line {i}: nick")
        if not isinstance(o.get("prof"), list): errs.append(f"line {i}: prof")
        cmp_ = o.get("cmp")
        if cmp_ is not None and not (isinstance(cmp_, dict) and cmp_.get("stance") in ("neg", "pos", "neutral") and cmp_.get("agent")):
            errs.append(f"line {i}: cmp")
        if not isinstance(o.get("req"), list) or not o["req"] or any(r not in REQ for r in o["req"]): errs.append(f"line {i}: req")
        if o.get("quote") not in (0, 1, 2, 3): errs.append(f"line {i}: quote")
        if o.get("qtag") not in QTAG: errs.append(f"line {i}: qtag")
        if (o.get("quote") or 0) >= 2 and not o.get("qwhy"): errs.append(f"line {i}: qwhy required when quote>=2")
        c = o.get("conf")
        if not isinstance(c, (int, float)) or not 0 <= c <= 1: errs.append(f"line {i}: conf")
        text = want[mid]["text"]
        ev = o.get("ev")
        if ev is not None and (not isinstance(ev, str) or ev not in text):
            errs.append(f"line {i}: ev must be an exact substring of the message text")
        if isinstance(o.get("nick"), str) and o["nick"] and o["nick"].lower() not in text.lower(): errs.append(f"line {i}: nick not in text")
        for w in o.get("prof") or []:
            if not isinstance(w, str) or w.lower() not in text.lower(): errs.append(f"line {i}: profanity '{w}' not in text")
    missing = set(want) - got
    if missing:
        errs.append(f"{len(missing)} missing ids e.g. {sorted(missing)[:2]}")
    return errs, len(want)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    errs, n = check(sys.argv[1], sys.argv[2])
    print("\n".join(errs[:40]) + (f"\n...{len(errs)} problems" if len(errs) > 40 else "") if errs else f"OK {n} records")
    sys.exit(1 if errs else 0)
