<div align="center">

<img src="docs/readme/trophy_duo.webp" width="300" alt="Clo and Dex, the two mascots, holding a trophy in a shower of confetti">

# Agent Wrapped

**Your year with AI coding agents, wrapped.**

You spent a year talking to Claude Code and Codex. You said "yes, continue" more times than you'd like to admit.
You coded at 2 am. You gave them nicknames. This kit finds all of it in your own history and turns it into a
swipeable, full-screen story of your year.

</div>

<p align="center">
  <img src="docs/readme/strip-story.jpg" alt="Four slides from the demo: the cover, 'The moon knows you', 'Codex starts it, Claude finishes it' and the swear jar">
</p>

<sub>Every screenshot here uses the fictional demo data that ships with the kit. Yours will be about you.</sub>

## What you get

A story of your year, told in 25–35 slides, built from things that are **actually in your history**:

- 🌙 **When you code.** Your night-owl hours, your longest streak, the day you sent 300 prompts.
- 🥊 **Which agent you lean on**, which one you hand off to, and who finishes the job.
- 💬 **What you call them.** "buddy", "chief", "legend"... it counts.
- 🫙 **The swear jar.** Yes, it counts that too.
- 🪦 **Your project graveyard**, and the one you brought back from the dead.
- 🃏 **Your developer archetype**, as a collectible trading card.

<p align="center">
  <img src="docs/readme/strip-cards.jpg" alt="Four more demo slides: nicknames, 'Meet your coworkers', the archetype trading card and the summary card">
</p>

You also get:

- **An explorer** with every finding, so you can dig past the slides.
- **A quote archive** of your best (and worst) messages, all verbatim.
- **Shareable PNG cards** in story, portrait and square sizes, ready for socials.

## How it works

There's no install wizard and no app. **Your coding agent builds it for you.**

<img align="right" src="docs/readme/night_duo.webp" width="220" alt="Clo and Dex asleep on a desk lamp">

1. Clone this repo and open the folder in **Claude Code** (Codex, or any agent that reads `AGENTS.md`, works too).
2. Say:

   > Read AGENTS.md and make my Agent Wrapped.

3. Answer a few questions: which year, your timezone, which agents you use, and whether you want custom art.
4. Go make a coffee. Then another. The agent works through seven phases and stops at each checkpoint to show you
   what it found:

   | | Phase | What happens |
   |---|---|---|
   | 📥 | **Collect** | Reads your history, read-only |
   | 🏷️ | **Label** | Classifies every session and message, with subagents |
   | 🔍 | **Analyze** | Digs up 100+ candidate findings, quotes and stories |
   | 📖 | **Story** | Picks the narrative and names your campaign |
   | 🎨 | **Art** | Uses the default art pack, or generates your own |
   | 🛠️ | **Site** | Builds the site and screenshots every slide |
   | ✍️ | **Review** | You go through the slides one by one and fix what's off |

5. Open your Wrapped:

   ```bash
   cd site && npm run dev
   ```

<br clear="right">

> **Just want a peek?** `cd site && npm install && npm run dev` shows the demo straight away. No history needed.

### Fair warning: it takes a while

A busy year is thousands of prompts, and the kit actually reads them.

- ⏱️ **A few hours** of agent time, mostly parallel subagents doing the labelling and analysis.
- 🔋 **A decent chunk of your agent plan's usage.** Run it on a day you're not also shipping something big.
- 🖼️ **Custom art is optional**: about $1 through OpenRouter, capped by a budget (default $5).
  Skip it and you get the default art pack.

## Meet Clo and Dex

<p align="center">
  <img src="docs/readme/clo_sheet.webp" width="380" alt="Clo: a small peach pearl blob with a star halo">
  <img src="docs/readme/dex_sheet.webp" width="380" alt="Dex: a blue retro handheld robot with green pixel eyes">
</p>

**Clo** stands in for Claude, **Dex** for Codex. They come in the default art pack, along with a moon, a swear jar,
a project graveyard and a few backgrounds. If you opt into custom art, the kit generates new ones for your story
from abstract prompts.

## What you need

- **Claude Code or Codex** with your history still on this machine. The kit looks in the usual places
  (`~/.claude`, `CLAUDE_CONFIG_DIR`, `~/.codex`, `CODEX_HOME`, the desktop apps, and WSL distros on Windows).
- **Python 3.10+**, plus:
  - `pip install tzdata` on Windows;
  - `pip install zstandard` if you use Codex and your Python is older than 3.14;
  - `pip install pillow` for the QA contact sheets.
- **Node 18+.**
- *Optional:* an `OPENROUTER_API_KEY` in `.env` for custom illustrations.

## Your data stays yours

<img align="right" src="docs/readme/obj_swearjar.webp" width="130" alt="A glass jar of shiny coins">

Your history is full of private stuff, so the kit is strict about it:

- 🔒 **Read-only.** It never touches your agent history or its retention settings.
- 🏠 **Nothing leaves your machine.** Your own agent does the labelling. The only optional network call is image
  generation, and it sends abstract art prompts only: no names, quotes or projects.
- 🙈 **Gitignored by default.** Your data lives in `workspace/` and `site/src/data/`. Don't commit them.
- 🃏 **Shareable cards are safe by default.** They show aggregate stats only. A quote or project name appears on a
  card only after you approve it in the *Quotes & stories* view. Session ids never appear.
- 🪞 **No navel-gazing.** The agent leaves its own session out of your stats.
- ✅ **No made-up numbers.** Every stat comes from a script you can rerun, and every quote is checked word for word
  against your real messages.

<br clear="right">

## What's inside

| Path | What |
|---|---|
| `AGENTS.md` | The playbook the agent follows |
| `prompts/` | One prompt per phase, plus the subagent labelling prompts in `prompts/labelers/` |
| `.claude/skills/` | Phase skills: the how-to, and the traps learned the hard way |
| `spec/` | The shared dataset contract (`DATA_SPEC.md`, schema, taxonomy) |
| `kitlib/config.py` | Config loader (year, timezone, workspace) used by every script |
| `pipeline/` | History collectors (Claude Code, Codex, WSL), alignment, labelling tools |
| `analysis/` | Metrics, enrichment batches, stories, candidate assembly |
| `site/` | The Wrapped website (React + Vite), the default art pack, the image generator |
| `qa/` | Playwright screenshots, export test, bundle leak check |

## License

[PolyForm Noncommercial 1.0.0](LICENSE). **Free for personal and other noncommercial use:** run it on your own
history, fork it, tweak it, share it with friends. **Commercial use is not allowed**, which includes selling it or
running it as a paid service. Want to use it commercially? Open an issue and let's talk.

## Credits

<img align="right" src="docs/readme/card_owl.webp" width="110" alt="A chrome owl wearing headphones, sitting on a crescent moon">

Built from one person's real Wrapped project, then made generic. The demo campaign, "Ship it, please", belongs to a
fictional developer. Yours will be named after whatever *you* typed the most.
