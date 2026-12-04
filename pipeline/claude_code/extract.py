"""Normalise the Claude Code history of ONE environment into an internal staging DB (no classification).

Read-only on every source. Usage (build.py calls it once per environment):
    python -I pipeline/claude_code/extract.py --environment windows --db <ws>/claude_code/internal/windows.sqlite
    python -I pipeline/claude_code/extract.py --environment wsl --wsl-distribution <distro> --claude-dir //wsl.localhost/<distro>/home/<user>/.claude --db ...

Sessions listed in wrapped.config.json "exclude_session_ids" (e.g. the session running the kit) and --exclude-session
are skipped. Only records inside the configured year (local timezone) are kept.

Format notes (Claude Code ~/.claude):
  projects/<encoded-cwd>/<session>.jsonl          main transcript; one JSON record per line
  projects/<encoded-cwd>/<session>/subagents/agent-<id>.jsonl (+ .meta.json)  sub-agent transcripts
  history.jsonl                                    prompt-only log (display text, pastedContents, project, sessionId);
                                                   survives transcript cleanup (cleanupPeriodDays, default 30 days)
  paste-cache/<contentHash>.txt                    full text of large pastes referenced from history.jsonl
  * user records carrying tool_result blocks are tool outputs, never human prompts
  * one API response is split over several assistant records sharing message.id: usage is counted once per id
  * forked/resumed sessions copy ancestor records (same uuid): the first owner keeps them, the copy is linked
  * compaction: isCompactSummary user records + system/compact_boundary records
  * prompts typed while the agent is busy are 'queued_command' attachments
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    CC_CFG, EXCLUDE_SESSIONS, HERE, HOME, INTERNAL, PLATFORM, SCHEMA_VERSION, TECH_RX, TZ, TZ_NAME, YEAR, claude_dirs, clip,
    in_year, iso, iso_local, jdump, native_environment, parse_ts, redact, redact_path, short_hash, sid, slug,
    tool_category, tool_input_summary,
)
from repo_identity import UNSCOPED_ROOTS  # noqa: E402

HUMAN_TEXT_MAX = 20000
ASSIST_TEXT_MAX = 4000
INJECT_TEXT_MAX = 1000

INJECTED_TAG_RE = re.compile(
    r"<(system-reminder|local-command-caveat|user-prompt-submit-hook|session-start-hook)\b[^>]*>[\s\S]*?</\1>",
    re.I)
AUTOMATION_PREFIXES = ("<task-notification", "<system-reminder", "<local-command-stdout", "<local-command-stderr",
                       "<local-command-caveat", "[SYSTEM NOTIFICATION", "Another Claude session sent",
                       "The coordinator sent", "[handback-")
INTERRUPT_RE = re.compile(r"^\[Request interrupted by user")
PASTE_PH_RE = re.compile(r"\[Pasted text #(\d+)(?: \+\d+ lines)?\]")
IMAGE_PH_RE = re.compile(r"\[Image #(\d+)\]")
# Built-in Claude Code commands that configure the client rather than ask for work.
BUILTIN_LOCAL_COMMANDS = {
    "model", "clear", "compact", "config", "login", "logout", "resume", "cost", "status", "help", "mcp", "plugin",
    "plugins", "permissions", "exit", "quit", "fast", "effort", "theme", "memory", "doctor", "statusline", "agents",
    "hooks", "ide", "add-dir", "rewind", "export", "context", "usage", "vim", "terminal-setup", "release-notes",
    "upgrade", "bug", "feedback", "privacy-settings", "sandbox", "todos", "output-style", "install-github-app",
    "extra-usage", "rename", "tasks", "workflows", "remote-control", "chrome", "voice", "skills",
    "login-status", "stats", "insights", "copy", "branch", "fork", "loop-stop", "keybindings",
}
# Plugin / custom commands that only toggle a client mode can be added in wrapped.config.json:
#   "claude_code": {"local_commands": ["mymode"]}
BUILTIN_LOCAL_COMMANDS |= {str(c).lstrip("/").lower() for c in (CC_CFG.get("local_commands") or [])}
CMD_RE = re.compile(r"<command-name>\s*/?([^<\s]+)\s*</command-name>", re.I)
CMD_ARGS_RE = re.compile(r"<command-args>([\s\S]*?)</command-args>", re.I)


# ============================================================ discovery
def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Manifest:
    def __init__(self):
        self.rows = {}

    def add(self, path: Path, kind: str, included: int, reason=None, completeness=None, records=None,
            errors=None, first=None, last=None, hash_file=True):
        try:
            st = path.stat()
            size, mtime = st.st_size, iso(dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc))
        except OSError:
            size = mtime = None
        key = str(path)
        self.rows[key] = dict(
            source_id=f"{PLATFORM}:src:{short_hash(key)}", platform=PLATFORM, source_kind=kind,
            source_path=redact_path(str(path)), file_size_bytes=size,
            sha256=sha256_file(path) if (hash_file and path.is_file()) else None, modified_at=mtime,
            record_count=records, parse_error_count=errors, first_timestamp=first, last_timestamp=last,
            included=included, exclusion_reason=reason, completeness=completeness)
        return self.rows[key]


# ============================================================ helpers
def block_text(content) -> tuple[str, int, list]:
    """Return (text, image_count, tool_result_blocks) of a message content field."""
    if isinstance(content, str):
        return content, 0, []
    texts, imgs, results = [], 0, []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            texts.append(b.get("text") or "")
        elif t == "image":
            imgs += 1
        elif t == "tool_result":
            results.append(b)
    return "\n".join(texts), imgs, results


def result_text_len(block) -> int:
    c = block.get("content")
    if isinstance(c, str):
        return len(c)
    n = 0
    for b in c or []:
        if isinstance(b, dict):
            n += len(b.get("text") or "") if b.get("type") == "text" else 0
    return n


def result_text_head(block) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c[:200]
    for b in c or []:
        if isinstance(b, dict) and b.get("type") == "text":
            return (b.get("text") or "")[:200]
    return ""


def strip_injections(text: str) -> str:
    return INJECTED_TAG_RE.sub("", text).strip()


def entry_interface(entrypoint: str | None) -> str:
    e = (entrypoint or "").lower()
    if e == "cli":
        return "cli"
    if "desktop" in e:
        return "desktop"
    if "vscode" in e or "jetbrains" in e or "ide" in e:
        return "ide"
    if "sdk" in e:
        return "sdk"
    if "web" in e or "remote" in e:
        return "web"
    return "unknown"


def classify_user_text(rec: dict, text: str, is_sub: bool, first_sub_prompt: bool, project_hint: str):
    """Return (message_kind, is_human, prompt_origin, cleaned_text)."""
    origin = (rec.get("origin") or {}).get("kind")
    src = rec.get("promptSource")
    entry = rec.get("entrypoint") or ""
    raw = text or ""
    stripped = raw.lstrip()
    if rec.get("isCompactSummary"):
        return "compaction_summary", 0, None, raw
    if is_sub:
        if first_sub_prompt and not rec.get("isMeta") and origin is None:
            return "subagent_prompt", 0, None, raw
        return "system_injection", 0, None, raw
    if rec.get("isMeta") or origin in ("task-notification", "peer", "coordinator"):
        return "system_injection", 0, None, raw
    if INTERRUPT_RE.match(stripped):
        return "interruption", 0, None, raw
    m = CMD_RE.search(stripped) if "<command-name>" in stripped else None
    if m:
        name = m.group(1).lstrip("/")
        am = CMD_ARGS_RE.search(stripped)
        args = (am.group(1) if am else "").strip()
        # built-in client commands configure Claude Code; anything else (skills, plugin/custom commands) requests work
        if name.lower() not in BUILTIN_LOCAL_COMMANDS:
            return "human_command", 1, _origin(src, entry, origin), f"/{name} {args}".strip()
        return "local_command", 0, None, f"/{name} {args}".strip()
    if stripped.startswith("<command-message>"):
        return "human_command", 1, _origin(src, entry, origin), raw
    if stripped.startswith(AUTOMATION_PREFIXES):
        kind = "local_command" if stripped.startswith("<local-command") else "system_injection"
        return kind, 0, None, raw
    cleaned = strip_injections(raw)
    if not cleaned:
        return "system_injection", 0, None, raw
    if entry.startswith("sdk") or src == "sdk":
        if origin == "human":
            return "human_prompt", 1, "desktop" if "desktop" in entry else "sdk_app", cleaned
        if "Temp" in project_hint or cleaned.strip().lower() in ("say hi.", "say hi", "hi", "ping"):
            return "automated_prompt", 0, None, cleaned
        if "desktop" in entry:
            return "human_prompt", 1, "desktop", cleaned
        return "human_prompt", 1, "sdk_app", cleaned
    return "human_prompt", 1, _origin(src, entry, origin), cleaned


def _origin(src, entry, origin) -> str:
    if "desktop" in (entry or ""):
        return "desktop"
    if src == "typed":
        return "typed"
    if src == "queued":
        return "queued"
    if src == "sdk":
        return "sdk_app"
    return "unknown"


def tech_hits(kind: str, text: str) -> list[str]:
    out = []
    for tid, _n, _t, frx, crx, trx in TECH_RX:
        rx = {"file_path": frx, "shell_command": crx, "prompt_text": trx}[kind]
        if rx is not None and rx.search(text):
            out.append(tid)
    return out


# ============================================================ project canonicalisation (internal staging only;
# the contract's project identity comes from repo_identity.resolve)
def git_root(real: Path) -> Path | None:
    try:
        p = real
        for _ in range(12):
            if p == HOME or p.parent == p:
                return None
            if (p / ".git").exists():
                return p
            p = p.parent
    except OSError:
        return None
    return None


def canonical_project(cwd: str | None):
    """Return (project_id, canonical_name, root_path_redacted, is_unscoped, git_root_or_None)."""
    if not cwd:
        return "unknown", "Unknown", None, 1, None
    rp = redact_path(cwd).rstrip("/")
    if rp in UNSCOPED_ROOTS:
        name = rp.split("/")[-1].strip("<>").lower()
        return slug(name), f"{name} (unscoped)", rp, 1, None
    low = rp.lower()
    if "/appdata/local/temp" in low or low.startswith(("/tmp", "/private/tmp", "/var/folders")) or "/temp/" in low:
        return "temp-sandbox", "Temporary directories (unscoped)", "<TEMP>", 1, None
    try:
        gr = git_root(Path(cwd))
    except (OSError, ValueError):
        gr = None
    if gr is not None:
        root = redact_path(str(gr)).rstrip("/")
        if root not in UNSCOPED_ROOTS:
            return slug(gr.name), gr.name, root, 0, root
    # first folder below the deepest unscoped container (home, Downloads, ...), else the first two components
    parents = [u for u in UNSCOPED_ROOTS if rp.startswith(u + "/")]
    if parents:
        base = max(parents, key=len)
        root = base + "/" + rp[len(base) + 1:].split("/")[0]
    else:
        parts = rp.split("/")
        root = "/".join(parts[:3]) if len(parts) >= 3 else rp
    name = root.split("/")[-1]
    return slug(name), name, root, 0, None


# ============================================================ main extraction
class Extractor:
    def __init__(self, exclude: set[str], environment: str = "windows", distribution: str | None = None,
                 source_root: str | None = None):
        self.exclude = exclude
        self.environment = environment
        self.distribution = distribution
        self.source_root = source_root
        self.session_repo = {}
        self.man = Manifest()
        self.sessions = {}          # native session id -> dict
        self.messages = {}          # message_id -> dict
        self.msg_ext = {}
        self.api_msg = {}           # api message id -> message_id
        self.tool_calls = {}        # tool_use_id -> dict
        self.usage = {}
        self.subagents = {}
        self.links = {}
        self.seen_uuid = {}         # record uuid -> native session id (first owner)
        self.tech = collections.defaultdict(lambda: collections.Counter())  # (session native) -> Counter[(tid, evidence)]
        self.aliases = set()
        self.missing_pastes = []
        self.daily_stats = []
        self.daily_tokens = []
        self.stats = collections.Counter()
        self.notes = []
        self.desktop_meta = {}
        self.history_unmatched_in_transcript = collections.Counter()
        self.cur_loc = None
        self.tool_ext = {}
        self.cwd_raw = collections.defaultdict(collections.Counter)
        self.queued = []

    # ------------------------------------------------ sessions
    def sess(self, native: str) -> dict:
        s = self.sessions.get(native)
        if s is None:
            s = self.sessions[native] = dict(
                native=native, files=set(), times=[], cwds=collections.Counter(), branches=collections.Counter(),
                entrypoints=collections.Counter(), custom_title=None, ai_title=None, desktop_title=None,
                parent=None, compactions=0, has_transcript=False, has_main=False, relocated=set(),
                versions=collections.Counter(), history_projects=collections.Counter())
        return s

    # ------------------------------------------------ transcripts
    def run_transcripts(self, cdir: Path):
        proj_root = cdir / "projects"
        files = sorted(glob.glob(str(proj_root / "**" / "*.jsonl"), recursive=True))
        # order: main session files by first timestamp, then subagents (so original owners claim shared ancestors)
        firsts = []
        for f in files:
            first = None
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if r.get("timestamp"):
                        first = r["timestamp"]
                        break
            firsts.append(("subagents" in Path(f).parts, first or "9999", f))
        firsts.sort()
        for is_sub, _first, f in firsts:
            self.parse_transcript(Path(f), is_sub, proj_root)
        self.add_queued_prompts()
        # other files in projects/ (indexes, titles, memory) -> manifest
        for p in proj_root.rglob("*"):
            if not p.is_file() or p.suffix == ".jsonl":
                continue
            if p.name.endswith(".meta.json"):
                continue  # recorded with the subagent transcript
            if p.name == "sessions-index.json":
                self.man.add(p, "session_index", 1, completeness="metadata")
                try:
                    for e in json.load(open(p, encoding="utf-8")).get("entries", []):
                        s = self.sessions.get(e.get("sessionId"))
                        if s is not None and e.get("projectPath"):
                            self.aliases.add((redact_path(e["projectPath"]), "cwd", e["sessionId"]))
                except (OSError, json.JSONDecodeError):
                    pass
            elif p.name == "custom-title.json":
                self.man.add(p, "session_title", 1, completeness="metadata")
                try:
                    t = json.load(open(p, encoding="utf-8")).get("customTitle")
                    native = p.parent.name
                    if t and native in self.sessions and not self.sessions[native]["custom_title"]:
                        self.sessions[native]["custom_title"] = t
                except (OSError, json.JSONDecodeError):
                    pass
            elif "memory" in p.parts:
                self.man.add(p, "memory_file", 0, reason="agent memory notes, not conversation history",
                             hash_file=False)
            else:
                self.man.add(p, "other_project_file", 0, reason="not conversation history", hash_file=False)

    def parse_transcript(self, path: Path, is_sub: bool, proj_root: Path):
        native_from_name = path.stem
        agent_native = None
        meta = {}
        if is_sub:
            agent_native = path.stem.replace("agent-", "", 1)
            native_from_name = path.parent.parent.name
            mp = path.with_suffix("").with_suffix(".meta.json")
            if mp.exists() and native_from_name not in self.exclude:
                try:
                    meta = json.load(open(mp, encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    meta = {}
                self.man.add(mp, "subagent_meta", 1, completeness="metadata")
        if native_from_name in self.exclude:
            self.man.add(path, "subagent_transcript" if is_sub else "transcript", 0,
                         reason="current analytics session (excluded)", hash_file=False)
            self.stats["excluded_current_session_files"] += 1
            return
        n = errs = kept = 0
        first = last = None
        encoded_dir = path.parent.parent.parent.name if is_sub else path.parent.name
        first_sub_prompt_done = False
        sub_msgs = sub_tools = 0
        sub_times = []
        src_label = redact_path(str(path))
        with open(path, encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                n += 1
                self.cur_loc = f"{src_label}#L{lineno}"
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    errs += 1
                    continue
                t = r.get("type")
                native = r.get("sessionId") or native_from_name
                if native in self.exclude:
                    continue
                ts = parse_ts(r.get("timestamp"))
                if ts:
                    first = first or ts
                    last = ts
                s = self.sess(native)
                s["files"].add(str(path))
                self.aliases.add((encoded_dir, "encoded_dir", native))
                # ---- metadata records
                if t == "custom-title" and r.get("customTitle"):
                    s["custom_title"] = r["customTitle"]
                    continue
                if t == "ai-title" and r.get("aiTitle"):
                    s["ai_title"] = r["aiTitle"]
                    continue
                if t == "derived-from":
                    for d in r.get("sessions") or []:
                        if d.get("id") and d.get("id") != native:
                            self.links[(native, d["id"], "derived_from_" + str(d.get("via") or "unknown"))] = None
                            s["parent"] = s["parent"] or d["id"]
                    continue
                if t == "relocated" and r.get("relocatedCwd"):
                    s["relocated"].add(r["relocatedCwd"])
                    continue
                if t == "attachment" and not is_sub:
                    a = r.get("attachment") or {}
                    okind = (a.get("origin") or {}).get("kind")
                    if (a.get("type") == "queued_command" and a.get("commandMode") == "prompt"
                            and okind in ("human", None) and not a.get("isMeta") and isinstance(a.get("prompt"), str)
                            and ts and in_year(ts) and r.get("uuid") not in self.seen_uuid):
                        self.seen_uuid[r.get("uuid")] = native
                        self.queued.append((r, native, ts, encoded_dir, self.cur_loc))
                        continue
                if t not in ("user", "assistant", "system"):
                    self.stats[f"skipped_record:{t}"] += 1
                    continue
                if not ts:
                    self.stats["record_without_timestamp"] += 1
                    continue
                if not in_year(ts):
                    self.stats["record_outside_year"] += 1
                    continue
                uuid = r.get("uuid")
                if uuid:
                    owner = self.seen_uuid.get(uuid)
                    if owner is not None:
                        if owner != native:
                            key = (native, owner, "shared_ancestor_fork")
                            self.links[key] = (self.links.get(key) or 0) + 1
                            s["parent"] = s["parent"] or owner
                        self.stats["duplicate_record_skipped"] += 1
                        continue
                    self.seen_uuid[uuid] = native
                kept += 1
                s["has_transcript"] = True
                if not is_sub:
                    s["has_main"] = True
                s["times"].append(ts)
                if not is_sub and r.get("cwd"):
                    s["cwds"][r["cwd"]] += 1
                    self.cwd_raw[native][r["cwd"]] += 1
                if r.get("gitBranch") and r.get("gitBranch") != "HEAD":
                    s["branches"][r["gitBranch"]] += 1
                if r.get("entrypoint") and not is_sub:
                    s["entrypoints"][r["entrypoint"]] += 1
                if r.get("version"):
                    s["versions"][r["version"]] += 1
                agent_id = f"{PLATFORM}:agent:{agent_native}" if is_sub else None
                if is_sub:
                    sub_times.append(ts)
                if t == "system":
                    if r.get("subtype") == "compact_boundary":
                        s["compactions"] += 1
                    self.stats[f"system:{r.get('subtype')}"] += 1
                    continue
                if t == "user":
                    made = self.handle_user(r, s, native, ts, is_sub, agent_id, not first_sub_prompt_done, encoded_dir)
                    if is_sub and made:
                        first_sub_prompt_done = True
                        sub_msgs += 1
                elif t == "assistant":
                    tc = self.handle_assistant(r, s, native, ts, is_sub, agent_id)
                    if is_sub:
                        sub_msgs += 1
                        sub_tools += tc
        kind = "subagent_transcript" if is_sub else "transcript"
        self.man.add(path, kind, 1 if kept else 0,
                     reason=None if kept else ("no records in year" if n else "empty file"),
                     completeness="full_transcript", records=n, errors=errs, first=iso(first), last=iso(last))
        if is_sub and kept:
            parent_tool = meta.get("toolUseId")
            self.subagents[agent_native] = dict(
                agent_id=f"{PLATFORM}:agent:{agent_native}", session_id=sid(native_from_name),
                parent_tool_call_id=sid(parent_tool) if parent_tool else None,
                agent_type=meta.get("agentType"), description=redact(meta.get("description")),
                model=meta.get("model"), spawn_depth=meta.get("spawnDepth"),
                started_at=iso(min(sub_times)) if sub_times else None,
                ended_at=iso(max(sub_times)) if sub_times else None,
                message_count=sub_msgs, tool_call_count=sub_tools)

    def add_queued_prompts(self):
        """Prompts typed while the agent was busy are stored as queued_command attachments.
        Add them as human prompts unless the same text already exists as a user record nearby."""
        norm = lambda x: re.sub(r"\s+", " ", x or "").strip().lower()[:200]
        existing = collections.defaultdict(list)
        for m in self.messages.values():
            if m["is_human_prompt"] and not m["is_subagent"]:
                existing[m["session_id"]].append((parse_ts(m["timestamp"]), norm(m["text"])))
        for r, native, ts, encoded_dir, loc in self.queued:
            self.cur_loc = loc
            a = r["attachment"]
            text = a["prompt"]
            key = norm(redact(strip_injections(text)))
            if any(abs((t - ts).total_seconds()) < 1800 and k == key for t, k in existing.get(sid(native), [])):
                self.stats["queued_prompt_duplicate_of_user_record"] += 1
                continue
            s = self.sess(native)
            s["times"].append(ts)
            rr = dict(r, entrypoint=r.get("entrypoint"), promptSource="queued", origin={"kind": "human"})
            kind, human, origin, cleaned = classify_user_text(rr, text, False, False, encoded_dir)
            mid = sid(r.get("uuid") or short_hash(native, iso(ts), text))
            paste = "inline" if "<pasted_content" in text else ("missing" if PASTE_PH_RE.search(text) else "none")
            self.add_message(mid, native, r.get("uuid"), rr, ts, "user", kind, human, origin if human else None,
                             False, None, cleaned if human else text, 0, paste if human else None,
                             maxlen=HUMAN_TEXT_MAX if human else INJECT_TEXT_MAX)
            existing[sid(native)].append((ts, key))
            self.stats["queued_prompt_added"] += 1
            if human:
                for tid in tech_hits("prompt_text", cleaned):
                    self.tech[native][(tid, "prompt_text")] += 1

    def handle_user(self, r, s, native, ts, is_sub, agent_id, first_sub_prompt, encoded_dir) -> bool:
        msg = r.get("message") or {}
        content = msg.get("content")
        text, imgs, results = block_text(content)
        uuid = r.get("uuid") or short_hash(native, iso(ts), text)
        mid = sid(uuid)
        if results:
            # tool results (possibly several); link each to its invocation
            for b in results:
                tid = b.get("tool_use_id")
                tc = self.tool_calls.get(tid)
                head = result_text_head(b)
                status = "error" if b.get("is_error") else "success"
                if "interrupted by user" in head or "doesn't want to proceed" in head or "rejected" in head[:80].lower():
                    status = "interrupted"
                tur = r.get("toolUseResult") if isinstance(r.get("toolUseResult"), dict) else {}
                if tc is not None:
                    te = self.tool_ext[tid]
                    te["result_is_error"] = 1 if b.get("is_error") else 0
                    te["interrupted"] = 1 if (status == "interrupted" or tur.get("interrupted") is True) else 0
                    dur = tur.get("durationMs") or tur.get("totalDurationMs")
                    if dur is None and isinstance(tur.get("durationSeconds"), (int, float)):
                        dur = tur["durationSeconds"] * 1000
                    te["duration_ms_explicit"] = int(dur) if isinstance(dur, (int, float)) else None
                    te["exit_code"] = tur.get("code") if isinstance(tur.get("code"), int) else None
                    te["result_head"] = redact(head[:160])
                    tc["status"] = status
                    tc["result_message_id"] = mid
                    tc["result_char_count"] = result_text_len(b)
                    t0 = parse_ts(tc["timestamp"])
                    tc["duration_seconds"] = round((ts - t0).total_seconds(), 3) if t0 else None
                else:
                    self.stats["tool_result_without_call"] += 1
        if (results and not text.strip()) or (results and r.get("toolUseResult") is not None):
            self.add_message(mid, native, uuid, r, ts, "user", "tool_result", 0, None, is_sub, agent_id, None,
                             imgs, "none")
            return False
        project_hint = encoded_dir
        kind, human, origin, cleaned = classify_user_text(r, text, is_sub, first_sub_prompt, project_hint)
        paste = "inline" if "<pasted_content" in text else ("missing" if PASTE_PH_RE.search(text) else "none")
        maxlen = HUMAN_TEXT_MAX if human else INJECT_TEXT_MAX
        self.add_message(mid, native, uuid, r, ts, "user", kind, human, origin, is_sub, agent_id,
                         cleaned if human else text, imgs, paste if human else None, maxlen=maxlen)
        if human:
            for tid in tech_hits("prompt_text", cleaned):
                self.tech[native][(tid, "prompt_text")] += 1
        return True

    def add_message(self, mid, native, uuid, r, ts, role, kind, human, origin, is_sub, agent_id, text, imgs,
                    paste, maxlen=HUMAN_TEXT_MAX, model=None):
        red = redact(text) if text is not None else None
        txt, L, trunc = clip(red, maxlen)
        self.messages[mid] = dict(
            message_id=mid, session_id=sid(native), platform=PLATFORM, source_message_id=uuid,
            parent_message_id=sid(r["parentUuid"]) if r.get("parentUuid") else None,
            timestamp=iso(ts), timestamp_local=iso_local(ts), role=role, message_kind=kind,
            is_human_prompt=human, prompt_origin=origin, is_subagent=1 if is_sub else 0, agent_id=agent_id,
            source_type="transcript", model=model, text=txt, text_char_count=L, text_truncated=trunc,
            image_count=imgs, pasted_content_status=paste, tool_call_count=0,
            input_tokens_uncached=None, cache_read_tokens=None, cache_write_tokens=None, output_tokens=None,
            category=None, prompt_act=None, category_confidence=None, classification_method=None)
        self.msg_ext[mid] = dict(
            message_id=mid, api_message_id=None, request_id=r.get("requestId"), record_count=1,
            entrypoint=r.get("entrypoint"), cli_version=r.get("version"), cwd=redact_path(r.get("cwd")),
            git_branch=r.get("gitBranch") or None, effort=None, stop_reason=None, thinking_block_count=None,
            service_tier=None, cache_write_5m_tokens=None, cache_write_1h_tokens=None, web_search_requests=None,
            source_file=self.cur_loc)
        return self.messages[mid]

    def handle_assistant(self, r, s, native, ts, is_sub, agent_id) -> int:
        msg = r.get("message") or {}
        api_id = msg.get("id") or r.get("uuid")
        model = msg.get("model")
        mid = self.api_msg.get(api_id)
        synthetic = model == "<synthetic>" or r.get("isApiErrorMessage")
        if mid is None:
            mid = sid(r.get("uuid") or short_hash(native, api_id))
            self.api_msg[api_id] = mid
            m = self.add_message(mid, native, r.get("uuid"), r, ts, "assistant",
                                 "assistant_error" if synthetic else "assistant_response", 0, None, is_sub,
                                 agent_id, None, 0, None, model=None if synthetic else model)
            m["_texts"] = []
            ext = self.msg_ext[mid]
            ext.update(api_message_id=msg.get("id"), effort=r.get("effort"), thinking_block_count=0, record_count=0)
            u = msg.get("usage")
            if u and not synthetic:
                self.add_usage(mid, native, ts, model, u, is_sub, agent_id, api_id, ext)
        m = self.messages[mid]
        ext = self.msg_ext[mid]
        ext["record_count"] += 1
        if msg.get("stop_reason"):
            ext["stop_reason"] = msg["stop_reason"]
        ntools = 0
        for b in msg.get("content") or []:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text":
                m.setdefault("_texts", []).append(b.get("text") or "")
            elif bt in ("thinking", "redacted_thinking"):
                ext["thinking_block_count"] = (ext["thinking_block_count"] or 0) + 1
            elif bt in ("tool_use", "server_tool_use"):
                ntools += 1
                self.add_tool_call(b, mid, native, ts, is_sub, agent_id)
        m["tool_call_count"] += ntools
        return ntools

    def add_usage(self, mid, native, ts, model, u, is_sub, agent_id, api_id, ext):
        def g(k):
            v = u.get(k)
            return int(v) if isinstance(v, (int, float)) else None
        inp, cr, cw, out = g("input_tokens"), g("cache_read_input_tokens"), g("cache_creation_input_tokens"), g("output_tokens")
        rt = (u.get("output_tokens_details") or {}).get("thinking_tokens")
        cc = u.get("cache_creation") or {}
        stu = u.get("server_tool_use") or {}
        ext.update(service_tier=u.get("service_tier"),
                   cache_write_5m_tokens=cc.get("ephemeral_5m_input_tokens"),
                   cache_write_1h_tokens=cc.get("ephemeral_1h_input_tokens"),
                   web_search_requests=stu.get("web_search_requests"))
        tot = inp + cr + cw if None not in (inp, cr, cw) else None
        self.usage[api_id] = dict(
            usage_event_id=f"{PLATFORM}:usage:{api_id}", session_id=sid(native), message_id=mid, platform=PLATFORM,
            timestamp=iso(ts), model=model, granularity="per_response", input_tokens_uncached=inp,
            cache_read_tokens=cr, cache_write_tokens=cw, output_tokens=out,
            reasoning_tokens=int(rt) if isinstance(rt, (int, float)) else None, total_input_tokens=tot,
            is_subagent=1 if is_sub else 0, agent_id=agent_id)
        m = self.messages[mid]
        m.update(input_tokens_uncached=inp, cache_read_tokens=cr, cache_write_tokens=cw, output_tokens=out)

    def add_tool_call(self, b, mid, native, ts, is_sub, agent_id):
        tid = b.get("id") or short_hash(mid, b.get("name"))
        if tid in self.tool_calls:
            self.stats["duplicate_tool_use_skipped"] += 1
            return
        name = b.get("name") or "unknown"
        cat, server = tool_category(name)
        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
        args = {}
        for k, v in inp.items():
            if isinstance(v, str) and len(v) > 500:
                v = v[:500] + f"...[truncated {len(v) - 500} chars]"
            args[k] = v
        fpaths = [inp[k] for k in ("file_path", "path", "notebook_path") if isinstance(inp.get(k), str)]
        self.tool_ext[tid] = dict(
            tool_call_id=sid(tid), arguments_redacted=redact(json.dumps(args, ensure_ascii=False, default=str))[:4000],
            file_paths=json.dumps([redact_path(x) for x in fpaths], ensure_ascii=False), duration_ms_explicit=None,
            result_is_error=None, interrupted=None, exit_code=None, result_head=None, source_file=self.cur_loc)
        self.tool_calls[tid] = dict(
            tool_call_id=sid(tid), session_id=sid(native), message_id=mid, result_message_id=None, platform=PLATFORM,
            timestamp=iso(ts), tool_name=name, tool_category=cat, mcp_server=server,
            input_summary=tool_input_summary(name, inp), status="no_result", result_char_count=None,
            duration_seconds=None, is_subagent=1 if is_sub else 0, agent_id=agent_id)
        # technology evidence (full input, never stored)
        for k in ("file_path", "path", "notebook_path"):
            v = inp.get(k)
            if isinstance(v, str):
                for t in tech_hits("file_path", v):
                    self.tech[native][(t, "file_path")] += 1
        cmd = inp.get("command")
        if isinstance(cmd, str):
            for t in tech_hits("shell_command", cmd):
                self.tech[native][(t, "shell_command")] += 1

    # ------------------------------------------------ prompt history
    def run_history(self, cdir: Path):
        hp = cdir / "history.jsonl"
        if not hp.exists():
            return
        paste_dir = cdir / "paste-cache"
        rows, errs = [], 0
        hp_label = redact_path(str(hp))
        with open(hp, encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                try:
                    rr = json.loads(line)
                    rr["_loc"] = f"{hp_label}#L{lineno}"
                    rows.append(rr)
                except json.JSONDecodeError:
                    errs += 1
        tss = [parse_ts(r.get("timestamp")) for r in rows]
        valid = [t for t in tss if t]
        self.man.add(hp, "prompt_history", 1, completeness="prompt_only", records=len(rows), errors=errs,
                     first=iso(min(valid)) if valid else None, last=iso(max(valid)) if valid else None)
        if paste_dir.exists():
            for p in paste_dir.iterdir():
                if p.is_file():
                    self.man.add(p, "paste_cache", 1, completeness="paste_content")
        self.stats["history_total"] = len(rows)
        # transcript human-ish messages per session for matching
        by_sess = collections.defaultdict(list)
        for m in self.messages.values():
            if m["role"] == "user" and not m["is_subagent"] and m["message_kind"] in (
                    "human_prompt", "human_command", "local_command", "automated_prompt"):
                by_sess[m["session_id"]].append(m)
        for v in by_sess.values():
            v.sort(key=lambda m: m["timestamp"])
        matched_ids = set()
        nosess = []
        for r, ts in zip(rows, tss):
            if ts is None:
                self.stats["history_no_timestamp"] += 1
                continue
            native = r.get("sessionId")
            if native in self.exclude:
                self.stats["history_excluded_current_session"] += 1
                continue
            if not in_year(ts):
                self.stats["history_outside_year"] += 1
                continue
            disp = r.get("display") or ""
            self.cur_loc = r.get("_loc")
            text, paste_status, missing, imgs = self.expand_paste(disp, r.get("pastedContents") or {}, paste_dir)
            kind, human = history_kind(disp)
            hid = f"{PLATFORM}:hist:{short_hash(native, r.get('timestamp'), disp)}"
            if native is None:
                nosess.append((ts, r, text, paste_status, missing, imgs, kind, human, hid))
                continue
            s = self.sessions.get(native)
            if s is not None and s["has_main"]:
                m = self.match(by_sess.get(sid(native), []), ts, disp, matched_ids)
                if m is not None:
                    matched_ids.add(m["message_id"])
                    m["source_type"] = "transcript+prompt_history"
                    if m["pasted_content_status"] in ("missing", "none") and PASTE_PH_RE.search(disp):
                        # transcript holds the expanded paste even when the history entry only has a placeholder
                        m["pasted_content_status"] = "inline"
                    self.stats["history_matched_transcript"] += 1
                    continue
                if not (ts < min(s["times"]) - dt.timedelta(minutes=2) or ts > max(s["times"]) + dt.timedelta(minutes=2)) and kind == "local_command":
                    self.stats["history_unmatched_local_command_in_transcript"] += 1
                    continue
                dup = self.match(by_sess.get(sid(native), []), ts, disp, set(), window=300)
                if dup is not None and dup["message_id"] in matched_ids:
                    # history.jsonl sometimes logs one submission twice (e.g. queued while busy)
                    self.stats["history_duplicate_entry_skipped"] += 1
                    continue
                if disp.strip().lower().startswith("/btw"):
                    # side questions are answered ephemerally and never written to the transcript
                    self.stats["history_btw_side_question"] += 1
                else:
                    self.stats["history_unmatched_in_transcript_session"] += 1
                    self.history_unmatched_in_transcript[native] += 1
            s = self.sess(native)
            s["times"].append(ts)
            s["history_projects"][r.get("project")] += 1
            if r.get("project"):
                self.cwd_raw[native][r["project"]] += 1
            self.add_hist_message(hid, native, ts, text, paste_status, missing, imgs, kind, human)
        # entries without sessionId: group by project with 60-min gap
        nosess.sort(key=lambda x: (x[1].get("project") or "", x[0]))
        cur_key, cur_native, last_ts = None, None, None
        for ts, r, text, ps, missing, imgs, kind, human, hid in nosess:
            self.cur_loc = r.get("_loc")
            proj = r.get("project") or ""
            if proj != cur_key or last_ts is None or (ts - last_ts) > dt.timedelta(minutes=60):
                cur_key = proj
                cur_native = f"hist:{short_hash(proj, r.get('timestamp'))}"
            last_ts = ts
            s = self.sess(cur_native)
            s["synthetic"] = True
            s["times"].append(ts)
            s["history_projects"][proj] += 1
            if proj:
                self.cwd_raw[cur_native][proj] += 1
            self.add_hist_message(hid, cur_native, ts, text, ps, missing, imgs, kind, human)
            self.stats["history_without_session_id"] += 1

    def expand_paste(self, disp, pcs, paste_dir):
        missing = []
        status = "none"
        imgs = len(IMAGE_PH_RE.findall(disp))

        def rep(m):
            nonlocal status
            pc = pcs.get(m.group(1)) or {}
            if pc.get("type") == "text" and isinstance(pc.get("content"), str):
                status = "inline" if status in ("none", "inline") else status
                return pc["content"]
            h = pc.get("contentHash")
            if h:
                f = paste_dir / f"{h}.txt"
                if f.exists():
                    status = "recovered" if status != "missing" else status
                    return f.read_text(encoding="utf-8", errors="replace")
            missing.append((m.group(0), h, "paste-cache entry not found" if h else "no paste content recorded"))
            status = "missing"
            return m.group(0)

        text = PASTE_PH_RE.sub(rep, disp)
        return text, status, missing, imgs

    def match(self, cands, ts, disp, used, window=900):
        norm = lambda x: re.sub(r"\s+", " ", x or "").strip().lower()
        d = norm(redact(PASTE_PH_RE.sub("", IMAGE_PH_RE.sub("", disp))))[:60]
        best, bestdt = None, None
        for m in cands:
            if m["message_id"] in used:
                continue
            mt = parse_ts(m["timestamp"])
            delta = abs((mt - ts).total_seconds())
            if delta > window:
                continue
            mtxt = norm(m["text"] or "")
            if d:
                head = d[:40]
                ok = head in mtxt or mtxt[:40] in d or (d.startswith("/") and mtxt.startswith(d.split(" ")[0]))
                if not ok:
                    # redaction may alter text; fall back to tight time window
                    ok = delta <= 5
            else:
                ok = delta <= 120
            if ok and (bestdt is None or delta < bestdt):
                best, bestdt = m, delta
        return best

    def add_hist_message(self, hid, native, ts, text, paste_status, missing, imgs, kind, human):
        red = redact(text)
        txt, L, trunc = clip(red, HUMAN_TEXT_MAX)
        self.messages[hid] = dict(
            message_id=hid, session_id=sid(native), platform=PLATFORM, source_message_id=None, parent_message_id=None,
            timestamp=iso(ts), timestamp_local=iso_local(ts), role="user", message_kind=kind, is_human_prompt=human,
            prompt_origin="prompt_history" if human else None, is_subagent=0, agent_id=None,
            source_type="prompt_history", model=None, text=txt, text_char_count=L, text_truncated=trunc,
            image_count=imgs, pasted_content_status=paste_status, tool_call_count=0, input_tokens_uncached=None,
            cache_read_tokens=None, cache_write_tokens=None, output_tokens=None, category=None, prompt_act=None,
            category_confidence=None, classification_method=None)
        self.msg_ext[hid] = dict(message_id=hid, api_message_id=None, request_id=None, record_count=1, entrypoint=None,
                                 cli_version=None, cwd=None, git_branch=None, effort=None, stop_reason=None,
                                 thinking_block_count=None, service_tier=None, cache_write_5m_tokens=None,
                                 cache_write_1h_tokens=None, web_search_requests=None, source_file=self.cur_loc)
        for ph, ref, reason in missing:
            self.missing_pastes.append(dict(message_id=hid, placeholder=ph, paste_ref=ref, reason=reason))
        if human:
            for tid in tech_hits("prompt_text", text):
                self.tech[native][(tid, "prompt_text")] += 1

    # ------------------------------------------------ aggregate + desktop sources
    def run_stats_cache(self, cdir: Path):
        p = cdir / "stats-cache.json"
        if not p.exists():
            return
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.man.add(p, "aggregate_stats", 0, reason="unreadable")
            return
        days = [a for a in d.get("dailyActivity", []) if str(a.get("date", "")).startswith(str(YEAR))]
        for a in days:
            self.daily_stats.append(dict(date_local=a["date"], message_count=a.get("messageCount"),
                                         session_count=a.get("sessionCount"), tool_call_count=a.get("toolCallCount"),
                                         source="stats-cache.json"))
        for a in d.get("dailyModelTokens", []):
            if str(a.get("date", "")).startswith(str(YEAR)):
                for mdl, tok in (a.get("tokensByModel") or {}).items():
                    self.daily_tokens.append(dict(date_local=a["date"], model=mdl, tokens_unspecified=tok,
                                                  source="stats-cache.json"))
        self.man.add(p, "aggregate_stats", 1, completeness="aggregate_only", records=len(days),
                     first=days[0]["date"] if days else None, last=days[-1]["date"] if days else None)

    def run_desktop(self):
        """Claude Desktop app metadata (titles of Claude Code sessions started from the app)."""
        if os.name == "nt":
            if not os.environ.get("APPDATA"):
                return
            base = Path(os.environ["APPDATA"]) / "Claude"
        elif sys.platform == "darwin":
            base = HOME / "Library" / "Application Support" / "Claude"
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "Claude"
        if not base.is_dir():
            return
        for f in glob.glob(str(base / "claude-code-sessions" / "*" / "*" / "local_*.json")):
            p = Path(f)
            try:
                d = json.load(open(p, encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.man.add(p, "desktop_session_meta", 0, reason="unreadable")
                continue
            cli = d.get("cliSessionId")
            self.desktop_meta[cli] = d
            inc = 1 if cli in self.sessions else 0
            self.man.add(p, "desktop_session_meta", inc, completeness="metadata",
                         reason=None if inc else "transcript not available",
                         first=iso(parse_ts(d.get("createdAt"))), last=iso(parse_ts(d.get("lastActivityAt"))))
            if cli in self.sessions and d.get("title"):
                self.sessions[cli]["desktop_title"] = d["title"]
        for f in glob.glob(str(base / "claude-code-sessions" / "*" / "*" / "deleted_*")):
            self.man.add(Path(f), "desktop_session_tombstone", 0, reason="deleted session marker", hash_file=False)
        # Cowork (local agent mode): a separate product surface -> report, do not merge.
        for f in glob.glob(str(base / "local-agent-mode-sessions" / "*" / "*" / "local_*" / "audit.jsonl")):
            p = Path(f)
            n, first, last = 0, None, None
            with open(p, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    n += 1
                    try:
                        t = parse_ts(json.loads(line).get("_audit_timestamp"))
                    except json.JSONDecodeError:
                        continue
                    if t:
                        first = first or t
                        last = t
            self.man.add(p, "cowork_audit_transcript", 0,
                         reason="Claude Desktop Cowork (agent mode) session - separate product surface, reported not merged",
                         completeness="full_transcript", records=n, first=iso(first), last=iso(last))

    def run_misc_inventory(self, cdir: Path):
        """Record (without parsing content) other history-adjacent locations."""
        for name, kind, reason in (
                ("file-history", "file_history_snapshots", "file edit backups, not conversation history"),
                ("plans", "plan_files", "plan documents, not conversation history"),
                ("debug", "debug_logs", "debug logs, not conversation history"),
                ("telemetry", "telemetry", "telemetry, not conversation history"),
                ("sessions", "session_locks", "runtime session locks"),
                ("backups", "config_backups", "configuration backups (may hold credentials) - not read"),
        ):
            p = cdir / name
            if p.exists():
                cnt = sum(1 for _ in p.rglob("*") if _.is_file())
                row = self.man.add(p, kind, 0, reason=reason, hash_file=False)
                row["record_count"] = cnt

    # ------------------------------------------------ finalisation
    def finalize(self):
        from repo_identity import resolve
        cache = {}
        for native, cnt in self.cwd_raw.items():
            cwd = cnt.most_common(1)[0][0]
            if cwd not in cache:
                cache[cwd] = resolve(cwd, self.environment, self.distribution)
            self.session_repo[native] = dict(cache[cwd], session_id=sid(native))
        for m in self.messages.values():
            texts = m.pop("_texts", None)
            if texts is not None:
                red = redact("\n".join(t for t in texts if t))
                txt, L, tr = clip(red, ASSIST_TEXT_MAX)
                m.update(text=txt or None, text_char_count=L if txt else 0, text_truncated=tr)
        # drop usage/tool rows whose message no longer exists (should not happen)
        projects = {}
        sess_rows = []
        msgs_by_s = collections.defaultdict(list)
        for m in self.messages.values():
            msgs_by_s[m["session_id"]].append(m)
        tools_by_s = collections.defaultdict(list)
        for t in self.tool_calls.values():
            tools_by_s[t["session_id"]].append(t)
        usage_by_s = collections.defaultdict(list)
        for u in self.usage.values():
            usage_by_s[u["session_id"]].append(u)
        subs_by_s = collections.Counter(a["session_id"] for a in self.subagents.values())
        for native, s in self.sessions.items():
            S = sid(native)
            ms = msgs_by_s.get(S, [])
            if not ms:
                continue
            times = sorted(parse_ts(m["timestamp"]) for m in ms)
            cwd = s["cwds"].most_common(1)[0][0] if s["cwds"] else (
                s["history_projects"].most_common(1)[0][0] if s["history_projects"] else None)
            pid, pname, root, unscoped, groot = canonical_project(cwd)
            pr = projects.setdefault(pid, dict(project_id=pid, canonical_name=pname, root_path=root,
                                               is_unscoped=unscoped, times=[], sessions=0, prompts=0))
            for c in list(s["cwds"]) + list(s["history_projects"]) + list(s["relocated"]):
                if c:
                    self.aliases.add((redact_path(c), "cwd", native))
            if groot:
                self.aliases.add((groot, "git_root", native))
            s["project_id"] = pid
            humans = [m for m in ms if m["is_human_prompt"]]
            assists = [m for m in ms if m["role"] == "assistant" and m["message_kind"] == "assistant_response"]
            tools = tools_by_s.get(S, [])
            us = usage_by_s.get(S, [])
            if s["has_main"]:
                comp = "partial_transcript" if self.history_unmatched_in_transcript.get(native) else "full_transcript"
            elif s["has_transcript"]:
                comp = "partial_transcript"  # subagent-only remnants
            else:
                comp = "prompt_only"
            has_t = s["has_transcript"]
            gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
            active = sum(g for g in gaps if g <= 1800)
            mc = collections.Counter(m["model"] for m in assists if m["model"])
            ent = s["entrypoints"].most_common(1)[0][0] if s["entrypoints"] else None
            iface = entry_interface(ent) if ent else ("desktop" if native in self.desktop_meta else "unknown")
            if native in self.desktop_meta:
                iface = "desktop"

            def tsum(k):
                # NULL when no usage value was recorded at all; otherwise the sum of recorded values
                vals = [u[k] for u in us if u[k] is not None]
                return sum(vals) if vals else None
            title = s["custom_title"] or s["ai_title"] or s["desktop_title"]
            if not title and humans:
                title = (humans[0]["text"] or "")[:80]
            sess_rows.append(dict(
                session_id=S, platform=PLATFORM, source_session_id=None if s.get("synthetic") else native,
                project_id=pid, parent_session_id=sid(s["parent"]) if s["parent"] else None,
                record_completeness=comp, interface=iface, title=redact(title),
                started_at=iso(times[0]), ended_at=iso(times[-1]), started_at_local=iso_local(times[0]),
                start_date_local=times[0].astimezone(TZ).date().isoformat(),
                duration_seconds=round((times[-1] - times[0]).total_seconds(), 3),
                active_duration_seconds=round(active, 3),
                human_prompt_count=len(humans),
                assistant_message_count=len(assists) if has_t else None,
                tool_call_count=len(tools) if has_t else None,
                tool_error_count=sum(1 for t in tools if t["status"] == "error") if has_t else None,
                subagent_count=subs_by_s.get(S, 0) if has_t else None,
                compaction_count=s["compactions"] if has_t else None,
                git_branch=s["branches"].most_common(1)[0][0] if s["branches"] else None,
                primary_model=mc.most_common(1)[0][0] if mc else None,
                input_tokens_uncached=tsum("input_tokens_uncached") if has_t else None,
                cache_read_tokens=tsum("cache_read_tokens") if has_t else None,
                cache_write_tokens=tsum("cache_write_tokens") if has_t else None,
                output_tokens=tsum("output_tokens") if has_t else None,
                reasoning_tokens=tsum("reasoning_tokens") if has_t else None,
                primary_category=None, category_confidence=None, classification_method=None, summary=None))
            pr["times"] += [times[0], times[-1]]
            pr["sessions"] += 1
            pr["prompts"] += len(humans)
        self.session_rows = sess_rows
        self.project_rows = [dict(project_id=p["project_id"], canonical_name=p["canonical_name"],
                                  root_path=p["root_path"], is_unscoped=p["is_unscoped"],
                                  first_seen_at=iso(min(p["times"])), last_seen_at=iso(max(p["times"])),
                                  session_count=p["sessions"], human_prompt_count=p["prompts"])
                             for p in projects.values()]
        kept = {r["session_id"] for r in sess_rows}
        alias_rows = {}
        for alias, atype, native in self.aliases:
            s = self.sessions.get(native)
            if not s or sid(native) not in kept or not alias:
                continue
            alias = redact_path(alias)
            alias_rows[(alias, atype)] = dict(alias=alias, alias_type=atype, project_id=s["project_id"],
                                              platform=PLATFORM)
        self.alias_rows = list(alias_rows.values())
        # session_models
        sm = {}
        for m in self.messages.values():
            if m["role"] != "assistant" or m["message_kind"] != "assistant_response" or not m["model"]:
                continue
            k = (m["session_id"], m["model"])
            r = sm.setdefault(k, dict(session_id=k[0], model=k[1], assistant_message_count=0, input_tokens_uncached=0,
                                      cache_read_tokens=0, cache_write_tokens=0, output_tokens=0,
                                      first_used_at=m["timestamp"], last_used_at=m["timestamp"], subagent_only=1,
                                      _nulls=collections.Counter()))
            r["assistant_message_count"] += 1
            for f in ("input_tokens_uncached", "cache_read_tokens", "cache_write_tokens", "output_tokens"):
                if m[f] is None:
                    r["_nulls"][f] += 1
                else:
                    r[f] += m[f]
            r["first_used_at"] = min(r["first_used_at"], m["timestamp"])
            r["last_used_at"] = max(r["last_used_at"], m["timestamp"])
            if not m["is_subagent"]:
                r["subagent_only"] = 0
        for r in sm.values():
            nulls = r.pop("_nulls")
            for f, c in nulls.items():
                if c == r["assistant_message_count"]:
                    r[f] = None
        self.session_model_rows = list(sm.values())
        # technologies
        self.tech_rows = []
        for native, cnt in self.tech.items():
            S = sid(native)
            if S not in kept:
                continue
            best = {}
            for (tid, ev), c in cnt.items():
                conf = {"file_path": 0.9, "shell_command": 0.8, "prompt_text": 0.6}[ev]
                cur = best.get(tid)
                total = sum(v for (t2, _e), v in cnt.items() if t2 == tid)
                if cur is None or conf > cur["confidence"]:
                    best[tid] = dict(session_id=S, technology_id=tid, evidence_type=ev, evidence_count=total,
                                     confidence=conf)
            self.tech_rows += list(best.values())
        used = {r["technology_id"] for r in self.tech_rows}
        self.technology_rows = [dict(technology_id=t, name=n, technology_type=ty) for t, n, ty, *_ in TECH_RX
                                if t in used]
        self.link_rows = [dict(session_id=sid(a), related_session_id=sid(b), link_type=lt,
                               shared_record_count=c) for (a, b, lt), c in self.links.items()
                          if sid(a) in kept]

    # ------------------------------------------------ write
    def write(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if db_path.exists():
            db_path.unlink()
        con = sqlite3.connect(db_path)
        con.executescript((HERE / "schema_internal.sql").read_text(encoding="utf-8"))
        kept = {r["session_id"] for r in self.session_rows}

        def ins(table, rows):
            rows = list(rows)
            if not rows:
                return
            cols = [c[1] for c in con.execute(f"PRAGMA table_info({table})")]
            con.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            [tuple(r.get(c) for c in cols) for r in rows])
        ins("projects", self.project_rows)
        ins("project_aliases", self.alias_rows)
        ins("sessions", self.session_rows)
        ins("messages", (m for m in self.messages.values() if m["session_id"] in kept))
        ins("tool_calls", (t for t in self.tool_calls.values() if t["session_id"] in kept))
        ins("usage_events", (u for u in self.usage.values() if u["session_id"] in kept))
        ins("session_models", self.session_model_rows)
        ins("technologies", self.technology_rows)
        ins("session_technologies", self.tech_rows)
        ins("source_manifest", self.man.rows.values())
        ins("claude_code_subagents", (a for a in self.subagents.values() if a["session_id"] in kept))
        ins("claude_code_session_links", self.link_rows)
        ins("claude_code_message_ext", (e for k, e in self.msg_ext.items()
                                        if k in self.messages and self.messages[k]["session_id"] in kept))
        ins("claude_code_daily_stats", self.daily_stats)
        ins("claude_code_daily_model_tokens", self.daily_tokens)
        ins("claude_code_missing_pastes", self.missing_pastes)
        ins("claude_code_tool_ext", (e for k, e in self.tool_ext.items()
                                     if k in self.tool_calls and self.tool_calls[k]["session_id"] in kept))
        ins("claude_code_session_repo", (r for r in self.session_repo.values() if r["session_id"] in kept))
        con.executemany("INSERT INTO claude_code_environment VALUES (?,?)", [
            ("environment", self.environment), ("wsl_distribution", self.distribution or ""),
            ("source_root", self.source_root or "")])
        con.execute("CREATE TABLE _extraction_meta (key TEXT PRIMARY KEY, value TEXT)")
        meta = dict(schema_version=SCHEMA_VERSION, local_timezone=TZ_NAME,
                    extracted_at=iso(dt.datetime.now(dt.timezone.utc)), stats=jdump(dict(self.stats)),
                    excluded_sessions=jdump(sorted(self.exclude)))
        con.executemany("INSERT INTO _extraction_meta VALUES (?,?)", list(meta.items()))
        con.commit()
        con.close()


def history_kind(disp: str):
    d = disp.strip()
    if d.startswith("!"):
        return "local_command", 0  # bash-mode shell command typed by the user
    if d.startswith("/"):
        parts = d.split(None, 1)
        if parts[0][1:].lower() in BUILTIN_LOCAL_COMMANDS:
            return "local_command", 0
        return "human_command", 1
    return "human_prompt", 1


def main():
    env0, dist0, label0 = native_environment()
    ap = argparse.ArgumentParser()
    ap.add_argument("--exclude-session", action="append", default=[])
    ap.add_argument("--db", default=None, help="output staging DB (default <workspace>/claude_code/internal/<env>.sqlite)")
    ap.add_argument("--claude-dir", action="append", default=None,
                    help="history root(s); default: CLAUDE_CONFIG_DIR / ~/.claude of this account")
    ap.add_argument("--environment", default=env0, choices=["windows", "wsl", "macos", "linux", "unknown"])
    ap.add_argument("--wsl-distribution", default=dist0)
    ap.add_argument("--skip-desktop", action="store_true", help="do not scan Claude Desktop app storage")
    a = ap.parse_args()
    excl = set(a.exclude_session) | EXCLUDE_SESSIONS
    dirs = [Path(x) for x in a.claude_dir] if a.claude_dir else claude_dirs()
    label = label0 if a.environment == env0 else (f"wsl-{a.wsl_distribution}" if a.environment == "wsl" else a.environment)
    ex = Extractor(excl, a.environment, a.wsl_distribution,
                   source_root=",".join(redact_path(str(d)) for d in dirs))
    ex.notes.append(f"config dirs: {[redact_path(str(d)) for d in dirs]}")
    for d in dirs:
        if (d / "projects").exists() or (d / "history.jsonl").exists():
            ex.run_transcripts(d)
            ex.run_history(d)
            ex.run_stats_cache(d)
            ex.run_misc_inventory(d)
    if not a.skip_desktop and a.environment == env0 and a.wsl_distribution == dist0:
        ex.run_desktop()
    ex.finalize()
    ex.write(Path(a.db) if a.db else INTERNAL / f"{label}.sqlite")
    print(json.dumps(dict(sessions=len(ex.session_rows), messages=len(ex.messages), tool_calls=len(ex.tool_calls),
                          usage=len(ex.usage), stats=dict(ex.stats)), indent=1, default=str))


if __name__ == "__main__":
    main()
