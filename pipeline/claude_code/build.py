"""Claude Code pipeline, one entry point. Read-only on every history source.

    python -I pipeline/claude_code/build.py [--exclude-session <uuid> ...] [--skip-labels]

Config: wrapped.config.json (year, timezone, workspace, exclude_session_ids, include_wsl); see kitlib/config.py.
Output: <workspace>/claude_code/ (history.sqlite, contract CSVs, record_provenance.csv, extensions/, schema copies,
ingestion_report.json, contract_validation.json). Steps:

 1 discover_environments.py  native home (+ every WSL distribution on Windows)
 2 extract.py                one internal staging DB per environment (internal/<env>.sqlite)
 3 validate.py               extraction checks against raw-source samples, per environment
 4 to_contract.py            per-environment contract exports (exports/<env>/)
 5 combine.py                cross-environment de-duplication -> merged dataset at the top level
 6 ../labels/apply_labels.py re-applies existing reviewed labels (only if some exist; fingerprint-checked)
 7 validate_contract.py      contract / provenance / dedup / privacy checks
 8 report.py                 ingestion_report.json + schema.sql / schema.json / taxonomy.json
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import CFG, INTERNAL, OUT_DIR  # noqa: E402

ENV = dict(os.environ, MSYS_NO_PATHCONV="1", PYTHONIOENCODING="utf-8")


def run(script, *args, fatal=True):
    print(f"== {Path(script).name} {' '.join(args)}", flush=True)
    r = subprocess.run([sys.executable, "-I", str(HERE / script), *args], env=ENV)
    if r.returncode and fatal:
        sys.exit(f"{script} failed")
    return r.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exclude-session", action="append", default=[])
    ap.add_argument("--skip-labels", action="store_true", help="do not re-apply existing labels")
    a = ap.parse_args()
    excl = [x for s in a.exclude_session for x in ("--exclude-session", s)]
    run("discover_environments.py")
    disc = json.loads((INTERNAL / "environment_discovery.json").read_text(encoding="utf-8"))
    envs = [e for e in disc["environments"] if e["claude_dirs"]]
    if not envs:
        sys.exit("No Claude Code history found (looked for ~/.claude, CLAUDE_CONFIG_DIR"
                 + (" and WSL homes" if os.name == "nt" and CFG.include_wsl else "") + ").")
    exports_root = OUT_DIR / "exports"
    if exports_root.exists():
        shutil.rmtree(exports_root)  # generated data only; rebuilt below
    for old in INTERNAL.glob("*.sqlite"):
        old.unlink()
    exports = []
    for e in envs:
        db = INTERNAL / f"{e['label']}.sqlite"
        args = ["--environment", e["environment"], "--db", str(db), *excl]
        if e.get("wsl_distribution"):
            args += ["--wsl-distribution", e["wsl_distribution"]]
        for d in e["claude_dirs"]:
            args += ["--claude-dir", d]
        run("extract.py", *args)
        run("validate.py", "--db", str(db), "--claude-dir", e["claude_dirs"][0],
            "--out", str(INTERNAL / f"validation_{e['label']}.json"), fatal=False)
        out = exports_root / e["label"]
        run("to_contract.py", str(db), str(out))
        exports.append(out)
    run("combine.py", *[str(o) for o in exports])
    if not a.skip_labels:
        run("../labels/apply_labels.py", "--platform", "claude_code", "--if-present", fatal=False)
    run("validate_contract.py", fatal=False)
    run("report.py")
    print(f"done: {OUT_DIR}")


if __name__ == "__main__":
    main()
