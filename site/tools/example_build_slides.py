"""EXAMPLE / STARTING POINT - an agent is expected to rewrite this per person.

Assembles a working slides.json from the analysis with the generic helpers in slide_data.py. It is deliberately
plain: it picks layouts that every history can fill (rhythm, colleagues, projects, evolution), adds a few slides for the
top-ranked wrapped candidates, and uses curated quotes. A good Wrapped needs what this script cannot do:
  * choose the campaign name from the person's own signature phrase (their most-typed message, a catchphrase...);
  * write headlines with a point of view (affectionate roast, every joke tied to a real number or verbatim line);
  * pick the 25-35 most surprising findings and the best layout for each (see LAYOUTS.md), never two adjacent
    slides with the same layout, and palettes that alternate;
  * name the archetype and write the trading-card flavour text;
  * check every quote is fun AND fine to show (they stay private on public cards until approved).

    python tools/example_build_slides.py                  # writes src/data/slides.json (overwrites!)
    python tools/example_build_slides.py --out /tmp/x.json
    python tools/validate_slides.py                       # always validate afterwards

Then `python tools/build_archive.py` for explorer.json + archive.json, and `npm run dev`.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling import under python -I
from slide_data import Ctx, SITE


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(SITE / "src" / "data" / "slides.json"))
    ap.add_argument("--analysis")
    ap.add_argument("--extra", type=int, default=4, help="slides generated from the top-ranked candidates")
    a = ap.parse_args()
    c = Ctx.load(a.analysis)
    year, total = c.cfg.year, c.total_prompts()
    if not total:
        raise SystemExit("no human prompts found for this year: run the analysis phases first")
    S: list[dict] = []

    def slide(chapter, layout, palette, headline, support="", stat=None, sources=(), assets=(), **kw):
        S.append(dict(id=f"s{len(S) + 1:02d}", chapter=chapter, purpose=kw.pop("purpose", ""), layout=layout, palette=palette,
                      headline=headline, support=support, stat=stat, sources=c.sources(*sources), assets=list(assets),
                      motion="orchestrated", duration=kw.pop("duration", 7), shareable=kw.pop("shareable", True), **kw))

    # campaign name: the person's most-typed short message(s). REWRITE this choice by hand if something better exists.
    rep = c.most_repeated_messages(10)
    sig = rep[0][0] if rep else "continue"
    campaign = f"{sig.capitalize()}, {rep[1][0]}" if len(rep) > 1 and len(sig) + len(rep[1][0]) < 22 else sig.capitalize()

    daily, hourly = c.daily(), c.hourly()
    streak, quiet = c.longest_streak(daily), c.quiet_window(hourly, 4)
    busiest = c.busiest_days(daily, 5)
    plat = c.platform_totals()
    night = c.share_in_hours(0, 4)

    # ------------------------------------------------ intro
    slide("intro", "cover", "chrome-uv", campaign, f"Your {year} with Claude Code and Codex, told by the messages you actually sent.",
          stat=dict(value=rep[0][1] if rep else None, stamp_word=sig[:8]), assets=["bg_iridescent_uv", "clo_sheet", "dex_sheet"], duration=6)
    slide("intro", "counter-wall", "cream-cherry", "You and two agents, one year.", "Every number below is a real count from your history.",
          stat=dict(items=[dict(value=total, label="prompts you wrote"), dict(value=len({m['session'] for m in c.messages()}), label="sessions"),
                           dict(value=len(c.project_stats()), label="projects"), dict(value=c.active_days(), label="active days")]))
    # ------------------------------------------------ rhythm
    slide("rhythm", "clock", "midnight", f"From {quiet['start']:02d} to {quiet['end']:02d}: your quietest hours.",
          f"{quiet['prompts']} prompts in that window, all year.",
          stat=dict(value=quiet["prompts"], label=f"prompts between {quiet['start']:02d}:00 and {quiet['end']:02d}:00", hourly=hourly,
                    night=[0, 4], quiet=[quiet["start"], quiet["end"]]), assets=["night_duo"], viz=dict(type="radial-24h", data="stat.hourly"))
    slide("rhythm", "moon", "midnight", "The moon knows you.", f"Prompts sent between midnight and 4 am: {night['share_pct']}% of the year.",
          stat=dict(value=night["value"]), assets=["obj_moon"])
    if streak["value"]:
        slide("rhythm", "calendar", "yellow-plum", f"{streak['value']} days in a row.", f"From {streak['start']} to {streak['end']}, every single day.",
              stat=dict(value=streak["value"], start=streak["start"], end=streak["end"], daily=daily), viz=dict(type="calendar-heatmap", data="stat.daily"))
    if busiest:
        slide("rhythm", "spike", "hotpink-orange", "prompts in one day.", f"{busiest[0][0]}: your busiest day of {year}.",
              stat=dict(value=busiest[0][1], date=busiest[0][0], top=busiest))
    # ------------------------------------------------ colleagues
    slide("colleagues", "colleagues", "peach-cobalt", "Meet your coworkers.", "Prompts per month to each agent.",
          stat=dict(claude=plat["claude_code"], codex=plat["codex"], monthly=c.monthly_by_platform()),
          assets=["bg_peach_cobalt", "clo_sheet", "dex_sheet"], viz=dict(type="mirrored-waves", data="stat.monthly"))
    # quotes: top curated quotes (memorable_quotes.json order); they stay private on public cards until approved
    qs = [q for q in (c.memorable_quote(x.get("quote_id")) for x in c.quotes[:12]) if q and len(q["text"]) <= 140][:3]
    if qs:
        slide("colleagues", "quote-stack", "cobalt-peach", "In your own words.", "Three lines from your year.", quotes=qs, assets=["rescue"], shareable=False)
    # ------------------------------------------------ projects
    planets = c.project_planets(40)
    if planets:
        slide("multiverse", "planets", "yellow-plum", "{value} worlds.", "Each planet is a project, sized by how much you talked about it.",
              stat=dict(value=len(c.project_stats()), planets=planets), assets=["obj_planets"], viz=dict(type="bubble-orbit", data="stat.planets"))
        slide("multiverse", "ranked", "acid-black", "Your top five.", "Ranked by prompts.",
              stat=dict(items=[dict(name=p["name"], value=p["prompts"], detail=f"{p['active_days']} days") for p in c.project_stats()[:5]]))
        slide("multiverse", "graveyard", "lavender-cobalt", f"{c.one_day_projects()} projects lived exactly one day.", "New projects started per month.",
              stat=dict(value=c.one_day_projects(), new_per_month=c.new_projects_per_month()), assets=["obj_tombstones"])
    # ------------------------------------------------ top candidates (generic big-number slides; rewrite with better layouts)
    big = ["maze", "breakup", "resurrection", "pie-plan"]
    home = {"maze": "chrome-uv", "breakup": "cherry-cream", "resurrection": "acid-black", "pie-plan": "lavender-cobalt"}  # see LAYOUTS.md
    used = 0
    for cand in c.top_candidates(40):
        if used >= a.extra:
            break
        try:
            v = float(str(cand.get("value")).replace(",", ""))
        except ValueError:
            continue
        fids = cand.get("finding_ids") or []
        if isinstance(fids, str):
            fids = re.findall(r"[A-Za-z0-9_]+", fids)
        lay = big[used % len(big)]
        if lay == "pie-plan" and not 0 <= v <= 100:
            lay = "maze"
        slide("multiverse", lay, home[lay], cand.get("title", ""), str(cand.get("headline_statistic", "")),
              stat=dict(value=int(v) if v.is_integer() else round(v, 1), unit="" if lay != "pie-plan" else None), sources=fids,
              caveat=None if cand.get("kind") == "measured" else f"{cand.get('kind')} result, see How we counted.", purpose="from wrapped_candidates")
        used += 1
    # ------------------------------------------------ evolution
    series = c.prompt_length_by_quarter()
    if len(series) > 1:
        slide("evolution", "shrinking-type", "acid-black", "How long your prompts were.", "Median prompt length by quarter.",
              stat=dict(series=series, unit="chars"), assets=["bg_acid"])
    # ------------------------------------------------ finale
    archetype = "The Night-Shift Delegator"  # placeholder: name it after the person's real habits
    slide("finale", "trading-card", "holo", archetype + ".", "Rewrite this flavour text from the person's measured habits.",
          stat=dict(traits=[dict(label="Night", value=f"{round(night['share_pct'])}% after midnight"), dict(label="Streak", value=f"{streak['value']} days"),
                            dict(label="Projects", value=str(len(c.project_stats()))), dict(label="Signature move", value=f"“{sig}” ×{rep[0][1] if rep else 0}")]),
          assets=["card_owl"], caveat="Playful editorial interpretation of measured habits, not a personality test.")
    slide("finale", "summary", "chrome-uv", f"{campaign}. {year}.", "Your year in one card.",
          stat=dict(items=[dict(value=total, label="prompts"), dict(value=c.active_days(), label="active days"), dict(value=night["value"], label="after midnight"),
                           dict(value=streak["value"], label="day streak"), dict(value=len(c.project_stats()), label="projects"),
                           dict(value=rep[0][1] if rep else 0, label=f"“{sig}”")]), assets=["bg_iridescent_uv", "card_owl"])
    slide("finale", "outro", "midnight", "See you next year.", "Every number here comes from your own history. Tap “How we counted” for the methods.",
          assets=["night_duo"])

    chapters = [dict(id=i, title=t) for i, t in [("intro", "A year in prompts"), ("rhythm", "When you code"), ("colleagues", "The colleagues"),
                                                  ("multiverse", "What you built"), ("evolution", "How you changed"), ("finale", "The finale")]]
    meta = dict(campaign=campaign, title=f"Agent Wrapped {year}", year=year, timezone=c.cfg.tz_name, archetype=archetype,
                methodology_note="Methods and limits for every number are in the analysis findings.")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dict(meta=meta, chapters=chapters, slides=S), indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {len(S)} slides to {out} - now edit them, then run tools/validate_slides.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
