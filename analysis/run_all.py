"""Run the analysis stage.

    python -I analysis/run_all.py quant   # unify + metrics + deterministic insights (no LLM output needed)
    python -I analysis/run_all.py prep    # enrichment batches + prompts, load any enrichment, story dossiers + prompts
    python -I analysis/run_all.py all     # quant + prep + semantic + insights + assemble, using whatever LLM outputs exist

LLM steps are done by subagents following the rendered prompts (see README.md):
  <analysis>/checkpoints/enrich/prompts/batch_XX.md   -> output/batch_XX.jsonl
  <analysis>/checkpoints/stories/prompts/group_XX.md  -> out/group_XX.json
Then re-run `all`.
"""
import subprocess
import sys
from pathlib import Path

H = Path(__file__).resolve().parent
STAGES = {
    "quant": ["unify.py", "metrics.py", "insights.py"],
    "prep": ["make_enrich_batches.py", "semantic.py", "stories_prep.py"],
    "all": ["unify.py", "metrics.py", "make_enrich_batches.py", "semantic.py", "insights.py", "stories_prep.py", "assemble.py"],
    "assemble": ["semantic.py", "insights.py", "assemble.py"],
}


def main():
    stage = sys.argv[1] if len(sys.argv) > 1 else "all"
    if stage not in STAGES:
        sys.exit(f"usage: python -I analysis/run_all.py [{'|'.join(STAGES)}]")
    for s in STAGES[stage]:
        print("==", s, flush=True)
        if subprocess.run([sys.executable, "-I", str(H / s)]).returncode:
            sys.exit(f"{s} failed")


if __name__ == "__main__":
    main()
