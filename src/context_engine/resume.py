"""Resume a paused planner run when the escalated Slack user replies — plus the sweeper
that reminds and eventually times out escalations nobody answered.

Shared by both inbound paths (HTTP /events on Platform, Socket Mode for the demo).

Double-resume safety: a human reply and the timeout sweep can race for the same paused
thread. Both go through `store.claim()` — an atomic take under the store's file lock —
so exactly one of them resumes; the loser sees None and walks away. A failed resume
`restore()`s the claimed entry, so a transient API error doesn't orphan the run either.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Literal

from langgraph_sdk import get_client

from . import escalation_store as store
from . import slack_owner
from .settings import (
    ESCALATION_REMIND_AFTER_S,
    ESCALATION_TIMEOUT_S,
    LANGGRAPH_URL,
    PLANNER_GRAPH_ID,
)

LOGGER = logging.getLogger(__name__)

ResumeStatus = Literal["resumed", "ambiguous", "none"]


async def _resume_thread(thread_id: str, value: object) -> None:
    client = get_client(url=LANGGRAPH_URL)
    # Command(resume=...) feeds the value back into the pending interrupt().
    await client.runs.create(thread_id, PLANNER_GRAPH_ID, command={"resume": value})


async def resume_from_reply(
    slack_user_id: str, reply_text: str, thread_ts: str | None = None
) -> ResumeStatus:
    """Route a DM reply back to the paused run it answers.

    Matching: a thread reply maps to the escalation anchored on that thread. A top-level DM
    (no thread) is accepted only when exactly one escalation is pending for the user;
    with several pending we return "ambiguous" so the caller can ask for a thread reply.
    """
    try:
        entry = store.claim(slack_user_id, thread_ts)
    except store.AmbiguousReply:
        return "ambiguous"
    if entry is None:
        return "none"

    try:
        await _resume_thread(entry["thread_id"], reply_text)
    except Exception:
        store.restore(entry)  # don't orphan the run on a transient API failure
        raise
    LOGGER.info("Resumed thread %s from Slack reply by %s", entry["thread_id"], slack_user_id)
    return "resumed"


async def sweep_escalations() -> None:
    """One pass over pending escalations: remind once, then time out.

    Timeout resumes the run with an explicit "no answer" so write_plan proceeds with a
    clearly-stated assumption instead of pausing forever.
    """
    now = time.time()
    for entry in store.all_entries():
        age = now - entry.get("created_at", now)
        user_id, thread_ts = entry["slack_user_id"], entry["thread_ts"]
        try:
            if age >= ESCALATION_TIMEOUT_S:
                # Claim before resuming — a reply arriving right now must not also resume.
                claimed = store.claim(user_id, thread_ts)
                if claimed is None:
                    continue  # a concurrent reply won the race
                try:
                    hours = int(ESCALATION_TIMEOUT_S / 3600)
                    await _resume_thread(
                        claimed["thread_id"],
                        f"(no reply within {hours}h — proceed and state a clear, explicit "
                        f"assumption in the plan for: {claimed['question']})",
                    )
                except Exception:
                    store.restore(claimed)
                    raise
                try:
                    await slack_owner.dm_owner(
                        user_id,
                        "No worries — went ahead with a stated assumption so the plan isn't "
                        "blocked. Feel free to reply anyway and we'll fold it into a revision.",
                        thread_ts=thread_ts,
                    )
                except Exception:  # noqa: BLE001 — resume already succeeded; DM is best-effort
                    LOGGER.warning("Courtesy timeout DM failed for %s|%s", user_id, thread_ts)
                LOGGER.info("Timed out escalation for thread %s", claimed["thread_id"])
            elif age >= ESCALATION_REMIND_AFTER_S and not entry.get("reminded"):
                await slack_owner.dm_owner(
                    user_id,
                    ":hourglass: Gentle nudge — a plan is still paused on the question above. "
                    "Reply in this thread when you get a minute.",
                    thread_ts=thread_ts,
                )
                store.mark_reminded(user_id, thread_ts)
        except Exception:  # noqa: BLE001 — one bad entry must not stop the sweep
            LOGGER.exception("Sweep failed for escalation %s|%s", user_id, thread_ts)


async def sweep_loop(interval_s: int = 600) -> None:
    """Background loop for the demo listener / Platform app startup."""
    while True:
        await sweep_escalations()
        await asyncio.sleep(interval_s)
