"""Shared helpers of the labeling toolkit (both platforms use the same contract tables and taxonomy)."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[2]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))
from kitlib.config import load_config, personal_identifiers  # noqa: E402

PLATFORMS = ("claude_code", "codex")
SPEC = KIT_ROOT / "spec"
TAXONOMY = json.loads((SPEC / "taxonomy.json").read_text(encoding="utf-8"))
PROMPT_TEMPLATE = KIT_ROOT / "prompts" / "labelers" / "session_labeller.md"
VALIDATOR = Path(__file__).resolve().parent / "validate_batch.py"
SESSION_FIELDS = ("summary", "primary_category", "secondary_categories", "topics", "outcome", "outcome_evidence",
                  "complexity", "classification_confidence")
MESSAGE_FIELDS = ("language", "intent", "topics", "is_followup", "is_correction", "is_rejected_output",
                  "is_positive_feedback", "is_new_idea", "is_error_report", "is_scope_change")


def paths(platform: str, cfg=None) -> dict:
    cfg = cfg or load_config()
    base = Path(cfg.dirs["labels"]) / platform
    return dict(data=Path(cfg.dirs[platform]), db=Path(cfg.dirs[platform]) / "history.sqlite", base=base,
                input=base / "input", output=base / "output", prompts=base / "prompts",
                annotations=base / "annotations.json", log=base / "apply_log.json")


def fingerprint(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def session_fingerprint(msgs) -> str:
    """msgs: the session's messages ordered by (timestamp, message_id), each with message_id and content."""
    return fingerprint("\n".join(m["message_id"] + ":" + fingerprint(m["content"]) for m in msgs))


def load_messages(db: sqlite3.Connection) -> dict:
    out = {}
    for m in db.execute("SELECT message_id, session_id, timestamp, role, content FROM messages ORDER BY timestamp, message_id"):
        out.setdefault(m[1], []).append(dict(message_id=m[0], session_id=m[1], timestamp=m[2], role=m[3], content=m[4] or ""))
    return out


def load_annotations(p: Path) -> dict:
    if p.exists():
        a = json.loads(p.read_text(encoding="utf-8"))
        a.setdefault("sessions", {})
        a.setdefault("messages", {})
        return a
    return {"sessions": {}, "messages": {}}


_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")


def scrub(text):
    """Last-line privacy guard on labeller-written free text: emails, home paths, local account names."""
    if not isinstance(text, str):
        return text
    t = _EMAIL.sub("[REDACTED:email]", text)
    for v in sorted(personal_identifiers(), key=len, reverse=True):
        if "/" in v or "\\" in v:
            t = t.replace(v, "<HOME>").replace(v.replace("\\", "/"), "<HOME>")
        elif len(v) >= 4:
            t = re.sub(r"(?<![A-Za-z0-9])" + re.escape(v) + r"(?![A-Za-z0-9])", "<user>", t, flags=re.I)
    return t
