"""Parsing of Codex rollout JSONL (one file per thread) into sanitized records.

Rollout record types used: session_meta, turn_context, response_item (message, function_call,
custom_tool_call, web_search_call, local_shell_call and their *_output), event_msg (user_message,
agent_message, token_count, item_completed, thread_settings_applied) and token_usage_record.
Format gotchas handled here:
  * forks start with their own session_meta, then replay the parent's header and history: the FIRST
    session_meta is the identity;
  * event_msg user/agent messages mirror response_item messages: kept only when no response_item matches;
  * injected context (AGENTS.md, <environment_context>, permissions, plugin recommendations, recovery
    notes, subagent notifications) is not a human prompt;
  * event_msg token_count carries CUMULATIVE totals: differenced in source order; the first observed
    total is `cumulative_initial`; a decrease is a reset (explicit last usage used, else nothing);
  * modern token_usage_record.usage is incremental per response, deduplicated by response_id and
    preferred over the cumulative mirror from its first occurrence on;
  * built-in web_search_call / local_shell_call records can lack a call id: the id of an adjacent
    item_completed record is used so SQLite projections of the same call deduplicate.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import re

from privacy import sanitize
from sources import lines

VERSION = '2.0.0'
UTC = dt.timezone.utc


def uid(kind, *parts):
    return 'codex:' + kind + ':' + hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:32]


def stamp(value):
    """Any Codex timestamp (ISO with offset, epoch s or ms) -> ISO-8601 UTC 'Z', or None."""
    if value is None or value == '':
        return None
    try:
        if isinstance(value, (int, float)):
            if abs(value) > 1e11:
                value /= 1000
            t = dt.datetime.fromtimestamp(value, UTC)
        else:
            t = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            if t.tzinfo is None:
                return None
        return t.astimezone(UTC).isoformat(timespec='microseconds').replace('+00:00', 'Z').replace('.000000Z', 'Z')
    except (ValueError, OverflowError, OSError, TypeError):
        return None


def time_value(value):
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00')) if value else None


class Window:
    """[start, min(end, cutoff)) in UTC."""

    def __init__(self, start, end, cutoff=None):
        self.start = start if isinstance(start, dt.datetime) else time_value(start)
        end = end if isinstance(end, dt.datetime) else time_value(end)
        cut = cutoff if isinstance(cutoff, dt.datetime) or cutoff is None else time_value(cutoff)
        self.end = min(end, cut) if cut else end

    def __contains__(self, value):
        return bool(value) and self.start <= time_value(value) < self.end


_INJECTED_PREFIXES = ('# AGENTS.md instructions', '<turn_aborted>', '<subagent_notification', '<collaboration',
                      'You are a subagent', '[Automated', '<system_reminder>', '<skills_instructions>',
                      '<permissions instructions>', '<codex_internal_context', '<external_codex_apps_open_page>',
                      '<plugin_recommendations>')


def human_text(text):
    """Visible human prompt text, or '' for injected context."""
    text = text or ''
    if text.lstrip().startswith('<realtime_delegation>'):
        request = re.search(r'<input>(.*?)</input>', text, flags=re.S)
        return request.group(1).strip() if request else ''
    if text.startswith(_INJECTED_PREFIXES):
        return ''
    for tag in ('environment_context', 'permissions', 'permissions_instructions', 'developer_instructions',
                'system_reminder', 'INSTRUCTIONS'):
        text = re.sub(r'<' + tag + r'\b[^>]*>.*?</' + tag + '>', '', text, flags=re.S | re.I)
    return text.strip()


def usage_delta(current, previous):
    if any(current[k] < previous.get(k, 0) for k in current if isinstance(current[k], (int, float))):
        return None
    return {k: v - previous.get(k, 0) for k, v in current.items() if isinstance(v, (int, float))}


def text_content(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ''
    return '\n'.join(c.get('text', '') for c in content if isinstance(c, dict) and c.get('type') in ('text', 'input_text', 'output_text'))


def norm_text(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def prompt_match_key(s):
    # Rich-text composer histories escape a URL colon in their markdown serialization.
    return norm_text(re.sub(r'(https?)\\+:', r'\1:', s or '', flags=re.I))


def tool_category(name, args):
    """Mechanical tool-activity normalization from the tool name and explicit shell syntax."""
    n = name.lower()
    a = str(args).lower()
    if any(s in n for s in ('spawn_agent', 'send_message', 'wait_agent', 'collab', 'subagent', 'followup_task')):
        return 'subagent'
    if any(s in n for s in ('apply_patch', 'edit_file', 'replace')):
        return 'file_edit'
    if any(s in n for s in ('write_file', 'create_file')):
        return 'file_write'
    if any(s in n for s in ('read_file', 'get_content', 'view_image')):
        return 'file_read'
    if any(s in n for s in ('web', 'browser', 'cua', 'fetch', 'image_query')):
        return 'web_access'
    if 'search' in n or n in ('rg', 'grep', 'glob'):
        return 'search'
    if any(s in n for s in ('supabase', 'sql', 'database')):
        return 'database'
    if 'deploy' in n:
        return 'deployment'
    if any(s in n for s in ('exec', 'shell', 'terminal', 'command', 'stdin')):
        if re.search(r'\bgit\s+(status|diff|log|show|add|commit|merge|push|fetch|branch|switch|worktree|rev-parse|pull)', a):
            return 'git'
        if re.search(r'\b(pytest|unittest|npm (?:run )?test|cargo test|go test|jest|vitest)\b', a):
            return 'testing'
        if re.search(r'\b(gcloud run deploy|terraform apply|eas build|vercel deploy|fly deploy|kubectl apply)\b', a):
            return 'deployment'
        if re.search(r'\b(rg|grep|findstr)\b', a):
            return 'search'
        if re.search(r'\b(get-content|cat|head|sed -n)\b', a):
            return 'file_read'
        return 'shell_execution'
    if n.startswith(('mcp', 'functions.mcp')):
        return 'external_api'
    return 'other'


META_KEYS = ('id', 'session_id', 'timestamp', 'cwd', 'source', 'forked_from_id', 'parent_thread_id', 'thread_source', 'git')


def parse_rollout(p, excluded):
    """Parse one rollout file. Strings are sanitized; returns a JSON-serializable dict."""
    out = {'meta': {}, 'messages': [], 'tools': [], 'usage': [], 'events': [], 'errors': [], 'records': 0,
           'models': [], 'counters': collections.Counter(), 'excluded_user_fingerprints': []}
    completed_item = None
    responses, mirrors, callmap, structured, tokenrows = [], [], {}, [], []
    model = None
    src = sanitize(str(p))
    with lines(p) as f:
        for no, line in enumerate(f, 1):
            try:
                r = json.loads(line)
            except (json.JSONDecodeError, UnicodeError) as e:
                out['errors'].append({'line': no, 'error': type(e).__name__})
                continue
            out['records'] += 1
            if not isinstance(r, dict):
                continue
            q = r.get('payload', {})
            typ = r.get('type')
            ts = stamp(r.get('timestamp'))
            if not isinstance(q, dict):
                q = {}
            if typ == 'session_meta':
                if out['meta']:
                    out['counters']['inherited_session_metadata_ignored'] += 1
                    continue
                out['meta'] = {k: q.get(k) for k in META_KEYS if k in q}
                if (q.get('id') or q.get('session_id')) in excluded:
                    out['excluded'] = True
                    return _finish(out)
            if ts:
                out['events'].append(ts)
            st = q.get('type')
            loc = f'{src}#L{no}'
            if typ == 'event_msg' and st == 'item_completed' and isinstance(q.get('item'), dict):
                completed_item = (no, r.get('ordinal'), q['item'])
            if typ == 'turn_context':
                model = q.get('model', model)
                if model:
                    out['models'].append([model, ts])
            if typ == 'event_msg' and st == 'thread_settings_applied':
                model = (q.get('thread_settings') or {}).get('model', model)
                if model:
                    out['models'].append([model, ts])
            if typ == 'response_item' and st == 'message':
                role = q.get('role')
                text = text_content(q.get('content'))
                if role not in ('user', 'assistant'):
                    continue
                if role == 'assistant' and q.get('channel', q.get('phase')) in ('analysis', 'reasoning'):
                    continue
                if role == 'user':
                    clean = human_text(text)
                    kinds = (q.get('internal_chat_message_metadata_passthrough') or {}).get('content_item_kinds', [])
                    if kinds and all(not str(x).startswith('user.') for x in kinds):
                        clean = ''
                    if not clean:
                        out['excluded_user_fingerprints'].append(uid('injected', norm_text(sanitize(text))))
                        out['counters']['injected_user_records_excluded'] += 1
                        continue
                    text = clean
                if text.strip():
                    responses.append({'timestamp': ts, 'role': role, 'content': sanitize(text), 'model': model, 'source': loc,
                                      'native_id': q.get('id'), 'raw_timestamp': r.get('timestamp'), 'line': no})
            elif typ == 'event_msg' and st in ('user_message', 'agent_message'):
                text = q.get('message', '')
                role = 'user' if st == 'user_message' else 'assistant'
                if role == 'user':
                    text = human_text(text)
                if text:
                    mirrors.append({'timestamp': ts, 'role': role, 'content': sanitize(text), 'model': model, 'source': loc,
                                    'native_id': None, 'raw_timestamp': r.get('timestamp'), 'line': no})
            elif typ == 'response_item' and st in ('function_call', 'custom_tool_call', 'web_search_call', 'local_shell_call'):
                name = q.get('name') or st
                args = q.get('arguments', q.get('input', q.get('action', {})))
                cid = q.get('call_id') or q.get('id')
                if not cid and completed_item:
                    cn, co, item = completed_item
                    family = re.sub(r'[_-]', '', str(item.get('type', ''))).lower()
                    if (cn == no - 1 or isinstance(co, int) and r.get('ordinal') == co + 1) and \
                            ((st == 'web_search_call' and family == 'websearch') or (st == 'local_shell_call' and family == 'commandexecution')):
                        cid = item.get('id')
                cid = cid or f'line:{no}'
                t = {'native_id': cid, 'timestamp': ts, 'tool_name': name,
                     'arguments_redacted': sanitize(args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)),
                     'status': q.get('status'), 'duration_ms': None, 'file_paths': [], 'error_type': None, 'source': loc,
                     'line': no, 'raw_timestamp': r.get('timestamp'), 'tool_category': tool_category(name, args)}
                try:  # only explicit argument paths
                    obj = json.loads(args) if isinstance(args, str) else args
                    if isinstance(obj, dict):
                        t['file_paths'] = [sanitize(v) for k, v in obj.items() if k in ('path', 'file_path', 'workdir', 'cwd') and isinstance(v, str)]
                except (ValueError, TypeError):
                    pass
                callmap[cid] = t
                out['tools'].append(t)
            elif typ == 'response_item' and st in ('function_call_output', 'custom_tool_call_output'):
                t = callmap.get(q.get('call_id'))
                if t:
                    output = q.get('output', '')
                    s = output if isinstance(output, str) else json.dumps(output)
                    match = re.search(r'(?:Process exited with code|exit_code["\']?\s*[:=])\s*(-?\d+)', s)
                    if match:
                        t['status'] = 'success' if int(match[1]) == 0 else 'error'
                    elif re.search(r'(?i)\b(isError["\']?\s*:\s*true|Traceback \(most recent call last\)|Error executing tool)', s):
                        t['status'] = 'error'
                    else:
                        t['status'] = 'returned'
                    if t['status'] == 'error':
                        t['error_type'] = 'tool_error'
                    duration = re.search(r'Wall time:\s*([\d.]+)\s*seconds', s)
                    if duration:
                        t['duration_ms'] = round(float(duration[1]) * 1000)
            if typ == 'event_msg' and st == 'token_count' and q.get('info'):
                tokenrows.append((ts, q['info'], model, loc, no, r.get('timestamp')))
            if typ == 'token_usage_record':
                structured.append((ts, q, model, loc, no, r.get('timestamp')))
    # event_msg mirrors are alternatives, never additional streamed fragments.
    out['messages'] = responses[:]
    for m in mirrors:
        if uid('injected', norm_text(m['content'])) in out['excluded_user_fingerprints']:
            out['counters']['injected_user_records_excluded'] += 1
            continue
        matches = [x for x in responses if x['role'] == m['role'] and norm_text(x['content']) == norm_text(m['content']) and
                   (not x['timestamp'] or not m['timestamp'] or abs((time_value(x['timestamp']) - time_value(m['timestamp'])).total_seconds()) < 30)]
        if matches:
            out['counters']['message_mirrors_removed'] += 1
        else:
            out['messages'].append(m)
    # Cumulative counters -> deltas; repeated totals are not usage.
    lasttotal = None
    for ts, info, mod, loc, no, rawts in tokenrows:
        total = info.get('total_token_usage')
        last = info.get('last_token_usage')
        if isinstance(total, dict):
            delta = usage_delta(total, lasttotal or {})
            measurement = 'cumulative_delta' if lasttotal is not None else 'cumulative_initial'
            if delta is None:
                delta = last if isinstance(last, dict) else None
                measurement = 'incremental_after_counter_reset'
                out['counters']['usage_counter_resets'] += 1
            lasttotal = total
        else:
            delta = None  # last-only records can repeat; do not assume independent requests
        if delta and any(delta.get(k, 0) for k in ('input_tokens', 'output_tokens')):
            out['usage'].append({'timestamp': ts, 'model': mod, 'values': delta, 'measurement_type': measurement,
                                 'source': loc, 'raw_timestamp': rawts, 'line': no})
        else:
            out['counters']['usage_empty_or_repeat'] += 1
    # Modern per-response records are incremental; prefer them over mirrored counters.
    if structured:
        earliest = min(x[4] for x in structured)
        out['usage'] = [u for u in out['usage'] if u['line'] < earliest]
        seen = set()
        for ts, q, mod, loc, no, rawts in structured:
            response = q.get('response_id')
            if response and response in seen:
                out['counters']['structured_usage_duplicates_removed'] += 1
                continue
            if response:
                seen.add(response)
            v = q.get('usage')
            if not isinstance(v, dict):
                continue
            v = dict(v)
            if 'cache_write_input_tokens' in v:
                v['cache_write_tokens'] = v.pop('cache_write_input_tokens')
            out['usage'].append({'timestamp': ts, 'model': mod, 'values': v, 'measurement_type': 'incremental_response',
                                 'source': loc, 'raw_timestamp': rawts, 'line': no, 'response_id': response})
    out['messages'].sort(key=lambda m: (m['timestamp'] or '', m['line']))
    return _finish(out)


def _finish(out):
    out['counters'] = dict(out['counters'])
    out['meta'] = {k: (sanitize(v) if isinstance(v, str) else v) for k, v in out['meta'].items()}
    if isinstance(out['meta'].get('git'), dict):
        out['meta']['git'] = {k: (sanitize(v) if isinstance(v, str) else v) for k, v in out['meta']['git'].items()}
    out['version'] = VERSION
    return out
