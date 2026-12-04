"""Load validated enrichment outputs into unified_history.sqlite (table enriched_messages) and compute semantic
aggregates: enriched_messages.csv, emotional_analysis.csv, platform_comparison.csv, checkpoints/semantic_findings.json.

Reads <analysis>/checkpoints/enrich/output/batch_*.jsonl, each validated against input/<same name>; a batch with any
validation error is ignored (listed in enrichment_coverage.rejected_batches). With no valid batch, the table is still
written (enriched=0 everywhere) and every semantic finding is marked status="pending".
All semantic values are LLM judgements (kind='semantic').
"""
from __future__ import annotations

import collections
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import Findings, ck_dir, connect, label, present_platforms, read_csv, scope_text, write_csv  # noqa: E402
from analysis.validate_enrich_batch import BIN, check  # noqa: E402

F = Findings("semantic", f"human prompts (role='user'), {scope_text()}, all platforms present")
LIM = "Labels are LLM judgements with confidence; individual labels can be wrong."
PENDING = "No validated enrichment batches yet (checkpoints/enrich/output)."
COLS = ["message_id", "session_id", "platform", "environment", "project_name", "timestamp", "ts_local", "local_date",
        "local_hour", "weekday", "month", "position_in_session", "chars", "intent", "sent", "tone", "frus", "emo",
        "nick", "prof", "cmp_agent", "cmp_stance", "req", "quote", "qtag", "qwhy", "ev", "conf"] + BIN + [
        "is_correction", "is_positive_feedback", "is_rejected_output", "session_title", "primary_category",
        "user_message_count", "enriched", "text_excerpt"]
SEMANTIC_IDS = [("tone_distribution", "Dominant tone of human prompts"), ("frustration_rate", "Share of prompts with clear frustration"),
                ("nicknames", "Names/nicknames used for the agents"), ("profanity", "Swear words used"),
                ("agent_comparisons", "Messages comparing/mentioning another AI agent"),
                ("politeness_by_month", "Politeness, gratitude and frustration by month"),
                ("longest_correction_streak", "Longest run of consecutive correcting prompts"),
                ("frustration_by_hour_band", "Frustration rate by time of day"),
                ("frustration_by_session_length", "Frustration rate by session length"),
                ("requests_by_month", "Autonomy / verification / planning requests by month"),
                ("plan_first_sessions", "Sessions whose first prompt asks for a plan"), ("quote_pool", "Quote candidates")]


def load_labels():
    ck = ck_dir("enrich")
    labels, rejected, accepted = {}, {}, []
    for out in sorted((ck / "output").glob("batch_*.jsonl")):
        inp = ck / "input" / out.name
        if not inp.exists():
            rejected[out.name] = ["no matching input batch"]; continue
        errs, _ = check(inp, out)
        if errs:
            rejected[out.name] = errs[:3]; continue
        accepted.append(out.name)
        for l in open(out, encoding="utf-8"):
            if l.strip():
                o = json.loads(l)
                labels[o["id"]] = o
    return labels, rejected, accepted


def agg(g):
    k = len(g)
    if not k:
        return {}
    r = lambda pred: round(sum(1 for x in g if pred(x)) / k, 3)
    return dict(prompts=k, mean_sentiment=round(statistics.mean(x["sent"] for x in g), 3),
                frustration_rate=r(lambda x: x["frus"] >= 2), any_frustration_rate=r(lambda x: x["frus"] >= 1),
                politeness_rate=r(lambda x: x["polite"]), thanks_rate=r(lambda x: x["thanks"]), praise_rate=r(lambda x: x["praise"]),
                profanity_rate=r(lambda x: bool(x["prof"])), correction_rate=r(lambda x: x["corr"]), humor_rate=r(lambda x: x["humor"]),
                sarcasm_rate=r(lambda x: x["sarcasm"]), scope_change_rate=r(lambda x: x["scope"]),
                autonomy_rate=r(lambda x: "autonomy" in x["req"]), verify_rate=r(lambda x: "verify" in x["req"]),
                plan_rate=r(lambda x: "plan" in x["req"]), mean_chars=round(statistics.mean(x["chars"] for x in g), 1))


def hour_band(h):
    return "00-05" if h < 5 else "05-12" if h < 12 else "12-18" if h < 18 else "18-24"


def main():
    labels, rejected, accepted = load_labels()
    db = connect()
    plats = present_platforms(db)
    msgs = [dict(r) for r in db.execute(
        """SELECT m.message_id, m.session_id, m.platform, m.environment, m.project_name, m.timestamp, m.ts_local, m.local_date,
                  m.local_hour, m.weekday, m.month, m.content, length(m.content) chars, m.intent, m.is_correction,
                  m.is_positive_feedback, m.is_rejected_output, s.session_title, s.primary_category, s.user_message_count
           FROM messages m JOIN sessions s USING(session_id) WHERE m.role='user' ORDER BY m.timestamp""")]
    pos = collections.Counter()
    rows = []
    for m in msgs:
        pos[m["session_id"]] += 1
        o = labels.get(m["message_id"])
        r = dict(m, position_in_session=pos[m["session_id"]], enriched=int(o is not None), chars=m["chars"] or 0)
        r["text_excerpt"] = (r.pop("content") or "")[:300]
        if o:
            r.update(sent=o["sent"], tone=o["tone"], frus=o["frus"], emo=o["emo"], nick=o["nick"], prof=o["prof"],
                     cmp_agent=(o["cmp"] or {}).get("agent"), cmp_stance=(o["cmp"] or {}).get("stance"), req=o["req"],
                     quote=o["quote"], qtag=o["qtag"], qwhy=o["qwhy"], ev=o["ev"], conf=o["conf"], **{b: o[b] for b in BIN})
        rows.append(r)
    write_csv("enriched_messages.csv", rows, COLS)
    db.execute("DROP TABLE IF EXISTS enriched_messages")
    db.execute(f'CREATE TABLE enriched_messages ({",".join(chr(34)+c+chr(34) for c in COLS)})')
    db.executemany(f'INSERT INTO enriched_messages VALUES ({",".join("?"*len(COLS))})',
                   [tuple(json.dumps(r.get(c), ensure_ascii=False) if isinstance(r.get(c), (list, dict)) else r.get(c) for c in COLS) for r in rows])
    db.execute("CREATE INDEX IF NOT EXISTS ix_em ON enriched_messages(message_id)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_em_s ON enriched_messages(session_id)")
    db.commit()
    E = [r for r in rows if r["enriched"] and r["local_hour"] is not None]
    n = len(E)
    F.add("enrichment_coverage", "Human prompts with semantic enrichment", f"{n}/{len(rows)}",
          "Validated LLM annotations (evidence substrings verified) per human prompt.", n=n, denominator=len(rows),
          kind="measured", rejected_batches=rejected, accepted_batches=len(accepted), share=round(n / len(rows), 3) if rows else 0)
    quant = {r["platform"]: r for r in read_csv("platform_comparison_quant.csv")}
    if not n:
        for fid, title in SEMANTIC_IDS:
            F.pending(fid, title, PENDING)
        write_csv("emotional_analysis.csv", [], ["dimension", "group", "prompts"])
        write_csv("platform_comparison.csv", [quant[p] for p in plats if p in quant])
        F.write("semantic_findings.json")
        print(f"enriched 0/{len(rows)}: semantic findings pending; rejected batches: {list(rejected)}")
        return
    # ---------- emotional analysis table
    pos_bucket = lambda p: "1" if p == 1 else "2-5" if p <= 5 else "6-15" if p <= 15 else "16-40" if p <= 40 else "41+"
    len_bucket = lambda u: "1-3 prompts" if (u or 0) <= 3 else "4-15" if u <= 15 else "16-50" if u <= 50 else "51+"
    em = []
    for dim, key in (("month", lambda x: x["month"]), ("platform", lambda x: x["platform"]),
                     ("month_platform", lambda x: f"{x['month']}|{x['platform']}"), ("hour", lambda x: x["local_hour"]),
                     ("hour_band", lambda x: hour_band(x["local_hour"])), ("weekday", lambda x: x["weekday"]),
                     ("environment", lambda x: x["environment"]), ("position_in_session", lambda x: pos_bucket(x["position_in_session"])),
                     ("session_length", lambda x: len_bucket(x["user_message_count"])), ("category", lambda x: x["primary_category"])):
        grp = collections.defaultdict(list)
        for x in E:
            grp[key(x)].append(x)
        for k, g in sorted(grp.items(), key=lambda kv: str(kv[0])):
            em.append(dict(dimension=dim, group=k, **agg(g)))
    write_csv("emotional_analysis.csv", em)
    LIMS = dict(limitations=LIM)
    tones = collections.Counter(x["tone"] for x in E)
    F.add("tone_distribution", "Dominant tone of human prompts", tones.most_common(), "Count of tone labels.", n=n, **LIMS)
    frus = [x for x in E if x["frus"] >= 2]
    F.add("frustration_rate", "Share of prompts with clear frustration (level >= 2)", round(len(frus) / n, 3),
          "frus>=2 / enriched prompts", n=len(frus), denominator=n,
          evidence=[x["message_id"] for x in sorted(frus, key=lambda x: -x["frus"])[:10]], **LIMS)
    nick = collections.Counter(x["nick"].strip().lower() for x in E if x["nick"])
    nick_frus = collections.Counter(x["nick"].strip().lower() for x in E if x["nick"] and x["frus"] >= 1)
    nick_pl = collections.defaultdict(collections.Counter)
    for x in E:
        if x["nick"]:
            nick_pl[x["nick"].strip().lower()][x["platform"]] += 1
    F.add("nicknames", "Names/nicknames used for the agents", nick.most_common(20), "Count of nick labels (exact text verified).",
          n=sum(nick.values()), when_frustrated=nick_frus.most_common(10), by_platform={k: dict(v) for k, v in nick_pl.items()},
          evidence=[x["message_id"] for x in E if x["nick"]][:20], **LIMS)
    prof = collections.Counter(w.lower() for x in E for w in x["prof"])
    F.add("profanity", "Swear words used", prof.most_common(20), "Count of profanity tokens (exact text verified).",
          n=sum(prof.values()), prompts_with_profanity=sum(bool(x["prof"]) for x in E),
          by_platform=dict(collections.Counter(x["platform"] for x in E if x["prof"])),
          evidence=[x["message_id"] for x in E if x["prof"]][:20], **LIMS)
    for p in plats:
        sub = [x for x in E if x["platform"] == p]
        if not sub:
            continue
        F.add(f"praise_{p}", f"Compliments received by {label(p)}", sum(x["praise"] for x in sub), "Count of praise=1.",
              n=len(sub), rate=round(sum(x["praise"] for x in sub) / len(sub), 4),
              thanks=sum(x["thanks"] for x in sub), thanks_rate=round(sum(x["thanks"] for x in sub) / len(sub), 4),
              insults=sum(x["insult"] for x in sub), frustration_rate=round(sum(x["frus"] >= 2 for x in sub) / len(sub), 4), **LIMS)
    cmpx = [x for x in E if x["cmp_agent"]]
    F.add("agent_comparisons", "Messages comparing/mentioning another AI agent evaluatively", len(cmpx),
          "Count of cmp labels by platform, target and stance.", n=len(cmpx),
          breakdown=collections.Counter(f"{x['platform']} -> {x['cmp_agent'].lower()} ({x['cmp_stance']})" for x in cmpx).most_common(),
          evidence=[x["message_id"] for x in cmpx][:30], **LIMS)
    pm = collections.defaultdict(list)
    for x in E:
        pm[x["month"]].append(x)
    F.add("politeness_by_month", "Politeness, gratitude and frustration by month",
          {m: dict(polite=round(sum(x["polite"] for x in g) / len(g), 3), thanks=round(sum(x["thanks"] for x in g) / len(g), 3),
                   frustration=round(sum(x["frus"] >= 2 for x in g) / len(g), 3), n=len(g)) for m, g in sorted(pm.items())},
          "Rates per local month.", n=n, limitations="Month mix differs by platform and history coverage.")
    by_s = collections.defaultdict(list)
    for x in E:
        by_s[x["session_id"]].append(x)
    best = (0, None, None)
    for S, g in by_s.items():
        g.sort(key=lambda x: x["timestamp"])
        cur, st = 0, None
        for x in g:
            if x["corr"] or x["reject"] or x["repeat"]:
                cur += 1
                st = st or x["message_id"]
                if cur > best[0]:
                    best = (cur, S, st)
            else:
                cur, st = 0, None
    F.add("longest_correction_streak", "Longest run of consecutive correcting/rejecting/repeating prompts", best[0],
          "Max consecutive prompts in one session with corr|reject|repeat=1.", evidence=[x for x in best[1:] if x], **LIMS)
    hb = {r["group"]: r for r in em if r["dimension"] == "hour_band"}
    F.add("frustration_by_hour_band", "Frustration rate by time of day", {k: v.get("frustration_rate") for k, v in hb.items()},
          "frus>=2 rate per local hour band.", n=n, prompts={k: v.get("prompts") for k, v in hb.items()}, **LIMS)
    sl = {r["group"]: r for r in em if r["dimension"] == "session_length"}
    F.add("frustration_by_session_length", "Frustration rate by session length", {k: v.get("frustration_rate") for k, v in sl.items()},
          "frus>=2 rate per session-length bucket.", n=n, **LIMS)
    F.add("requests_by_month", "Autonomy / verification / planning requests by month",
          {m: dict(autonomy=round(sum('autonomy' in x['req'] for x in g) / len(g), 3), verify=round(sum('verify' in x['req'] for x in g) / len(g), 3),
                   plan=round(sum('plan' in x['req'] for x in g) / len(g), 3), mean_chars=round(statistics.mean(x['chars'] for x in g)))
           for m, g in sorted(pm.items())}, "Share of prompts with request type per month.", n=n, **LIMS)
    firsts = [g[0] for g in by_s.values() if g]
    F.add("plan_first_sessions", "Sessions whose first prompt asks for a plan", round(sum("plan" in x["req"] for x in firsts) / len(firsts), 3),
          "share of sessions with 'plan' in req of first human prompt", n=len(firsts),
          by_platform={p: round(sum("plan" in x["req"] for x in firsts if x["platform"] == p) / max(1, sum(1 for x in firsts if x["platform"] == p)), 3) for p in plats},
          **LIMS)
    pc = []
    for p in plats:
        g = [x for x in E if x["platform"] == p]
        reqs = collections.Counter(r for x in g for r in x["req"])
        pc.append(dict(quant.get(p, {"platform": p}), **{f"sem_{k}": v for k, v in agg(g).items()},
                       top_requests=json.dumps(reqs.most_common(6)), top_tones=json.dumps(collections.Counter(x["tone"] for x in g).most_common(5))))
    write_csv("platform_comparison.csv", pc)
    pool = [x for x in E if x["quote"] >= 2]
    F.add("quote_pool", "Quote candidates (quote score >= 2)", len(pool), "Count of messages rated quotable by annotators.", n=n,
          by_tag=collections.Counter(x["qtag"] for x in pool).most_common(), **LIMS)
    F.write("semantic_findings.json")
    print(f"enriched {n}/{len(rows)}; rejected batches: {list(rejected)}; findings {len(F.items)}")


if __name__ == "__main__":
    main()
