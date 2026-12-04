"""Find Codex history homes on this machine (read-only, directory metadata only).

Candidate homes, in order:
  * $CODEX_HOME and ~/.codex (CLI, IDE extension and desktop app share this home)
  * Windows desktop app package storage: %LOCALAPPDATA%/Packages/OpenAI.Codex_*/LocalCache/{Roaming,Local}/...
  * macOS / Linux desktop app data dirs (probed; used only if they hold Codex history stores)
  * on Windows, every WSL distribution (`wsl.exe -l -q`, UTF-16LE output) -> \\\\wsl.localhost\\<distro>\\home\\*\\.codex
  * `codex.extra_homes` in wrapped.config.json and --extra-home on the command line
Only well-known Codex store names are collected; credentials (auth.json), config, logs, caches and
unrelated files are never opened.
"""
from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

ROLLOUT_SUFFIXES = ('.jsonl', '.jsonl.zst', '.jsonl.gz')
ROOT_FILES = ('history.jsonl', 'session_index.jsonl', '.codex-global-state.sqlite')
ROOT_GLOBS = ('state_*.sqlite', 'thread_history_*.sqlite', 'sqlite/*.db')
IDE_APPS = ('Code', 'Code - Insiders', 'Cursor', 'Windsurf', 'VSCodium')


def host_environment() -> tuple[str, str | None]:
    """(environment, wsl_distribution) of the machine running the collector."""
    if os.environ.get('WSL_DISTRO_NAME'):
        return 'wsl', os.environ['WSL_DISTRO_NAME']
    try:
        if 'microsoft' in platform.uname().release.lower():
            return 'wsl', None
    except Exception:
        pass
    return {'Windows': 'windows', 'Darwin': 'macos', 'Linux': 'linux'}.get(platform.system(), 'unknown'), None


def wsl_distributions() -> tuple[list[str], str | None]:
    if os.name != 'nt':
        return [], None
    try:
        out = subprocess.run(['wsl.exe', '-l', '-q'], capture_output=True, timeout=30,
                             env=dict(os.environ, WSL_UTF8='1'))
    except (OSError, subprocess.SubprocessError) as e:
        return [], f'wsl.exe unavailable: {type(e).__name__}'
    raw = out.stdout or b''
    text = raw.decode('utf-16-le', 'replace') if (raw[:2] == b'\xff\xfe' or b'\x00' in raw[:20]) else raw.decode('utf-8', 'replace')
    names = [ln.strip().lstrip('﻿').strip() for ln in text.splitlines()]
    names = [n for n in names if n and not n.lower().startswith('docker-desktop')]
    return names, None


def _probe_dir(p: Path) -> bool:
    try:
        return p.is_dir()
    except OSError:
        return False


def candidate_homes(include_wsl: bool = True, extra=()) -> tuple[list[dict], list[dict], list[str]]:
    """Return (roots, probes, notes, wsl_user_names). A root = {path, environment, wsl_distribution, kind}."""
    env, distro = host_environment()
    roots, probes, notes = [], [], []

    def add(path, kind, environment=env, dist=distro):
        p = Path(path)
        ok = _probe_dir(p)
        probes.append({'path': str(p), 'kind': kind, 'exists': ok})
        if ok and not any(str(r['path']).casefold() == str(p).casefold() for r in roots):
            roots.append({'path': p, 'environment': environment, 'wsl_distribution': dist, 'kind': kind})

    home = Path.home()
    if os.environ.get('CODEX_HOME'):
        add(os.environ['CODEX_HOME'], 'codex_home_env')
    add(home / '.codex', 'codex_home')
    if os.name == 'nt':
        local = Path(os.environ.get('LOCALAPPDATA') or home / 'AppData' / 'Local')
        roaming = Path(os.environ.get('APPDATA') or home / 'AppData' / 'Roaming')
        pkgs = local / 'Packages'
        for pkg in sorted(pkgs.glob('OpenAI.Codex_*')) if _probe_dir(pkgs) else []:
            for sub in ('LocalCache/Roaming/Codex', 'LocalCache/Local/Codex', 'LocalCache/Roaming/.codex',
                        'LocalCache/Local/.codex', 'LocalState/.codex'):
                add(pkg / sub, 'desktop_package')
        for sub in (local / 'OpenAI' / 'Codex', roaming / 'Codex', roaming / 'OpenAI' / 'Codex'):
            add(sub, 'desktop_app')
    elif env == 'macos':
        for sub in ('Library/Application Support/Codex', 'Library/Application Support/com.openai.codex'):
            add(home / sub, 'desktop_app')
    else:
        add(home / '.config' / 'Codex', 'desktop_app')
    wsl_users = set()
    if include_wsl and os.name == 'nt':
        dists, err = wsl_distributions()
        if err:
            notes.append(err)
        for d in dists:
            base = Path(f'\\\\wsl.localhost\\{d}\\home')
            try:
                users = [u for u in base.iterdir() if u.is_dir()] if _probe_dir(base) else []
            except OSError as e:
                notes.append(f'WSL {d}: {type(e).__name__}')
                users = []
            for u in users:
                wsl_users.add(u.name)
                add(u / '.codex', 'wsl_codex_home', 'wsl', d)
    for x in extra:
        p = Path(os.path.expanduser(str(x)))
        if str(p).lower().startswith(('\\\\wsl', '//wsl')):
            parts = [s for s in str(p).replace('\\', '/').split('/') if s]
            add(p, 'extra_home', 'wsl', parts[1] if len(parts) > 1 else None)
        else:
            add(p, 'extra_home')
    return roots, probes, notes, sorted(wsl_users)


def history_sources(root: Path) -> list[Path]:
    """Known Codex history stores inside one home (or desktop data dir)."""
    found = set()
    for sub in ('sessions', 'archived_sessions'):
        folder = root / sub
        if _probe_dir(folder):
            for p in folder.rglob('*'):
                try:
                    if p.is_file() and p.name.endswith(ROLLOUT_SUFFIXES):
                        found.add(p)
                except OSError:
                    continue
    for name in ROOT_FILES:
        if (root / name).is_file():
            found.add(root / name)
    for pattern in ROOT_GLOBS:
        found.update(p for p in root.glob(pattern) if p.is_file())
    return sorted(found)


def ide_catalogs() -> list[Path]:
    """VS Code-family agent-host catalogs (only counted: they hold other providers' sessions too)."""
    home = Path.home()
    if os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or home / 'AppData' / 'Roaming')
    elif platform.system() == 'Darwin':
        base = home / 'Library' / 'Application Support'
    else:
        base = home / '.config'
    return [base / app / 'User' / 'globalStorage' / 'agent-host.db' for app in IDE_APPS]


def root_of(path: Path, roots: list[dict]) -> int | None:
    """Index of the deepest root containing `path` (None if outside every root)."""
    s = str(path).replace('\\', '/').casefold()
    best, best_len = None, -1
    for i, r in enumerate(roots):
        rp = str(r['path']).replace('\\', '/').casefold().rstrip('/') + '/'
        if s.startswith(rp) and len(rp) > best_len:
            best, best_len = i, len(rp)
    return best
