"""Structural validation of the Codex contract dataset (run automatically at the end of build.py).

    python -I pipeline/codex/validate.py

Checks: SQLite integrity and foreign keys, CSV == SQLite row for row, headers == spec, unique keys,
'codex:' id prefixes, JSON arrays, 0/1 booleans, ISO-8601 'Z' timestamps, session spans and counts,
events inside session spans, token values, tool vocabulary, provenance completeness, semantic fields
still NULL (unlabeled contract form), and privacy leaks (generic patterns + this machine's identity).
Writes validation_report.json (with per-table content fingerprints, useful for idempotence checks:
two runs with the same --cutoff must give identical fingerprints).
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))

SEMANTIC = {'sessions': ['summary', 'primary_category', 'secondary_categories', 'topics', 'outcome', 'outcome_evidence', 'complexity',
                         'classification_confidence'],
            'messages': ['language', 'intent', 'topics', 'is_followup', 'is_correction', 'is_rejected_output', 'is_positive_feedback',
                         'is_new_idea', 'is_error_report', 'is_scope_change']}
TS_COLS = ('timestamp', 'started_at', 'ended_at', 'first_seen', 'last_seen')


def run(out_dir: Path) -> dict:
    from parse import time_value
    from privacy import leak_hits
    spec = json.loads((HERE.parents[1] / 'spec' / 'schema.json').read_text(encoding='utf-8'))
    taxonomy = json.loads((HERE.parents[1] / 'spec' / 'taxonomy.json').read_text(encoding='utf-8'))
    c = sqlite3.connect(out_dir / 'history.sqlite')
    c.row_factory = sqlite3.Row
    errors, checks, counts, fingerprints = [], {}, {}, {}
    checks['sqlite_integrity'] = c.execute('pragma integrity_check').fetchone()[0]
    if checks['sqlite_integrity'] != 'ok':
        errors.append('sqlite_integrity')
    fk = [tuple(r) for r in c.execute('pragma foreign_key_check')]
    checks['foreign_key_violations'] = len(fk)
    if fk:
        errors.append('foreign_keys')
    for table, d in spec['tables'].items():
        cols, pk, arrays = d['columns'], d['primary_key'], set(d.get('array_columns', []))
        with (out_dir / (table + '.csv')).open(encoding='utf-8', newline='') as f:
            rd = csv.DictReader(f)
            header, csvrows = rd.fieldnames, list(rd)
        sqlrows = [{k: '' if row[k] is None else str(row[k]) for k in cols} for row in c.execute('select * from ' + table)]
        if header != cols:
            errors.append(table + ':header')
        a = collections.Counter(tuple(r[k] for k in cols) for r in csvrows)
        b = collections.Counter(tuple(r[k] for k in cols) for r in sqlrows)
        if a != b:
            errors.append(table + ':csv_sqlite_mismatch')
        ids = [tuple(r[k] for k in pk) for r in csvrows]
        if len(ids) != len(set(ids)):
            errors.append(table + ':duplicate_pk')
        for row in csvrows:
            for col in cols:
                v = row[col]
                if col in ('session_id', 'message_id', 'tool_call_id', 'project_id', 'technology_id', 'usage_event_id') and v and not v.startswith('codex:'):
                    errors.append(table + ':id_prefix')
                if col in arrays and v:
                    try:
                        if not isinstance(json.loads(v), list):
                            errors.append(table + ':array')
                    except ValueError:
                        errors.append(table + ':array_json')
                if (col.startswith('is_') or col == 'history_complete') and v not in ('', '0', '1'):
                    errors.append(table + ':boolean')
                if col in TS_COLS and v:
                    try:
                        if not v.endswith('Z'):
                            errors.append(table + ':non_utc')
                        time_value(v)
                    except ValueError:
                        errors.append(table + ':timestamp')
        counts[table] = len(csvrows)
        fingerprints[table] = hashlib.sha256(json.dumps(sorted(a.items()), ensure_ascii=False).encode()).hexdigest()
    bad = c.execute('select count(*) from sessions where started_at>ended_at or duration_minutes<0 or active_minutes_estimated<0 '
                    'or active_minutes_estimated>duration_minutes+0.00001').fetchone()[0]
    checks['bad_session_spans'] = bad
    if bad:
        errors.append('session_spans')
    badcounts = 0
    for s in c.execute('select * from sessions'):
        mc = dict(c.execute('select role,count(*) from messages where session_id=? group by role', (s['session_id'],)).fetchall())
        tc = c.execute('select count(*) from tool_calls where session_id=?', (s['session_id'],)).fetchone()[0]
        if s['user_message_count'] != mc.get('user', 0) or s['assistant_message_count'] != mc.get('assistant', 0) or s['tool_call_count'] != tc:
            badcounts += 1
    checks['bad_session_counts'] = badcounts
    if badcounts:
        errors.append('session_counts')
    spans = {r['session_id']: (time_value(r['started_at']), time_value(r['ended_at'])) for r in c.execute('select session_id,started_at,ended_at from sessions')}
    outside = 0
    for table in ('messages', 'tool_calls', 'usage_events'):
        for row in c.execute('select session_id,timestamp from ' + table + ' where timestamp is not null'):
            t = time_value(row['timestamp'])
            start, end = spans[row['session_id']]
            outside += not (start <= t <= end)
    checks['events_outside_session_span'] = outside
    if outside:
        errors.append('events_outside_session_span')
    tok = c.execute('select count(*) from usage_events where input_tokens<0 or output_tokens<0 or cached_input_tokens<0 '
                    'or cache_write_tokens<0 or cached_input_tokens>input_tokens').fetchone()[0]
    checks['invalid_token_values'] = tok
    if tok:
        errors.append('invalid_token_values')
    vocab = {('messages', 'role'): set(taxonomy['message_roles']), ('tool_calls', 'status'): {None, 'success', 'error', 'returned'},
             ('tool_calls', 'tool_category'): set(taxonomy['tool_categories']),
             ('usage_events', 'measurement_type'): {'incremental_response', 'cumulative_delta', 'cumulative_initial', 'incremental_after_counter_reset'},
             ('project_aliases', 'alias_type'): {'git_remote', 'working_directory'}}
    for (t, col), allowed in vocab.items():
        extra = {r[0] for r in c.execute(f'select distinct {col} from {t}')} - allowed
        if extra:
            errors.append(f'{t}.{col}:vocabulary')
            checks[f'{t}.{col}_unexpected'] = sorted(map(str, extra))
    for t, cols in SEMANTIC.items():
        filled = sum(c.execute(f'select count(*) from {t} where "{col}" is not null').fetchone()[0] for col in cols)
        checks[f'{t}_semantic_fields_filled'] = filled
    prov = {(r[0], r[1]) for r in c.execute('select entity_type, entity_id from record_provenance')}
    missing = sum(('session', r[0]) not in prov for r in c.execute('select session_id from sessions')) + \
        sum(('message', r[0]) not in prov for r in c.execute('select message_id from messages'))
    checks['entities_without_provenance'] = missing
    if missing:
        errors.append('provenance_missing')
    leaks = collections.Counter()
    for t in spec['tables']:
        for col in spec['tables'][t]['columns']:
            for (v,) in c.execute(f'select "{col}" from {t} where typeof("{col}")=\'text\''):
                for h in leak_hits(v):
                    leaks[h] += 1
    for (v,) in c.execute('select source_root from record_provenance where source_root is not null'):
        for h in leak_hits(v):
            leaks[h] += 1
    checks['privacy_pattern_hits'] = dict(leaks)
    if leaks:
        errors.append('privacy_patterns')
    c.close()
    result = {'passed': not errors, 'errors': sorted(set(errors)), 'checks': checks, 'counts': counts,
              'table_content_fingerprints': fingerprints}
    (out_dir / 'validation_report.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


def main():
    from kitlib.config import load_config
    out_dir = Path(load_config().dirs['codex'])
    result = run(out_dir)
    print(json.dumps({k: result[k] for k in ('passed', 'errors', 'counts')}, indent=1))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
