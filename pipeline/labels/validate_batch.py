"""Validate one label output file against its input batch and the shared taxonomy (spec/taxonomy.json).

    python -I pipeline/labels/validate_batch.py <input/batch_NN.jsonl> <output/batch_NN.jsonl>

Prints 'OK <n> records' (exit 0) or the problems (exit 1). Stdlib only, no workspace access needed.
"""
import json
import sys
from pathlib import Path

T = json.loads((Path(__file__).resolve().parents[2] / "spec" / "taxonomy.json").read_text(encoding="utf-8"))
CATS, INTENTS, OUTCOMES = set(T["primary_categories"]), set(T["message_intents"]), set(T["outcomes"])
FLAGS = ["is_followup", "is_correction", "is_rejected_output", "is_positive_feedback", "is_new_idea", "is_error_report",
         "is_scope_change"]


def snake(x):
    return isinstance(x, str) and bool(x) and x == x.lower() and " " not in x and len(x) <= 60


def check(inp, out):
    want = [w for w in (json.loads(l) for l in open(inp, encoding="utf-8") if l.strip()) if w["kind"] != "context"]
    errs, got = [], {}
    for i, l in enumerate(open(out, encoding="utf-8"), 1):
        if not l.strip():
            continue
        try:
            o = json.loads(l)
        except json.JSONDecodeError as e:
            errs.append(f"line {i}: bad json {e}")
            continue
        if not isinstance(o, dict):
            errs.append(f"line {i}: not an object")
            continue
        got[(o.get("kind"), o.get("id"))] = o
        f = o.get("fields") or {}
        if o.get("kind") == "session":
            if f.get("primary_category") not in CATS:
                errs.append(f"line {i}: primary_category")
            sc = f.get("secondary_categories")
            if not isinstance(sc, list) or len(sc) > 2 or any(c not in CATS or c == f.get("primary_category") for c in sc):
                errs.append(f"line {i}: secondary_categories")
            t = f.get("topics")
            if not isinstance(t, list) or not 1 <= len(t) <= 4 or not all(snake(x) for x in t):
                errs.append(f"line {i}: topics")
            if f.get("outcome") not in OUTCOMES:
                errs.append(f"line {i}: outcome")
            if f.get("outcome") != "unknown" and not f.get("outcome_evidence"):
                errs.append(f"line {i}: outcome_evidence required")
            if f.get("complexity") not in (1, 2, 3, 4, 5):
                errs.append(f"line {i}: complexity")
            c = f.get("classification_confidence")
            if not isinstance(c, (int, float)) or isinstance(c, bool) or not 0 <= c <= 1:
                errs.append(f"line {i}: classification_confidence")
            if not isinstance(f.get("summary"), str) or not f["summary"].strip():
                errs.append(f"line {i}: summary")
        elif o.get("kind") == "message":
            if f.get("intent") not in INTENTS:
                errs.append(f"line {i}: intent")
            if not isinstance(f.get("language"), str) or not 2 <= len(f["language"]) <= 3:
                errs.append(f"line {i}: language")
            t = f.get("topics")
            if not isinstance(t, list) or len(t) > 3 or not all(snake(x) for x in t):
                errs.append(f"line {i}: topics")
            for fl in FLAGS:
                if f.get(fl) not in (0, 1):
                    errs.append(f"line {i}: {fl}")
        else:
            errs.append(f"line {i}: kind")
    for w in want:
        o = got.get((w["kind"], w["id"]))
        if o is None:
            errs.append(f"missing {w['kind']} {w['id']}")
        elif o.get("fingerprint") != w["fingerprint"]:
            errs.append(f"fingerprint mismatch {w['id']}")
    extra = set(got) - {(w["kind"], w["id"]) for w in want}
    if extra:
        errs.append(f"{len(extra)} unknown ids")
    return errs, len(want)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    errs, n = check(sys.argv[1], sys.argv[2])
    print("\n".join(errs[:40]) + (f"\n... {len(errs)} problems" if len(errs) > 40 else "") if errs else f"OK {n} records")
    sys.exit(1 if errs else 0)
