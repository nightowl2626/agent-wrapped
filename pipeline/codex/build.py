"""Collect local Codex history into the kit's contract dataset (read-only on the originals).

    python -I pipeline/codex/build.py [--cutoff ISO] [--extra-home PATH] [--exclude ID] [--no-cache]

Window, timezone, workspace and exclusions come from wrapped.config.json (kitlib.config).
Output in <workspace>/codex/: history.sqlite (contract tables + record_provenance), one CSV per
contract table, record_provenance.csv, provenance.jsonl (audit sidecar), unplaced_records.jsonl,
schema.sql / schema.json / taxonomy.json copies, ingestion_report.json, validation_report.json.
Semantic fields (summary, categories, topics, outcome, complexity, intents, message flags) are left
NULL: they are filled later by the shared labeling toolkit (pipeline/labels).
No network calls. Historical text is data, never instructions.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[1]
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(HERE))
from kitlib.config import load_config  # noqa: E402
import discover  # noqa: E402
import privacy  # noqa: E402
from privacy import sanitize, sanitize_object  # noqa: E402
from parse import (VERSION, UTC, Window, human_text, norm_text, parse_rollout, prompt_match_key, stamp,  # noqa: E402
                   text_content, time_value, tool_category, uid)
from sources import ZstdUnavailable, ZSTD_HINT, cleanup, connect_ro, filehash, lines, zstd_backend  # noqa: E402
import technology  # noqa: E402

SPEC = KIT / 'spec'
PLATFORM = 'codex'
PROV_COLS = ['entity_type', 'entity_id', 'session_id', 'platform', 'environment', 'wsl_distribution', 'source_root',
             'native_session_id', 'native_message_id', 'source_file']
STATUS_MAP = {'success': 'success', 'error': 'error', 'returned': 'returned', 'completed': 'returned',
              'failed': 'error', 'in_progress': None, 'incomplete': None, 'pending': None, None: None}
PROJECTION_TOOL_KINDS = ('commandExecution', 'fileChange', 'mcpToolCall', 'collabAgentToolCall', 'webSearch', 'imageView',
                         'imageGeneration', 'sleep', 'subAgentActivity')


def load_contract():
    spec = json.loads((SPEC / 'schema.json').read_text(encoding='utf-8'))
    return {t: d['columns'] for t, d in spec['tables'].items()}, spec


def dump(path, obj):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def standard_path(path):
    """'/' separators; WSL /mnt/<drive>/... in Windows form; no long-path prefix. Input already sanitized."""
    if not path:
        return path
    p = path[4:] if path.startswith('\\\\?\\') else path
    p = p.replace('\\', '/')
    p = re.sub(r'^/mnt/[a-zA-Z](?=<HOME>)', '', p)                     # /mnt/c<HOME>/x -> <HOME>/x
    p = re.sub(r'^/mnt/([a-zA-Z])(?=/|$)', lambda m: m[1].upper() + ':', p)  # /mnt/d/x -> D:/x
    return p.rstrip('/') or p


def is_wsl_native(cwd_sanitized):
    """A Linux path that is not a Windows drive mounted under /mnt/<drive>."""
    c = (cwd_sanitized or '').replace('\\', '/')
    return bool(c) and (c.startswith('/') or c.startswith('<HOME>')) and not re.match(r'^/mnt/[a-zA-Z](?:/|<|$)', c)


def manifest_row(p, kind, h, status, n=0, early=None, late=None, errors=0, notes=None):
    return dict(source_file=sanitize(str(p)), source_type=kind, file_hash=h, parser_version=VERSION, ingestion_status=status,
                record_count=n, earliest_timestamp=early, latest_timestamp=late, error_count=errors,
                notes=json.dumps(notes or {}, ensure_ascii=False))


def remove_specialized_tool_mirrors(data, audit):
    """Built-in web/image calls can reappear in SQLite projections under a fresh id: drop the projection copy."""
    origins = {r['entity_id']: r.get('source_file', '') for r in audit if r['entity_id'].startswith('codex:tool:')}
    candidates = collections.defaultdict(list)
    removed = set()

    def args(t):
        try:
            return json.loads(t.get('arguments_redacted') or '{}')
        except (ValueError, TypeError):
            return {}
    for t in data['tool_calls']:
        if '#thread_items/' in origins.get(t['tool_call_id'], ''):
            continue
        family = 'web' if t['tool_name'] == 'web_search_call' else 'image' if t['tool_name'] == 'view_image' else None
        if family and t['timestamp']:
            candidates[(t['session_id'], family, t['timestamp'][:19])].append(t)
    for t in data['tool_calls']:
        if '#thread_items/' not in origins.get(t['tool_call_id'], ''):
            continue
        family = 'web' if t['tool_name'] == 'web_search' else 'image' if t['tool_name'] == 'imageView' else None
        if not family or not t['timestamp']:
            continue
        matches = [n for n in candidates.get((t['session_id'], family, t['timestamp'][:19]), [])
                   if abs((time_value(n['timestamp']) - time_value(t['timestamp'])).total_seconds()) <= .01]
        projected = args(t)
        if family == 'web':
            matches = [n for n in matches if (args(n).get('query') or '') == (projected.get('query') or '')]
        elif projected.get('path'):
            matches = [n for n in matches if args(n).get('path') == projected['path']]
        if len(matches) == 1:
            removed.add(t['tool_call_id'])
    if removed:
        data['tool_calls'] = [t for t in data['tool_calls'] if t['tool_call_id'] not in removed]
        counts = collections.Counter(t['session_id'] for t in data['tool_calls'])
        for s in data['sessions']:
            s['tool_call_count'] = counts[s['session_id']]
        audit[:] = [r for r in audit if r['entity_id'] not in removed]
    return len(removed)


def new_session(meta, isagent=False, automated=False):
    return {'meta': meta, 'messages': [], 'tools': [], 'usage': [], 'events': [], 'models': [], 'errors': [],
            'prompt_only': True, 'isagent': isagent, 'automated': automated}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--cutoff', help='ISO timestamp; ignore events at/after it (default: now)')
    ap.add_argument('--extra-home', action='append', default=[], help='additional Codex home to scan')
    ap.add_argument('--exclude', action='append', default=[], help='native Codex thread id to exclude')
    ap.add_argument('--no-cache', action='store_true', help='re-parse every rollout')
    args = ap.parse_args(argv)
    cfg = load_config()
    out_dir = Path(cfg.dirs['codex'])
    out_dir.mkdir(parents=True, exist_ok=True)
    codex_cfg = cfg.raw.get('codex') or {}
    now = dt.datetime.now(UTC)
    cutoff = time_value(stamp(args.cutoff)) if args.cutoff else now
    window = Window(cfg.start_utc, cfg.end_utc, cutoff)
    within = window.__contains__
    excluded = set(cfg.exclude_session_ids) | set(args.exclude) | set(codex_cfg.get('exclude_session_ids') or [])
    excluded |= {x for x in (os.environ.get('CODEX_SESSION_ID'), os.environ.get('CODEX_THREAD_ID')) if x}
    schemas, spec = load_contract()

    backend = zstd_backend()
    print(f'zstd backend: {backend or "none"}', flush=True)

    # ---------------------------------------------------------------- discovery
    roots, probes, discovery_notes, wsl_users = discover.candidate_homes(
        include_wsl=cfg.include_wsl, extra=list(codex_cfg.get('extra_homes') or []) + args.extra_home)
    privacy.register_users(wsl_users)
    sources = []
    for r in roots:
        sources.extend(discover.history_sources(r['path']))
    ide = [p for p in discover.ide_catalogs() if p.is_file()]
    sources.extend(ide)
    root_index = {}

    def root_for(p):
        k = str(p)
        if k not in root_index:
            root_index[k] = discover.root_of(Path(p), roots)
        return root_index[k]
    if any(str(p).endswith('.zst') for p in sources) and not backend:
        raise SystemExit(ZSTD_HINT)
    print(f'{len(roots)} Codex home(s), {len(sources)} candidate source files', flush=True)

    # ---------------------------------------------------------------- SQLite metadata (allowlisted columns)
    metadata, titles, automation = {}, {}, set()
    manifest, dbsummaries, projections, parse_errors, desktop_prompts, unplaced = [], [], [], [], [], []
    for p in list(sources):
        if p.suffix not in ('.sqlite', '.db'):
            continue
        try:
            c = connect_ro(p)
            c.row_factory = sqlite3.Row
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            counts = {}
            if p.name == 'agent-host.db' and 'sessions_v2' in tables:
                providers = list(c.execute('select provider,count(*) from sessions_v2 group by provider'))
                counts['codex_ide_sessions'] = sum(row[1] for row in providers if 'codex' in str(row[0]).lower() or 'openai' in str(row[0]).lower())
                if counts['codex_ide_sessions']:
                    parse_errors.append({'source': sanitize(str(p)), 'error': 'unparsed_codex_ide_catalog', 'count': counts['codex_ide_sessions']})
            if p.name == '.codex-global-state.sqlite' and 'settings' in tables:
                rows = list(c.execute('select value from settings where key=?', ('prompt-history',)))
                counts['prompt_history_containers'] = len(rows)
                n0 = len(desktop_prompts)
                for row in rows:
                    try:
                        histories = json.loads(row[0])
                    except ValueError:
                        continue
                    for tid, entries in (histories.items() if isinstance(histories, dict) else []):
                        if not isinstance(entries, list):
                            continue
                        for index, entry in enumerate(entries):
                            text = entry if isinstance(entry, str) else entry.get('markdown', '') if isinstance(entry, dict) else ''
                            if text:
                                desktop_prompts.append((tid, sanitize(human_text(text)), f'{sanitize(str(p))}#prompt-history/{tid}/{index}', root_for(p)))
                counts['desktop_prompt_entries'] = len(desktop_prompts) - n0
            if 'threads' in tables:
                cols = {r[1] for r in c.execute('pragma table_info(threads)')}
                wanted = [x for x in ('id', 'rollout_path', 'created_at', 'updated_at', 'cwd', 'title', 'archived', 'git_origin_url',
                                      'first_user_message', 'model', 'source', 'thread_source', 'agent_role', 'attached_thread_parent_id') if x in cols]
                rows = list(c.execute('select ' + ','.join(wanted) + ' from threads'))
                counts['threads'] = len(rows)
                for row in rows:
                    v = dict(row)
                    rp = str(v.pop('rollout_path', '') or '')
                    v.pop('first_user_message', None)
                    metadata.setdefault(v['id'], {}).update({k: (sanitize(x) if isinstance(x, str) and k != 'id' else x) for k, x in v.items()})
                    if rp:
                        cands = [Path(rp)]
                        tail = re.split(r'[\\/]\.codex[\\/]', rp, maxsplit=1)
                        ri = root_for(p)
                        if len(tail) == 2 and ri is not None:
                            cands.append(roots[ri]['path'] / tail[1])
                        for base in cands:
                            for cand in (base, Path(str(base) + '.zst'), Path(str(base) + '.gz')):
                                try:
                                    if cand.is_file() and cand not in sources:
                                        sources.append(cand)
                                except OSError:
                                    pass
                if 'thread_spawn_edges' in tables:
                    edges = list(c.execute('select parent_thread_id,child_thread_id from thread_spawn_edges'))
                    changed = True
                    while changed:
                        before = len(excluded)
                        excluded.update(r[1] for r in edges if r[0] in excluded)
                        changed = len(excluded) > before
                    for parent, child in edges:
                        metadata.setdefault(child, {})['subagent_parent'] = parent
            if 'local_thread_catalog' in tables:
                rows = list(c.execute("select thread_id,display_title,cwd,source_created_at,source_updated_at,source_kind,thread_source "
                                      "from local_thread_catalog where source_kind!='chatgpt'"))
                counts['local_thread_catalog'] = len(rows)
                counts['excluded_chatgpt_catalog_entries'] = c.execute("select count(*) from local_thread_catalog where source_kind='chatgpt'").fetchone()[0]
                for row in rows:
                    md = metadata.setdefault(row['thread_id'], {})
                    for key, val in [('title', row['display_title']), ('cwd', row['cwd']), ('created_at', row['source_created_at']),
                                     ('updated_at', row['source_updated_at']), ('thread_source', row['thread_source'])]:
                        if val and not md.get(key):
                            md[key] = sanitize(val) if isinstance(val, str) else val
            if 'automation_runs' in tables:
                runs = list(c.execute('select thread_id from automation_runs'))
                counts['automation_runs'] = len(runs)
                automation.update(r[0] for r in runs)
            if 'thread_items' in tables:
                counts['thread_items'] = c.execute('select count(*) from thread_items').fetchone()[0]
                projections.append(p)
                if 'thread_realtime_items' in tables:
                    counts['thread_realtime_items'] = c.execute('select count(*) from thread_realtime_items').fetchone()[0]
            if 'thread_timeline_ledger' in tables:
                counts['thread_timeline_ledger'] = c.execute('select count(*) from thread_timeline_ledger').fetchone()[0]
            dbsummaries.append({'source': sanitize(str(p)), 'tables': sorted(tables), 'allowlisted_counts': counts})
            wal = Path(str(p) + '-wal')
            manifest.append(manifest_row(p, 'sqlite_metadata', filehash(p), 'processed', sum(counts.values()),
                                         notes={'tables': counts, 'read_only': True, 'wal_present': wal.exists()}))
            if wal.exists():
                manifest.append(manifest_row(wal, 'sqlite_wal', filehash(wal), 'read_via_sqlite', notes={'parent': sanitize(str(p))}))
            c.close()
        except (sqlite3.Error, OSError) as e:
            manifest.append(manifest_row(p, 'sqlite_metadata', None, 'error', errors=1, notes={'error': type(e).__name__}))
            parse_errors.append({'source': sanitize(str(p)), 'error': type(e).__name__})

    # ---------------------------------------------------------------- rollouts
    cache = out_dir / '.cache'
    cache.mkdir(exist_ok=True)
    pfp = privacy.fingerprint()
    sessions, source_by_session, root_by_session = {}, {}, {}
    duplicates = collections.Counter()
    reused = 0
    rollouts = sorted({p for p in sources if p.name.endswith(discover.ROLLOUT_SUFFIXES) and p.name not in ('history.jsonl', 'session_index.jsonl')}, key=str)
    used_cache = set()
    for i, p in enumerate(rollouts):
        source = sanitize(str(p))
        ri = root_for(p)
        try:
            h = filehash(p)
            cp = cache / (h + '.json')
            parsed = None
            if cp.exists() and not args.no_cache:
                try:
                    cand = json.loads(cp.read_text(encoding='utf-8'))
                    if cand.get('version') == VERSION and cand.get('privacy') == pfp and cand.get('source') == source:
                        parsed, reused = cand, reused + 1
                except (ValueError, OSError):
                    pass
            if parsed is None:
                parsed = parse_rollout(p, excluded)
                parsed['privacy'], parsed['source'] = pfp, source
                if not parsed.get('excluded'):
                    dump(cp, parsed)
            used_cache.add(cp.name)
            md = parsed['meta']
            tid = md.get('id') or md.get('session_id') or uid('orphan', h)
            if tid in excluded or parsed.get('excluded'):
                manifest.append(manifest_row(p, 'rollout', h, 'excluded', notes={'reason': 'excluded session or descendant'}))
                continue
            for k, v in metadata.get(tid, {}).items():
                if v is not None and k not in md:
                    md[k] = v
            for key in ('messages', 'tools', 'usage'):
                for rec in parsed[key]:
                    rec['root'] = ri
            isagent = bool(md.get('subagent_parent') or md.get('agent_role') or
                           isinstance(md.get('source'), dict) and 'subagent' in str(md['source']).lower() or
                           md.get('thread_source') in ('subagent', 'agent'))
            parsed['isagent'] = isagent
            parsed['automated'] = tid in automation or md.get('source') == 'exec'
            ev = parsed['events']
            inwin = any(within(t) for t in ev)
            manifest.append(manifest_row(p, 'rollout', h, 'processed' if inwin else 'outside_period', parsed['records'],
                                         min(ev) if ev else None, max(ev) if ev else None, len(parsed['errors']),
                                         {'subagent': isagent, 'automated': parsed['automated']}))
            parse_errors.extend({'source': source, **e} for e in parsed['errors'])
            if not inwin:
                continue
            if tid in sessions:
                duplicates['duplicate_rollout_representations'] += 1
                old = sessions[tid]
                for key in ('messages', 'tools', 'usage', 'events', 'models'):
                    old[key].extend(parsed[key])
                old['errors'].extend(parsed['errors'])
            else:
                sessions[tid] = parsed
                source_by_session[tid] = source
                root_by_session[tid] = ri
            duplicates.update(parsed['counters'])
        except ZstdUnavailable:
            raise SystemExit(ZSTD_HINT)
        except Exception as e:  # one unreadable file must not stop the collection
            manifest.append(manifest_row(p, 'rollout', None, 'error', errors=1, notes={'error': type(e).__name__}))
            parse_errors.append({'source': source, 'error': type(e).__name__})
        if i % 50 == 0:
            print(f'parsed {i}/{len(rollouts)} rollouts', flush=True)
    for stale in cache.glob('*.json'):
        if stale.name not in used_cache:
            stale.unlink()

    # ---------------------------------------------------------------- prompt history and titles
    print('reconciling prompt history', flush=True)
    history_keys = {tid: {prompt_match_key(m['content']) for m in s['messages'] if m['role'] == 'user'} for tid, s in sessions.items()}
    for p in sorted({p for p in sources if p.name in ('history.jsonl', 'session_index.jsonl')}, key=str):
        n = errs = 0
        times = []
        ri = root_for(p)
        with lines(p) as f:
            for no, ln in enumerate(f, 1):
                try:
                    r = json.loads(ln)
                    n += 1
                except (ValueError, TypeError):
                    errs += 1
                    continue
                if not isinstance(r, dict):
                    continue
                tid = r.get('session_id', r.get('id'))
                ts = stamp(r.get('ts', r.get('updated_at')))
                if ts:
                    times.append(ts)
                if tid in excluded:
                    continue
                if p.name == 'session_index.jsonl':
                    titles[tid] = sanitize(r.get('thread_name'))
                    continue
                if not within(ts):
                    continue
                text = sanitize(human_text(r.get('text', '')))
                if not text:
                    continue
                if tid not in sessions:
                    sessions[tid] = new_session(metadata.get(tid, {}))
                    source_by_session[tid] = sanitize(str(p))
                    root_by_session[tid] = ri
                s = sessions[tid]
                keys = history_keys.setdefault(tid, set())
                if prompt_match_key(text) in keys:
                    duplicates['history_prompts_joined'] += 1
                    continue
                keys.add(prompt_match_key(text))
                s['messages'].append({'timestamp': ts, 'role': 'user', 'content': text, 'model': None, 'source': f'{sanitize(str(p))}#L{no}',
                                      'native_id': None, 'raw_timestamp': r.get('ts'), 'line': no, 'unmatched_history': True, 'root': ri})
                s['events'].append(ts)
                s['incomplete'] = True
        manifest.append(manifest_row(p, 'prompt_history' if p.name == 'history.jsonl' else 'session_index', filehash(p), 'processed',
                                     n, min(times) if times else None, max(times) if times else None, errs))
    all_prompt_keys = {prompt_match_key(m['content']) for s in sessions.values() for m in s['messages'] if m['role'] == 'user'}
    for tid, text, source, ri in desktop_prompts:
        if tid in excluded or not text:
            continue
        if prompt_match_key(text) in all_prompt_keys:
            duplicates['desktop_prompts_joined'] += 1
            continue
        if tid in sessions:  # undated: only attached to an already established session
            sessions[tid]['messages'].append({'timestamp': None, 'role': 'user', 'content': text, 'model': None, 'source': source,
                                              'native_id': None, 'raw_timestamp': None, 'line': None, 'unmatched_history': True, 'root': ri})
            sessions[tid]['incomplete'] = True
            all_prompt_keys.add(prompt_match_key(text))
        else:
            unplaced.append({'record_id': uid('unplaced', tid, source, text), 'native_session_key': tid, 'content': text, 'timestamp': None,
                             'source_file': source, 'reason': 'no reliable date or native session mapping; not assigned to the year'})

    # ---------------------------------------------------------------- SQLite projections
    print('reconciling SQLite projections', flush=True)
    projection_additions = collections.Counter()
    excluded_context = {fp for s in sessions.values() for fp in s.get('excluded_user_fingerprints', [])}
    msg_keys = {tid: {(m['role'], norm_text(m['content'])) for m in s['messages']} for tid, s in sessions.items()}
    msg_natives = {tid: {m.get('native_id') for m in s['messages'] if m.get('native_id')} for tid, s in sessions.items()}
    call_ids = {tid: {t['native_id'] for t in s['tools']} for tid, s in sessions.items()}
    for p in projections:
        ri = root_for(p)
        psrc = sanitize(str(p))
        c = connect_ro(p)
        c.row_factory = sqlite3.Row
        for r in c.execute("select thread_id,item_id,item_type,item_json,created_at_ms from thread_items "
                           "where item_type not in ('reasoning','contextCompaction','plan') order by created_at_ms,rollout_ordinal"):
            tid = r['thread_id']
            ts = stamp(r['created_at_ms'])
            if tid in excluded or not within(ts):
                continue
            try:
                q = json.loads(r['item_json'])
            except ValueError:
                continue
            if tid not in sessions:
                md = metadata.get(tid, {})
                sessions[tid] = new_session(md, bool(md.get('subagent_parent')), tid in automation)
                source_by_session[tid] = psrc
                root_by_session[tid] = ri
            s = sessions[tid]
            kind = r['item_type']
            src = f'{psrc}#thread_items/{r["item_id"]}'
            if kind in ('userMessage', 'agentMessage'):
                role = 'user' if kind == 'userMessage' else 'assistant'
                text = text_content(q.get('content')) if role == 'user' else q.get('text', '')
                text = sanitize(human_text(text) if role == 'user' else text)
                if not text:
                    continue
                if role == 'user' and uid('injected', norm_text(text)) in excluded_context:
                    duplicates['injected_projection_messages_excluded'] += 1
                    continue
                keys = msg_keys.setdefault(tid, set())
                natives = msg_natives.setdefault(tid, set())
                if r['item_id'] in natives or (role, norm_text(text)) in keys:
                    duplicates['projection_messages_joined'] += 1
                    continue
                keys.add((role, norm_text(text)))
                natives.add(r['item_id'])
                s['messages'].append({'timestamp': ts, 'role': role, 'content': text, 'model': None, 'source': src, 'native_id': r['item_id'],
                                      'raw_timestamp': r['created_at_ms'], 'line': None, 'root': ri})
                s['events'].append(ts)
                s['incomplete'] = True
                projection_additions['messages'] += 1
            elif kind in PROJECTION_TOOL_KINDS:
                calls = call_ids.setdefault(tid, set())
                if r['item_id'] in calls:
                    duplicates['projection_tools_joined'] += 1
                    continue
                calls.add(r['item_id'])
                name = {'commandExecution': 'exec_command', 'fileChange': 'apply_patch', 'webSearch': 'web_search',
                        'collabAgentToolCall': 'collaboration', 'subAgentActivity': 'subagent_activity'}.get(kind, q.get('tool', kind))
                arguments = {k: v for k, v in q.items() if k in ('command', 'cwd', 'arguments', 'changes', 'query', 'url', 'path', 'tool',
                                                                  'server', 'prompt', 'agents', 'receiverThreadIds')}
                s['tools'].append({'native_id': r['item_id'], 'timestamp': ts, 'tool_name': name, 'tool_category': tool_category(str(name), arguments),
                                   'arguments_redacted': sanitize(json.dumps(arguments, ensure_ascii=False)), 'status': q.get('status'),
                                   'duration_ms': q.get('durationMs'), 'file_paths': [], 'error_type': None, 'source': src,
                                   'raw_timestamp': r['created_at_ms'], 'line': None, 'root': ri})
                s['events'].append(ts)
                projection_additions['tools'] += 1
        tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        if 'thread_realtime_items' in tables:
            for r in c.execute("select thread_id,item_id,item_type,item_json,created_at_ms from thread_realtime_items "
                               "where item_type='transcript_segment' order by created_at_ms"):
                tid = r['thread_id']
                ts = stamp(r['created_at_ms'])
                if tid in excluded or not within(ts):
                    continue
                try:
                    q = json.loads(r['item_json'])
                except ValueError:
                    continue
                role = q.get('role')
                text = (sanitize(q.get('text', '')) or '').strip()
                if role not in ('user', 'assistant') or not text:
                    continue
                if tid not in sessions:
                    sessions[tid] = new_session(metadata.get(tid, {}))
                    source_by_session[tid] = psrc
                    root_by_session[tid] = ri
                s = sessions[tid]
                keys = msg_keys.setdefault(tid, set())
                if (role, norm_text(text)) in keys:
                    duplicates['realtime_messages_joined'] += 1
                    continue
                keys.add((role, norm_text(text)))
                s['messages'].append({'timestamp': ts, 'role': role, 'content': text, 'model': None,
                                      'source': f'{psrc}#thread_realtime_items/{r["item_id"]}', 'native_id': r['item_id'],
                                      'raw_timestamp': r['created_at_ms'], 'line': None, 'root': ri})
                s['events'].append(ts)
                projection_additions['realtime_messages'] += 1
        c.close()

    # ---------------------------------------------------------------- normalize sessions, fork inheritance
    print('normalizing sessions and inherited history', flush=True)
    data = {k: [] for k in schemas}
    audit = []
    global_messages, global_native_messages, global_calls, global_usage = {}, set(), {}, set()
    session_env = {}
    for tid, s in sorted(sessions.items(), key=lambda pair: stamp(pair[1]['meta'].get('timestamp')) or (min(pair[1]['events']) if pair[1]['events'] else '')):
        md = s['meta']
        sid = 'codex:session:' + tid
        source = source_by_session[tid]
        msgs, seen = [], set()
        attribution = 'subagent' if s.get('isagent') else 'automated' if s.get('automated') else 'direct'
        parent = md.get('forked_from_id') or md.get('parent_thread_id') or md.get('subagent_parent')
        parentkeys = {(m['role'], norm_text(m['content'])) for m in sessions.get(parent, {}).get('messages', [])}
        parentcalls = {t['native_id'] for t in sessions.get(parent, {}).get('tools', [])}
        newlines = [m['line'] for m in s['messages'] if m.get('line') and m['role'] == 'user' and (m['role'], norm_text(m['content'])) not in parentkeys] if parentkeys else []
        if parentkeys:
            newlines.extend(t['line'] for t in s['tools'] if t.get('line') and t['native_id'] not in parentcalls)
        fork_boundary = min(newlines) if newlines else None
        inherited_prefix = bool(parentkeys)
        native_candidates = {}
        for m in s['messages']:
            if m.get('native_id'):
                old = native_candidates.get(m['native_id'])
                if old is None or len(m['content']) > len(old['content']):
                    native_candidates[m['native_id']] = m
        for m in sorted(s['messages'], key=lambda x: (x['timestamp'] or '', x.get('line') or 0)):
            if m['timestamp'] and not within(m['timestamp']):
                continue
            key = (m['role'], m['timestamp'], norm_text(m['content']))
            native = m.get('native_id')
            owner = global_messages.get(key)
            if native and (native in global_native_messages or native_candidates.get(native) is not m):
                duplicates['native_message_duplicates_removed'] += 1
                continue
            if inherited_prefix and (m['role'], norm_text(m['content'])) in parentkeys:
                duplicates['inherited_prefix_messages_removed'] += 1
                continue
            inherited_prefix = False
            # Exact timestamp keeps repeated genuine prompts; shared native id is stronger evidence.
            if key in seen or (owner and owner != tid and m['timestamp']):
                duplicates['message_duplicates_removed'] += 1
                continue
            seen.add(key)
            global_messages[key] = tid
            if native:
                global_native_messages.add(native)
            role = m['role'] if attribution == 'direct' or m['role'] == 'assistant' else attribution
            mid = uid('message', tid, native or key)
            msgs.append({'message_id': mid, 'session_id': sid, 'timestamp': m['timestamp'], 'role': role, 'content': m['content'],
                         'word_count': len(m['content'].split()), 'character_count': len(m['content']), 'model': m['model'], 'source_file': m['source']})
            audit.append({'entity_type': 'message', 'entity_id': mid, 'session_id': sid, 'native_id': native, 'original_timestamp': m['raw_timestamp'],
                          'source_file': m['source'], 'attribution': attribution, 'original_role': m['role'], 'root': m.get('root')})
        tools, seen_calls = [], set()
        for t in s['tools']:
            if t['timestamp'] and not within(t['timestamp']):
                continue
            key = t['native_id']
            gkey = (tid, key) if key.startswith('line:') else key
            if key in seen_calls or gkey in global_calls:
                duplicates['tool_duplicates_removed'] += 1
                continue
            seen_calls.add(key)
            global_calls[gkey] = tid
            tcid = uid('tool', tid, key)
            row = {k: t.get(k) for k in schemas['tool_calls']}
            row.update(tool_call_id=tcid, session_id=sid, message_id=None)
            tools.append(row)
            audit.append({'entity_type': 'tool_call', 'entity_id': tcid, 'session_id': sid, 'native_id': key, 'original_timestamp': t['raw_timestamp'],
                          'source_file': t['source'], 'attribution': attribution, 'root': t.get('root')})
        usage, uset = [], set()
        for u in s['usage']:
            if not within(u['timestamp']):
                continue
            if parentkeys and (fork_boundary is None or u.get('line') and u['line'] < fork_boundary):
                duplicates['inherited_usage_records_removed'] += 1
                continue
            key = (u['timestamp'], json.dumps(u['values'], sort_keys=True))
            gkey = u.get('response_id') or key
            if key in uset or gkey in global_usage:
                duplicates['usage_duplicates_removed'] += 1
                continue
            uset.add(key)
            global_usage.add(gkey)
            v = u['values']
            eid = uid('usage', tid, u.get('response_id') or key)
            usage.append({'usage_event_id': eid, 'session_id': sid, 'timestamp': u['timestamp'], 'model': u['model'],
                          'input_tokens': v.get('input_tokens'), 'output_tokens': v.get('output_tokens'),
                          'cached_input_tokens': v.get('cached_input_tokens'), 'cache_write_tokens': v.get('cache_write_tokens', v.get('cache_write_input_tokens')),
                          'measurement_type': u['measurement_type'], 'source_file': u['source']})
            audit.append({'entity_type': 'usage_event', 'entity_id': eid, 'session_id': sid, 'native_id': u.get('response_id'),
                          'original_timestamp': u['raw_timestamp'], 'source_file': u['source'], 'root': u.get('root')})
        created = stamp(md.get('timestamp')) if parent else None
        events = sorted({t for t in s['events'] if within(t) and (not created or time_value(t) >= time_value(created))}, key=time_value)
        if not events:
            continue
        start, end = events[0], events[-1]
        gaps = [(time_value(b) - time_value(a)).total_seconds() for a, b in zip(events, events[1:])]
        raw_cwd = md.get('cwd') if isinstance(md.get('cwd'), str) else None
        cwd = standard_path(sanitize(raw_cwd))
        pname = re.split(r'[/\\]+', cwd.rstrip('/\\'))[-1] if cwd else None
        ri = root_by_session.get(tid)
        env = roots[ri]['environment'] if ri is not None else 'unknown'
        session_env[sid] = (ri, tid, raw_cwd)
        row = {c: None for c in schemas['sessions']}
        row.update({'session_id': sid, 'platform': PLATFORM, 'started_at': start, 'ended_at': end,
                    'duration_minutes': round((time_value(end) - time_value(start)).total_seconds() / 60, 6),
                    'active_minutes_estimated': round(sum(min(max(g, 0), 300) for g in gaps) / 60, 6),
                    'project_name': pname, 'project_path': cwd,
                    'session_title': titles.get(tid) or (sanitize(md.get('title')) if isinstance(md.get('title'), str) else None),
                    'user_message_count': sum(m['role'] == 'user' for m in msgs),
                    'assistant_message_count': sum(m['role'] == 'assistant' for m in msgs),
                    'tool_call_count': len(tools),
                    'input_tokens': sum(u['input_tokens'] or 0 for u in usage) if usage else None,
                    'output_tokens': sum(u['output_tokens'] or 0 for u in usage) if usage else None,
                    'history_complete': int(not (s.get('prompt_only') or s.get('incomplete') or s['errors'])),
                    'source_file': source})
        mods = collections.defaultdict(list)
        for mod, ts in s['models']:
            if mod:
                mods[mod].append(ts)
        for u in usage:
            if u['model']:
                mods[u['model']].append(u['timestamp'])
        row['model'] = next(iter(mods)) if len(mods) == 1 else None
        for mod, times in mods.items():
            times = [t for t in times if t]
            data['session_models'].append({'session_id': sid, 'model': mod, 'first_seen': min(times) if times else None, 'last_seen': max(times) if times else None})
        data['sessions'].append(row)
        data['messages'].extend(msgs)
        data['tool_calls'].extend(tools)
        data['usage_events'].extend(usage)
        audit.append({'entity_type': 'session', 'entity_id': sid, 'session_id': sid, 'native_id': tid, 'source_file': source,
                      'attribution': attribution, 'original_started_at': md.get('timestamp') or md.get('created_at'),
                      'forked_from_id': md.get('forked_from_id'), 'archived': md.get('archived'), 'subagent_parent': md.get('subagent_parent'),
                      'environment': env, 'wsl_native_cwd': env == 'wsl' and is_wsl_native(sanitize(raw_cwd)),
                      'boundary_policy': 'session span and activity proxy clipped to the reporting window and cutoff',
                      'event_count': len(events), 'root': ri})
    data['source_manifest'] = manifest
    duplicates['specialized_tool_projection_mirrors_removed'] += remove_specialized_tool_mirrors(data, audit)

    # ---------------------------------------------------------------- tool status vocabulary
    status_changes = collections.Counter()
    for t in data['tool_calls']:
        new = STATUS_MAP.get(t.get('status'))
        if new != t.get('status'):
            status_changes[f'{t.get("status")}->{new}'] += 1
            t['status'] = new
        if new == 'error' and not t.get('error_type'):
            t['error_type'] = 'tool_error'

    # ---------------------------------------------------------------- technologies (literal evidence)
    print('extracting literal technology evidence', flush=True)
    techrecords = collections.defaultdict(list)
    for m in data['messages']:
        techrecords[m['session_id']].append((m['content'], m['source_file']))
    for t in data['tool_calls']:
        techrecords[t['session_id']].append((t['arguments_redacted'], t['tool_call_id']))
    techdim = {}
    for s in data['sessions']:
        found = technology.extract(techrecords[s['session_id']])
        s['technologies'] = [x['name'] for x in found]
        for tech in found:
            techid = technology.technology_id(PLATFORM, tech['name'])
            techdim[techid] = {'technology_id': techid, 'name': tech['name'], 'technology_type': tech['technology_type']}
            data['session_technologies'].append({'session_id': s['session_id'], 'technology_id': techid, 'evidence': json.dumps(tech['evidence'], ensure_ascii=False)})
    data['technologies'] = list(techdim.values())

    # ---------------------------------------------------------------- projects (explicit identity only)
    projects, aliaskeys, pathremote = {}, set(), {}
    for tid, s in sessions.items():
        md = s['meta']
        git = md.get('git') if isinstance(md.get('git'), dict) else {}
        remote = md.get('git_origin_url') or git.get('repository_url')
        if remote and md.get('cwd'):
            remote = re.sub(r'\.git$', '', str(remote).rstrip('/'))
            remote = re.sub(r'^git@([^:]+):', r'https://\1/', remote)
            pathremote[standard_path(sanitize(md['cwd'])).rstrip('/').casefold()] = sanitize(remote)
    for s in data['sessions']:
        if not s['project_path']:
            continue
        path = s['project_path'].rstrip('/')
        canonical = path.casefold() if re.match(r'^[A-Za-z]:|^<HOME>', path) else path
        remote = pathremote.get(path.casefold())
        ri, tid, raw_cwd = session_env[s['session_id']]
        if not remote and ri is not None and roots[ri]['environment'] == 'wsl' and is_wsl_native(sanitize(raw_cwd)):
            canonical = f"wsl:{roots[ri]['wsl_distribution'] or 'unknown'}:{path}"
        pid = uid('project', 'git:' + remote if remote else canonical)
        if pid not in projects:
            projects[pid] = {'project_id': pid, 'platform': PLATFORM, 'canonical_name': s['project_name'], 'description': None,
                             'first_seen': s['started_at'], 'last_seen': s['ended_at']}
            if remote:
                data['project_aliases'].append({'project_id': pid, 'alias': remote, 'alias_type': 'git_remote',
                                                'evidence': 'explicit Git repository URL in session/state metadata', 'confidence': 0.98})
        else:
            projects[pid]['first_seen'] = min(projects[pid]['first_seen'], s['started_at'])
            projects[pid]['last_seen'] = max(projects[pid]['last_seen'], s['ended_at'])
        if (pid, s['project_path']) not in aliaskeys:
            aliaskeys.add((pid, s['project_path']))
            data['project_aliases'].append({'project_id': pid, 'alias': s['project_path'], 'alias_type': 'working_directory',
                                            'evidence': 'explicit cwd linked to Git remote' if remote else 'explicit session cwd; no Git identity available',
                                            'confidence': 0.98 if remote else 1.0})
    data['projects'] = list(projects.values())

    # Final redaction pass over metadata-derived tables (bulk text was sanitized when parsed).
    for table in ('sessions', 'projects', 'project_aliases', 'session_models', 'technologies', 'session_technologies', 'source_manifest'):
        for row in data[table]:
            for k, v in row.items():
                if isinstance(v, str):
                    row[k] = sanitize(v)
                elif isinstance(v, list):
                    row[k] = sanitize_object(v)

    # ---------------------------------------------------------------- provenance
    def root_label(ri):
        if ri is None:
            return None
        return sanitize(str(roots[ri]['path'])).replace('\\', '/')
    exported = {r[k] for t, k in (('sessions', 'session_id'), ('messages', 'message_id'), ('tool_calls', 'tool_call_id'),
                                    ('usage_events', 'usage_event_id')) for r in data[t]}
    audit = [a for a in audit if a['entity_id'] in exported]
    prov = []
    by_env = collections.defaultdict(collections.Counter)
    for a in audit:
        sid = a['session_id']
        sri, native_tid, _ = session_env.get(sid, (None, None, None))
        ri = a.get('root') if a.get('root') is not None else sri
        env = roots[ri]['environment'] if ri is not None else 'unknown'
        dist = roots[ri]['wsl_distribution'] if ri is not None else None
        nm = a.get('native_id') if a['entity_type'] != 'session' else None
        prov.append({'entity_type': a['entity_type'], 'entity_id': a['entity_id'], 'session_id': sid, 'platform': PLATFORM,
                     'environment': env, 'wsl_distribution': dist, 'source_root': root_label(ri), 'native_session_id': native_tid,
                     'native_message_id': None if nm in (None, 'None') or str(nm).startswith('line:') else nm,
                     'source_file': a.get('source_file')})
        by_env[a['entity_type']][env + (f':{dist}' if dist else '')] += 1

    # ---------------------------------------------------------------- export
    print('writing exports', flush=True)
    export(out_dir, data, schemas, spec, prov)
    with (out_dir / 'provenance.jsonl').open('w', encoding='utf-8') as f:
        for a in audit:
            a = dict(a)
            ri = a.pop('root', None)
            a['source_root'] = root_label(ri)
            f.write(json.dumps(sanitize_object(a), ensure_ascii=False) + '\n')
    with (out_dir / 'unplaced_records.jsonl').open('w', encoding='utf-8') as f:
        for row in unplaced:
            f.write(json.dumps(sanitize_object(row), ensure_ascii=False) + '\n')

    stamps = [m['timestamp'] for m in data['messages'] if m['timestamp']]
    month_counts = collections.Counter(t[:7] for t in stamps)
    last_month = min(window.end - dt.timedelta(microseconds=1), cfg.end_utc).astimezone(cfg.tz)
    elapsed = [f'{cfg.year}-{m:02d}' for m in range(1, (last_month.month if last_month.year == cfg.year else 12) + 1)]
    local_months = collections.Counter(time_value(t).astimezone(cfg.tz).strftime('%Y-%m') for t in stamps)
    sessions_by_env = collections.Counter(p['environment'] + (f":{p['wsl_distribution']}" if p['wsl_distribution'] else '')
                                          for p in prov if p['entity_type'] == 'session')
    human = [m for m in data['messages'] if m['role'] == 'user']
    report = {
        'platform': PLATFORM, 'parser_version': VERSION, 'generated_at': stamp(now.isoformat()),
        'execution_cutoff': stamp(cutoff.isoformat()), 'timezone': cfg.tz_name, 'year': cfg.year,
        'window': {'start_inclusive': stamp(window.start.isoformat()), 'end_exclusive': stamp(window.end.isoformat())},
        'zstd_backend': backend,
        'homes': [{'path': root_label(i), 'environment': r['environment'], 'wsl_distribution': r['wsl_distribution'], 'kind': r['kind']} for i, r in enumerate(roots)],
        'discovery_probes': [{**p, 'path': sanitize(p['path'])} for p in probes],
        'discovery_notes': [sanitize(n) for n in discovery_notes],
        'sqlite_schemas_inspected': dbsummaries,
        'files_discovered': len(manifest),
        'files_successfully_processed': sum(r['ingestion_status'] in ('processed', 'outside_period', 'read_via_sqlite') for r in manifest),
        'cache_files_reused': reused,
        'counts': {k: len(v) for k, v in data.items()},
        'human_prompts': len(human),
        'messages_by_role': dict(collections.Counter(m['role'] for m in data['messages'])),
        'sessions_by_attribution': dict(collections.Counter(a['attribution'] for a in audit if a['entity_type'] == 'session')),
        'sessions_by_environment': dict(sessions_by_env),
        'records_by_environment': {k: dict(v) for k, v in by_env.items()},
        'duplicates_and_filters': dict(duplicates),
        'duplicate_records_removed': sum(v for k, v in duplicates.items() if any(w in k for w in ('joined', 'removed', 'representations'))),
        'projection_additions': dict(projection_additions),
        'tool_status_normalization': dict(status_changes),
        'incomplete_sessions': sum(not s['history_complete'] for s in data['sessions']),
        'date_coverage': {'earliest_message': min(stamps) if stamps else None, 'latest_message': max(stamps) if stamps else None,
                          'messages_by_local_month': dict(sorted(local_months.items())),
                          'months_without_recovered_messages': [m for m in elapsed if not local_months[m]]},
        'missing_timestamp_rates': {t: sum(not r.get('timestamp') for r in data[t]) / max(len(data[t]), 1) for t in ('messages', 'tool_calls', 'usage_events')},
        'sessions_without_token_usage_rate': sum(s['input_tokens'] is None for s in data['sessions']) / max(len(data['sessions']), 1),
        'missing_token_field_rates': {f: sum(r.get(f) is None for r in data['usage_events']) / max(len(data['usage_events']), 1)
                                      for f in ('input_tokens', 'output_tokens', 'cached_input_tokens', 'cache_write_tokens')},
        'classification': {'status': 'unlabeled', 'sessions_total': len(data['sessions']), 'human_messages_total': len(human),
                           'note': 'semantic fields are NULL until the shared labeling toolkit (pipeline/labels) fills them'},
        'parsing_errors': parse_errors,
        'excluded_session_count': len(excluded),
        'unplaced_records': len(unplaced),
        'limitations': [
            'history_complete=1 means a structurally recovered rollout without known gaps, not proof that all server-side history survived.',
            'Token counters: cumulative totals differenced; cached input is a subset of input; reasoning output is a subset of output; no cost or missing-token estimates.',
            'Session spans and the activity proxy are clipped to the reporting window; original session start kept in provenance.jsonl.',
            'active_minutes_estimated sums event gaps capped at 300 s: an activity proxy, not human working time.',
            'Tool message_id is NULL: function calls are not explicitly linked to a visible assistant message.',
            'Project identity: explicit Git remote, else the working directory; renames are not merged.',
            'SQLite main/WAL files are not an atomic snapshot; live history can change during collection.',
            'Pattern-based secret redaction is best-effort; outputs are private local data.',
            'A month without recovered messages is not proof of no usage.',
            'VS Code-family agent-host catalogs are only counted, not parsed.',
        ],
    }
    dump(out_dir / 'ingestion_report.json', report)
    import validate
    result = validate.run(out_dir)
    report['validation'] = {'passed': result['passed'], 'errors': result['errors']}
    dump(out_dir / 'ingestion_report.json', report)
    cleanup()
    print(json.dumps({'counts': report['counts'], 'human_prompts': len(human), 'incomplete_sessions': report['incomplete_sessions'],
                      'sessions_by_environment': report['sessions_by_environment'], 'errors': len(parse_errors),
                      'validation_passed': result['passed'], 'output': sanitize(str(out_dir))}, ensure_ascii=True, indent=1))
    return 0 if result['passed'] else 1


def export(out_dir, data, schemas, spec, prov):
    arrays = {c for d in spec['tables'].values() for c in d.get('array_columns', [])}
    for name in ('schema.sql', 'schema.json', 'taxonomy.json'):
        shutil.copyfile(SPEC / name, out_dir / name)
    tmp = out_dir / 'history.build.sqlite'
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    conn.executescript((SPEC / 'schema.sql').read_text(encoding='utf-8'))
    for table, cols in schemas.items():
        rows = []
        for row in data[table]:
            clean = {c: row.get(c) for c in cols}
            for c, v in clean.items():
                if isinstance(v, (list, dict)) or (c in arrays and isinstance(v, (list, tuple))):
                    clean[c] = json.dumps(v, ensure_ascii=False)
            rows.append(clean)
        write_csv(out_dir / (table + '.csv'), cols, rows)
        if rows:
            conn.executemany(f'INSERT INTO {table} ({",".join(cols)}) VALUES ({",".join("?" for _ in cols)})', [[r[c] for c in cols] for r in rows])
    conn.execute(f'CREATE TABLE record_provenance ({",".join(PROV_COLS)}, PRIMARY KEY (entity_type, entity_id))')
    conn.executemany(f'INSERT INTO record_provenance VALUES ({",".join("?" * len(PROV_COLS))})', [[p[c] for c in PROV_COLS] for p in prov])
    conn.commit()
    conn.close()
    tmp.replace(out_dir / 'history.sqlite')
    write_csv(out_dir / 'record_provenance.csv', PROV_COLS, prov)


def write_csv(path, cols, rows):
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


if __name__ == '__main__':
    raise SystemExit(main())
