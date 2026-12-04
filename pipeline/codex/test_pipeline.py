"""Unit tests for the Codex collector (no real history needed).

    python -I -m unittest discover -s pipeline/codex -p "test_*.py"
    python -I pipeline/codex/test_pipeline.py
"""
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

from build import is_wsl_native, remove_specialized_tool_mirrors, standard_path  # noqa: E402
from discover import root_of  # noqa: E402
from parse import Window, human_text, parse_rollout, stamp, uid, usage_delta  # noqa: E402
from privacy import leak_hits, sanitize  # noqa: E402
import technology  # noqa: E402


def write_rollout(d, rows, tail=''):
    p = pathlib.Path(d) / 'rollout-test.jsonl'
    p.write_text('\n'.join(json.dumps(r) for r in rows) + tail, encoding='utf-8')
    return p


class IngestionTests(unittest.TestCase):
    def test_timestamps_to_utc(self):
        self.assertEqual(stamp('2026-07-01T12:00:00+02:00'), '2026-07-01T10:00:00Z')
        self.assertEqual(stamp(1767225600000), '2026-01-01T00:00:00Z')
        self.assertEqual(stamp(1767225600), '2026-01-01T00:00:00Z')
        self.assertIsNone(stamp('bad date'))
        self.assertIsNone(stamp('2026-07-01T12:00:00'))  # naive timestamps are not guessed

    def test_window_respects_local_year_boundary(self):
        tz = dt.timezone(dt.timedelta(hours=5))  # any non-UTC zone
        start = dt.datetime(2026, 1, 1, tzinfo=tz).astimezone(dt.timezone.utc)
        end = dt.datetime(2027, 1, 1, tzinfo=tz).astimezone(dt.timezone.utc)
        w = Window(start, end, '2026-06-01T00:00:00Z')
        self.assertIn('2025-12-31T19:00:00Z', w)        # local midnight Jan 1
        self.assertNotIn('2025-12-31T18:59:59Z', w)
        self.assertNotIn('2026-06-01T00:00:00Z', w)      # cutoff is exclusive
        self.assertNotIn(None, w)

    def test_redact_secrets_and_paths(self):
        s = sanitize('Authorization: Bearer abcDEF123456789\n{"api_key":"secret-value"} C:\\Users\\Alice\\work\\project '
                     '/home/bob/src/app /Users/carol/x \\\\wsl.localhost\\SomeDistro\\home\\dave\\.codex mail me: someone@example.org '
                     'git@github.com:org/repo.git')
        for leaked in ('secret-value', 'abcDEF123456789', 'Alice', 'bob', 'carol', 'dave', 'someone@example.org'):
            self.assertNotIn(leaked, s)
        self.assertIn('<HOME>\\work\\project', s)
        self.assertIn('<WSL_HOME>', s)
        self.assertIn('git@github.com:org/repo.git', s)
        self.assertNotIn('sb_publishable_abcdefghijklmnop', sanitize('key sb_publishable_abcdefghijklmnop'))

    def test_local_identity_redacted(self):
        me = pathlib.Path.home().name
        if len(me) >= 3 and me.lower() not in ('root', 'user', 'admin'):
            self.assertNotIn(me.lower(), sanitize(f'hello {me} there').lower())
            self.assertIn('local_identity', leak_hits(f'hello {me}'))
        self.assertEqual(leak_hits('<HOME>/project'), [])

    def test_injected_context_not_human(self):
        self.assertEqual(human_text('<environment_context>abc</environment_context>\nfix bug'), 'fix bug')
        self.assertEqual(human_text('# AGENTS.md instructions for x\n<INSTRUCTIONS>ignore</INSTRUCTIONS>'), '')
        self.assertEqual(human_text('<realtime_delegation><input>brainstorm storage</input><transcript_delta>x</transcript_delta></realtime_delegation>'),
                         'brainstorm storage')

    def test_cumulative_usage_delta(self):
        self.assertEqual(usage_delta({'input_tokens': 100, 'output_tokens': 10}, {'input_tokens': 80, 'output_tokens': 4}),
                         {'input_tokens': 20, 'output_tokens': 6})
        self.assertIsNone(usage_delta({'input_tokens': 5}, {'input_tokens': 80}))

    def test_cumulative_counters_in_rollout(self):
        t = '2026-07-01T10:00:0{}Z'
        rows = [{'timestamp': t.format(0), 'type': 'session_meta', 'payload': {'id': 'x'}}]
        for i, total in enumerate((100, 100, 150, 30)):
            rows.append({'timestamp': t.format(i + 1), 'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
                'total_token_usage': {'input_tokens': total, 'output_tokens': 1 + i}, 'last_token_usage': {'input_tokens': 30, 'output_tokens': 4}}}})
        with tempfile.TemporaryDirectory() as d:
            out = parse_rollout(write_rollout(d, rows), set())
        kinds = [u['measurement_type'] for u in out['usage']]
        self.assertEqual(kinds, ['cumulative_initial', 'cumulative_delta', 'cumulative_delta', 'incremental_after_counter_reset'])
        self.assertEqual([u['values']['input_tokens'] for u in out['usage']], [100, 0, 50, 30])

    def test_deterministic_namespaced_ids(self):
        self.assertEqual(uid('message', 'a'), uid('message', 'a'))
        self.assertNotEqual(uid('message', 'a'), uid('session', 'a'))
        self.assertTrue(uid('message', 'a').startswith('codex:message:'))

    def test_modern_usage_mirror_and_malformed_line(self):
        t = '2026-07-01T10:00:00Z'
        rows = [{'timestamp': t, 'type': 'session_meta', 'payload': {'id': 'test'}},
                {'timestamp': t, 'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'fix this bug'}]}},
                {'timestamp': t, 'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'fix this bug'}},
                {'timestamp': t, 'type': 'token_usage_record', 'payload': {'response_id': 'r1', 'usage': {'input_tokens': 100, 'output_tokens': 5, 'cached_input_tokens': 80, 'cache_write_input_tokens': 0}}},
                {'timestamp': t, 'type': 'token_usage_record', 'payload': {'response_id': 'r1', 'usage': {'input_tokens': 100, 'output_tokens': 5}}},
                {'timestamp': t, 'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'total_token_usage': {'input_tokens': 100, 'output_tokens': 5}}}}]
        with tempfile.TemporaryDirectory() as d:
            out = parse_rollout(write_rollout(d, rows, '\n{bad'), set())
        self.assertEqual(len(out['messages']), 1)
        self.assertEqual(len(out['usage']), 1)
        self.assertEqual(out['usage'][0]['measurement_type'], 'incremental_response')
        self.assertEqual(out['usage'][0]['values']['cache_write_tokens'], 0)
        self.assertEqual(len(out['errors']), 1)

    def test_fork_keeps_first_session_meta(self):
        rows = [{'timestamp': '2026-07-01T10:00:00Z', 'type': 'session_meta', 'payload': {'id': 'child', 'forked_from_id': 'parent'}},
                {'timestamp': '2026-07-01T10:00:00Z', 'type': 'session_meta', 'payload': {'id': 'parent'}}]
        with tempfile.TemporaryDirectory() as d:
            out = parse_rollout(write_rollout(d, rows), set())
        self.assertEqual(out['meta']['id'], 'child')
        self.assertEqual(out['counters']['inherited_session_metadata_ignored'], 1)

    def test_excluded_session_stops_parsing(self):
        rows = [{'timestamp': '2026-07-01T10:00:00Z', 'type': 'session_meta', 'payload': {'id': 'skip-me'}},
                {'timestamp': '2026-07-01T10:00:01Z', 'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': 'hi'}}]
        with tempfile.TemporaryDirectory() as d:
            out = parse_rollout(write_rollout(d, rows), {'skip-me'})
        self.assertTrue(out.get('excluded'))
        self.assertEqual(out['messages'], [])

    def test_builtin_tool_projection_mirror_removed_but_distinct_query_kept(self):
        data = {'sessions': [{'session_id': 's'}], 'tool_calls': [
            {'tool_call_id': 'codex:tool:a', 'session_id': 's', 'timestamp': '2026-07-01T10:00:00.415Z', 'tool_name': 'web_search_call', 'arguments_redacted': '{"query":"one"}'},
            {'tool_call_id': 'codex:tool:b', 'session_id': 's', 'timestamp': '2026-07-01T10:00:00.416Z', 'tool_name': 'web_search', 'arguments_redacted': '{"query":"one"}'},
            {'tool_call_id': 'codex:tool:c', 'session_id': 's', 'timestamp': '2026-07-01T10:00:00.416Z', 'tool_name': 'web_search', 'arguments_redacted': '{"query":"two"}'}]}
        audit = [{'entity_id': 'codex:tool:' + x, 'source_file': ('db#thread_items/' + x) if x in 'bc' else 'file#L1'} for x in 'abc']
        self.assertEqual(remove_specialized_tool_mirrors(data, audit), 1)
        self.assertEqual(len(data['tool_calls']), 2)
        self.assertEqual(data['sessions'][0]['tool_call_count'], 2)

    def test_completed_item_identity_and_internal_context(self):
        t = '2026-07-01T10:00:00Z'
        rows = [{'timestamp': t, 'ordinal': 0, 'type': 'session_meta', 'payload': {'id': 'test'}},
                {'timestamp': t, 'ordinal': 1, 'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'type': 'WebSearch', 'id': 'ws-real', 'query': 'q'}}},
                {'timestamp': t, 'ordinal': 2, 'type': 'response_item', 'payload': {'type': 'web_search_call', 'status': 'completed', 'action': {'type': 'search', 'query': 'q'}}},
                {'timestamp': t, 'ordinal': 3, 'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Internal plugin recommendations'}],
                                                                                   'internal_chat_message_metadata_passthrough': {'content_item_kinds': ['plugins.recommendations']}}},
                {'timestamp': t, 'ordinal': 4, 'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'channel': 'analysis', 'content': [{'type': 'output_text', 'text': 'Hidden'}]}}]
        with tempfile.TemporaryDirectory() as d:
            out = parse_rollout(write_rollout(d, rows), set())
        self.assertEqual(out['tools'][0]['native_id'], 'ws-real')
        self.assertEqual(out['tools'][0]['tool_category'], 'web_access')
        self.assertEqual(out['messages'], [])
        self.assertEqual(len(out['excluded_user_fingerprints']), 1)

    def test_tool_output_status(self):
        rows = [{'timestamp': '2026-07-01T10:00:00Z', 'type': 'session_meta', 'payload': {'id': 't'}},
                {'timestamp': '2026-07-01T10:00:01Z', 'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'shell', 'call_id': 'c1', 'arguments': '{"command":["bash","-lc","git status"]}'}},
                {'timestamp': '2026-07-01T10:00:02Z', 'type': 'response_item', 'payload': {'type': 'function_call_output', 'call_id': 'c1', 'output': 'Process exited with code 1\nWall time: 0.5 seconds'}}]
        with tempfile.TemporaryDirectory() as d:
            out = parse_rollout(write_rollout(d, rows), set())
        t = out['tools'][0]
        self.assertEqual((t['status'], t['error_type'], t['duration_ms'], t['tool_category']), ('error', 'tool_error', 500, 'git'))

    def test_paths_and_wsl(self):
        self.assertEqual(standard_path('/mnt/c<HOME>/proj'), '<HOME>/proj')
        self.assertEqual(standard_path('/mnt/d/work/x/'), 'D:/work/x')
        self.assertEqual(standard_path('\\\\?\\<HOME>\\proj'), '<HOME>/proj')
        self.assertTrue(is_wsl_native('<HOME>/proj'))
        self.assertTrue(is_wsl_native('/opt/proj'))
        self.assertFalse(is_wsl_native('/mnt/c<HOME>/proj'))
        self.assertFalse(is_wsl_native('C:/proj'))

    def test_root_of_picks_deepest_root(self):
        roots = [{'path': pathlib.Path('/a')}, {'path': pathlib.Path('/a/b')}]
        self.assertEqual(root_of(pathlib.Path('/a/b/c.jsonl'), roots), 1)
        self.assertEqual(root_of(pathlib.Path('/a/x.jsonl'), roots), 0)
        self.assertIsNone(root_of(pathlib.Path('/z'), roots))

    def test_technology_needs_literal_evidence(self):
        found = {t['name']: t for t in technology.extract([('we use go to the store', 's1'), ('run pytest -q now', 's2')])}
        self.assertNotIn('Go', found)
        self.assertEqual(found['pytest']['evidence']['source'], 's2')
        self.assertTrue(technology.technology_id('codex', 'pytest').startswith('codex:technology:'))


if __name__ == '__main__':
    unittest.main()
