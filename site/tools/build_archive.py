"""Build the site's explorer and archive data from the analysis outputs.

    python tools/build_archive.py                    # reads load_config().dirs['analysis'], writes src/data/
    python tools/build_archive.py --analysis DIR --out DIR

Inputs  (<analysis>/): findings.json, wrapped_candidates.json, memorable_quotes.json, memorable_stories.json
Outputs (src/data/):
  explorer.json  every wrapped candidate with its findings (method, kind, sample size, limitations, value)
  archive.json   curated quotes + stories, all private:true (approve items in the site's archive to allow them on public cards)

Evidence identifiers (session / message / tool ids, raw UUIDs) are replaced by "[id]" and story-quote message ids by
opaque hashes, so nothing in the bundle points back into your raw history. slides.json is NOT written here: an agent
assembles it per person (see tools/example_build_slides.py and LAYOUTS.md).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
KIT = SITE.parent
sys.path.insert(0, str(KIT))

IDS = re.compile(r"(?:claude_code|codex):(?:session|message|tool|usage|project|technology|subagent)[:/][A-Za-z0-9:_\-./]+")
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")


def scrub(obj):
    """Replace evidence ids anywhere in a JSON-able object."""
    s = json.dumps(obj, ensure_ascii=False, default=str)
    s = UUID.sub("[id]", IDS.sub("[id]", s))
    return json.loads(s)


def opaque(x: str) -> str:
    return "SQ" + hashlib.sha1(str(x).encode("utf-8")).hexdigest()[:10]


def as_list(v):
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.startswith("["):
        try:
            return json.loads(v.replace("'", '"'))
        except ValueError:
            return [v]
    return [] if v in (None, "") else [v]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--analysis", help="analysis dir (default: load_config().dirs['analysis'])")
    ap.add_argument("--out", default=str(SITE / "src" / "data"))
    a = ap.parse_args()
    if a.analysis:
        an = Path(a.analysis)
    else:
        from kitlib.config import load_config
        an = load_config().dirs["analysis"]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    def load(name, default):
        p = an / name
        if not p.exists():
            print(f"note: {p.name} not found, using an empty list")
            return default
        return json.loads(p.read_text(encoding="utf-8"))

    F = {f["id"]: f for f in load("findings.json", {"findings": []})["findings"]}
    W = load("wrapped_candidates.json", {"candidates": []}).get("candidates", [])
    Q = load("memorable_quotes.json", [])
    S = load("memorable_stories.json", [])

    exp = [dict(id=c.get("id"), rank=c.get("rank"), title=c.get("title"), category=c.get("category") or "other",
                headline=str(c.get("headline_statistic", "")), kind=c.get("kind", "measured"), confidence=c.get("confidence"),
                narrative=c.get("narrative", ""), visualization=c.get("suggested_visualization", ""), scores=c.get("scores"),
                findings=[dict(id=i, method=F[i].get("method"), kind=F[i].get("kind"), n=F[i].get("sample_size"),
                               limitations=F[i].get("limitations"),
                               value=json.dumps(F[i].get("value"), ensure_ascii=False, default=str)[:600])
                          for i in as_list(c.get("finding_ids")) if i in F],
                data=json.dumps(c.get("supporting_data"), ensure_ascii=False, default=str)[:800])
           for c in sorted(W, key=lambda c: (c.get("rank") or 1e9))]
    exp = scrub(exp)

    quotes = [dict(id=x.get("quote_id") or opaque(x.get("text", "")), text=x.get("text", ""),
                   when=str(x.get("timestamp_local", ""))[:16].replace("T", " "), platform=x.get("platform"),
                   environment=x.get("environment"), project=x.get("project"), tag=x.get("tag") or "other",
                   why=x.get("why_interesting"), tone=x.get("tone"), context=x.get("context_before_agent_reply"), private=True)
              for x in Q]
    stories = []
    for s in S:
        sq = [dict(text=q.get("text", ""), why=q.get("why"), quote_id=opaque(q.get("message_id") or q.get("text", "")))
              for q in as_list(s.get("quotes")) if isinstance(q, dict)]
        stories.append(dict(id=s.get("story_id") or opaque(s.get("title", "")), title=s.get("title"), kind=s.get("kind"),
                            project=s.get("project"), platforms=as_list(s.get("platforms")), time_span=s.get("time_span"),
                            summary=s.get("summary"), beats=as_list(s.get("beats")), quotes=sq, outcome=s.get("verified_outcome"),
                            interest=s.get("interest"), humor=s.get("humor"), private=True))
    arch = scrub(dict(quotes=quotes, stories=stories))

    (out / "explorer.json").write_text(json.dumps(exp, ensure_ascii=False), encoding="utf-8")
    (out / "archive.json").write_text(json.dumps(arch, ensure_ascii=False), encoding="utf-8")
    print(f"explorer {len(exp)} candidates, archive {len(quotes)} quotes / {len(stories)} stories -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
