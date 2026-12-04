"""Validate a slides.json before you build, share or host the site.

    python tools/validate_slides.py                          # src/data/slides.json against your analysis
    python tools/validate_slides.py path/to/slides.json      # another file
    python tools/validate_slides.py --demo demo-data/slides.json   # demo data: skips the DB / findings checks

Checks (errors make the exit code 1; warnings don't). Also enforces workspace/creative/vetoes.json if present.
  1. JSON Schema (slides.schema.json; built-in subset validator, no extra dependency)
  2. structure: unique slide ids, chapter ids exist, every layout id is implemented in src/Slides.tsx
  3. every quote (slides[].quotes[].text and story quotes) is an EXACT substring of a role='user' message in
     <analysis>/unified_history.sqlite                                   (skipped with --demo)
  4. every sources[].finding exists in <analysis>/findings.json       (skipped with --demo)
  5. every referenced asset (assets[] and art{}) exists in public/assets/gen/
  6. privacy: no session/message evidence ids, home paths, e-mail addresses or kitlib.config.personal_identifiers()
     strings anywhere in the file
  7. per-layout payload hints from LAYOUTS.md (warnings)
<analysis> is load_config().dirs['analysis'] (override with --analysis DIR).
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
KIT = SITE.parent
sys.path.insert(0, str(KIT))

EVIDENCE = re.compile(r"\b(?:claude_code|codex):(?:session|message|tool|usage|project)[:/][A-Za-z0-9]")
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
HOME = re.compile(r"[A-Za-z]:\\\\?Users\\\\?[^\\\s\"']+|/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+")

# minimal payload expectations per layout (see LAYOUTS.md); missing ones render as empty space, so we warn
NEEDS = {
    "counter-wall": ["items"], "ratio": ["a", "b"], "moon": ["value"], "clock": ["hourly"], "versus-bars": ["a", "b"],
    "calendar": ["value", "daily"], "spike": ["value"], "split-mood": ["a", "b"], "colleagues": ["claude", "codex"],
    "job-split": ["claude|codex"], "relay": ["items"], "breakup": ["value"], "bubbles": ["items"], "ledger": ["items"],
    "swear-jar": ["top"], "meters": ["items"], "planets": ["planets"], "ranked": ["items"], "graveyard": ["value"],
    "resurrection": ["value"], "maze": ["value"], "terminal": ["value"], "marathon": ["value"], "shrinking-type": ["series"],
    "trend-duo": ["a|autonomy", "b|verify"], "pie-plan": ["value"], "awards": ["items"], "trading-card": ["traits"], "summary": ["items"],
}
NEEDS_QUOTES = {"quote-stack": 1, "glitch-collage": 1, "quote-poster": 1}


# ---------------------------------------------------------------- tiny JSON-schema subset validator
def _type_ok(v, t):
    m = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, m[t])


def schema_errors(v, sch, root, path="$"):
    if "$ref" in sch:
        ref = sch["$ref"].split("/")[1:]
        node = root
        for k in ref:
            node = node[k]
        return schema_errors(v, node, root, path)
    errs = []
    if "type" in sch:
        ts = sch["type"] if isinstance(sch["type"], list) else [sch["type"]]
        if not any(_type_ok(v, t) for t in ts):
            return [f"{path}: expected {'/'.join(ts)}, got {type(v).__name__}"]
    if "enum" in sch and v not in sch["enum"]:
        errs.append(f"{path}: {v!r} not one of {[e for e in sch['enum'] if e is not None]}")
    if isinstance(v, str):
        if len(v) < sch.get("minLength", 0):
            errs.append(f"{path}: empty string")
        if "pattern" in sch and not re.search(sch["pattern"], v):
            errs.append(f"{path}: {v!r} does not match {sch['pattern']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in sch and v < sch["minimum"]:
            errs.append(f"{path}: {v} < {sch['minimum']}")
        if "maximum" in sch and v > sch["maximum"]:
            errs.append(f"{path}: {v} > {sch['maximum']}")
    if isinstance(v, list):
        if len(v) < sch.get("minItems", 0):
            errs.append(f"{path}: needs at least {sch['minItems']} item(s)")
        if "maxItems" in sch and len(v) > sch["maxItems"]:
            errs.append(f"{path}: at most {sch['maxItems']} item(s)")
        if "items" in sch:
            for i, x in enumerate(v):
                errs += schema_errors(x, sch["items"], root, f"{path}[{i}]")
    if isinstance(v, dict):
        for k in sch.get("required", []):
            if k not in v:
                errs.append(f"{path}: missing required field '{k}'")
        props = sch.get("properties", {})
        for k, x in v.items():
            if k in props:
                errs += schema_errors(x, props[k], root, f"{path}.{k}")
            elif sch.get("additionalProperties") is False:
                errs.append(f"{path}: unknown field '{k}'")
            elif isinstance(sch.get("additionalProperties"), dict):
                errs += schema_errors(x, sch["additionalProperties"], root, f"{path}.{k}")
    return errs


def implemented_layouts() -> set[str]:
    src = (SITE / "src" / "Slides.tsx").read_text(encoding="utf-8")
    block = src[src.index("export const LAYOUTS"):]
    block = block[:block.index("}\n")]
    return set(re.findall(r"'([a-z-]+)'\s*:", block)) | set(re.findall(r"[\s{,]([a-z]+)\s*:\s*[A-Z]", block))


def walk_strings(x, path="$"):
    if isinstance(x, str):
        yield path, x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield f"{path}.{k}", str(k)
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from walk_strings(v, f"{path}[{i}]")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("slides", nargs="?", default=str(SITE / "src" / "data" / "slides.json"))
    ap.add_argument("--demo", action="store_true", help="demo data: skip DB quote and findings checks")
    ap.add_argument("--analysis", help="analysis dir (default: load_config().dirs['analysis'])")
    a = ap.parse_args()
    path = Path(a.slides)
    errs: list[str] = []
    warns: list[str] = []
    try:
        D = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"ERROR: cannot read {path}: {e}")
        return 1

    # 1. schema
    schema = json.loads((SITE / "slides.schema.json").read_text(encoding="utf-8"))
    errs += [f"schema {e}" for e in schema_errors(D, schema, schema)]
    slides = D.get("slides") or []
    chapters = {c.get("id") for c in D.get("chapters") or [] if isinstance(c, dict)}

    # 2. structure
    layouts = implemented_layouts()
    seen = set()
    for s in slides:
        sid = s.get("id", "?")
        if sid in seen:
            errs.append(f"{sid}: duplicate slide id")
        seen.add(sid)
        if s.get("chapter") not in chapters:
            errs.append(f"{sid}: chapter {s.get('chapter')!r} not in chapters[]")
        if s.get("layout") not in layouts:
            errs.append(f"{sid}: layout {s.get('layout')!r} is not implemented in src/Slides.tsx")
        st = s.get("stat") if isinstance(s.get("stat"), dict) else {}
        for need in NEEDS.get(s.get("layout"), []):
            if not any(st.get(k) not in (None, [], {}) for k in need.split("|")):
                warns.append(f"{sid} ({s.get('layout')}): stat.{need} missing, see LAYOUTS.md")
        if len(s.get("quotes") or []) < NEEDS_QUOTES.get(s.get("layout"), 0):
            warns.append(f"{sid} ({s.get('layout')}): needs at least one quote")
        if "{value}" in (s.get("headline") or "") and st.get("value") is None:
            errs.append(f"{sid}: headline uses {{value}} but stat.value is missing")
    if not any(s.get("layout") == "summary" for s in slides):
        warns.append("no 'summary' slide: the 'Download summary card' button will be hidden")

    # vetoes: the user's off-limits projects / quotes (workspace/creative/vetoes.json, see AGENTS.md)
    if not a.demo:
        from kitlib.config import load_config
        vp = load_config().workspace / "creative" / "vetoes.json"
        if vp.exists():
            V = json.loads(vp.read_text(encoding="utf-8"))
            for s in slides:
                blob = json.dumps(s, ensure_ascii=False).lower()
                for proj in V.get("projects") or []:
                    if proj and proj.lower() in blob:
                        errs.append(f"{s.get('id')}: uses vetoed project {proj!r}")
                for q in s.get("quotes") or []:
                    if q.get("quote_id") in set(V.get("quote_ids") or []):
                        errs.append(f"{s.get('id')}: uses vetoed quote {q.get('quote_id')}")
            if V.get("topics"):
                warns.append(f"{len(V['topics'])} vetoed topic(s) in {vp.name}: check them by reading the slides")

    # 3 + 4. quotes and findings against the analysis
    if not a.demo:
        an = Path(a.analysis) if a.analysis else None
        if an is None:
            from kitlib.config import load_config
            an = load_config().dirs["analysis"]
        dbp, fp = an / "unified_history.sqlite", an / "findings.json"
        if not dbp.exists() or not fp.exists():
            errs.append(f"analysis outputs not found in {an} (need unified_history.sqlite and findings.json); use --demo for demo data")
        else:
            db = sqlite3.connect(f"file:{dbp.as_posix()}?mode=ro", uri=True)
            nq = 0
            for s in slides:
                qs = [(q.get("text") or "") for q in s.get("quotes") or []]
                qs += [(q.get("text") or "") for q in ((s.get("story") or {}).get("quotes") or [])]
                for t in qs:
                    nq += 1
                    if not t or not db.execute("SELECT 1 FROM messages WHERE role='user' AND instr(content, ?) > 0 LIMIT 1", (t,)).fetchone():
                        errs.append(f"{s.get('id')}: quote is not an exact substring of any user message: {t[:50]!r}")
            F = {f["id"] for f in json.loads(fp.read_text(encoding="utf-8"))["findings"]}
            for s in slides:
                for src in s.get("sources") or []:
                    if src.get("finding") not in F:
                        errs.append(f"{s.get('id')}: unknown finding {src.get('finding')!r}")
            print(f"checked {nq} quotes against the history and sources against {len(F)} findings")

    # 5. assets
    gen = SITE / "public" / "assets" / "gen"
    for s in slides:
        ids = list(s.get("assets") or []) + [v for v in (s.get("art") or {}).values() if v]
        for x in ids:
            if not (gen / f"{x}.png").exists():
                errs.append(f"{s.get('id')}: missing asset public/assets/gen/{x}.png")

    # 6. privacy
    try:
        from kitlib.config import personal_identifiers
        pids = [x for x in personal_identifiers() if len(x) >= 4]
    except Exception:
        pids = []
    for p, t in walk_strings(D):
        if EVIDENCE.search(t):
            errs.append(f"{p}: contains a session/message evidence id")
        elif UUID.search(t):
            errs.append(f"{p}: contains a UUID (session id?)")
        if EMAIL.search(t):
            errs.append(f"{p}: contains an e-mail address")
        if HOME.search(t):
            errs.append(f"{p}: contains a home-directory path")
        low = t.lower()
        for x in pids:
            if x.lower() in low:
                errs.append(f"{p}: contains a personal identifier (user/home/git name)")
                break

    for w in warns:
        print("warning:", w)
    for e in errs:
        print("ERROR:", e)
    print(f"{'FAIL' if errs else 'OK'}: {path.name}: {len(slides)} slides, {len(errs)} error(s), {len(warns)} warning(s)"
          + (" [demo mode: DB/findings checks skipped]" if a.demo else ""))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
