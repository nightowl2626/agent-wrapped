"""Select story candidates from the data and write chronological dossiers plus narrator prompts.

Selection is data-driven (each candidate records why it was selected). It uses the message enrichment when it
exists (frustration, corrections, praise, quotability) and otherwise the contract flags from the labelling phase
(is_correction, is_rejected_output, is_positive_feedback) plus purely quantitative signals (long sessions, agent
switches, debugging episodes, project resurrections). Re-run after enrichment for a better selection.

    python -I analysis/stories_prep.py [--group-size 5]

Writes into <analysis>/checkpoints/stories/:
  dossiers/candidate_XX.md   human messages verbatim (<= 700 chars), agent reply excerpts, tool error counts
  candidates.json            why each candidate was chosen
  prompts/group_XX.md        prompts/labelers/story_narrator.md rendered for one subagent (a few dossiers each)
  out/                       where each narrator writes out/group_XX.json (validated by validate_stories.py)
"""
import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import HERE, KIT, cfg, ck_dir, connect, db_path, has_table, posix, read_csv, render_template  # noqa: E402

TEMPLATE = KIT / "prompts" / "labelers" / "story_narrator.md"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group-size", type=int, default=5, help="dossiers per narrator subagent")
    a = ap.parse_args()
    OUT = ck_dir("stories")
    for d in ("dossiers", "prompts", "out"):
        (OUT / d).mkdir(exist_ok=True)
    for f in (OUT / "dossiers").glob("candidate_*.md"):
        f.unlink()
    for f in (OUT / "prompts").glob("group_*.md"):
        f.unlink()
    db = connect()
    q = lambda s, *a: [dict(r) for r in db.execute(s, a)]
    sess = {r["session_id"]: r for r in q("SELECT * FROM sessions")}
    E = q("SELECT * FROM enriched_messages WHERE enriched=1 AND timestamp IS NOT NULL") if has_table(db, "enriched_messages") else []
    semantic = bool(E)
    if not semantic:  # contract flags as a fallback
        E = q("""SELECT message_id, session_id, timestamp, is_correction AS corr, is_rejected_output AS reject, 0 AS repeat,
                        is_positive_feedback AS praise, NULL AS tone, 0 AS frus, NULL AS cmp_agent, NULL AS qtag, 0 AS quote
                 FROM messages WHERE role='user' AND timestamp IS NOT NULL""")
    by_s = collections.defaultdict(list)
    for x in E:
        by_s[x["session_id"]].append(x)
    cand = []

    def add(kind, why, sessions, score):
        sessions = [S for S in sessions if S in sess]
        if not sessions or any(tuple(c["sessions"]) == tuple(sessions) for c in cand):
            return
        cand.append(dict(kind=kind, why=why, sessions=list(sessions), score=score))

    if semantic:
        fr = sorted(by_s.items(), key=lambda kv: -sum(x["frus"] for x in kv[1]))
        for S, g in fr[:4]:
            if sum(x["frus"] for x in g):
                add("frustration_saga", f"highest summed frustration ({sum(x['frus'] for x in g)}) over {len(g)} prompts", [S], sum(x["frus"] for x in g))

    def streak(g):
        best = cur = 0
        for x in sorted(g, key=lambda x: x["timestamp"]):
            cur = cur + 1 if (x["corr"] or x["reject"] or x["repeat"]) else 0
            best = max(best, cur)
        return best
    for S, g in sorted(by_s.items(), key=lambda kv: -streak(kv[1]))[:3]:
        if streak(g) >= 2:
            add("correction_marathon", f"{streak(g)} consecutive correcting/rejecting/repeating prompts", [S], streak(g))
    for S, g in by_s.items():
        g = sorted(g, key=lambda x: x["timestamp"])
        if semantic:
            f = next((i for i, x in enumerate(g) if x["frus"] >= 2), None)
            if f is not None and any(x["praise"] or x["tone"] in ("satisfied", "relieved", "excited") for x in g[f + 1:]):
                add("emotional_reversal", "clear frustration later followed by praise/relief in the same session", [S], sum(x["frus"] for x in g))
        else:
            f = next((i for i, x in enumerate(g) if x["corr"] or x["reject"]), None)
            if f is not None and sum(1 for x in g if x["corr"] or x["reject"]) >= 3 and any(x["praise"] for x in g[f + 1:]):
                add("emotional_reversal", "repeated corrections later followed by positive feedback in the same session", [S],
                    sum(1 for x in g if x["corr"] or x["reject"]))
    for r in q("SELECT session_id, active_minutes_estimated a FROM sessions WHERE active_minutes_estimated IS NOT NULL ORDER BY a DESC LIMIT 3"):
        add("marathon_session", f"one of the longest sessions ({round((r['a'] or 0) / 60, 1)} h active estimate)", [r["session_id"]], r["a"] or 0)
    sw = read_csv("agent_switches.csv")
    eps = {r["episode_id"]: r for r in read_csv("task_episodes.csv")}
    cmp_sessions = {x["session_id"] for x in E if x.get("cmp_agent")}
    ep = collections.defaultdict(list)
    for s in sw:
        ep[s["episode_id"]].append(s)
    ranked = sorted(ep.items(), key=lambda kv: -(len(kv[1]) * 2 + sum(1 for s in kv[1] if s["to_session"] in cmp_sessions or s["from_session"] in cmp_sessions) * 5
                                                 + float(eps[kv[0]]["active_minutes"] or 0) / 120))
    for E_id, ss in ranked[:6]:
        sids = json.loads(eps[E_id]["session_ids"])
        add("agent_switch", f"{len(ss)} agent switches in one task episode on {eps[E_id]['project_name']}", sids[:6], len(ss))
    for S in sorted(cmp_sessions)[:6]:
        add("agent_comparison", "human explicitly compares/mentions another agent", [S], 3)
    deb = sorted([e for e in eps.values() if e["main_category"] == "debugging"], key=lambda e: -float(e["active_minutes"] or 0))[:2]
    for e in deb:
        if float(e["active_minutes"] or 0) > 0:
            add("debugging_rabbit_hole", f"longest debugging episode ({round(float(e['active_minutes']) / 60, 1)} h) on {e['project_name']}",
                json.loads(e["session_ids"])[:5], float(e["active_minutes"]))
    pl = sorted([r for r in read_csv("project_lifecycles.csv") if r.get("is_unscoped_folder") != "1"], key=lambda r: -int(r["resurrections"] or 0))
    for r in pl[:2]:
        det = json.loads(r["resurrection_detail"] or "[]")
        if det:
            day = det[-1]["resumed_on"]
            sids = [x["session_id"] for x in q("SELECT session_id FROM sessions WHERE project_key=? AND local_date>=? ORDER BY started_at LIMIT 2", r["project_key"], day)]
            add("project_resurrection", f"{r['project_name']} revived after {det[-1]['dormant_days']} dormant days", sids, int(r["resurrections"]))
    if semantic:
        for x in sorted([x for x in E if x["qtag"] == "ambitious"], key=lambda x: -x["quote"])[:3]:
            add("ambitious_launch", "first-class ambitious prompt", [x["session_id"]], x["quote"])
    cand.sort(key=lambda c: -c["score"])
    for i, c in enumerate(cand, 1):
        lines = [f"# Candidate {i:02d}: {c['kind']}", f"Selected because: {c['why']}", ""]
        for S in c["sessions"]:
            s = sess.get(S, {})
            lines.append(f"## Session {S}\nplatform={s.get('platform')} environment={s.get('environment')} project={s.get('project_name')} "
                         f"title={s.get('session_title')!r} start_local={s.get('start_local')} outcome={s.get('outcome')} "
                         f"category={s.get('primary_category')} summary={s.get('summary')!r}")
            terr = q("SELECT count(*) n, sum(status='error') e FROM tool_calls WHERE session_id=?", S)[0]
            lines.append(f"tool_calls={terr['n']} tool_errors={terr['e'] or 0}\n")
            for m in q("SELECT message_id, role, ts_local, content FROM messages WHERE session_id=? AND role IN ('user','assistant') ORDER BY timestamp", S):
                if m["role"] == "user":
                    lines.append(f"[HUMAN {m['message_id']} @ {m['ts_local']}]\n{(m['content'] or '')[:700]}\n")
                else:
                    lines.append(f"[agent @ {m['ts_local']}] {(m['content'] or '')[:260]}\n")
            lines.append("")
        (OUT / "dossiers" / f"candidate_{i:02d}.md").write_text("\n".join(lines), encoding="utf-8")
        c["dossier"] = f"dossiers/candidate_{i:02d}.md"
        c["chars"] = sum(len(l) for l in lines)
    (OUT / "candidates.json").write_text(json.dumps(dict(selection="enrichment" if semantic else "contract flags + quantitative",
                                                         candidates=cand), indent=1), encoding="utf-8")
    # narrator groups, balanced by size
    gs = max(1, a.group_size)
    ngroups = max(1, -(-len(cand) // gs)) if cand else 0
    groups, sizes = [[] for _ in range(ngroups)], [0] * ngroups
    for c in sorted(cand, key=lambda c: -c["chars"]):
        i = min(range(ngroups), key=lambda k: (len(groups[k]) >= gs, sizes[k]))
        groups[i].append(c); sizes[i] += c["chars"]
    for i, g in enumerate(groups, 1):
        g.sort(key=lambda c: c["dossier"])
        render_template(TEMPLATE, OUT / "prompts" / f"group_{i:02d}.md",
                        DOSSIERS="\n".join(f"- {c['dossier']}  ({c['kind']}: {c['why']})" for c in g),
                        STORIES_DIR=posix(OUT), OUTPUT=posix(OUT / "out" / f"group_{i:02d}.json"),
                        VALIDATOR=posix(HERE / "validate_stories.py"), DB=posix(db_path()),
                        PYTHON=Path(sys.executable).as_posix(), YEAR=cfg().year)
    for c in cand:
        print(c["dossier"], c["kind"], c["chars"] // 1000, "kB", c["why"][:90])
    print(f"{len(cand)} candidates ({'enrichment' if semantic else 'no enrichment yet: contract flags'}); "
          f"{ngroups} narrator prompt(s) in {posix(OUT / 'prompts')}")


if __name__ == "__main__":
    main()
