"""Behavioural hypotheses and patterns (writes checkpoints/insight_findings.json).

Deterministic findings (regexes, counts, lengths) use every human prompt with a timestamp and run in the `quant`
stage. Semantic findings use the validated LLM enrichment (table enriched_messages, built by semantic.py); while it
does not exist they are written with status="pending" and value=None. Run again after semantic.py.
"""
from __future__ import annotations

import collections
import json
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import Findings, connect, has_table, present_platforms, read_csv, scope_text  # noqa: E402

F = Findings("measured", f"human prompts / sessions in {scope_text()}, all platforms present")
PENDING = "Needs message enrichment (checkpoints/enrich): run the LLM batches, then `run_all.py all`."

STOP = set("the and for you that this with are can have not but was all what how its it's from your just about into then "
           "there they them this these those our out get got let make now one use using also when where which will would "
           "should could need want like some any more here".split())
WORKFLOW_TERMS = r"\b(plan mode|subagents?|sub-agents?|skills?|worktrees?|mcp|hooks?|tdd|brainstorm\w*|ultrathink|think hard|code review|parallel agents?)\b"


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def rate(xs, pred):
    xs = list(xs)
    return round(sum(1 for x in xs if pred(x)) / len(xs), 3) if xs else None


def quarter(m):
    return f"Q{(int(m[5:7]) - 1) // 3 + 1}"


def main():
    db = connect()
    q = lambda s, *a: [dict(r) for r in db.execute(s, a)]
    plats = present_platforms(db)
    envs = [r[0] for r in db.execute("SELECT DISTINCT environment FROM messages WHERE role='user' AND environment IS NOT NULL ORDER BY 1")]
    M = q("""SELECT m.message_id, m.session_id, m.platform, m.environment, m.project_name, m.timestamp, m.local_date, m.local_hour,
                    m.weekday, m.month, m.intent, m.content, length(m.content) AS chars, s.primary_category
             FROM messages m JOIN sessions s USING(session_id) WHERE m.role='user' AND m.timestamp IS NOT NULL ORDER BY m.timestamp""")
    for x in M:
        x["content"] = x["content"] or ""
        x["chars"] = x["chars"] or 0
    sess = {r["session_id"]: r for r in q("SELECT * FROM sessions")}
    E = []
    if has_table(db, "enriched_messages"):
        lab = {r["message_id"]: r for r in q("SELECT * FROM enriched_messages WHERE enriched=1")}
        for x in M:
            o = lab.get(x["message_id"])
            if o:
                y = dict(o, content=x["content"], chars=x["chars"])
                y["req"] = json.loads(y["req"] or "[]"); y["prof"] = json.loads(y["prof"] or "[]")
                E.append(y)
    sem = bool(E)
    n = len(M)
    byq = collections.defaultdict(list)
    for x in M:
        byq[quarter(x["month"])].append(x)
    by_s = collections.defaultdict(list)
    for x in M:
        by_s[x["session_id"]].append(x)
    # ======================= deterministic =======================
    F.add("prompt_length_trend", "Median human prompt length per quarter (chars)", {k: med([x["chars"] for x in v]) for k, v in sorted(byq.items())},
          "Median characters of human prompts per quarter.", n=n,
          by_platform={p: {k: med([x["chars"] for x in v if x["platform"] == p]) for k, v in sorted(byq.items())} for p in plats},
          limitations="Pasted logs inflate length; prompt-history-only months may store typed text only.")
    tpp = q("""SELECT s.platform, substr(s.local_date,1,7) m, sum(s.tool_call_count) t, sum(s.user_message_count) u
               FROM sessions s WHERE s.record_completeness='full_transcript' AND s.local_date IS NOT NULL GROUP BY 1,2 ORDER BY 1,2""")
    F.add("tool_calls_per_prompt", "Agent tool calls per human prompt (full transcripts), by month",
          [dict(platform=r["platform"], month=r["m"], ratio=round(r["t"] / r["u"], 1) if r["u"] and r["t"] is not None else None) for r in tpp],
          "sum(tool_call_count)/sum(user_message_count) over full-transcript sessions", n=sum(r["u"] or 0 for r in tpp),
          limitations="Only months with surviving full transcripts.")
    if len(envs) >= 2:
        env = {}
        for e in envs:
            g = [x for x in M if x["environment"] == e]
            env[e] = dict(prompts=len(g), median_chars=med([x["chars"] for x in g]), late_night=rate(g, lambda x: x["local_hour"] < 5),
                          platform_shares={p: rate(g, lambda x, p=p: x["platform"] == p) for p in plats},
                          top_projects=collections.Counter(x["project_name"] for x in g).most_common(5),
                          top_categories=collections.Counter(x["primary_category"] for x in g).most_common(4),
                          frustration=rate([y for y in E if y["environment"] == e], lambda y: y["frus"] >= 2) if sem else None)
        distros = sorted({s["wsl_distribution"] for s in sess.values() if s.get("wsl_distribution")})
        F.add("environment_profiles", "Working style per environment (e.g. Windows vs WSL)", env, "Per-environment aggregates of human prompts.",
              n=n, environments=envs, wsl_distributions=distros)
    eps = read_csv("task_episodes.csv")
    if len(plats) >= 2:
        cats = collections.defaultdict(collections.Counter)
        for s in sess.values():
            cats[s["platform"]][s["primary_category"]] += 1
        F.add("category_mix_by_agent", "Task category mix by agent (sessions)",
              {p: {k: round(v / sum(cc.values()), 3) for k, v in cc.most_common()} for p, cc in cats.items()},
              "share of sessions per primary_category", kind="semantic", n=len(sess),
              limitations="primary_category is a session label from the labelling phase; None = unlabelled.")
        first_agent, last_agent = collections.Counter(), collections.Counter()
        role_cat = collections.defaultdict(collections.Counter)
        for e in eps:
            if "+" in e["platforms"]:
                ids = [S for S in json.loads(e["session_ids"]) if S in sess]
                if not ids:
                    continue
                first_agent[sess[ids[0]]["platform"]] += 1; last_agent[sess[ids[-1]]["platform"]] += 1
                for S in ids:
                    role_cat[sess[S]["platform"]][sess[S]["primary_category"]] += 1
        F.add("agent_stage_roles", "Who opens and who closes multi-agent task episodes",
              dict(opens=dict(first_agent), closes=dict(last_agent), categories={p: cc.most_common(4) for p, cc in role_cat.items()}),
              "Order of platforms in episodes with more than one agent.", n=sum(first_agent.values()), kind="estimate",
              limitations="Episode grouping heuristic (same project, <= 3 h gap).")
    act = {S: (s["active_minutes_estimated"] or 0) for S, s in sess.items()}
    firsts = {S: g[0] for S, g in by_s.items() if S in act}
    base = statistics.mean(act[S] for S in firsts) if firsts else 0
    words = collections.defaultdict(list)
    for S, x in firsts.items():
        for t in set(re.findall(r"[a-z][a-z']{2,}", x["content"].lower()[:400])):
            words[t].append(act[S])
    min_n = max(5, min(12, len(firsts) // 40))
    lift = sorted([(t, round(statistics.mean(v) / base, 2), len(v)) for t, v in words.items() if len(v) >= min_n and t not in STOP],
                  key=lambda x: -x[1]) if base else []
    F.add("long_session_predictors", "Words in the first prompt associated with longer sessions", lift[:15],
          f"mean active minutes of sessions whose first prompt contains the word / overall mean (words in >= {min_n} first prompts)",
          kind="estimate", n=len(firsts), shortest=lift[-10:], baseline_minutes=round(base, 1),
          limitations="Correlational, small samples; prompt-only sessions have ~0 active minutes which lowers baselines.")
    low = lambda x: x["content"].lower()
    F.add("politeness_literal", "Literal 'please' and 'thanks' in prompts",
          sum(1 for x in M if re.search(r"\b(thanks|thank you|thx|ty|merci|danke|gracias)\b", low(x))),
          "regex on human text (thanks / thank you / thx / ty and a few non-English forms)", n=n,
          please_literal=sum(1 for x in M if re.search(r"\b(please|pls|plz|stp|bitte|por favor)\b", low(x))))
    norm = collections.Counter(re.sub(r"\s+", " ", x["content"].strip().lower()) for x in M if 0 < len(x["content"].strip()) < 40)
    F.add("most_repeated_messages", "Most frequent short human messages", norm.most_common(15), "exact (case-folded) messages < 40 chars", n=n)
    stuck = [x for x in M if re.search(r"\b(stuck|frozen|hanging|taking (so )?long|still running|are you (still )?(there|working|alive))\b", low(x))]
    F.add("stuck_checks", "Messages asking whether the agent is stuck / slow", len(stuck),
          "regex on human text (stuck, frozen, taking so long, still running...)", n=n,
          by_platform=dict(collections.Counter(x["platform"] for x in stuck)), evidence=[x["message_id"] for x in stuck[:15]])
    rl = [x for x in M if "rate-limit" in x["content"] or re.search(r"\b(rate limit|usage limit|ran out of tokens|hit the limit|out of credits|limit reached|weekly limit)\b", low(x))]
    F.add("rate_limit_mentions", "Messages about rate/usage limits or running out of tokens", len(rl), "regex on human text", n=n,
          by_platform=dict(collections.Counter(x["platform"] for x in rl)), evidence=[x["message_id"] for x in rl[:10]])
    excl = [x for x in M if "!!!" in x["content"]]
    F.add("triple_exclamations", "Messages containing '!!!'", len(excl), "literal count", n=n, evidence=[x["message_id"] for x in excl[:10]])
    caps_all = [x for x in M if len(re.findall(r"\b[A-Z]{3,}\b", x["content"])) >= 3]
    voice = [x for x in M if len(re.findall(r"\b(uh|um|uhm|erm)\b", low(x))) >= 2]
    F.add("dictated_prompts", "Prompts that look dictated (2+ 'uh'/'um')", len(voice), "regex count of filler words", n=n,
          by_platform=dict(collections.Counter(x["platform"] for x in voice)), evidence=[x["message_id"] for x in voice[:8]])
    sleep = [x for x in M if re.search(r"\b(go(ing)? to sleep|go to bed|going to bed|i'?m off to bed|while i sleep|while i'?m asleep|overnight|good ?night)\b", low(x))]
    F.add("bedtime_handoffs", "Messages handing work to the agent before sleeping", len(sleep), "regex on human text", n=n,
          evidence=[x["message_id"] for x in sleep[:20]])
    sk = collections.Counter()
    for x in M:
        t = x["content"]
        m = re.match(r"\s*/([a-z][a-z0-9_-]{1,30}(?::[a-z0-9_-]+)?)(?=\s|$)", t.lower())  # slash command at message start
        if m:
            sk["/" + m.group(1)] += 1
        for s in re.findall(WORKFLOW_TERMS, t.lower()):
            sk[re.sub(r"s$", "", s) if s.endswith("s") and s not in ("hooks",) else s] += 1
    F.add("workflow_skill_mentions", "Slash commands and workflow features named in prompts", sk.most_common(10),
          "regex on human text: a '/command' at the start of a prompt plus workflow terms (plan mode, subagent, skill, worktree, MCP, hooks, TDD...)", n=n,
          limitations="Built-in slash commands are often stripped upstream; only what reached the history is counted.")
    hrs = collections.Counter(x["local_hour"] for x in M)
    gap, best_gap, cur_start = 0, (0, None), None
    for h in list(range(24)) * 2:
        if hrs.get(h, 0) == 0:
            cur_start = h if gap == 0 else cur_start
            gap += 1
            if gap > best_gap[0] and gap <= 24:
                best_gap = (gap, cur_start)
        else:
            gap = 0
    F.add("night_owl_profile", "Prompts by local hour", {h: hrs.get(h, 0) for h in range(24)}, "count of human prompts per hour", n=n,
          after_midnight_0_4=sum(hrs.get(h, 0) for h in range(4)), quietest_hours=dict(length=best_gap[0], start_hour=best_gap[1]),
          earliest_hour_with_activity=min((h for h in hrs if h >= 5), default=None),
          last_hour_before_dawn=max((h for h in hrs if h < 5), default=None))
    pl = read_csv("project_lifecycles.csv")
    one_day = [r for r in pl if int(r["active_days"] or 0) == 1 and r.get("is_unscoped_folder") != "1"]
    F.add("one_day_projects", "Projects touched on a single day only", len(one_day), "projects with active_days=1 (unscoped folders excluded)",
          n=len(pl), examples=[r["project_name"] for r in one_day[:15]])
    # ======================= semantic =======================
    if not sem:
        for fid, title in (("autonomy_trend", "Share of prompts explicitly delegating autonomy, per quarter"),
                           ("verify_trend", "Share of prompts asking for verification/testing, per quarter"),
                           ("scope_expansion_rate", "Sessions where scope changes after the first prompt"),
                           ("frustration_by_prompt_index", "Frustration rate by position in session"),
                           ("gratitude_total", "Messages expressing gratitude"), ("approval_share", "Share of prompts that are approvals"),
                           ("caps_lock_moments", "Frustrated messages with 3+ ALL-CAPS words"),
                           ("weekend_mood", "Frustration and prompt length: weekend vs weekday")):
            F.pending(fid, title, PENDING)
    else:
        eq = collections.defaultdict(list)
        for x in E:
            eq[quarter(x["month"])].append(x)
        F.add("autonomy_trend", "Share of prompts explicitly delegating autonomy, per quarter",
              {k: rate(v, lambda x: "autonomy" in x["req"]) for k, v in sorted(eq.items())}, "autonomy in req / prompts", kind="semantic", n=len(E))
        F.add("verify_trend", "Share of prompts asking for verification/testing, per quarter",
              {k: rate(v, lambda x: "verify" in x["req"]) for k, v in sorted(eq.items())}, "verify in req / prompts", kind="semantic", n=len(E))
        es = collections.defaultdict(list)
        for x in E:
            es[x["session_id"]].append(x)
        for g in es.values():
            g.sort(key=lambda x: x["timestamp"])
        multi = {S: g for S, g in es.items() if len(g) >= 4}
        scoped = [S for S, g in multi.items() if any(x["scope"] or x["idea"] for x in g[1:])]
        F.add("scope_expansion_rate", "Sessions (>= 4 prompts) where scope changes or a new idea appears after the first prompt",
              round(len(scoped) / len(multi), 3) if multi else None,
              "sessions with scope|idea in prompts 2..n / sessions with >= 4 prompts", kind="semantic", n=len(multi), evidence=scoped[:10])
        pos_fr = collections.defaultdict(list)
        for g in es.values():
            for i, x in enumerate(g):
                pos_fr[min(i // 10, 5)].append(x["frus"] >= 2)
        F.add("frustration_by_prompt_index", "Frustration rate by position in session (bins of 10 prompts)",
              {(f"{k*10+1}-{k*10+10}" if k < 5 else "51+"): round(sum(v) / len(v), 3) for k, v in sorted(pos_fr.items())},
              "frus>=2 rate per bin", kind="semantic", n=len(E))
        F.add("gratitude_total", "Messages expressing gratitude ('thanks')", sum(x["thanks"] for x in E), "count thanks=1", kind="semantic",
              n=len(E), polite=sum(x["polite"] for x in E), praise=sum(x["praise"] for x in E),
              please_literal=sum(1 for x in E if re.search(r"\b(please|pls|plz)\b", x["content"].lower())),
              thanks_literal=sum(1 for x in E if re.search(r"\b(thanks|thank you|thx|ty)\b", x["content"].lower())))
        approvals = sum(1 for x in E if x["intent"] == "approve")
        F.add("approval_share", "Share of prompts that are approvals ('yes', 'go ahead', 'continue')", round(approvals / len(E), 3),
              "intent='approve' / prompts", kind="semantic", n=len(E), count=approvals)
        caps = [x for x in E if len(re.findall(r"\b[A-Z]{3,}\b", x["content"])) >= 3 and x["frus"] >= 1]
        F.add("caps_lock_moments", "Frustrated messages with 3+ ALL-CAPS words", len(caps), "frus>=1 and >=3 all-caps words", n=len(E),
              evidence=[x["message_id"] for x in caps[:10]], all_caps_messages=len(caps_all))
        wk = {k: [x for x in E if (x["weekday"] in ("Sat", "Sun")) == k] for k in (True, False)}
        F.add("weekend_mood", "Frustration and prompt length: weekend vs weekday",
              {"weekend": dict(frus=rate(wk[True], lambda x: x["frus"] >= 2), chars=med([x["chars"] for x in wk[True]])),
               "weekday": dict(frus=rate(wk[False], lambda x: x["frus"] >= 2), chars=med([x["chars"] for x in wk[False]]))},
              "rates per day type", kind="semantic", n=len(E))
    F.write("insight_findings.json")
    print(f"insights: {sum(f['status'] == 'ok' for f in F.items)} ok, {sum(f['status'] == 'pending' for f in F.items)} pending "
          f"(enriched prompts: {len(E)}/{n})")


if __name__ == "__main__":
    main()
