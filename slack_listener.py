"""Demo-only Slack inbound via Socket Mode — no public URL needed on a laptop.

Run this alongside `langgraph dev` during the demo:

    python slack_listener.py

It reuses the exact same Bolt app / DM handler as the Platform HTTP path
(src/context_engine/server.py); at deploy time you drop this and Slack posts to
the /slack/events route instead. Same resume logic either way.

Also runs the escalation sweeper: reminds owners who haven't replied, and times out
escalations so a run is never paused forever.

Requires SLACK_APP_TOKEN (xapp-, scope connections:write) in addition to SLACK_BOT_TOKEN.
"""

from __future__ import annotations

import asyncio
import logging

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler

from context_engine.resume import sweep_loop
from context_engine.settings import SLACK_APP_TOKEN
from context_engine.slack_app import slack_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def main() -> None:
    logging.getLogger("context-engine.listener").info("Socket Mode listener starting…")
    sweeper = asyncio.create_task(sweep_loop())
    handler = AsyncSocketModeHandler(slack_app, SLACK_APP_TOKEN)
    try:
        await handler.start_async()
    finally:
        sweeper.cancel()


if __name__ == "__main__":
    asyncio.run(main())
