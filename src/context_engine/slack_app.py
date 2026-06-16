"""Shared Slack Bolt app (DMs only).

A single AsyncApp + DM handler, reused by both inbound paths:
- server.py wraps it with AsyncSlackRequestHandler for the HTTP /events route (Platform).
- slack_listener.py wraps it with AsyncSocketModeHandler for the demo (no public ingress).

The only thing it does: when an escalated owner replies in a DM, resume their paused run.
Replies are matched per escalation thread (the DM we sent anchors a thread), so one expert
can hold several pending questions at once without cross-talk.
"""

from __future__ import annotations

import logging

from slack_bolt.async_app import AsyncApp

from .resume import resume_from_reply
from .settings import SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET

LOGGER = logging.getLogger(__name__)

# Fallbacks keep construction (and `langgraph dev` importing server.py) working before Slack is
# configured; real values come from the environment at runtime.
slack_app = AsyncApp(
    token=SLACK_BOT_TOKEN or "xoxb-not-configured",
    signing_secret=SLACK_SIGNING_SECRET or "not-configured",
)


@slack_app.event("message")
async def handle_message(event: dict, ack) -> None:
    """Resume the paused planner run when the awaited owner replies in a DM."""
    await ack()
    LOGGER.info(
        "inbound message event: channel_type=%s user=%s subtype=%s bot_id=%s thread_ts=%s",
        event.get("channel_type"), event.get("user"), event.get("subtype"),
        event.get("bot_id"), event.get("thread_ts"),
    )

    # DMs only; ignore bot/own messages and edits.
    if event.get("channel_type") != "im":
        return
    if event.get("bot_id") or event.get("subtype"):
        return

    user_id = event.get("user")
    text = (event.get("text") or "").strip()
    if not user_id or not text:
        return

    status = await resume_from_reply(user_id, text, thread_ts=event.get("thread_ts"))
    # The acknowledgement DMs are best-effort: the resume already happened (or didn't), and
    # a Slack hiccup here must not surface as an unhandled error in Bolt.
    try:
        if status == "resumed":
            await slack_app.client.chat_postMessage(
                channel=user_id,
                thread_ts=event.get("thread_ts"),
                text=":pray: Thanks — folding that into the plan now.",
            )
        elif status == "ambiguous":
            await slack_app.client.chat_postMessage(
                channel=user_id,
                text=(
                    ":thinking_face: You have a few questions pending from me — could you reply "
                    "*in the thread* of the question you're answering, so I match it to the "
                    "right plan?"
                ),
            )
        # status == "none": not a reply to anything we're waiting on — stay silent.
    except Exception:  # noqa: BLE001
        LOGGER.warning("Acknowledgement DM failed for %s (status=%s)", user_id, status)
