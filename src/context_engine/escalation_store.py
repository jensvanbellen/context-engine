"""Pending-escalation map: (slack_user_id, dm_message_ts) -> {thread_id, question, ...}.

When the graph DMs an owner and interrupts, we record which paused run is waiting on which
DM message, so an inbound reply can be routed back to the right run. Keying by the DM
message's `ts` (the Slack thread anchor) means:
- one user can have many concurrent pending escalations (no silent overwrite), and
- a reply is matched to the *specific* question it answers (thread reply), not just
  "any DM from that user".

Entries carry `created_at` / `reminded` so the sweeper (resume.py) can send one reminder
and eventually time the escalation out instead of pausing a run forever.

Concurrency: the store is touched by separate processes (the graph server records;
the Slack listener/sweeper claims), so every read-modify-write holds an exclusive
`fcntl.flock` on a sidecar lock file. `claim()` is the atomic take — whoever claims an
entry first (human reply vs. timeout sweep) owns the resume; the loser sees None. A failed
resume should `restore()` the claimed entry so the run isn't orphaned.

Demo: a small JSON file on disk. Platform: swap for the LangGraph store / a shared KV — the
interface below is all the rest of the code depends on.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

_STORE_PATH = Path(os.environ.get("ESCALATION_STORE_PATH", ".escalations.json"))
_LOCK_PATH = _STORE_PATH.with_name(_STORE_PATH.name + ".lock")


class AmbiguousReply(Exception):
    """A top-level (non-thread) reply matched more than one pending escalation."""


@contextmanager
def _locked():
    with open(_LOCK_PATH, "a") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _key(slack_user_id: str, thread_ts: str) -> str:
    return f"{slack_user_id}|{thread_ts}"


def _read() -> dict[str, dict]:
    if not _STORE_PATH.exists():
        return {}
    try:
        return json.loads(_STORE_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def _write(data: dict[str, dict]) -> None:
    _STORE_PATH.write_text(json.dumps(data, indent=2))


def record(slack_user_id: str, thread_ts: str, thread_id: str, question: str) -> None:
    """Remember that `thread_id` is paused waiting on a thread reply to DM `thread_ts`."""
    with _locked():
        data = _read()
        data[_key(slack_user_id, thread_ts)] = {
            "slack_user_id": slack_user_id,
            "thread_ts": thread_ts,
            "thread_id": thread_id,
            "question": question,
            "created_at": time.time(),
            "reminded": False,
        }
        _write(data)


def restore(entry: dict) -> None:
    """Re-insert a claimed entry after a failed resume, preserving its timestamps."""
    with _locked():
        data = _read()
        data[_key(entry["slack_user_id"], entry["thread_ts"])] = entry
        _write(data)


def claim(slack_user_id: str, thread_ts: str | None = None) -> dict | None:
    """Atomically remove and return the matching escalation — the resume "take".

    With `thread_ts`: exact match. Without: the user's sole pending escalation, or
    AmbiguousReply if they have several. Returns None when nothing matches (including
    when a concurrent claimer got there first).
    """
    with _locked():
        data = _read()
        if thread_ts is not None:
            entry = data.pop(_key(slack_user_id, thread_ts), None)
        else:
            keys = [k for k, e in data.items() if e.get("slack_user_id") == slack_user_id]
            if len(keys) > 1:
                raise AmbiguousReply(slack_user_id)
            entry = data.pop(keys[0], None) if keys else None
        if entry is not None:
            _write(data)
        return entry


def find(slack_user_id: str, thread_ts: str) -> dict | None:
    """Return the pending escalation for this user+DM thread, without removing it."""
    with _locked():
        return _read().get(_key(slack_user_id, thread_ts))


def entries_for_user(slack_user_id: str) -> list[dict]:
    """All pending escalations waiting on this user."""
    with _locked():
        return [e for e in _read().values() if e.get("slack_user_id") == slack_user_id]


def all_entries() -> list[dict]:
    """All pending escalations (for the sweeper)."""
    with _locked():
        return list(_read().values())


def mark_reminded(slack_user_id: str, thread_ts: str) -> None:
    with _locked():
        data = _read()
        entry = data.get(_key(slack_user_id, thread_ts))
        if entry is not None:
            entry["reminded"] = True
            _write(data)
