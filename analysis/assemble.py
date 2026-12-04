"""Assemble memorable_quotes.json, memorable_stories.json, findings.json, wrapped_candidates.json and
analysis_report.md in <workspace>/analysis/.

Every quote is re-verified as an exact substring of a human message in unified_history.sqlite. Narratives are
templates filled with computed values, and their wording branches on the data (rising vs falling, which agent leads,
...): nothing about a specific person is hard-coded. 'kind' separates measured / estimate / semantic / editorial.
Narratives address the user as "you"; pronouns in LLM-written text are neutralised.
A candidate whose findings are missing or pending (e.g. no enrichment yet, only one platform) is skipped and listed
in wrapped_candidates.json -> skipped.
"""
from __future__ import annotations

import collections
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import HERE, an_dir, cfg, ck_dir, connect, env_label, has_table, label, present_platforms, read_csv  # noqa: E402
from analysis.validate_stories import check as check_stories  # noqa: E402

PRON = [(r"\bhimself\b", "themselves"), (r"\bherself\b", "themselves"), (r"\bhis\b", "their"), (r"\bher\b", "their"),
        (r"\bHe\b", "They"), (r"\bhe\b", "they"), (r"\bShe\b", "They"), (r"\bshe\b", "they"), (r"\bhim\b", "them")]
CAT_SHORT = {"testing_quality_assurance": "testing/QA", "infrastructure_deployment": "infra/deploy", "refactoring_optimization": "refactoring",
             "research_experimentation": "research", "architecture_planning": "architecture", "product_business_strategy": "product strategy",
             "design_ui_ux": "design/UI", "content_documentation": "docs/content", "learning_explanation": "learning",
             "administration_productivity": "admin", "feature_development": "feature-building", "data_analysis": "data analysis"}
SOURCES = {"metrics_findings.json": "analysis/metrics.py", "semantic_findings.json": "analysis/semantic.py",
           "insight_findings.json": "analysis/insights.py"}


def neutral(t):
    if not t:
        return t
    for a, b in PRON:
        t = re.sub(a, b, t)
    return t


def pct(x, d=1):
    v = round((x or 0) * 100, d)
    return f"{int(v) if d == 0 else v}%"


def load_findings():
    F = {}
    for f, src in SOURCES.items():
        for x in json.loads((ck_dir() / f).read_text(encoding="utf-8")) if (ck_dir() / f).exists() else []:
            x["source_script"] = src
            F[x["id"]] = x
    return F


class Cands:
    def __init__(self, F):
        self.F, self.C, self.skipped = F, [], []

    def ok(self, *ids):
        return all(i in self.F and self.F[i].get("status", "ok") == "ok" and self.F[i].get("value") is not None for i in ids)

    def add(self, title, category, headline, stat, data, evidence, confidence, kind, viz, narrative, novelty, personal,
            reliability, humor, visual, finding_ids=()):
        self.C.append(dict(id=None, title=title, category=category, headline_statistic=headline, value=stat, supporting_data=data,
                           evidence=[e for e in evidence if e], finding_ids=list(finding_ids), confidence=confidence, kind=kind,
                           suggested_visualization=viz, narrative=narrative,
                           scores=dict(novelty=novelty, personal_relevance=personal, reliability=reliability, humor=humor, visual=visual)))

    def guard(self, name, needs, fn):
        """Run one generator; skip it (with the reason) when its findings are missing/pending or the data is too thin."""
        if not self.ok(*needs):
            self.skipped.append(dict(candidate=name, reason="needs " + ", ".join(i for i in needs if not self.ok(i))))
            return
        try:
            r = fn()
            if r is False:
                self.skipped.append(dict(candidate=name, reason="not enough data"))
        except (IndexError, KeyError, ZeroDivisionError, TypeError, ValueError) as e:
            self.skipped.append(dict(candidate=name, reason=f"not enough data ({type(e).__name__}: {e})"))


def trend_word(a, b, up="rose", down="fell", flat="held steady", tol=0.15):
    if a is None or b is None:
        return flat
    if a == 0 and b == 0:
        return flat
    if a == 0:
        return up
    r = b / a
    return up if r > 1 + tol else down if r < 1 - tol else flat


def build_quotes(db, q):
    if not has_table(db, "enriched_messages"):
        return []
    pool = q("""SELECT e.*, m.content, s.session_title FROM enriched_messages e
                JOIN messages m USING(message_id) JOIN sessions s USING(session_id)
                WHERE e.enriched=1 AND (e.quote>=2 OR (e.quote=1 AND e.frus>=2)) ORDER BY e.quote DESC, e.frus DESC, e.timestamp""")
    seen, quotes = set(), []
    for x in pool:
        content = x["content"] or ""
        text = content if len(content) <= 420 else (x["ev"] if x["ev"] and x["ev"] in content else content[:420])
        if not text.strip() or text not in content:
            continue
        key = re.sub(r"[^a-z0-9]+", "", text.lower())[:80]
        if key in seen:
            continue
        seen.add(key)
        pr = db.execute("SELECT content FROM messages WHERE session_id=? AND role='assistant' AND timestamp<? ORDER BY timestamp DESC LIMIT 1",
                        (x["session_id"], x["timestamp"])).fetchone()
        nxt = db.execute("SELECT content FROM messages WHERE session_id=? AND role='user' AND timestamp>? ORDER BY timestamp LIMIT 1",
                         (x["session_id"], x["timestamp"])).fetchone()
        quotes.append(dict(quote_id=f"Q{len(quotes) + 1:03d}", text=text, is_full_message=text == content, message_id=x["message_id"],
                           timestamp_utc=x["timestamp"], timestamp_local=x["ts_local"], platform=x["platform"], environment=x["environment"],
                           project=x["project_name"], session_id=x["session_id"], session_title=x["session_title"],
                           context_before_agent_reply=(pr[0][-240:] if pr and pr[0] else None),
                           context_next_human_message=(nxt[0][:200] if nxt and nxt[0] else None),
                           tag=x["qtag"] or ("frustrated" if x["frus"] >= 2 else None), quotability=x["quote"],
                           why_interesting=neutral(x["qwhy"]) or "High frustration level", tone=x["tone"], frustration=x["frus"],
                           nickname=x["nick"], profanity=json.loads(x["prof"] or "[]"), confidence=x["conf"], verified_exact_substring=True))
    return quotes


def build_stories():
    stories, rejected = [], {}
    d = ck_dir("stories") / "out"
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        errs, _ = check_stories(f)
        if errs:
            rejected[f.name] = errs[:3]
            print("story file rejected", f.name, errs[:3])
            continue
        for s in json.loads(f.read_text(encoding="utf-8")):
            s["summary"] = neutral(s.get("summary"))
            for b in s.get("beats", []):
                b["event"] = neutral(b.get("event"))
            for qq in s.get("quotes", []):
                qq["why"] = neutral(qq.get("why"))
            s["source"] = f"checkpoints/stories/out/{f.name}"
            stories.append(s)
    stories.sort(key=lambda s: -(s["interest"] * 2 + s["humor"]))
    for i, s in enumerate(stories, 1):
        s["story_id"] = f"S{i:02d}"
    return stories, rejected


def main():
    c = cfg()
    A = an_dir()
    db = connect()
    q = lambda s, *a: [dict(r) for r in db.execute(s, a)]
    plats = present_platforms(db)
    two = len(plats) >= 2
    F = load_findings()
    quotes = build_quotes(db, q)
    (A / "memorable_quotes.json").write_text(json.dumps(quotes, indent=1, ensure_ascii=False), encoding="utf-8")
    stories, rejected_stories = build_stories()
    (A / "memorable_stories.json").write_text(json.dumps(stories, indent=1, ensure_ascii=False), encoding="utf-8")
    allf = list(F.values())
    (A / "findings.json").write_text(json.dumps(dict(
        generated_by="analysis/run_all.py", year=c.year, timezone=c.tz_name, platforms=plats,
        kinds={"measured": "direct count/aggregate over recorded data",
               "estimate": "derived with an explicit heuristic (e.g. 5-min activity gaps, episode grouping)",
               "semantic": "aggregates of LLM content-review labels (enriched_messages, classification fields)",
               "editorial": "interpretation/humour, only in wrapped_candidates"},
        pending=[f["id"] for f in allf if f.get("status") == "pending"], findings=allf), indent=1, ensure_ascii=False, default=str),
        encoding="utf-8")
    K = Cands(F)
    v = lambda k: F[k]["value"]
    g = lambda k, a, d=None: F[k].get(a, d)
    Y = c.year
    L = label
    # ================================================================ volume & rhythm
    def overview():
        tp, tc = v("total_human_prompts"), v("total_tool_calls")
        nar = f"You typed {tp:,} prompts across {v('total_sessions'):,} sessions"
        nar += f" and your agents answered with {tc:,} tool calls — roughly {round(tc / tp, 1)} actions for every prompt you wrote." if tc else "."
        K.add("The year in numbers", "overview", f"{tp:,} prompts, {v('total_sessions'):,} sessions, {tc:,} tool calls", tp,
              {k: v(f"total_{k}") for k in ("sessions", "human_prompts", "assistant_messages", "tool_calls", "projects")}, [], 0.95, "measured",
              "big-number stack", nar, 2, 4, 5, 2, 4, ["total_sessions", "total_human_prompts", "total_tool_calls"])
    K.guard("overview", ["total_human_prompts", "total_sessions", "total_tool_calls"], overview)

    def hours():
        if not v("active_time_total"):
            return False
        K.add("Hours spent pair-programming with AI", "overview", f"{v('active_time_total')} hours of measurable interaction", v("active_time_total"),
              dict(overlap_removed=g("active_time_total", "overlap_removed_hours")), [], 0.6, "estimate", "clock / hourglass",
              f"At least {v('active_time_total')} hours of back-and-forth with agents (overlapping sessions counted once; "
              f"{g('active_time_total', 'overlap_removed_hours')} h of parallel sessions removed). Prompt-only history adds an unknown amount on top.",
              3, 4, 3, 1, 3, ["active_time_total"])
    K.guard("hours", ["active_time_total"], hours)
    K.guard("active_days", ["active_days"], lambda: K.add(
        "Active days", "rhythm", f"{v('active_days')} days with at least one prompt", v("active_days"), {}, [], 0.9, "measured", "calendar heatmap",
        f"You talked to a coding agent on {v('active_days')} different days in {Y}.", 2, 4, 4, 1, 5, ["active_days"]))

    def streak():
        if v("longest_streak") < 2:
            return False
        K.add("The streak", "rhythm", f"{v('longest_streak')} days in a row", v("longest_streak"),
              dict(start=g("longest_streak", "start"), end=g("longest_streak", "end")), [], 0.9, "measured", "streak bar on calendar",
              f"From {g('longest_streak', 'start')} to {g('longest_streak', 'end')} you did not skip a single day — "
              f"{v('longest_streak')} consecutive days with an agent.", 3, 4, 4, 2, 4, ["longest_streak"])
    K.guard("streak", ["longest_streak"], streak)

    def silence():
        if not v("longest_break"):
            return False
        K.add("The longest silence", "rhythm", f"{v('longest_break')} days without a prompt", v("longest_break"),
              dict(after=g("longest_break", "after"), before=g("longest_break", "before")), [], 0.6, "measured", "gap on timeline",
              f"Your longest recorded break lasted {v('longest_break')} days ({g('longest_break', 'after')} → {g('longest_break', 'before')}). "
              "Or the history just went missing — the data can't tell.", 2, 3, 3, 2, 3, ["longest_break"])
    K.guard("silence", ["longest_break"], silence)
    K.guard("busiest_day", ["busiest_day_prompts"], lambda: K.add(
        "Busiest day", "rhythm", f"{v('busiest_day_prompts')} prompts on {g('busiest_day_prompts', 'date')}", v("busiest_day_prompts"),
        dict(top10=g("busiest_day_prompts", "top10")), [], 0.9, "measured", "spike on daily line chart",
        f"On {g('busiest_day_prompts', 'date')} you sent {v('busiest_day_prompts')} prompts"
        + (f" — about one every {round(600 / v('busiest_day_prompts'))} minutes over a ten-hour day." if v("busiest_day_prompts") >= 20 else "."),
        3, 4, 4, 2, 4, ["busiest_day_prompts"]))

    def longest_day():
        if not v("busiest_day_active"):
            return False
        K.add("Longest day at the keyboard", "rhythm", f"{v('busiest_day_active')} hours of activity on {g('busiest_day_active', 'date')}",
              v("busiest_day_active"), dict(top10=g("busiest_day_active", "top10")), [], 0.6, "estimate", "24h ring",
              f"{g('busiest_day_active', 'date')}: about {v('busiest_day_active')} hours of agent activity in one day.", 3, 4, 3, 2, 4,
              ["busiest_day_active"])
    K.guard("longest_day", ["busiest_day_active"], longest_day)
    hrs = {int(k): n for k, n in (v("night_owl_profile") or {}).items()} if K.ok("night_owl_profile") else {}
    K.guard("peak_hour", ["peak_hour"], lambda: K.add(
        "Favourite coding hour", "rhythm", f"{v('peak_hour')}:00 is your hour", v("peak_hour"), dict(by_hour=hrs), [], 0.9, "measured",
        "radial clock histogram", f"Most of your prompts land around {v('peak_hour')}:00 — {pct(g('peak_hour', 'share'))} of the year's prompts in one hour.",
        2, 4, 5, 1, 5, ["peak_hour"]))

    def night_owl():
        night = sum(hrs.get(h, 0) for h in range(4))
        qh = g("night_owl_profile", "quietest_hours") or {}
        total = sum(hrs.values())
        share = night / total if total else 0
        if night == 0:
            K.add("Early to bed", "rhythm", "0 prompts between midnight and 4 am", 0, dict(by_hour=hrs), [], 0.9, "measured", "24h clock, dark at night",
                  "Not a single prompt between midnight and 4 am all year. Your agents only ever saw you at civilised hours.", 3, 4, 5, 3, 4,
                  ["night_owl_profile"])
            return
        dead = ""
        if qh.get("length", 0) >= 2:
            a, b = qh["start_hour"], (qh["start_hour"] + qh["length"]) % 24
            dead = f"; zero between {a:02d}:00 and {b:02d}:00"
        title = "Night owl certified" if share >= 0.08 else "Occasional night shift"
        K.add(title, "rhythm", f"{night:,} prompts between midnight and 4 am{dead}", night, dict(by_hour=hrs, quietest_hours=qh), [], 0.9, "measured",
              "24h clock with a dark gap",
              f"{night:,} prompts after midnight ({pct(share)} of the year)"
              + (f", and not one single prompt between {qh['start_hour']:02d}:00 and {(qh['start_hour'] + qh['length']) % 24:02d}:00 all year." if dead else ".")
              + (" The agents never saw your sunrise." if dead and qh["start_hour"] <= 6 <= qh["start_hour"] + qh["length"] else ""),
              5 if share >= 0.08 else 3, 5, 5, 4 if share >= 0.08 else 2, 5, ["night_owl_profile", "late_night_share"])
    K.guard("night_owl", ["night_owl_profile"], night_owl)

    def midnight_vs_morning():
        m, nine = hrs.get(0, 0), hrs.get(9, 0)
        if m + nine == 0:
            return False
        if m > nine:
            ratio = round(m / nine, 1) if nine else None
            K.add("Midnight beats 9 am", "rhythm", f"{m} prompts at 00:xx vs {nine} at 09:xx", m, dict(by_hour=hrs), [], 0.9, "measured",
                  "bar chart hour 0 vs 9", f"You sent more prompts at midnight ({m}) than at 9 am ({nine})"
                  + (f" — about {ratio} to one." if ratio else ". Mornings simply did not happen."), 4, 5, 5, 4, 4, ["night_owl_profile"])
        else:
            K.add("Morning person", "rhythm", f"{nine} prompts at 09:xx vs {m} at midnight", nine, dict(by_hour=hrs), [], 0.9, "measured",
                  "bar chart hour 9 vs 0", f"9 am ({nine} prompts) beats midnight ({m}). You and your agents keep office hours.", 3, 4, 5, 2, 3,
                  ["night_owl_profile"])
    K.guard("midnight_vs_morning", ["night_owl_profile"], midnight_vs_morning)

    def night_mood():
        fb = v("frustration_by_hour_band")
        night, morning = fb.get("00-05"), fb.get("05-12")
        day = [x for x in (fb.get("12-18"), fb.get("18-24")) if x is not None]
        base = morning if morning is not None else (sum(day) / len(day) if day else None)
        if night is None or base is None or (g("frustration_by_hour_band", "prompts") or {}).get("00-05", 0) < 30:
            return False
        if night > base * 1.3:
            K.add("Midnight coding personality", "behaviour", f"Frustration {round(night / max(base, 0.001), 1)}x higher after midnight", night, fb, [], 0.65,
                  "semantic", "two faces: day vs night", f"Daytime you is calm ({pct(base)} frustrated prompts). After midnight it's {pct(night)}. "
                  "The 1 am version of you has opinions.", 5, 5, 3, 4, 4, ["frustration_by_hour_band"])
        else:
            K.add("Calm after midnight", "behaviour", f"{pct(night)} frustrated after midnight vs {pct(base)} by day", night, fb, [], 0.6, "semantic",
                  "moon with a zen face", "Late nights did not make you crankier: the after-midnight you is as patient as the daytime one.",
                  4, 4, 3, 3, 3, ["frustration_by_hour_band"])
    K.guard("night_mood", ["frustration_by_hour_band"], night_mood)

    def weekend():
        r = v("weekend_vs_weekday")
        nar = (f"Weekends got {round(r * 100)}% of a weekday's prompt volume. Rest is a suggestion." if r >= 0.5 else
               f"Weekends got only {round(r * 100)}% of a weekday's prompt volume. You actually take weekends off. Mostly.")
        if r > 1:
            nar = f"A weekend day carried {r}x the prompts of a weekday. Side projects have no office hours."
        K.add("Weekend warrior?", "rhythm", f"Weekend days carry {r}x the prompts of a weekday", r, g("weekend_vs_weekday", "by_weekday"), [], 0.8,
              "measured", "weekday bar chart", nar, 2, 3, 4, 2, 3, ["weekend_vs_weekday"])
    K.guard("weekend", ["weekend_vs_weekday"], weekend)

    def weekend_mood():
        wm = v("weekend_mood")
        a, b = wm["weekend"]["frus"], wm["weekday"]["frus"]
        hotter = a > b
        K.add("Weekend you is grumpier" if hotter else "Weekend you is chill", "behaviour",
              f"{pct(a)} frustrated on weekends vs {pct(b)} on weekdays", a, wm, [], 0.5, "semantic", "mood split bar",
              "Weekend sessions run hotter than weekday ones — when you code on a Saturday, something is usually on fire." if hotter else
              "Weekend sessions are calmer than weekday ones: weekend coding is for fun, apparently.", 3, 4, 2, 3, 2, ["weekend_mood"])
    K.guard("weekend_mood", ["weekend_mood"], weekend_mood)

    # ================================================================ platforms
    def migration():
        mp = v("monthly_prompts_by_platform_env")
        lead = {}
        for m, cnt in mp.items():
            per = collections.Counter()
            for k, n in cnt.items():
                per[k.split(":")[0]] += n
            lead[m] = per.most_common(1)[0][0]
        months = sorted(lead)
        runs = []
        for m in months:
            if runs and runs[-1][0] == lead[m]:
                runs[-1][2] = m
            else:
                runs.append([lead[m], m, m])
        if len(runs) == 1:
            head = f"{L(runs[0][0])} led every month"
            nar = f"Every single month, {L(runs[0][0])} got more of your prompts. Loyalty, or habit."
        else:
            head = "; ".join(f"{L(p)} {a[5:]}–{b[5:]}" if a != b else f"{L(p)} {a[5:]}" for p, a, b in runs[-4:])
            last = runs[-1]
            nar = (f"The lead changed hands {len(runs) - 1} time(s) over the year; since {last[1]} it's been {L(last[0])}. "
                   "(Retention matters: months with prompt-only history can under-count an agent.)")
        K.add("The Great Migration", "agents", head, None, mp, [], 0.7, "measured", "stacked area by month", nar,
              4 if len(runs) > 1 else 2, 5, 3, 2, 5, ["monthly_prompts_by_platform_env"])

    def roles():
        ar = v("agent_stage_roles")
        o, cl = collections.Counter(ar["opens"]), collections.Counter(ar["closes"])
        tot = sum(o.values())
        if tot < 3:
            return False
        op, cp = o.most_common(1)[0][0], cl.most_common(1)[0][0]
        if op != cp:
            title, nar = f"{L(op)} opens, {L(cp)} closes", (f"When a task needed both agents, {L(op)} usually went first ({o[op]}/{tot}) and "
                                                            f"{L(cp)} usually had the last word ({cl[cp]}/{tot}). {L(op)} drafts, {L(cp)} closes.")
        else:
            title, nar = f"{L(op)} runs the relay", f"In multi-agent tasks {L(op)} both opened ({o[op]}/{tot}) and closed ({cl[cp]}/{tot}) most of them."
        K.add(title, "agents", f"{L(op)} started {o[op]} of {tot} two-agent tasks; {L(cp)} finished {cl[cp]}", ar, ar, [], 0.55, "estimate",
              "relay baton diagram", nar, 5, 5, 3, 3, 4, ["agent_stage_roles"])

    def specialist():
        cm = v("category_mix_by_agent")
        a, b = plats[0], plats[1]
        cats = {k for p in (a, b) for k in cm.get(p, {}) if k}
        if not cats:
            return False
        best = max(cats, key=lambda k: abs(cm[a].get(k, 0) - cm[b].get(k, 0)))
        hi, lo = (a, b) if cm[a].get(best, 0) >= cm[b].get(best, 0) else (b, a)
        nice = CAT_SHORT.get(best, best.replace("_", " "))
        K.add(f"{L(hi)}, the {nice} department", "agents", f"{pct(cm[hi].get(best, 0), 0)} of {L(hi)} sessions are {nice} vs {pct(cm[lo].get(best, 0), 0)} for {L(lo)}",
              cm[hi].get(best), cm, [], 0.6, "semantic", "side-by-side category bars",
              f"The biggest difference in what you gave each agent: {nice}. {L(hi)} got that work far more often than {L(lo)}.", 4, 4, 3, 2, 4,
              ["category_mix_by_agent"])
    pc = {r["platform"]: r for r in read_csv("platform_comparison.csv")} or {r["platform"]: r for r in read_csv("platform_comparison_quant.csv")}

    def essays():
        a, b = plats[0], plats[1]
        ma, mb = int(float(pc[a]["median_prompt_chars"])), int(float(pc[b]["median_prompt_chars"]))
        hi, lo = (a, b) if ma >= mb else (b, a)
        K.add("Who gets the essays", "agents", f"Median prompt: {ma} chars to {L(a)} vs {mb} to {L(b)}", None, {p: pc[p]["median_prompt_chars"] for p in pc},
              [], 0.7, "measured", "two speech bubbles sized by length",
              f"You write {L(hi)} longer briefs and give {L(lo)} shorter, punchier instructions." if abs(ma - mb) > 0.1 * max(ma, mb) else
              "Same length, same tone: you brief both agents the same way.", 3, 4, 4, 2, 3, ["platform_comparison"])

    def workload():
        a, b = plats[0], plats[1]
        if not pc[a].get("tool_calls_per_full_session") or not pc[b].get("tool_calls_per_full_session"):
            return False
        K.add("Agent workload ratio", "agents", f"{pc[a]['tool_calls_per_full_session']} tool calls per {L(a)} session vs {pc[b]['tool_calls_per_full_session']} for {L(b)}",
              None, {p: pc[p]["tool_calls_per_full_session"] for p in pc}, [], 0.6, "measured", "workload dumbbells",
              "Per full session, one agent clearly did more running around. (Different tool granularity — not a quality score.)", 2, 3, 3, 1, 3,
              ["platform_comparison"])

    def compliments():
        a, b = plats[0], plats[1]
        pa, pb = F[f"praise_{a}"], F[f"praise_{b}"]
        lead = a if pa["rate"] >= pb["rate"] else b
        close = abs(pa["rate"] - pb["rate"]) < 0.25 * max(pa["rate"], pb["rate"], 1e-9)
        nar = (f"Praise per prompt is a near tie ({pct(pa['rate'])} vs {pct(pb['rate'])})." if close else
               f"{L(lead)} is the favourite: {pct(F['praise_' + lead]['rate'])} of its prompts contained a compliment.")
        if pa["insults"] or pb["insults"]:
            nar += f" Insults: {L(a)} {pa['insults']}, {L(b)} {pb['insults']}."
        K.add("Who gets the compliments", "agents", f"{L(a)}: {pa['value']} compliments ({pct(pa['rate'])}); {L(b)}: {pb['value']} ({pct(pb['rate'])})",
              None, {a: pa, b: pb}, [], 0.6, "semantic", "trophy podium", nar, 4, 5, 3, 4, 4, [f"praise_{a}", f"praise_{b}"])

    def frus_by_agent():
        a, b = plats[0], plats[1]
        fa, fb_ = F[f"praise_{a}"]["frustration_rate"], F[f"praise_{b}"]["frustration_rate"]
        hi = a if fa >= fb_ else b
        K.add("Frustration by agent", "agents", f"{pct(fa)} of {L(a)} prompts frustrated vs {pct(fb_)} for {L(b)}", None, {a: fa, b: fb_}, [], 0.5,
              "semantic", "two thermometers", f"{L(hi)} made you angrier per prompt — but task mix and history coverage differ. Context, not a verdict.",
              4, 5, 2, 3, 3, [f"praise_{a}", f"praise_{b}"])

    def two_timed():
        n = v("projects_on_both_agents")
        if not n:
            return False
        K.add("Projects you two-timed", "agents", f"{n} projects used both agents", n, g("projects_on_both_agents", "projects"), [], 0.8, "measured",
              "Venn diagram", f"{n} projects saw both {L(plats[0])} and {L(plats[1])}. Nobody was exclusive.", 3, 4, 4, 3, 4, ["projects_on_both_agents"])

    def switcheroos():
        n = g("task_episodes", "agent_switches")
        if not n:
            return False
        K.add("Agent switcheroos", "agents", f"{n} handovers between agents in {g('task_episodes', 'multi_agent_episodes')} task episodes", n, {}, [], 0.55,
              "estimate", "ping-pong timeline", f"{n} times you dropped one agent mid-task and picked up the other within three hours on the same project.",
              4, 5, 3, 3, 4, ["task_episodes"])
    if two:
        K.guard("migration", ["monthly_prompts_by_platform_env"], migration)
        K.guard("roles", ["agent_stage_roles"], roles)
        K.guard("specialist", ["category_mix_by_agent"], specialist)
        K.guard("essays", [], essays)
        K.guard("workload", [], workload)
        K.guard("compliments", [f"praise_{p}" for p in plats], compliments)
        K.guard("frustration_by_agent", [f"praise_{p}" for p in plats], frus_by_agent)
        K.guard("two_timed", ["projects_on_both_agents"], two_timed)
        K.guard("switcheroos", ["task_episodes"], switcheroos)
    else:
        K.skipped.append(dict(candidate="agent comparisons", reason=f"only one platform present ({', '.join(map(L, plats))})"))

    def gossip():
        cf = F["agent_comparisons"]
        if not cf["value"]:
            return False
        K.add("Talking about the other one", "agents", f"{cf['value']} messages compare or mention another AI", cf["value"], cf["breakdown"], cf["evidence"],
              0.6, "semantic", "gossip speech bubbles",
              f"{cf['value']} times you brought up another AI tool mid-conversation — "
              + ("mostly not as a compliment." if sum(n for k, n in cf["breakdown"] if "(neg)" in k) > cf["value"] / 2 else "for better and for worse."),
              3, 4, 3, 3, 3, ["agent_comparisons"])
    K.guard("gossip", ["agent_comparisons"], gossip)
    # ================================================================ emotions & language
    def nickname():
        nk = v("nicknames")
        if not nk:
            return False
        top, n = nk[0]
        fr = dict(g("nicknames", "when_frustrated") or []).get(top, 0)
        tail = (" Not exactly a term of endearment." if fr / n > 0.5 else " Mostly said in good spirits.") if n >= 3 else ""
        K.add("Favourite agent nickname", "language", f"'{top}' ({n} times)", nk[0], dict(all=nk, when_frustrated=g("nicknames", "when_frustrated")),
              g("nicknames", "evidence"), 0.8, "semantic", "name tag stickers",
              f"Your go-to name for an AI coworker is '{top}' — and {fr} of {n} uses were in a frustrated message.{tail}", 5, 5, 4, 5, 4, ["nicknames"])
    K.guard("nickname", ["nicknames"], nickname)

    def menagerie():
        nk = v("nicknames")
        if len(nk) < 3:
            return False
        names = [n for n, _ in nk[:8]]
        frs = sum(n for _, n in (g("nicknames", "when_frustrated") or []))
        tot = sum(n for _, n in nk)
        K.add("The nickname menagerie", "language", ", ".join(names), nk, nk, g("nicknames", "evidence"), 0.75, "semantic", "word cloud",
              f"Over the year your agents were {', '.join(names[:-1])} and {names[-1]} — a whole friend group"
              + (", mostly addressed in moments of crisis." if frs > tot / 2 else "."), 4, 5, 4, 5, 4, ["nicknames"])
    K.guard("menagerie", ["nicknames"], menagerie)

    def swear():
        pf = v("profanity")
        tp = v("total_human_prompts")
        if not pf:
            K.add("Clean mouth award", "language", "0 swear words all year", 0, {}, [], 0.8, "semantic", "halo",
                  f"{tp:,} prompts and not a single swear word. Your agents have never heard you curse.", 4, 4, 4, 4, 3, ["profanity"])
            return
        bp = g("profanity", "by_platform") or {}
        split = (" " + ", ".join(f"{L(p)} earned {bp.get(p, 0)}" for p in plats) + ".") if two else ""
        K.add("Most frequent swear word", "language", f"'{pf[0][0]}' x{pf[0][1]}", pf[0],
              dict(all=pf, prompts_with_profanity=g("profanity", "prompts_with_profanity"), by_platform=bp), g("profanity", "evidence"), 0.85, "semantic",
              "censored word with bleep", f"{g('profanity', 'prompts_with_profanity')} of {tp:,} prompts contain a swear word — and when you swear, "
              f"it's '{pf[0][0]}'.{split}", 4, 5, 4, 5, 3, ["profanity"])
    K.guard("swear", ["profanity", "total_human_prompts"], swear)

    def thanks():
        pl_ = F["politeness_literal"]
        mr = v("most_repeated_messages")
        top = mr[0] if mr else ("", 0)
        K.add("Thank-you count", "language", f"{pl_['value']} 'thanks' all year vs {top[1]} plain '{top[0]}'", pl_["value"], pl_, [], 0.85, "measured",
              f"tiny 'thanks' next to a giant '{top[0]}'",
              f"You said 'thanks' {pl_['value']} times in {v('total_human_prompts'):,} prompts. 'please' made {pl_['please_literal']} appearances. "
              f"'{top[0]}' alone: {top[1]}." + (" Efficient, not rude." if top[1] > pl_["value"] else " Your agents were raised on good manners."),
              5, 5, 4, 5, 4, ["politeness_literal", "most_repeated_messages"])
    K.guard("thanks", ["politeness_literal", "most_repeated_messages", "total_human_prompts"], thanks)

    def politeness_curve():
        pbm = v("politeness_by_month")
        ms = [m for m in sorted(pbm) if pbm[m]["n"] >= 20] or sorted(pbm)
        if len(ms) < 3:
            return False
        a, b = pbm[ms[0]]["polite"], pbm[ms[-1]]["polite"]
        mean = sum(pbm[m]["polite"] for m in ms) / len(ms)
        if mean < 0.03:
            head, nar = "Politeness stays near zero all year", (f"We went looking for an AI politeness decay curve. There was nothing to decay: courtesy "
                                                                f"hovered around {pct(mean)} from {ms[0]} to {ms[-1]}.")
        else:
            w = trend_word(a, b, "grew", "decayed", "held steady")
            head, nar = f"Politeness {w}: {pct(a)} → {pct(b)}", f"From {ms[0]} to {ms[-1]} your courtesy rate {w} ({pct(a)} → {pct(b)} of prompts)."
        K.add("Politeness decay curve", "language", head, None, pbm, [], 0.55, "semantic", "line over months", nar, 4, 4, 3, 4, 3, ["politeness_by_month"])
    K.guard("politeness_curve", ["politeness_by_month"], politeness_curve)

    def palette():
        tones = dict(v("tone_distribution"))
        tot = sum(tones.values())
        top = sorted(tones.items(), key=lambda kv: -kv[1])
        neg = sum(tones.get(t, 0) for t in ("frustrated", "impatient", "angry", "disappointed"))
        K.add("Your emotional palette", "emotions", ", ".join(f"{round(n / tot * 100)}% {t}" for t, n in top[:4]), tones, tones, [], 0.6, "semantic",
              "mood donut", f"Mostly {top[0][0]}. Then a thin band of {pct(neg / tot)} frustrated, impatient or angry messages that made the year memorable."
              if neg else f"Mostly {top[0][0]}, and not a single angry message. Remarkable.", 3, 4, 3, 2, 5, ["tone_distribution"])
    K.guard("palette", ["tone_distribution"], palette)

    def frus_rate():
        r = v("frustration_rate")
        if not r:
            return False
        K.add("Frustration rate", "emotions", f"{pct(r)} of prompts clearly frustrated", r, {}, F["frustration_rate"]["evidence"], 0.6, "semantic",
              "progress bar", f"Roughly 1 prompt in {round(1 / r)} is genuinely frustrated — error pastes alone don't count, it has to come from you.",
              3, 4, 3, 2, 3, ["frustration_rate"])
    K.guard("frustration_rate", ["frustration_rate"], frus_rate)

    def corr_chain():
        cs = v("longest_correction_streak")
        if cs < 2:
            return False
        K.add("Longest correction chain", "emotions", f"{cs} corrections in a row", cs, {}, F["longest_correction_streak"]["evidence"], 0.6, "semantic",
              "chain links", f"In one session you corrected, rejected or repeated yourself {cs} prompts in a row before the agent got it.", 4, 5, 3, 4, 3,
              ["longest_correction_streak"])
    K.guard("correction_chain", ["longest_correction_streak"], corr_chain)

    def caps():
        n = v("caps_lock_moments")
        if not n:
            return False
        K.add("CAPS LOCK moments", "language", f"{n} frustrated messages with 3+ all-caps words", n, {}, F["caps_lock_moments"]["evidence"], 0.7, "measured",
              "all-caps text block", f"{n} times your frustration came WITH CAPS LOCK ON.", 3, 4, 4, 4, 3, ["caps_lock_moments"])
    K.guard("caps", ["caps_lock_moments"], caps)

    def bangs():
        n = v("triple_exclamations")
        if not n:
            return False
        K.add("Triple exclamation club", "language", f"{n} messages with '!!!'", n, {}, F["triple_exclamations"]["evidence"], 0.9, "measured", "!!!",
              f"'!!!' appeared {n} times. Punctuation as a status code.", 3, 4, 5, 4, 2, ["triple_exclamations"])
    K.guard("bangs", ["triple_exclamations"], bangs)

    def stuck():
        n = v("stuck_checks")
        if not n:
            return False
        bp = g("stuck_checks", "by_platform") or {}
        K.add("'Is it stuck?' meter", "language", f"{n} times you asked if the agent was stuck or slow", n, bp, F["stuck_checks"]["evidence"], 0.7,
              "measured", "loading spinner counter", f"{n} 'is it stuck?'-style check-ins"
              + (" — " + ", ".join(f"{bp.get(p, 0)} to {L(p)}" for p in plats) + "." if two else "."), 4, 5, 4, 4, 3, ["stuck_checks"])
    K.guard("stuck", ["stuck_checks"], stuck)

    def limits():
        n = v("rate_limit_mentions")
        if not n:
            return False
        K.add("Rate-limit roulette", "agents", f"{n} messages about limits / tokens running out", n, g("rate_limit_mentions", "by_platform"),
              F["rate_limit_mentions"]["evidence"], 0.7, "measured", "fuel gauge",
              f"{n} times the conversation was about limits, credits or an agent running out of tokens.", 3, 4, 4, 3, 3, ["rate_limit_mentions"])
    K.guard("limits", ["rate_limit_mentions"], limits)

    def repeated():
        mr = v("most_repeated_messages")
        if len(mr) < 2 or mr[0][1] < 3:
            return False
        K.add("Most repeated instruction", "language", f"'{mr[0][0]}' x{mr[0][1]}, '{mr[1][0]}' x{mr[1][1]}", mr[0], mr, [], 0.95, "measured",
              "word ranking", f"Your most-typed message of {Y} was '{mr[0][0]}' ({mr[0][1]} times), followed by '{mr[1][0]}' ({mr[1][1]}). "
              "Peak human-in-the-loop.", 4, 5, 5, 4, 4, ["most_repeated_messages"])
    K.guard("repeated", ["most_repeated_messages"], repeated)

    def approvals():
        r = v("approval_share")
        if not r:
            return False
        K.add("Approval rubber stamp", "behaviour", f"{pct(r)} of prompts are approvals", r, {}, [], 0.6, "semantic", "stamp",
              f"One prompt in {round(1 / r)} is just you approving what the agent proposed.", 3, 4, 3, 3, 3, ["approval_share"])
    K.guard("approvals", ["approval_share"], approvals)

    def voice():
        n = v("dictated_prompts")
        if not n:
            return False
        K.add("Voice-note developer", "language", f"{n} prompts that look dictated ('uh', 'um')", n, g("dictated_prompts", "by_platform"),
              F["dictated_prompts"]["evidence"], 0.6, "measured", "speech waveform", f"{n} prompts read like voice dictation, 'uh's and all.", 4, 4, 3, 4, 3,
              ["dictated_prompts"])
    K.guard("voice", ["dictated_prompts"], voice)

    def bedtime():
        n = v("bedtime_handoffs")
        if not n:
            return False
        K.add("Bedtime handoffs", "behaviour", f"{n} times sleep (or 'overnight') came up in a prompt", n, {}, F["bedtime_handoffs"]["evidence"], 0.6,
              "measured", "moon + robot", f"{n} prompts mention sleeping, bedtime or overnight work — some nights the night shift was outsourced.",
              4, 5, 3, 4, 3, ["bedtime_handoffs"])
    K.guard("bedtime", ["bedtime_handoffs"], bedtime)

    def toolbelt():
        sk = v("workflow_skill_mentions")
        if len(sk) < 2:
            return False
        K.add("Your power-user toolbelt", "behaviour", ", ".join(f"{a} x{b}" for a, b in sk[:4]), sk, sk, [], 0.7, "measured", "badge collection",
              "You don't just prompt — you summon workflows: " + ", ".join(f"{a} ({b})" for a, b in sk[:3]) + ".", 4, 5, 3, 3, 3, ["workflow_skill_mentions"])
    K.guard("toolbelt", ["workflow_skill_mentions"], toolbelt)

    # ================================================================ evolution
    def qtrend(fid, title, what, up_nar, down_nar, flat_nar, viz="rising line"):
        t = v(fid)
        qs = [k for k in sorted(t) if t[k] is not None]
        if len(qs) < 2:
            return False
        a, b = t[qs[0]], t[qs[-1]]
        w = trend_word(a, b)
        K.add(title, "evolution", f"{what} {pct(a)} → {pct(b)} of prompts ({qs[0]}→{qs[-1]})", t, t, [], 0.55, "semantic", viz,
              up_nar if w == "rose" else down_nar if w == "fell" else flat_nar, 4, 5, 3, 2, 4, [fid])
    K.guard("autonomy", ["autonomy_trend"], lambda: qtrend(
        "autonomy_trend", "Learning to let go", "Autonomy requests",
        "As the year went on, you increasingly told agents to just handle it themselves.",
        "You started the year delegating freely and ended it keeping a tighter grip.",
        "Your appetite for 'just do it yourself' stayed remarkably constant all year."))
    K.guard("verify", ["verify_trend"], lambda: qtrend(
        "verify_trend", "Trust, but verify", "Verification requests",
        "You asked for tests and checks more and more often as the year went on.",
        "Requests for tests and checks became rarer as the year went on — either trust grew, or patience shrank.",
        "Your rate of 'now test it' requests barely moved all year."))

    def shorter():
        pl_ = v("prompt_length_trend")
        qs = [k for k in sorted(pl_) if pl_[k]]
        if len(qs) < 2:
            return False
        a, b = pl_[qs[0]], pl_[qs[-1]]
        w = trend_word(a, b, "longer", "shorter", "about the same length")
        K.add(f"Prompts got {w}" if w != "about the same length" else "Prompt length held steady", "evolution", f"Median prompt {a} → {b} chars", pl_,
              dict(by_quarter=pl_, by_platform=g("prompt_length_trend", "by_platform")), [], 0.6, "measured", "speech bubble over time",
              {"shorter": "Your prompts got shorter over the year. Either you got more precise, or the agents learned your shorthand.",
               "longer": "Your prompts got longer over the year: bigger asks, more context, fewer one-liners."}.get(
                  w, "Your prompt length barely moved all year: you found your style early."), 3, 4, 3, 2, 3, ["prompt_length_trend"])
    K.guard("prompt_length", ["prompt_length_trend"], shorter)

    def per_prompt():
        tpp = v("tool_calls_per_prompt")
        best = None
        for p in plats:
            rows = [r for r in tpp if r["platform"] == p and r["ratio"]]
            if len(rows) >= 2 and (best is None or len(rows) > len(best[1])):
                best = (p, rows)
        if not best:
            return False
        p, rows = best
        w = trend_word(rows[0]["ratio"], rows[-1]["ratio"], "more", "fewer", "about as many")
        K.add("More done per prompt" if w == "more" else "Actions per prompt", "evolution",
              f"{L(p)} tool calls per prompt: {rows[0]['ratio']} ({rows[0]['month']}) → {rows[-1]['ratio']} ({rows[-1]['month']})", tpp, tpp, [], 0.5,
              "measured", "line chart", f"Each of your prompts set off {w} agent actions by the end of the year than at the start.", 3, 4, 3, 1, 3,
              ["tool_calls_per_prompt"])
    K.guard("per_prompt", ["tool_calls_per_prompt"], per_prompt)

    def scope():
        r = v("scope_expansion_rate")
        K.add("Scope creep is a lifestyle" if r >= 0.3 else "Scope discipline", "behaviour", f"{pct(r, 0)} of multi-prompt sessions changed scope", r, {},
              F["scope_expansion_rate"]["evidence"], 0.55, "semantic", "expanding circles",
              f"In {pct(r, 0)} of your longer sessions the task grew or a new idea appeared after the opening prompt.", 4, 5, 3, 4, 3, ["scope_expansion_rate"])
    K.guard("scope", ["scope_expansion_rate"], scope)

    def plan_first():
        r = v("plan_first_sessions")
        K.add("Plan first?", "behaviour", f"{pct(r)} of sessions open with a planning request", r, g("plan_first_sessions", "by_platform"), [], 0.55,
              "semantic", "plan vs build pie",
              f"About {round((1 - r) * 10)} in 10 sessions start by asking for the thing directly; {pct(r, 0)} start with a plan.", 4, 5, 3, 3, 3,
              ["plan_first_sessions"])
    K.guard("plan_first", ["plan_first_sessions"], plan_first)

    def first_words():
        lp = v("long_session_predictors")
        if not lp or lp[0][1] <= 1.2:
            return False
        K.add("Famous first words", "behaviour", f"Sessions opening with '{lp[0][0]}' run {lp[0][1]}x longer", lp,
              dict(longest=lp, shortest=g("long_session_predictors", "shortest")), [], 0.35, "estimate", "word bars by session length",
              f"When your first prompt mentions '{lp[0][0]}', clear the evening: those sessions average {lp[0][1]}x the usual length.", 4, 4, 2, 3, 3,
              ["long_session_predictors"])
    K.guard("first_words", ["long_session_predictors"], first_words)

    def patience():
        fp = v("frustration_by_prompt_index")
        ks = list(fp)
        if len(ks) < 2:
            return False
        first, later = fp[ks[0]], max(fp[k] for k in ks[1:])
        rising = later > first * 1.3
        K.add("When patience runs out" if rising else "Patience of a saint", "emotions",
              "Frustration rises after the first 10 prompts" if rising else "Frustration doesn't build up over long sessions", fp, fp, [], 0.45,
              "semantic", "line by prompt index",
              "The first ten prompts of a session are the calmest; frustration climbs once the back-and-forth drags on." if rising else
              "Long sessions did not wear you down: prompt 50 is as calm as prompt 1.", 3, 4, 2, 2, 3, ["frustration_by_prompt_index"])
    K.guard("patience", ["frustration_by_prompt_index"], patience)

    def environments():
        we = v("environment_profiles")
        es = sorted(we, key=lambda e: -we[e]["prompts"])
        main, other = es[0], es[1]
        K.add("Two environments, two personalities", "environment",
              f"{env_label(other)}: {we[other]['prompts']} prompts vs {env_label(main)}: {we[main]['prompts']}", we, we, [], 0.6, "measured", "split-screen",
              f"{env_label(main)} was the main stage ({we[main]['prompts']} prompts); {env_label(other)} the side lab ({we[other]['prompts']}, "
              f"median prompt {we[other]['median_chars']} chars vs {we[main]['median_chars']}).", 3, 4, 3, 2, 3, ["environment_profiles"])
    K.guard("environments", ["environment_profiles"], environments)
    # ================================================================ projects
    for key, lab in (("top_projects_by_human_prompts", "prompts"), ("top_projects_by_sessions", "sessions"),
                     ("top_projects_by_active_minutes", "active minutes"), ("top_projects_by_output_tokens", "output tokens")):
        def top_proj(key=key, lab=lab):
            top = v(key)
            if not top:
                return False
            nar = f"Your #1 project by {lab}: {top[0][0]}." + (f" Runner-up: {top[1][0]}." if len(top) > 1 else "")
            K.add(f"Top project by {lab}", "projects", f"{top[0][0]} ({top[0][1]:,} {lab})", top[0], top, [], 0.75 if "tokens" not in key else 0.5,
                  "estimate" if "minutes" in key else "measured", "ranked bars", nar, 2, 5, 4, 1, 4, [key])
        K.guard(key, [key], top_proj)

    def new_fever():
        npm = v("new_projects_per_month")
        if not npm:
            return False
        bm = max(npm, key=npm.get)
        K.add("New-project fever", "projects", f"{npm[bm]} new projects in {bm}", npm[bm], npm, [], 0.7, "measured", "monthly new-project bars",
              f"{bm} was peak 'ooh, new repo' month with {npm[bm]} projects started.", 3, 5, 4, 3, 4, ["new_projects_per_month"])
    K.guard("new_fever", ["new_projects_per_month"], new_fever)

    def one_day():
        n = v("one_day_projects")
        if not n:
            return False
        K.add("One-day wonders", "projects", f"{n} projects touched on a single day", n, g("one_day_projects", "examples"), [], 0.75, "measured",
              "graveyard of tiny tombstones", f"{n} projects lived exactly one day.", 4, 5, 4, 4, 3, ["one_day_projects"])
    K.guard("one_day", ["one_day_projects"], one_day)

    def zombies():
        rp = F["resurrected_projects"]
        if not rp["value"]:
            return False
        K.add("Back from the dead", "projects", f"{rp['value']} projects revived after 30+ days", rp["value"], rp["top"], [], 0.6, "measured",
              "zombie hand timeline", f"{rp['value']} projects went quiet for over a month and then came back. {rp['top'][0][0]} leads the resurrection count.",
              4, 5, 3, 3, 4, ["resurrected_projects"])
    K.guard("zombies", ["resurrected_projects"], zombies)

    def marathon():
        ls = F["longest_session_active"]
        if not ls["value"]:
            return False
        t = f", in a session titled '{ls['session_title']}'" if ls.get("session_title") else ""
        K.add("The marathon session", "projects", f"{ls['value']} h of activity in one session ({ls['project']})", ls["value"], ls.get("top10"),
              ls["evidence"], 0.55, "estimate", "long horizontal bar",
              f"Your longest single session ran about {ls['value']} active hours on {ls['project']}{t}.", 5, 5, 3, 4, 3, ["longest_session_active"])
    K.guard("marathon", ["longest_session_active"], marathon)

    def talkative():
        ms = F["longest_session_prompts"]
        K.add("Most talkative session", "projects", f"{ms['value']} prompts in one session", ms["value"], ms.get("top10"), ms["evidence"], 0.85,
              "measured", "message bubble stack", f"{ms['value']} human prompts in a single {L(ms['platform'])} session on {ms['project']}.", 3, 4, 4, 2, 3,
              ["longest_session_prompts"])
    K.guard("talkative", ["longest_session_prompts"], talkative)
    # ================================================================ tech & tools
    def stack():
        tt = v("top_technologies")
        if len(tt) < 2:
            return False
        K.add("Your stack", "technology", ", ".join(t for t, _ in tt[:6]), tt, tt, [], 0.6, "measured", "stack bricks",
              f"{', '.join(t for t, _ in tt[:3])} and {tt[3][0] if len(tt) > 3 else tt[-1][0]} — {tt[0][0]} alone showed up in {tt[0][1]} sessions.",
              2, 4, 3, 1, 4, ["top_technologies"])
    K.guard("stack", ["top_technologies"], stack)

    def couple():
        tp_ = v("top_technology_pairs")
        if not tp_:
            return False
        K.add("Power couple", "technology", f"{tp_[0][0]} ({tp_[0][1]} sessions)", tp_[0], tp_, [], 0.5, "measured", "pair bubbles",
              f"Most frequent technology duo: {tp_[0][0]}.", 2, 3, 3, 1, 3, ["top_technology_pairs"])
    K.guard("couple", ["top_technology_pairs"], couple)

    def cmd_repeat():
        rc = v("most_repeated_commands")
        if not rc:
            return False
        cmd = rc[0][0]
        quip = ("Somebody really needed to know what changed." if re.search(r"git (status|diff)", cmd) else
                "Muscle memory, but for robots.")
        K.add("Command on repeat", "technology", f"'{cmd}' run {rc[0][1]:,} times", rc[0], rc, F["most_repeated_commands"]["evidence"], 0.8, "measured",
              "terminal with counter", f"Your agents typed `{cmd}` {rc[0][1]:,} times. {quip}", 4, 4, 4, 4, 3, ["most_repeated_commands"])
    K.guard("cmd_repeat", ["most_repeated_commands"], cmd_repeat)
    fam_txt = {"type_check": ("Type-check ritual", "type-check", "The agents type-checked so often it became a ritual."),
               "tests": ("Test-suite addiction", "test", "Tests ran, tests failed, tests ran again."),
               "lint": ("Lint police", "lint/format", "Somebody cared a lot about formatting."),
               "build": ("Build, build, build", "build", "Every change ended with a build."),
               "install": ("Dependency shopping spree", "install", "Package managers got a workout.")}
    for fam, (title, word, quip) in fam_txt.items():
        def family(fam=fam, title=title, word=word, quip=quip):
            n = (v("command_families") or {}).get(fam, 0)
            if n < 10:
                return False
            top = (g("command_families", "top_by_family") or {}).get(fam, [])
            K.add(title, "technology", f"{n:,} {word} commands run by your agents", n, top, [], 0.75, "measured", "stamps / counter",
                  f"{n:,} {word} commands" + (f", led by `{top[0][0][:40]}` ({top[0][1]:,})" if top else "") + f". {quip}", 3, 4, 4, 3, 2, ["command_families"])
        K.guard(f"family_{fam}", ["command_families"], family)

    def failure_tools():
        ter = v("tool_error_rates")
        worst = sorted([r for r in ter if r["calls"] >= 100 and r["error_rate"] is not None], key=lambda r: -r["error_rate"])
        if not worst or not worst[0]["error_rate"]:
            return False
        w = worst[0]
        K.add("Most failure-prone tool category", "technology", f"{L(w['platform'])} {w['category']}: {pct(w['error_rate'])} errors", w, ter, [], 0.5,
              "measured", "error-rate bars", "Tool failures concentrate in a couple of categories — not everywhere.", 2, 3, 3, 1, 3, ["tool_error_rates"])
    K.guard("failure_tools", ["tool_error_rates"], failure_tools)
    tok = {p: F[f"tokens_{p}"]["value"] for p in plats if K.ok(f"tokens_{p}") and F[f"tokens_{p}"]["value"].get("usage_events")}

    def cache():
        parts = [f"{pct(t['cache_hit_share'])} of {L(p)} input" for p, t in tok.items() if t.get("cache_hit_share") is not None]
        if not parts:
            return False
        hi = max(t["cache_hit_share"] or 0 for t in tok.values())
        K.add("Cache is king", "tokens", " and ".join(parts) + " came from cache", None, tok, [], 0.7, "measured", "cache pie",
              "Almost every input token was re-read from cache — long-running agents remember a lot." if hi >= 0.8 else
              "A good share of input tokens came from cache: long conversations are cheaper than they look.", 3, 3, 4, 1, 3,
              [f"tokens_{p}" for p in tok])
    K.guard("cache", [], cache)

    def tokens_out():
        tot = sum(t["output"] or 0 for t in tok.values())
        if not tot:
            return False
        K.add("Tokens generated", "tokens", f"{tot / 1e6:.1f}M output tokens" + (" across both agents" if len(tok) > 1 else ""), tot, tok, [], 0.5,
              "measured", "big number", "Millions of tokens written for you — a partial count: only sessions with surviving usage records."
              if tot >= 1e6 else "A partial count: only sessions with surviving usage records.", 2, 3, 3, 1, 3, [f"tokens_{p}" for p in tok])
    K.guard("tokens_out", [], tokens_out)

    def model_year():
        mbo = [m for m in v("models_by_output_tokens") if m.get("model") and m.get("o")]
        if not mbo:
            return False
        K.add("Model of the year", "tokens", f"{mbo[0]['model']} ({mbo[0]['o'] / 1e6:.1f}M output tokens)", mbo[0], mbo, [], 0.5, "measured",
              "model leaderboard", f"The model that wrote the most for you: {mbo[0]['model']}" + (f", followed by {mbo[1]['model']}." if len(mbo) > 1 else "."),
              3, 4, 3, 1, 3, ["models_by_output_tokens"])
    K.guard("model_year", ["models_by_output_tokens"], model_year)
    # ================================================================ archetypes (editorial, built from traits)
    def archetype():
        traits, ids = [], []
        late = v("late_night_share") if K.ok("late_night_share") else 0
        adj = "Nocturnal" if late >= 0.1 else "Daylight" if late < 0.03 else "Twilight"
        traits.append(f"{pct(late)} of prompts after midnight"); ids.append("late_night_share")
        noun, why = "Builder", "you mostly ask for the thing and let the agent run"
        if K.ok("autonomy_trend"):
            at = v("autonomy_trend"); qs = [k for k in sorted(at) if at[k] is not None]
            if len(qs) >= 2 and trend_word(at[qs[0]], at[qs[-1]]) == "rose":
                noun, why = "Delegator", "you hand agents bigger chunks of work as the year goes on"
                traits.append(f"autonomy requests {pct(at[qs[0]])} → {pct(at[qs[-1]])}"); ids.append("autonomy_trend")
        if noun == "Builder" and K.ok("approval_share") and v("approval_share") >= 0.08:
            noun, why = "Rubber-Stamper", "a steady stream of approvals keeps the loop moving"
            traits.append(f"{pct(v('approval_share'))} approvals"); ids.append("approval_share")
        if noun == "Builder" and K.ok("plan_first_sessions") and v("plan_first_sessions") >= 0.25:
            noun, why = "Architect", "you open sessions by asking for a plan"
            traits.append(f"{pct(v('plan_first_sessions'))} plan-first sessions"); ids.append("plan_first_sessions")
        extra = ""
        if K.ok("verify_trend"):
            vt = v("verify_trend"); qs = [k for k in sorted(vt) if vt[k] is not None]
            if len(qs) >= 2 and trend_word(vt[qs[0]], vt[qs[-1]]) == "rose":
                extra = " You also insist they verify it, more and more."; ids.append("verify_trend")
        mr = v("most_repeated_messages") if K.ok("most_repeated_messages") else []
        if mr and mr[0][1] >= 10:
            traits.append(f"'{mr[0][0]}' x{mr[0][1]}"); ids.append("most_repeated_messages")
            extra += f" And '{mr[0][0]}' is your love language ({mr[0][1]} times)."
        K.add(f"Your developer archetype: The {adj} {noun}", "archetype", " + ".join(traits), None, dict(traits=traits), [], 0.4, "editorial",
              "archetype card", f"{'You code at night' if adj == 'Nocturnal' else 'You code mostly in daylight' if adj == 'Daylight' else 'You code into the evening'}, "
              f"and {why}.{extra}", 4, 5, 2, 4, 5, ids)
    K.guard("archetype", ["total_human_prompts"], archetype)

    def manager():
        ar = v("agent_stage_roles")
        o, cl = collections.Counter(ar["opens"]), collections.Counter(ar["closes"])
        if not sum(o.values()):
            return False
        op, cp = o.most_common(1)[0][0], cl.most_common(1)[0][0]
        K.add("Alternate archetype: The Multi-Agent Manager", "archetype", f"{v('projects_on_both_agents')} shared projects, {L(op)} opens / {L(cp)} closes",
              None, ar, [], 0.4, "editorial", "org chart",
              f"You run your agents like a small team: {L(op)} usually starts the job, {L(cp)} usually finishes it, and you referee.", 4, 5, 2, 3, 4,
              ["agent_stage_roles", "projects_on_both_agents"])
    if two:
        K.guard("manager", ["agent_stage_roles", "projects_on_both_agents"], manager)
    # ================================================================ computed extras
    sw = read_csv("agent_switches.csv")
    sem = has_table(db, "enriched_messages") and db.execute("SELECT count(*) FROM enriched_messages WHERE enriched=1").fetchone()[0] > 0

    def betrayal():
        betray = []
        for x in sw:
            last = q("SELECT frus, message_id FROM enriched_messages WHERE session_id=? AND enriched=1 ORDER BY timestamp DESC LIMIT 5", x["from_session"])
            if any((r["frus"] or 0) >= 2 for r in last):
                betray.append(dict(x, evidence=[r["message_id"] for r in last if (r["frus"] or 0) >= 2]))
        if not betray:
            return False
        K.add("Agent betrayal count", "agents", f"{len(betray)} times you switched agents right after getting frustrated", len(betray),
              [dict(project=b["project_name"], frm=b["from_platform"], to=b["to_platform"], gap_min=b["gap_minutes"]) for b in betray],
              [e for b in betray for e in b["evidence"]][:10], 0.5, "estimate", "broken-heart switch icons",
              f"{len(betray)} times a session ended with you frustrated and the same project continued with the other agent within three hours. "
              "Revenge switching is real.", 5, 5, 3, 5, 4, ["task_episodes"])
    if two and sem and sw:
        K.guard("betrayal", [], betrayal)

    def rescue():
        names = "|".join(re.escape(x) for x in ("codex", "claude", "other agent", "another agent", "previous agent", "prev agent"))
        resc = [x for x in sw if re.search(rf"\b({names})\b", (x["to_first_prompt"] or "").lower())]
        mention = q("""SELECT message_id, platform, project_name, substr(content,1,200) t FROM messages WHERE role='user' AND (
                       (platform='claude_code' AND lower(content) LIKE '%codex%') OR (platform='codex' AND lower(content) LIKE '%claude%'))
                       AND (lower(content) LIKE '%stuck%' OR lower(content) LIKE '%tried%' OR lower(content) LIKE '%fail%' OR lower(content) LIKE '%couldn%'
                            OR lower(content) LIKE '%attempt%' OR lower(content) LIKE '%for ages%')""")
        if not resc and not mention:
            return False
        K.add("Rescue missions", "agents", f"{len(resc)} hand-offs that brief the new agent about the other one; {len(mention)} messages citing the other agent's attempts",
              len(resc), dict(switches=[dict(project=x["project_name"], to=x["to_platform"], first_prompt=(x["to_first_prompt"] or "")[:160]) for x in resc],
                              explicit_mentions=mention),
              [x["to_first_prompt_id"] for x in resc] + [m["message_id"] for m in mention], 0.6, "measured", "relay with a lifebuoy",
              "Sometimes the hand-off came with a briefing: what the other agent had already tried, and where it got stuck.", 5, 5, 3, 4, 3, ["task_episodes"])
    if two:
        K.guard("rescue", [], rescue)

    def chaos():
        ch = q("""SELECT session_id, project_name, platform, count(*) n, count(DISTINCT tone) tones, sum(frus>=2) fr, sum(scope) sc, sum(corr) co, sum(undo) un
                  FROM enriched_messages WHERE enriched=1 GROUP BY session_id HAVING n>=15 ORDER BY (tones + fr + sc + co + un) * 1.0 / n DESC LIMIT 5""")
        if not ch:
            return False
        c0 = ch[0]
        K.add("Most chaotic session", "projects", f"{c0['tones']} different moods, {c0['sc']} scope changes, {c0['co']} corrections in {c0['n']} prompts", c0, ch,
              [c0["session_id"]], 0.45, "semantic", "mood confetti timeline",
              f"On {c0['project_name']} ({L(c0['platform'])}) one {c0['n']}-prompt session packed {c0['tones']} distinct moods, {c0['sc']} scope changes "
              f"and {c0['co']} corrections.", 4, 5, 2, 4, 4, ["tone_distribution"])
    if sem:
        K.guard("chaos", [], chaos)

    def ambitious():
        amb = q("""SELECT session_id, project_name, platform, session_title, summary, complexity, tool_call_count FROM sessions
                   WHERE complexity=5 ORDER BY tool_call_count DESC LIMIT 5""")
        if not amb:
            return False
        n5 = db.execute("SELECT count(*) FROM sessions WHERE complexity=5").fetchone()[0]
        a0 = amb[0]
        K.add("Most technically ambitious task", "projects", f"{n5} sessions rated complexity 5/5; top: {a0['project_name']}", a0, amb, [a0["session_id"]],
              0.45, "semantic", "mountain icon", f"The biggest swing: {a0['summary'] or a0['session_title']} ({L(a0['platform'])}, {a0['tool_call_count'] or 0} tool calls).",
              4, 5, 2, 2, 3, [])
    K.guard("ambitious", [], ambitious)

    def rabbit_hole():
        deb = q("""SELECT s.session_id, s.project_name, s.platform, s.session_title, s.active_minutes_estimated a, s.outcome,
                   (SELECT content FROM messages m WHERE m.session_id=s.session_id AND role='user' ORDER BY timestamp LIMIT 1) first
                   FROM sessions s WHERE primary_category='debugging' AND active_minutes_estimated > 0 ORDER BY a DESC LIMIT 3""")
        if not deb:
            return False
        d0 = deb[0]
        h = round(d0["a"] / 60, 1)
        K.add("Biggest debugging rabbit hole", "projects", f"{h} h debugging session on {d0['project_name']}", d0["a"], deb, [d0["session_id"]], 0.5,
              "estimate", "descending spiral", f"Your deepest debugging hole: about {h} active hours on {d0['project_name']} ({L(d0['platform'])}). "
              f"Outcome label: {d0['outcome']}.", 4, 5, 3, 3, 3, [])
        if d0["first"]:
            K.add("Famous last words", "quote", d0["first"][:140], None, dict(session=d0["session_id"], hours=h), [d0["session_id"]], 0.6, "measured",
                  "quote + stopwatch", f"How the longest debugging session of the year began — {h} hours later it was still going.", 5, 5, 4, 5, 3, [])
    K.guard("rabbit_hole", [], rabbit_hole)
    # ================================================================ quotes & stories
    for qq in sorted(quotes, key=lambda x: (-x["quotability"], -(x["frustration"] or 0)))[:40]:
        hi = qq["quotability"] >= 3
        K.add(f"Quote: \"{qq['text'][:60]}{'...' if len(qq['text']) > 60 else ''}\"", "quote", qq["text"][:140], None,
              dict(platform=qq["platform"], project=qq["project"], local_time=qq["timestamp_local"], tag=qq["tag"]), [qq["message_id"]],
              round(qq["confidence"] or 0.7, 2), "semantic", "quote card with timestamp",
              f"{(qq['timestamp_local'] or '')[:16].replace('T', ' ')} · {L(qq['platform'])} · {qq['project']}: {qq['why_interesting']}",
              3 if hi else 2, 5 if hi else 4, 5, (5 if hi else 4) if qq["tag"] in ("funny", "dramatic", "chaotic") else (4 if hi else 3), 3)
    for s in stories:
        K.add(f"Story: {s['title']}", "story", s["title"], None, dict(kind=s["kind"], project=s.get("project"), platforms=s.get("platforms"),
              time_span=s.get("time_span"), outcome=s.get("verified_outcome"), story_id=s["story_id"]),
              [x.get("message_id") for x in s.get("quotes", [])], s.get("confidence", 0.6), "semantic", "story slides (3-5 beats)",
              s["summary"], 4, 5, 3, s.get("humor", 3), 4)
    if not quotes:
        K.skipped.append(dict(candidate="quotes", reason="no enrichment yet (quotes come from enrichment quotability)"))
    if not stories:
        K.skipped.append(dict(candidate="stories", reason="no validated narrator output in checkpoints/stories/out"))
    # ================================================================ ranking & output
    C = K.C
    for x in C:
        sc = x["scores"]
        x["rank_score"] = round(sc["novelty"] * 1.0 + sc["personal_relevance"] * 1.3 + sc["reliability"] * 1.1 + sc["humor"] * 1.2 + sc["visual"] * 0.8, 2)
    C.sort(key=lambda x: -x["rank_score"])
    for i, x in enumerate(C, 1):
        x["rank"] = i
        x["id"] = f"W{i:03d}"
    (A / "wrapped_candidates.json").write_text(json.dumps(dict(
        ranking_formula="novelty*1.0 + personal_relevance*1.3 + reliability*1.1 + humor*1.2 + visual*0.8 (scores 1-5, editorial)",
        count=len(C), by_category=dict(collections.Counter(x["category"] for x in C)), skipped=K.skipped, candidates=C),
        indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    meth = HERE / "METHODOLOGY.md"
    if meth.exists():
        shutil.copyfile(meth, A / "methodology.md")
    write_report(A, F, C, K.skipped, quotes, stories, plats, rejected_stories)
    print(f"quotes {len(quotes)}, stories {len(stories)}, findings {len(allf)} ({sum(f.get('status') == 'pending' for f in allf)} pending), "
          f"candidates {len(C)} (skipped generators: {len(K.skipped)})")


def write_report(A, F, C, skipped, quotes, stories, plats, rejected_stories):
    c = cfg()
    val = lambda k, d="n/a": F[k]["value"] if k in F and F[k].get("value") is not None else d
    ext = lambda k, a, d="n/a": F[k].get(a, d) if k in F else d
    tag = {"measured": "M", "estimate": "E", "semantic": "S", "editorial": "Ed"}
    L = [f"# AI Coding Wrapped {c.year}: analysis report", "",
         f"Generated by `analysis/run_all.py` (timezone {c.tz_name}). Every number traces to `findings.json` (id, method, denominator, kind,",
         "limitations). Candidate slides: `wrapped_candidates.json`; verified quotes: `memorable_quotes.json`; stories: `memorable_stories.json`.",
         "Read `methodology.md` before reusing a number.", "", "> Labels: **[M]** measured · **[E]** estimate · **[S]** semantic (LLM labels) · **[Ed]** editorial", "",
         "## 1. Data foundation", ""]
    cov = val("coverage_by_platform", {})
    for p in plats:
        x = cov.get(p, {})
        L.append(f"- **{label(p)}**: {x.get('sessions', 0)} sessions, {x.get('first_day')} → {x.get('last_day')}; completeness {x.get('completeness')}; "
                 f"full transcripts {x.get('full_transcripts_from')} → {x.get('full_transcripts_to')}.")
    L += ["", "| metric | value | kind |", "|---|---|---|"]
    rows = [("Sessions", val("total_sessions"), "measured"), ("Human prompts", val("total_human_prompts"), "measured"),
            ("Assistant messages", val("total_assistant_messages"), "measured"), ("Tool calls", val("total_tool_calls"), "measured"),
            ("Projects", val("total_projects"), "measured"), ("Active days", val("active_days"), "measured"),
            ("Longest streak", f"{val('longest_streak')} days ({ext('longest_streak', 'start')} → {ext('longest_streak', 'end')})", "measured"),
            ("Longest gap", f"{val('longest_break')} days", "measured"),
            ("Busiest day (prompts)", f"{val('busiest_day_prompts')} on {ext('busiest_day_prompts', 'date')}", "measured"),
            ("Busiest day (activity)", f"~{val('busiest_day_active')} h on {ext('busiest_day_active', 'date')}", "estimate"),
            ("Active interaction time", f">= {val('active_time_total')} h ({ext('active_time_total', 'overlap_removed_hours')} h overlap removed)", "estimate"),
            ("Peak hour", f"{val('peak_hour')}:00", "measured"),
            ("After midnight (00-05)", f"{ext('late_night_share', 'count')} prompts ({pct(val('late_night_share', 0))})", "measured"),
            ("Weekend intensity", f"{val('weekend_vs_weekday')}x a weekday", "measured"),
            ("Task episodes / agent switches", f"{val('task_episodes')} / {ext('task_episodes', 'agent_switches')}", "estimate"),
            ("Enrichment coverage", val("enrichment_coverage"), "measured")]
    L += [f"| {a} | {b} | {tag[k]} |" for a, b, k in rows]
    if len(plats) >= 2:
        pc = {r["platform"]: r for r in read_csv("platform_comparison.csv")}
        keys = [("human_prompts", "Human prompts"), ("sessions", "Sessions"), ("active_days", "Active days"), ("median_prompt_chars", "Median prompt chars"),
                ("late_night_share", "Late-night share"), ("tool_error_rate", "Tool error rate"), ("sem_frustration_rate", "Frustrated prompts [S]"),
                ("sem_praise_rate", "Praise rate [S]"), ("sem_correction_rate", "Corrections [S]"), ("sem_autonomy_rate", "Autonomy requests [S]")]
        L += ["", "## 2. Platform comparison (roles, not rankings)", "", "| | " + " | ".join(label(p) for p in plats) + " |", "|---" * (len(plats) + 1) + "|"]
        L += [f"| {lab} | " + " | ".join(str(pc.get(p, {}).get(k, "") or "n/a") for p in plats) + " |" for k, lab in keys]
    L += ["", "## 3. Top candidates", ""]
    L += [f"{x['rank']}. **{x['title']}** [{tag.get(x['kind'], x['kind'])}] — {x['headline_statistic']}" for x in C[:25]]
    L += ["", f"Total candidates: **{len(C)}** ({', '.join(f'{k}: {n}' for k, n in collections.Counter(x['category'] for x in C).most_common())}).",
          f"Quotes: {len(quotes)}; stories: {len(stories)}." + (f" Rejected story files: {list(rejected_stories)}." if rejected_stories else "")]
    pend = [f["id"] for f in F.values() if f.get("status") == "pending"]
    if pend or skipped:
        L += ["", "## 4. Pending / skipped", ""]
        if pend:
            L.append(f"- Pending findings (need LLM enrichment): {', '.join(pend)}")
        L += [f"- Skipped candidate `{s['candidate']}`: {s['reason']}" for s in skipped]
    L += ["", "## 5. Caveats", "", "- Coverage differs by platform and month (retention); a missing month is not proof of no usage.",
          "- Semantic values are LLM judgements; outcome labels often reflect the agent's own claims.",
          "- Active time is an activity proxy (<= 5-min gaps), not keyboard time.",
          "- Quotes are verbatim; review them for third-party or sensitive content before sharing.", ""]
    (A / "analysis_report.md").write_text("\n".join(L), encoding="utf-8")


if __name__ == "__main__":
    main()
