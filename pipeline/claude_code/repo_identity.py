"""Environment-aware project identity: Windows paths, WSL-native paths and /mnt/<drive> paths.

Reads only repository metadata (.git/config, .git files of worktrees) of the working
directories recorded in the history. Project keys follow the Codex recipe so identical
repositories get identical project-id hashes across platforms:
    key = 'git:' + remote   when an explicit Git remote exists
    key = canonical path    otherwise (sanitised, '/' separators, casefolded for Windows/<HOME> paths)
"""
from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
from pathlib import Path, PureWindowsPath

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CC_CFG, PLATFORM, redact, redact_path  # noqa: E402

MNT_RE = re.compile(r"^/mnt/([a-zA-Z])(/.*)?$")
DEFAULT_UNSCOPED = ["", "Downloads", "Documents", "Desktop"]


def unscoped_roots() -> set[str]:
    """Folders that hold many unrelated projects (home, Downloads, Documents, Desktop, plus the optional
    wrapped.config.json "claude_code": {"unscoped_dirs": [...]} list, absolute or '~/...'), in sanitised form."""
    out = {("<HOME>/" + d).rstrip("/") for d in DEFAULT_UNSCOPED}
    for d in CC_CFG.get("unscoped_dirs") or []:
        d = str(d)
        if d.startswith("~"):
            d = str(Path.home()) + d[1:]
        out.add((redact_path(d) or "").rstrip("/"))
    return {x for x in out if x}


UNSCOPED_ROOTS = unscoped_roots()


def project_id(key: str) -> str:
    """Same construction as the Codex pipeline's uid('project', key), with this platform's prefix."""
    return f"{PLATFORM}:project:" + hashlib.sha256(json.dumps([key], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def cwd_kind(cwd: str, environment: str) -> str:
    if environment == "windows":
        return "windows"
    if environment != "wsl":
        return "native"
    if MNT_RE.match(cwd or ""):
        return "wsl_windows_mount"
    if (cwd or "").startswith("/"):
        return "wsl_native"
    return "unknown"


def to_accessible(cwd: str, environment: str, distribution: str | None) -> tuple[Path | None, str]:
    """Return (path readable from this process, normalized raw path)."""
    if not cwd:
        return None, ""
    if environment != "wsl":
        return Path(cwd), cwd
    m = MNT_RE.match(cwd)
    if m:  # a Windows drive seen from WSL: keyed in Windows form so it meets the Windows copy of the repo
        win = f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\")
        return (Path(cwd) if os.name != "nt" else Path(win)), win
    if cwd.startswith("/") and os.name != "nt":  # the kit runs inside this WSL distribution
        return Path(cwd), cwd
    if cwd.startswith("/") and distribution:
        return Path(f"//wsl.localhost/{distribution}{cwd}"), cwd
    return None, cwd


def canonical_path(raw_norm: str) -> str:
    path = (redact_path(raw_norm) or "").replace("\\", "/").rstrip("/")
    return path.casefold() if re.match(r"^[A-Za-z]:|^<HOME>", path) else path


def sanitize_remote(url: str) -> str:
    u = url.strip()
    u = re.sub(r"^(https?://)[^/@\s]+@", r"\1", u)        # strip credentials / tokens in URL
    u = re.sub(r"^ssh://git@([^/:]+)[:/]", r"https://\1/", u)
    u = re.sub(r"^git@([^:]+):", r"https://\1/", u)
    u = re.sub(r"\.git$", "", u.rstrip("/"))
    return redact(u)


def _read_remote(config_path: Path) -> str | None:
    cp = configparser.RawConfigParser(strict=False)
    try:
        cp.read_string(config_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, configparser.Error):
        return None
    remotes = [s for s in cp.sections() if s.startswith('remote "')]
    remotes.sort(key=lambda s: (s != 'remote "origin"', s))
    for sec in remotes:
        if cp.has_option(sec, "url"):
            return cp.get(sec, "url")
    return None


def find_repo(acc: Path, environment: str, distribution: str | None):
    """Walk up from a working directory; return (git_root, config_path) or (None, None)."""
    try:
        p = acc
        for _ in range(15):
            g = p / ".git"
            if g.is_dir():
                return p, g / "config"
            if g.is_file():  # worktree / submodule: 'gitdir: <path>'
                m = re.match(r"gitdir:\s*(.+)", g.read_text(encoding="utf-8", errors="replace").strip())
                if m:
                    gd_raw = m.group(1).strip()
                    gd, _ = to_accessible(gd_raw, environment, distribution) if gd_raw.startswith("/") else (
                        (p / gd_raw), gd_raw)
                    if gd is not None:
                        common = gd / "commondir"
                        base = (gd / common.read_text().strip()) if common.exists() else gd
                        return p, base / "config"
                return p, None
            if p.parent == p:
                return None, None
            p = p.parent
    except OSError:
        return None, None
    return None, None


def resolve(cwd: str, environment: str, distribution: str | None) -> dict:
    kind = cwd_kind(cwd, environment)
    acc, norm = to_accessible(cwd, environment, distribution)
    out = dict(cwd=redact_path(cwd), cwd_kind=kind, cwd_normalized=redact_path(norm), git_root=None, git_remote=None,
               resolution="no working directory")
    if acc is None:
        out["project_key"] = canonical_path(norm) if norm else "unknown"
        return out
    root, cfg = find_repo(acc, environment, distribution)
    if root is None:
        out["resolution"] = "no git repository found (or directory no longer exists)"
    else:
        if kind == "wsl_native" and os.name == "nt":  # UNC (//wsl.localhost/<distro>/home/x) back to the Linux form /home/x
            root_norm = "/" + "/".join(PureWindowsPath(str(root)).parts[1:])
        else:
            root_norm = str(root)
        if redact_path(root_norm).rstrip("/") in UNSCOPED_ROOTS:
            # a repository at the home directory / a catch-all folder (dotfiles etc.) is not every subfolder's project
            out["resolution"] = "enclosing git repository is an unscoped folder (home, Downloads...); ignored for project identity"
            out["project_key"] = canonical_path(norm)
            return out
        out["git_root"] = redact_path(root_norm)
        remote = _read_remote(cfg) if cfg is not None else None
        if remote:
            out["git_remote"] = sanitize_remote(remote)
            out["resolution"] = "explicit git remote in .git/config"
        else:
            out["resolution"] = "git repository without remote"
    # explicit remote > repository root > working directory
    if out["git_remote"]:
        out["project_key"] = f"git:{out['git_remote']}"
    elif root is not None:
        out["project_key"] = canonical_path(root_norm)
    else:
        out["project_key"] = canonical_path(norm)
    if not out["git_remote"] and kind == "wsl_native":
        # '<HOME>/x' inside Linux is not '<HOME>/x' on Windows: keep the distribution in the key
        out["project_key"] = f"wsl:{distribution}:{out['project_key']}"
    return out
