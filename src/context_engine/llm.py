"""Planning LLM factory — direct Anthropic API.

Planning is the ONLY place the Anthropic API is used. Plan *execution* runs on the
engineer's local Claude Code session and never calls the API.

Two tiers:
- "plan" (default) — the strong model, for plan synthesis and plan verification.
- "fast" — a cheaper model for framing, assessment, findings compression and owner
  extraction, where decomposition/classification quality is not the bottleneck.
"""

from __future__ import annotations

from typing import Literal

from langchain_anthropic import ChatAnthropic

from .settings import FAST_MODEL, MODEL


def get_llm(tier: Literal["plan", "fast"] = "plan") -> ChatAnthropic:
    """Return the planning LLM for the given tier. Reads ANTHROPIC_API_KEY from env.

    max_tokens must be raised from the LangChain default (which silently truncates long
    plans mid-sentence — caught by verify_plan in testing). Note: newer Opus models reject
    the `temperature` parameter, so we don't set it.
    """
    if tier == "plan":
        return ChatAnthropic(model=MODEL, max_tokens=16384)
    return ChatAnthropic(model=FAST_MODEL, max_tokens=8192)
