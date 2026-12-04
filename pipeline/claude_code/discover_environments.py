"""Discover Claude Code history roots: this account's home, and on Windows every WSL distribution.

Read-only. Native: CLAUDE_CONFIG_DIR, ~/.claude, ~/.config/claude ($XDG_CONFIG_HOME/claude).
Windows + include_wsl: `wsl.exe -l -q` (UTF-16LE output) lists distributions; their Linux homes are inspected
through the \\\\wsl.localhost\\<distro> share (/home/* and /root when the share lets us read it). No command is run
inside a distribution. Shell rc files are scanned (read-only) for CLAUDE_CONFIG_DIR overrides, which are reported.

Writes <claude_code>/internal/environment_discovery.json (raw paths, never shared) and
<claude_code>/environment_discovery.json (sanitised copy).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CFG, INTERNAL, OUT_DIR, claude_dirs, native_environment, redact_path

CLAUDE_NAMES = [".claude", ".config/claude"]
RC_FILES = [".bashrc", ".profile", ".zshrc", ".bash_profile", ".zprofile", ".config/fish/config.fish"]
SKIP_DISTROS = ("docker-desktop",)  # Docker Desktop's utility distributions have no user homes


def decode_wsl(raw: bytes) -> str:
    if raw[:2] == b"\xff\xfe" or b"\x00" in raw[:40]:
        return raw.decode("utf-16-le", "replace").lstrip("﻿")
    return raw.decode("utf-8", "replace")


def list_distributions() -> tuple[list[str], str | None]:
    try:
        out = subprocess.run(["wsl.exe", "-l", "-q"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return [], f"wsl.exe unavailable: {e}"
    if out.returncode != 0:
        return [], f"wsl.exe -l -q exited with {out.returncode} (WSL not installed?)"
    names = [l.strip().strip("\x00") for l in decode_wsl(out.stdout).splitlines()]
    return [n for n in names if n], None


def inspect_root(p: Path) -> dict:
    try:
        info = dict(path=str(p), exists=p.is_dir())
    except OSError as e:
        return dict(path=str(p), exists=None, error=f"not readable: {e.strerror}")
    if not info["exists"]:
        return info
    try:
        info["is_symlink"] = p.is_symlink()
        info["resolved"] = str(p.resolve())
        proj = p / "projects"
        info["transcript_files"] = sum(1 for _ in proj.rglob("*.jsonl")) if proj.is_dir() else 0
        info["history_jsonl"] = (p / "history.jsonl").is_file()
        info["has_history"] = bool(info["transcript_files"] or info["history_jsonl"])
        settings = p / "settings.json"
        if settings.is_file():  # retention setting, reported only (never modified)
            try:
                info["cleanupPeriodDays"] = json.loads(settings.read_text(encoding="utf-8")).get("cleanupPeriodDays")
            except (OSError, ValueError):
                info["cleanupPeriodDays"] = "unreadable"
    except OSError as e:
        info["error"] = str(e)
    return info


def rc_overrides(home: Path) -> list[str]:
    hits = []
    for rc in RC_FILES:
        try:
            for i, line in enumerate((home / rc).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if "CLAUDE_CONFIG_DIR" in line:
                    hits.append(f"{rc}:{i}: {line.strip()[:200]}")
        except OSError:
            continue
    return hits


def main():
    env, distro, label = native_environment()
    native_dirs = [inspect_root(d) for d in claude_dirs()]
    result = dict(native=dict(environment=env, wsl_distribution=distro, label=label, claude=native_dirs,
                              claude_config_dir_env=os.environ.get("CLAUDE_CONFIG_DIR")),
                  wsl_distributions=[], errors=[], environments=[])
    result["environments"].append(dict(label=label, environment=env, wsl_distribution=distro,
                                       claude_dirs=[d["path"] for d in native_dirs if d.get("has_history")]))
    if os.name == "nt" and CFG.include_wsl:
        dists, err = list_distributions()
        if err:
            result["errors"].append(err)
        for name in dists:
            entry = dict(name=name, users=[], homes=[], accessible=False, notes=[])
            if name.lower().startswith(SKIP_DISTROS):
                entry["notes"].append("utility distribution, skipped")
                result["wsl_distributions"].append(entry)
                continue
            base = None
            for prefix in ("//wsl.localhost", "//wsl$"):
                b = Path(f"{prefix}/{name}")
                try:
                    if (b / "home").is_dir():
                        base = b
                        break
                except OSError as e:
                    entry["notes"].append(f"{prefix}: {e}")
            if base is None:
                result["wsl_distributions"].append(entry)
                continue
            entry["accessible"] = True
            homes = []
            try:
                homes = [h for h in (base / "home").iterdir() if h.is_dir()]
            except OSError as e:
                entry["notes"].append(f"cannot list /home: {e}")
            try:
                if (base / "root").is_dir() and os.access(base / "root", os.R_OK):
                    list((base / "root").iterdir())
                    homes.append(base / "root")
            except OSError:
                entry["notes"].append("/root not readable through the share; not inspected")
            dirs = []
            for h in homes:
                hd = dict(home=str(h), user=h.name, claude=[inspect_root(h / n) for n in CLAUDE_NAMES],
                          rc_overrides=rc_overrides(h))
                entry["homes"].append(hd)
                found = [c["path"] for c in hd["claude"] if c.get("has_history")]
                if found:
                    entry["users"].append(h.name)
                    dirs += found
            result["wsl_distributions"].append(entry)
            if dirs:
                result["environments"].append(dict(label=f"wsl-{name}", environment="wsl", wsl_distribution=name,
                                                   claude_dirs=dirs))
    INTERNAL.mkdir(parents=True, exist_ok=True)
    (INTERNAL / "environment_discovery.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    # sanitised copy: placeholders for homes, user names replaced
    users = {u for d in result["wsl_distributions"] for u in d["users"] if u != "root"}

    def clean(s):
        s = redact_path(s)
        for u in users:
            s = re.sub(r"(?<![A-Za-z0-9])" + re.escape(u) + r"(?![A-Za-z0-9])", "<user>", s)
        return s
    pub = json.loads(json.dumps(result), object_hook=lambda o: {
        k: (clean(v) if isinstance(v, str) and k in ("path", "resolved", "home", "claude_config_dir_env") else
            [clean(x) for x in v] if k in ("claude_dirs", "rc_overrides") else
            ("root" if v == "root" else "<user>") if k == "user" else
            [("root" if x == "root" else "<user>") for x in v] if k == "users" else v) for k, v in o.items()})
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "environment_discovery.json").write_text(json.dumps(pub, indent=1), encoding="utf-8")
    for e in result["environments"]:
        print(f"{e['label']}: {len(e['claude_dirs'])} history dir(s)")
    for d in result["wsl_distributions"]:
        if not any(e["wsl_distribution"] == d["name"] for e in result["environments"]):
            print(f"wsl-{d['name']}: no Claude Code history found" + (f" ({'; '.join(d['notes'])})" if d["notes"] else ""))
    for e in result["errors"]:
        print("note:", e)


if __name__ == "__main__":
    main()
