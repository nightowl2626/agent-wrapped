"""Quantitative analysis on unified_history.sqlite (no LLM enrichment needed).

Writes CSVs (daily_activity, hourly_activity, project_lifecycles, technology_usage, task_episodes, agent_switches,
platform_comparison_quant) and checkpoints/metrics_findings.json: one record per metric with value, method,
denominator, sample size, filters, limitations, kind (measured | estimate) and supporting record ids.
Definitions used everywhere (see METHODOLOGY.md):
  human prompt   = messages.role='user'
  active day     = local date (configured timezone) with >= 1 human prompt
  activity event = any message (all roles) or tool call timestamp
  active time    = union over ALL sessions/platforms of intervals between consecutive events of the same
                   session that are <= 5 min apart (gaps > 5 min contribute nothing) -> no double counting
"""
from __future__ import annotations

import collections
import datetime as dt
import itertools
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.common import Findings, cfg, connect, label, present_platforms, write_csv  # noqa: E402

GAP = 300
EPISODE_GAP_H = 3
DORMANT_DAYS = 30
F = Findings("measured")
RETENTION_NOTE = ("Coverage depends on what each tool kept on disk: e.g. Claude Code deletes transcripts after ~30 days "
                  "by default, so older months can be prompt-history only (no replies, tools or tokens).")


def P(ts):
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


def merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


STANDARD_UNSCOPED = ("", "/downloads", "/desktop", "/documents", "/onedrive", "/source", "/source/repos", "/projects",
                     "/code", "/dev", "/src", "/repos", "/git", "/github", "/workspace", "/work")


def unscoped_keys(keys, extra=()):
    """Folders that are not really projects: the home folder and its standard sub-folders, temp folders, and any
    folder that contains >= 3 other project folders (a 'workspace container'). Extra keys come from the config
    (analysis.unscoped_project_keys)."""
    keys = [k for k in keys if k]
    low = {k: k.lower().rstrip("/") for k in keys}
    out = set()
    for k, l in low.items():
        base = re.sub(r"^wsl:[^:]+:", "", l)
        if base.startswith("git:"):
            continue
        if any(base == "<home>" + s or base == "<wsl_home>" + s for s in STANDARD_UNSCOPED):
            out.add(k)
        elif "/appdata/local/temp" in base or base in ("/tmp", "/var/tmp") or base.startswith("/tmp/"):
            out.add(k)
        elif sum(1 for o in low.values() if o != l and o.startswith(l + "/")) >= 3:
            out.add(k)
        elif l in {e.lower().rstrip("/") for e in extra}:
            out.add(k)
    return out


def main():
    c = cfg()
    db = connect()
    q = lambda s, *a: db.execute(s, a).fetchall()
    TZ = c.tz
    plats = present_platforms(db)
    sess = {r["session_id"]: dict(r) for r in q("SELECT * FROM sessions")}
    envs = sorted({s["environment"] or "unknown" for s in sess.values()})
    # ---------- coverage per platform
    cov = {}
    for p in plats:
        ss = [s for s in sess.values() if s["platform"] == p]
        full = [s for s in ss if s["record_completeness"] == "full_transcript"]
        rc = collections.Counter(s["record_completeness"] for s in ss)
        d = sorted(s["local_date"] for s in ss if s["local_date"])
        fd = sorted(s["local_date"] for s in full if s["local_date"])
        cov[p] = dict(sessions=len(ss), first_day=d[0] if d else None, last_day=d[-1] if d else None,
                      completeness=dict(rc), full_transcripts_from=fd[0] if fd else None, full_transcripts_to=fd[-1] if fd else None)
    F.add("coverage_by_platform", "History coverage by platform", cov,
          "Sessions per platform with first/last local date and record completeness (full transcript / partial / prompt only).",
          limitations=RETENTION_NOTE, platforms=plats, environments=envs)
    # ---------- events per session
    ev = collections.defaultdict(list)
    for r in q("SELECT session_id, timestamp FROM messages WHERE timestamp IS NOT NULL UNION ALL "
               "SELECT session_id, timestamp FROM tool_calls WHERE timestamp IS NOT NULL"):
        ev[r[0]].append(P(r[1]))
    intervals = collections.defaultdict(list)
    for S, ts in ev.items():
        ts.sort()
        for a, b in zip(ts, ts[1:]):
            if 0 < (b - a).total_seconds() <= GAP:
                intervals[S].append((a, b))
    allint = merge([iv for S in intervals for iv in intervals[S]])
    total_min = sum((b - a).total_seconds() for a, b in allint) / 60
    naive_min = sum(sum((b - a).total_seconds() for a, b in v) for v in intervals.values()) / 60
    F.add("active_time_total", "Active interaction time (union, no double counting)", round(total_min / 60, 1),
          "Union of <=5-min gaps between consecutive events within each session, merged across all sessions and platforms.",
          unit="hours", n=len(allint), sum_of_per_session_hours=round(naive_min / 60, 1),
          overlap_removed_hours=round((naive_min - total_min) / 60, 1),
          limitations="Prompt-only history (no assistant/tool events) contributes ~0; activity proxy, not keyboard time.",
          kind="estimate")
    plat = {S: sess[S]["platform"] for S in sess}
    day_min = collections.Counter(); hour_min = collections.Counter(); day_plat_min = collections.Counter()
    for a, b in allint:
        t = a
        while t < b:
            nxt = min(b, (t.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)))
            lt = t.astimezone(TZ)
            day_min[lt.date().isoformat()] += (nxt - t).total_seconds() / 60
            hour_min[lt.hour] += (nxt - t).total_seconds() / 60
            t = nxt
    for S, ivs in intervals.items():
        if S not in plat:
            continue
        for a, b in ivs:
            day_plat_min[(a.astimezone(TZ).date().isoformat(), plat[S])] += (b - a).total_seconds() / 60
    # ---------- prompts
    prompts = [dict(r) for r in q("SELECT message_id, session_id, platform, environment, project_key, project_name, "
                                  "timestamp, local_date, local_hour, weekday, iso_week, month, length(content) AS chars, "
                                  "intent FROM messages WHERE role='user' AND timestamp IS NOT NULL")]
    if not prompts:
        raise SystemExit("No human prompts with timestamps in the configured year: nothing to analyse.")
    asst = collections.Counter(r[0] for r in q("SELECT local_date FROM messages WHERE role='assistant'"))
    tools_day = collections.Counter(r[0] for r in q("SELECT local_date FROM tool_calls"))
    sess_day = collections.Counter(s["local_date"] for s in sess.values())
    by_day = collections.defaultdict(list)
    for p in prompts:
        by_day[p["local_date"]].append(p)
    days = sorted(by_day)
    start, end = dt.date(c.year, 1, 1), dt.date.fromisoformat(max(days))
    rows = []
    d = start
    while d <= end:
        k = d.isoformat()
        ps = by_day.get(k, [])
        pc = collections.Counter(p["platform"] for p in ps)
        ec = collections.Counter(p["environment"] for p in ps)
        row = dict(date=k, weekday=d.strftime("%a"), is_weekend=int(d.weekday() >= 5), human_prompts=len(ps))
        row.update({f"prompts_{p}": pc[p] for p in plats})
        row.update({f"prompts_{e}": ec[e] for e in envs})
        row.update(assistant_messages=asst.get(k, 0), tool_calls=tools_day.get(k, 0), active_minutes=round(day_min.get(k, 0), 1))
        row.update({f"active_minutes_{p}": round(day_plat_min.get((k, p), 0), 1) for p in plats})
        row.update(sessions_started=sess_day.get(k, 0), projects=len({p["project_key"] for p in ps if p["project_key"]}),
                   late_night_prompts=sum(1 for p in ps if p["local_hour"] < 5), active=int(bool(ps)))
        rows.append(row)
        d += dt.timedelta(days=1)
    write_csv("daily_activity.csv", rows)
    active_days = [r for r in rows if r["active"]]
    F.add("active_days", "Active days", len(active_days), "Count of local dates with >= 1 human prompt.",
          denominator=f"{len(rows)} calendar days from {start} to {end}", n=len(prompts))
    best, cur, best_end, prev = 0, 0, None, None
    for r in rows:
        if r["active"]:
            cur = cur + 1 if prev and prev["active"] else 1
            if cur > best:
                best, best_end = cur, r["date"]
        prev = r
    bstart = (dt.date.fromisoformat(best_end) - dt.timedelta(days=best - 1)).isoformat()
    F.add("longest_streak", "Longest streak of consecutive active days", best, "Max run of consecutive active days.",
          unit="days", start=bstart, end=best_end)
    gaps = []
    for a, b in zip(days, days[1:]):
        g = (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days - 1
        if g > 0:
            gaps.append((g, a, b))
    gaps.sort(reverse=True)
    F.add("longest_break", "Longest break without any recorded prompt", gaps[0][0] if gaps else 0,
          "Max number of consecutive calendar days without a human prompt between two active days.", unit="days",
          after=gaps[0][1] if gaps else None, before=gaps[0][2] if gaps else None, top5=gaps[:5],
          limitations="A gap can be missing history (deleted transcripts, other machines), not proof of no coding.")
    top_days = sorted(active_days, key=lambda r: -r["human_prompts"])[:10]
    F.add("busiest_day_prompts", "Busiest day by human prompts", top_days[0]["human_prompts"],
          "Local date with most human prompts.", date=top_days[0]["date"], top10=[(r["date"], r["human_prompts"]) for r in top_days])
    top_min = sorted(active_days, key=lambda r: -r["active_minutes"])[:10]
    F.add("busiest_day_active", "Busiest day by active time", round(top_min[0]["active_minutes"] / 60, 1),
          "Local date with most union active minutes.", unit="hours", kind="estimate",
          date=top_min[0]["date"], top10=[(r["date"], round(r["active_minutes"] / 60, 1)) for r in top_min])
    tot = dict(sessions=len(sess), human_prompts=len(prompts),
               assistant_messages=q("SELECT count(*) FROM messages WHERE role='assistant'")[0][0],
               subagent_messages=q("SELECT count(*) FROM messages WHERE role='subagent'")[0][0],
               automated_messages=q("SELECT count(*) FROM messages WHERE role='automated'")[0][0],
               tool_calls=q("SELECT count(*) FROM tool_calls")[0][0],
               projects=len({s["project_key"] for s in sess.values() if s["project_key"]}))
    for k, v in tot.items():
        F.add(f"total_{k}", f"Total {k.replace('_', ' ')}", v, f"Row count ({k}) in unified_history.sqlite.",
              limitations=RETENTION_NOTE if k in ("assistant_messages", "tool_calls", "subagent_messages") else None)
    # ---------- hourly / weekday
    hc = collections.Counter((p["local_hour"], p["platform"]) for p in prompts)
    hrows = []
    for h in range(24):
        r = dict(hour=h, human_prompts=sum(hc[(h, p)] for p in plats))
        r.update({f"prompts_{p}": hc[(h, p)] for p in plats})
        r.update(active_minutes=round(hour_min.get(h, 0), 1),
                 weekday_prompts=sum(1 for p in prompts if p["local_hour"] == h and p["weekday"] not in ("Sat", "Sun")),
                 weekend_prompts=sum(1 for p in prompts if p["local_hour"] == h and p["weekday"] in ("Sat", "Sun")))
        hrows.append(r)
    write_csv("hourly_activity.csv", hrows)
    peak = max(hrows, key=lambda r: r["human_prompts"])
    F.add("peak_hour", "Favourite coding hour (most human prompts)", peak["hour"], "Local hour with most human prompts.",
          n=len(prompts), prompts=peak["human_prompts"], share=round(peak["human_prompts"] / len(prompts), 3))
    late = sum(1 for p in prompts if p["local_hour"] < 5)
    early = sum(1 for p in prompts if 5 <= p["local_hour"] < 8)
    F.add("late_night_share", "Share of prompts sent between midnight and 05:00", round(late / len(prompts), 3),
          "late-night prompts / all human prompts", denominator=len(prompts), n=late, count=late)
    F.add("early_morning_share", "Share of prompts sent 05:00-08:00", round(early / len(prompts), 3),
          "early prompts / all human prompts", denominator=len(prompts), n=early, count=early)
    wk = collections.Counter(p["weekday"] for p in prompts)
    wkend = wk["Sat"] + wk["Sun"]
    nwkdays = sum(1 for r in rows if not r["is_weekend"]); nwkend = sum(1 for r in rows if r["is_weekend"])
    wd_rate = (len(prompts) - wkend) / nwkdays if nwkdays else 0
    F.add("weekend_vs_weekday", "Prompts per weekend day vs per weekday",
          round((wkend / nwkend) / wd_rate, 2) if nwkend and wd_rate else None,
          "(weekend prompts / weekend days) / (weekday prompts / weekdays), calendar days in range", unit="ratio",
          by_weekday=dict(wk), weekend_prompts=wkend)
    latest = max(prompts, key=lambda p: ((p["local_hour"] - 5) % 24, p["timestamp"]))
    F.add("latest_prompt_of_night", "Latest-in-the-night prompt (hours after 05:00 wrap)", latest["timestamp"],
          "Prompt whose local time is closest to 04:59.", evidence=[latest["message_id"]], local_hour=latest["local_hour"])
    mrows = collections.defaultdict(collections.Counter)
    for p in prompts:
        mrows[p["month"]][f"{p['platform']}:{p['environment']}"] += 1
    F.add("monthly_prompts_by_platform_env", "Human prompts per month by platform and environment",
          {m: dict(x) for m, x in sorted(mrows.items())}, "Count of human prompts grouped by local month, platform, environment.",
          limitations=RETENTION_NOTE)
    # ---------- sessions
    srows = []
    for S, s in sess.items():
        srows.append(dict(s, active_min=sum((b - a).total_seconds() for a, b in intervals.get(S, [])) / 60))
    longest = sorted(srows, key=lambda s: -s["active_min"])[:10]
    F.add("longest_session_active", "Longest session by active time", round(longest[0]["active_min"] / 60, 1),
          "Session with the largest sum of <=5-min event gaps.", unit="hours", kind="estimate",
          evidence=[longest[0]["session_id"]], project=longest[0]["project_name"], platform=longest[0]["platform"],
          session_title=longest[0]["session_title"],
          top10=[(s["session_id"], s["project_name"], s["platform"], round(s["active_min"] / 60, 1)) for s in longest])
    mostp = sorted(srows, key=lambda s: -(s["user_message_count"] or 0))[:10]
    F.add("longest_session_prompts", "Session with most human prompts", mostp[0]["user_message_count"],
          "Max sessions.user_message_count.", evidence=[mostp[0]["session_id"]],
          project=mostp[0]["project_name"], platform=mostp[0]["platform"], session_title=mostp[0]["session_title"],
          top10=[(s["session_id"], s["project_name"], s["platform"], s["user_message_count"]) for s in mostp])
    # ---------- tokens
    tp = collections.defaultdict(collections.Counter)
    for r in q("""SELECT platform, count(*) n, sum(input_tokens) i, sum(cached_input_tokens) c,
                  sum(cache_write_tokens) w, sum(output_tokens) o FROM usage_events GROUP BY 1"""):
        for k in ("i", "c", "w", "o", "n"):
            tp[r["platform"]][k] += r[k] or 0
    for p in plats:
        x = tp.get(p, collections.Counter())
        F.add(f"tokens_{p}", f"Token usage recorded for {label(p)}", dict(
            input_incl_cache=x["i"], cached_input=x["c"], cache_write=x["w"] or None, output=x["o"], usage_events=x["n"],
            cache_hit_share=round(x["c"] / x["i"], 3) if x["i"] else None),
            "Sum of usage_events; input includes cached input (contract).",
            limitations="Tokens exist only where transcripts survive. Not comparable across platforms as totals.")
    top_models = q("SELECT platform, model, count(*) n, sum(output_tokens) o FROM usage_events GROUP BY 1,2 ORDER BY o DESC")
    F.add("models_by_output_tokens", "Models ranked by output tokens", [dict(r) for r in top_models],
          "Sum of output tokens per model across usage events.")
    # ---------- projects / lifecycles
    pr = collections.defaultdict(lambda: dict(prompts=0, sessions=set(), days=set(), months=set(), platforms=collections.Counter(),
                                              envs=collections.Counter(), first=None, last=None, out_tokens=0, in_tokens=0))
    for p in prompts:
        if not p["project_key"]:
            continue
        x = pr[p["project_key"]]
        x["name"] = p["project_name"]; x["prompts"] += 1; x["sessions"].add(p["session_id"]); x["days"].add(p["local_date"])
        x["months"].add(p["month"]); x["platforms"][p["platform"]] += 1; x["envs"][p["environment"]] += 1
        x["first"] = min(x["first"] or p["local_date"], p["local_date"]); x["last"] = max(x["last"] or p["local_date"], p["local_date"])
    for S, s in sess.items():
        if s["project_key"]:
            pr[s["project_key"]]["sessions"].add(S); pr[s["project_key"]].setdefault("name", s["project_name"])
    for r in q("SELECT s.project_key, sum(u.output_tokens) o, sum(u.input_tokens) i FROM usage_events u JOIN sessions s USING(session_id) GROUP BY 1"):
        if r[0] in pr:
            pr[r[0]]["out_tokens"] = r[1] or 0; pr[r[0]]["in_tokens"] = r[2] or 0
    by_proj_int = collections.defaultdict(list)
    for S, ivs in intervals.items():
        k = sess.get(S, {}).get("project_key")
        if k:
            by_proj_int[k] += ivs
    proj_min = {k: sum((b - a).total_seconds() for a, b in merge(ivs)) / 60 for k, ivs in by_proj_int.items()}
    unsc = unscoped_keys(list(pr), (c.raw.get("analysis") or {}).get("unscoped_project_keys", []))
    plrows = []
    for k, x in pr.items():
        ds = sorted(x["days"])
        res = []
        for a, b in zip(ds, ds[1:]):
            g = (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days
            if g > DORMANT_DAYS:
                res.append(dict(dormant_days=g, resumed_on=b))
        status = "active" if ds and (end - dt.date.fromisoformat(ds[-1])).days <= DORMANT_DAYS else "inactive"
        row = dict(project_key=k, project_name=x.get("name"), first_active=ds[0] if ds else None, last_active=ds[-1] if ds else None,
                   lifespan_days=(dt.date.fromisoformat(ds[-1]) - dt.date.fromisoformat(ds[0])).days + 1 if ds else 0,
                   active_days=len(ds), active_months=len(x["months"]), sessions=len(x["sessions"]), human_prompts=x["prompts"],
                   active_minutes=round(proj_min.get(k, 0), 1), output_tokens=x["out_tokens"], input_tokens=x["in_tokens"])
        row.update({f"prompts_{p}": x["platforms"][p] for p in plats})
        row.update({f"prompts_{e}": x["envs"][e] for e in envs})
        row.update(platforms="+".join(sorted(p for p, v in x["platforms"].items() if v)),
                   resurrections=len(res), resurrection_detail=json.dumps(res), status_at_cutoff=status,
                   first_month=x["first"][:7] if x["first"] else None, is_unscoped_folder=int(k in unsc))
        plrows.append(row)
    plrows.sort(key=lambda r: -r["human_prompts"])
    write_csv("project_lifecycles.csv", plrows)
    scoped = [r for r in plrows if not r["is_unscoped_folder"]]
    for metric, lab in (("human_prompts", "prompts"), ("sessions", "sessions"), ("active_minutes", "active time"), ("output_tokens", "output tokens")):
        top = [r for r in sorted(scoped, key=lambda r: -(r[metric] or 0)) if r[metric]][:10]
        F.add(f"top_projects_by_{metric}", f"Top projects by {lab}", [(r["project_name"], r[metric]) for r in top],
              f"Rank projects (cross-platform project key, unscoped folders excluded) by {metric}.", n=len(plrows),
              kind="estimate" if metric == "active_minutes" else "measured",
              limitations="Token and active-time rankings only cover sessions with transcripts/usage data.",
              unscoped_folders_excluded=sum(1 for r in plrows if r["is_unscoped_folder"]))
    newpm = collections.Counter(r["first_month"] for r in plrows if r["first_month"])
    F.add("new_projects_per_month", "New projects per month (first prompt)", dict(sorted(newpm.items())),
          "Month of first human prompt per project.", n=len(plrows),
          limitations=f"'New' = first seen in recovered {c.year} history; projects may predate it.")
    resur = sorted([r for r in scoped if r["resurrections"]], key=lambda r: (-r["resurrections"], -r["human_prompts"]))
    F.add("resurrected_projects", f"Projects revived after > {DORMANT_DAYS} dormant days", len(resur),
          f"Projects with a gap > {DORMANT_DAYS} days between two active days.", n=len(plrows),
          top=[(r["project_name"], r["resurrections"], r["resurrection_detail"]) for r in resur[:10]],
          limitations="Dormancy may reflect missing history.")
    if len(plats) >= 2:
        both = [r for r in plrows if all(r.get(f"prompts_{p}") for p in plats)]
        F.add("projects_on_both_agents", "Projects worked on with both agents", len(both),
              "Projects with human prompts on every platform present.", denominator=len(plrows),
              projects=[(r["project_name"], *[r[f"prompts_{p}"] for p in plats]) for r in both], platforms=plats)
    # ---------- technologies
    tu = collections.defaultdict(lambda: dict(sessions=set(), platforms=collections.Counter(), months=set(), type=None))
    sess_tech = collections.defaultdict(set)
    for r in q("SELECT session_id, platform, technology, technology_type FROM technology_usage_base"):
        x = tu[r[2]]; x["sessions"].add(r[0]); x["platforms"][r[1]] += 1; x["type"] = r[3]
        if sess.get(r[0]) and sess[r[0]]["local_date"]:
            x["months"].add(sess[r[0]]["local_date"][:7])
        sess_tech[r[0]].add(r[2])
    pairs = collections.Counter()
    for S, ts in sess_tech.items():
        for a, b in itertools.combinations(sorted(ts), 2):
            pairs[(a, b)] += 1
    trows = []
    for k, v in tu.items():
        r = dict(technology=k, technology_type=v["type"], sessions=len(v["sessions"]))
        r.update({f"sessions_{p}": v["platforms"][p] for p in plats})
        r.update(active_months=len(v["months"]), first_month=min(v["months"]) if v["months"] else None,
                 last_month=max(v["months"]) if v["months"] else None)
        trows.append(r)
    trows.sort(key=lambda r: -r["sessions"])
    prow = [dict(technology=f"{a} + {b}", technology_type="combination", sessions=n) for (a, b), n in pairs.most_common(30)]
    write_csv("technology_usage.csv", trows + prow, ["technology", "technology_type", "sessions"] + [f"sessions_{p}" for p in plats]
              + ["active_months", "first_month", "last_month"])
    F.add("top_technologies", "Most used technologies (sessions with literal evidence)", [(r["technology"], r["sessions"]) for r in trows[:15]],
          "Sessions with literal mention/command evidence from the shared technology catalog.", n=len(sess),
          limitations="Mentions do not prove installation; limited to the technology catalog.")
    F.add("top_technology_pairs", "Most frequent technology combinations", [(f"{a} + {b}", n) for (a, b), n in pairs.most_common(10)],
          "Co-occurrence of two catalog technologies in one session.")
    cat = collections.Counter((s["local_date"][:7] if s["local_date"] else None, s["primary_category"], s["platform"]) for s in sess.values())
    F.add("categories_by_month", "Session primary categories by month and platform",
          [dict(month=m, category=k, platform=p, sessions=n) for (m, k, p), n in sorted(cat.items(), key=lambda x: (str(x[0][0]), str(x[0][1])))],
          "Count of sessions by start month, primary_category, platform.",
          limitations="primary_category is an LLM content-review label (semantic); NULL = not labelled yet.")
    intents = collections.Counter((p["platform"], p["intent"]) for p in prompts)
    F.add("intents_by_platform", "Human message intents by platform", {f"{a}:{b}": n for (a, b), n in intents.most_common()},
          "Count of user messages by intent label.", limitations="intent is an LLM label; None = not labelled yet.")
    # ---------- tool failures, repeated commands
    tf = q("SELECT platform, tool_category, count(*) n, sum(status='error') e, sum(status IS NULL) u FROM tool_calls GROUP BY 1,2 ORDER BY n DESC")
    F.add("tool_error_rates", "Tool error rate by platform and category",
          [dict(platform=r[0], category=r[1], calls=r[2], errors=r[3], unknown_status=r[4],
                error_rate=round(r[3] / (r[2] - r[4]), 3) if r[2] - r[4] else None) for r in tf],
          "errors / calls with known status per platform & tool category.",
          limitations="Status evidence differs per platform (explicit error flag vs exit codes/patterns); 'returned' != success.")
    cmds, cmd_ex = collections.Counter(), {}
    for r in q("SELECT tool_call_id, arguments_redacted FROM tool_calls WHERE tool_category IN ('shell_execution','git','testing','search','file_read','deployment')"):
        try:
            args = json.loads(r[1] or "{}")
        except json.JSONDecodeError:
            continue
        cm = (args.get("command") or args.get("cmd")) if isinstance(args, dict) else None
        if isinstance(cm, list):
            cm = " ".join(map(str, cm))
        if not isinstance(cm, str):
            continue
        cm = re.sub(r"\s+", " ", cm).strip()
        for _ in range(2):  # unwrap shell launchers: powershell -Command "...", bash -lc "..."
            m2 = re.match(r"""^["']?[^"']*?(?:powershell|pwsh|bash|zsh|sh|cmd)(?:\.exe)?["']?\s+(?:-\w+\s+)*?(?:-Command|-c|-lc|/c)\s+(["']?)(.*?)\1$""", cm, re.I)
            if not m2:
                break
            cm = m2.group(2).strip()
        key = re.sub(r"(['\"]).*?\1", "<str>", cm)[:80]
        cmds[key] += 1; cmd_ex.setdefault(key, r[0])
    F.add("most_repeated_commands", "Most repeated shell commands", cmds.most_common(15),
          "Shell commands normalised (quoted strings collapsed, first 80 chars) and counted.", n=sum(cmds.values()),
          evidence=[cmd_ex[k] for k, _ in cmds.most_common(5)])
    fam = {"type_check": r"\b(tsc|mypy|pyright|cargo check|go vet|flow check)\b",
           "tests": r"\b(pytest|jest|vitest|mocha|npm (run )?test|pnpm test|yarn test|cargo test|go test|unittest|phpunit|rspec)\b",
           "lint": r"\b(eslint|ruff|flake8|pylint|prettier|black|clippy|golangci)\b",
           "build": r"\b(npm run build|pnpm build|yarn build|vite build|next build|cargo build|go build|make\b|gradle|mvn)\b",
           "git_status_diff": r"\bgit (status|diff|log)\b", "install": r"\b(npm (i|install)|pnpm (i|install)|yarn add|pip install|uv (pip|add|sync)|cargo add|brew install|apt(-get)? install)\b"}
    famc = {k: sum(n for cmdk, n in cmds.items() if re.search(rx, cmdk, re.I)) for k, rx in fam.items()}
    F.add("command_families", "Shell commands by family (type-check, tests, lint, build, git status/diff, installs)", famc,
          "Regex families over the normalised command counts.", n=sum(cmds.values()),
          top_by_family={k: [(cmdk, n) for cmdk, n in cmds.most_common() if re.search(rx, cmdk, re.I)][:5] for k, rx in fam.items()})
    # ---------- task episodes & agent switches
    by_proj = collections.defaultdict(list)
    for s in srows:
        if s["project_key"] and s["started_at"]:
            by_proj[s["project_key"]].append(s)
    episodes, switches = [], []
    first_prompt, last_prompt = {}, {}
    for r in q("SELECT session_id, message_id, content, timestamp FROM messages WHERE role='user' ORDER BY timestamp"):
        first_prompt.setdefault(r[0], (r[1], (r[2] or "")[:300], r[3]))
        last_prompt[r[0]] = (r[1], (r[2] or "")[:300], r[3])
    end_of = lambda s: P(s["ended_at"] or s["started_at"])
    for k, ss in by_proj.items():
        ss.sort(key=lambda s: s["started_at"])
        cur = []
        for s in ss:
            if cur and P(s["started_at"]) - max(end_of(x) for x in cur) > dt.timedelta(hours=EPISODE_GAP_H):
                episodes.append(cur); cur = []
            cur.append(s)
        if cur:
            episodes.append(cur)
    erows = []
    for eid, ep in enumerate(episodes, 1):
        E = f"episode:{eid:04d}"
        pl = [s["platform"] for s in ep]
        a_min = sum((b - a).total_seconds() for a, b in merge([iv for s in ep for iv in intervals.get(s["session_id"], [])])) / 60
        cats = collections.Counter(s["primary_category"] for s in ep)
        erows.append(dict(episode_id=E, project_key=ep[0]["project_key"], project_name=ep[0]["project_name"],
                          start=ep[0]["started_at"], end=max((s["ended_at"] or s["started_at"]) for s in ep), sessions=len(ep),
                          platforms="+".join(sorted(set(pl))), environments="+".join(sorted({s["environment"] or "unknown" for s in ep})),
                          platform_sequence=">".join(pl), agent_switches=sum(1 for a, b in zip(pl, pl[1:]) if a != b),
                          human_prompts=sum(s["user_message_count"] or 0 for s in ep), active_minutes=round(a_min, 1),
                          main_category=cats.most_common(1)[0][0], outcomes=json.dumps([s["outcome"] for s in ep]),
                          session_ids=json.dumps([s["session_id"] for s in ep])))
        for a, b in zip(ep, ep[1:]):
            if a["platform"] != b["platform"]:
                gap = (P(b["started_at"]) - end_of(a)).total_seconds() / 60
                switches.append(dict(episode_id=E, project_name=a["project_name"], from_platform=a["platform"], to_platform=b["platform"],
                                     from_session=a["session_id"], to_session=b["session_id"], gap_minutes=round(gap, 1),
                                     overlapping=int(gap < 0), from_outcome=a["outcome"], from_category=a["primary_category"],
                                     to_category=b["primary_category"],
                                     from_last_prompt=(last_prompt.get(a["session_id"]) or (None, None))[1],
                                     to_first_prompt=(first_prompt.get(b["session_id"]) or (None, None))[1],
                                     to_first_prompt_id=(first_prompt.get(b["session_id"]) or (None,))[0]))
    write_csv("task_episodes.csv", erows, None if erows else ["episode_id", "project_key", "project_name", "start", "end", "sessions",
              "platforms", "environments", "platform_sequence", "agent_switches", "human_prompts", "active_minutes", "main_category",
              "outcomes", "session_ids"])
    write_csv("agent_switches.csv", switches, None if switches else ["episode_id", "project_name", "from_platform", "to_platform",
              "from_session", "to_session", "gap_minutes", "overlapping", "from_outcome", "from_category", "to_category",
              "from_last_prompt", "to_first_prompt", "to_first_prompt_id"])
    multi = [e for e in erows if "+" in e["platforms"]]
    F.add("task_episodes", f"Task episodes (same project, sessions <= {EPISODE_GAP_H} h apart)", len(erows),
          f"Group sessions by project; new episode when next session starts > {EPISODE_GAP_H} h after the previous ends.",
          multi_agent_episodes=len(multi), agent_switches=len(switches), kind="estimate",
          limitations="Episodes are a heuristic grouping; sessions without project are excluded.")
    write_csv("platform_comparison_quant.csv", platform_quant(db, plats, sess, intervals, prompts))
    F.write("metrics_findings.json")
    print(f"{len(F.items)} quantitative findings; {len(erows)} episodes; {len(switches)} agent switches; active {total_min/60:.1f} h")


def platform_quant(db, plats, sess, intervals, prompts):
    rows = []
    q = lambda s, *a: db.execute(s, a).fetchall()
    for p in plats:
        ss = [s for s in sess.values() if s["platform"] == p]
        ps = [x for x in prompts if x["platform"] == p]
        full = [s for s in ss if s["record_completeness"] == "full_transcript"]
        amin = sorted(sum((b - a).total_seconds() for a, b in intervals.get(s["session_id"], [])) / 60 for s in full)
        tc = q("SELECT count(*), sum(status='error'), sum(status IS NOT NULL) FROM tool_calls WHERE platform=?", p)[0]
        cats = collections.Counter(s["primary_category"] for s in ss)
        oc = collections.Counter(s["outcome"] for s in full)
        hrs = collections.Counter(x["local_hour"] for x in ps)
        envc = collections.Counter(x["environment"] for x in ps)
        rows.append(dict(platform=p, sessions=len(ss), full_transcript_sessions=len(full), human_prompts=len(ps),
                         active_days=len({x["local_date"] for x in ps}), projects=len({x["project_key"] for x in ps if x["project_key"]}),
                         median_prompt_chars=sorted(x["chars"] or 0 for x in ps)[len(ps) // 2] if ps else None,
                         mean_prompts_per_session=round(len(ps) / len(ss), 2) if ss else None,
                         median_active_min_full_sessions=round(amin[len(amin) // 2], 1) if amin else None,
                         tool_calls=tc[0], tool_error_rate=round(tc[1] / tc[2], 3) if tc[2] else None,
                         tool_calls_per_full_session=round(tc[0] / len(full), 1) if full else None,
                         top_categories=json.dumps(cats.most_common(5)), outcomes_full_sessions=json.dumps(dict(oc)),
                         peak_hour=hrs.most_common(1)[0][0] if hrs else None,
                         late_night_share=round(sum(v for h, v in hrs.items() if h < 5) / len(ps), 3) if ps else None,
                         environment_shares=json.dumps({e: round(n / len(ps), 3) for e, n in envc.most_common()}) if ps else None,
                         wsl_share=round(envc.get("wsl", 0) / len(ps), 3) if ps else None,
                         first_prompt=min(x["timestamp"] for x in ps) if ps else None, last_prompt=max(x["timestamp"] for x in ps) if ps else None))
    return rows


if __name__ == "__main__":
    main()
