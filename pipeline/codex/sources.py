"""Read-only access to Codex history files: compressed JSONL streams and SQLite databases.

Zstandard (`rollout-*.jsonl.zst`): stdlib `compression.zstd` (Python 3.14+), else the `zstandard`
package, else the `zstd` command-line tool. Nothing is written next to the originals.
SQLite: opened with `mode=ro`. Databases on a \\\\wsl.localhost share cannot use Windows locking:
without a WAL they are opened `immutable=1` through a file://// URI; with a WAL the db/-wal/-shm
files are copied to a private temp dir first (the originals stay untouched).
"""
from __future__ import annotations

import gzip
import hashlib
import io
import shutil
import sqlite3
import subprocess
import tempfile
import urllib.parse
from contextlib import contextmanager
from pathlib import Path

ZSTD_HINT = ("Codex rollouts are Zstandard-compressed (*.jsonl.zst). Install a decoder: "
             "`python -m pip install zstandard` (or use Python 3.14+, or put the `zstd` CLI on PATH).")


def zstd_backend() -> str | None:
    try:
        from compression import zstd  # noqa: F401  (Python 3.14+)
        return 'compression.zstd'
    except ImportError:
        pass
    try:
        import zstandard  # noqa: F401
        return 'zstandard'
    except ImportError:
        pass
    if shutil.which('zstd'):
        return 'zstd-cli'
    return None


class ZstdUnavailable(RuntimeError):
    pass


@contextmanager
def lines(p: Path):
    """Yield a text stream over a .jsonl / .jsonl.zst / .jsonl.gz file."""
    p = Path(p)
    if p.suffix == '.zst':
        backend = zstd_backend()
        if backend == 'compression.zstd':
            from compression import zstd
            with zstd.open(p, 'rt', encoding='utf-8', errors='replace') as t:
                yield t
        elif backend == 'zstandard':
            import zstandard
            with p.open('rb') as f, zstandard.ZstdDecompressor().stream_reader(f) as reader, \
                    io.TextIOWrapper(reader, encoding='utf-8', errors='replace') as t:
                yield t
        elif backend == 'zstd-cli':
            proc = subprocess.run(['zstd', '-dc', str(p)], capture_output=True, check=True)
            yield io.StringIO(proc.stdout.decode('utf-8', 'replace'))
        else:
            raise ZstdUnavailable(ZSTD_HINT)
    elif p.suffix == '.gz':
        with gzip.open(p, 'rt', encoding='utf-8', errors='replace') as t:
            yield t
    else:
        with p.open(encoding='utf-8', errors='replace') as t:
            yield t


def filehash(p: Path) -> str:
    h = hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def is_unc(p: Path) -> bool:
    s = str(p)
    return s.startswith('\\\\') or s.startswith('//')


_tmpdirs: list[tempfile.TemporaryDirectory] = []


def connect_ro(p: Path) -> sqlite3.Connection:
    p = Path(p)
    wal = Path(str(p) + '-wal')
    if is_unc(p):
        if wal.exists():
            # Cross-OS locks are incompatible and immutable=1 would ignore the WAL: read a private copy.
            td = tempfile.TemporaryDirectory(prefix='codex-ro-')
            _tmpdirs.append(td)
            dst = Path(td.name) / p.name
            for suffix in ('', '-wal', '-shm'):
                src = Path(str(p) + suffix)
                if src.exists():
                    shutil.copyfile(src, str(dst) + suffix)
            return sqlite3.connect(dst.as_uri() + '?mode=ro', uri=True)
        unc = str(p).replace('\\', '/').lstrip('/')
        return sqlite3.connect('file:////' + urllib.parse.quote(unc, safe='/:$') + '?mode=ro&immutable=1', uri=True)
    return sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)


def cleanup() -> None:
    while _tmpdirs:
        try:
            _tmpdirs.pop().cleanup()
        except OSError:
            pass
