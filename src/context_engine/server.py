"""FastAPI app mounted by langgraph.json (http.app) — the Platform inbound path.

Exposes the Slack events webhook so an escalated owner's DM reply resumes the paused run.
This deploys alongside the graph on LangGraph Platform; for the demo, slack_listener.py
(Socket Mode) does the same job without needing a public URL.

Also starts the escalation sweeper (reminders + timeouts) with the app lifespan.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler

from context_engine.resume import sweep_loop
from context_engine.slack_app import slack_app

_handler = AsyncSlackRequestHandler(slack_app)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    sweeper = asyncio.create_task(sweep_loop())
    try:
        yield
    finally:
        sweeper.cancel()


app = FastAPI(title="context-engine custom routes", lifespan=_lifespan)


@app.post("/slack/events")
async def slack_events(request: Request) -> Response:
    """Slack Events API endpoint (URL verification + message events)."""
    return await _handler.handle(request)


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}
