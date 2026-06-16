"""Driver the /plan-feature skill calls: kick off (or check/resume) a planner run, fetch the plan.

Usage:
    # start a new run (streams node-by-node progress)
    python run_planner.py --feature "<request>" [--repos a b c] [--requester "<name/email>"] [--no-escalate]

    # the planner asked the requester a question — answer it, or send it to Slack
    python run_planner.py --thread <thread_id> --answer "<the engineer's answer>"
    python run_planner.py --thread <thread_id> --ask-slack [--who "<better hint at who knows>"]

    # check/fetch a run that is waiting on a Slack reply
    python run_planner.py --thread <thread_id>

On completion it writes plans/<feature-slug>.md and prints the path + plan. On a pause it
prints the blocking question and exactly how to resume.

This talks to the graph over the LangGraph SDK (LANGGRAPH_URL). It does NOT call the
Anthropic API and does NOT execute the plan — execution is the local Claude Code session's job.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from pathlib import Path

from langgraph_sdk import get_client

LANGGRAPH_URL = os.environ.get("LANGGRAPH_URL", "http://localhost:2024")
GRAPH_ID = "planner"
PLANS_DIR = Path("plans")


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "feature"


def _plan_path(feature: str) -> Path:
    PLANS_DIR.mkdir(exist_ok=True)
    base = PLANS_DIR / f"{_slug(feature)}.md"
    if not base.exists():
        return base
    n = 2
    while (p := PLANS_DIR / f"{_slug(feature)}-{n}.md").exists():
        n += 1
    return p


def _pending_interrupt(state: dict) -> dict | None:
    """Return the pending interrupt payload if one exists, else None.

    None does NOT mean "finished" — a run can be pending/in-flight with no interrupt;
    the caller distinguishes via state["next"].
    """
    for task in state.get("tasks", []):
        for intr in task.get("interrupts", []):
            value = intr.get("value")
            if isinstance(value, dict):
                return value
    return None


def _print_pause(payload: dict, thread_id: str) -> None:
    question = payload.get("question", "(unknown question)")
    if payload.get("type") == "ask_requester":
        who = payload.get("who_hint") or "unknown"
        print(
            f"❓ The planner has a question it thinks YOU (the requester) may be able to answer:\n\n"
            f"    {question}\n\n"
            f"(its guess at who else would know: {who})\n\n"
            f"ASK THE USER this question now. Then either:\n"
            f"  - they answered  →  python run_planner.py --thread {thread_id} --answer \"<their answer>\"\n"
            f"  - they don't know →  python run_planner.py --thread {thread_id} --ask-slack [--who \"<hint>\"]\n"
            f"    (this DMs the owning expert on Slack; the run resumes when they reply)"
        )
    else:
        print(
            f"⏸  Run paused — escalated to a human on Slack:\n\n    {question}\n\n"
            f"Once they reply (or the escalation times out), the run resumes automatically.\n"
            f"Re-check with:\n    python run_planner.py --thread {thread_id}"
        )


async def _finish(client, thread_id: str) -> None:
    """Write the plan if the run is done; otherwise report what it's waiting on."""
    state = await client.threads.get_state(thread_id)
    pending = _pending_interrupt(state)
    if pending is not None:
        _print_pause(pending, thread_id)
        return
    if state.get("next"):
        # In flight (or pending) but NOT waiting on a question — don't misreport as paused.
        print(
            f"… Run for thread {thread_id} is still in progress (next: {state['next']}). "
            f"Re-check shortly with:\n    python run_planner.py --thread {thread_id}"
        )
        return

    values = state.get("values") or {}
    plan = values.get("plan")
    if not plan:
        print(f"Run for thread {thread_id} finished without producing a plan — check the server logs.")
        return

    path = _plan_path(values.get("feature_request", "feature"))
    path.write_text(plan)
    print(f"✅ Plan written to {path.resolve()}\n")

    verification = values.get("verification") or {}
    if verification and not verification.get("ok", True):
        print("⚠️  The plan reviewer flagged unresolved problems — read these before implementing:")
        for p in verification.get("problems", []):
            print(f"   - {p}")
        print()
    print(plan)


async def _stream(client, thread_id: str, *, input: dict | None = None, command: dict | None = None) -> None:
    """Run and stream node-by-node progress so the engineer sees what's happening."""
    labels = {
        "frame": "framing the request (repo overview + research questions)",
        "research": "researching via Unblocked",
        "compress": "compressing findings",
        "assess": "assessing whether we can plan yet",
        "ask_requester": "pausing to ask you a question",
        "escalate_slack": "finding the owning expert on Slack",
        "await_human": "waiting on the Slack reply",
        "write_plan": "writing the plan",
        "verify_plan": "verifying the plan",
    }
    async for chunk in client.runs.stream(
        thread_id, GRAPH_ID, input=input, command=command, stream_mode="updates"
    ):
        if chunk.event != "updates" or not isinstance(chunk.data, dict):
            continue
        for node in chunk.data:
            if node == "__interrupt__":
                continue
            print(f"  → {labels.get(node, node)}")


async def start(feature: str, repos: list[str], requester: str, no_escalate: bool) -> None:
    client = get_client(url=LANGGRAPH_URL)
    thread = await client.threads.create()
    thread_id = thread["thread_id"]
    print(f"▶  Started planner run on thread {thread_id}\n")
    await _stream(
        client,
        thread_id,
        input={
            "feature_request": feature,
            "repos": repos,
            "requester": requester,
            "no_escalate": no_escalate,
        },
    )
    print()
    await _finish(client, thread_id)


async def resume(thread_id: str, value: dict) -> None:
    client = get_client(url=LANGGRAPH_URL)
    print(f"▶  Resuming thread {thread_id}\n")
    await _stream(client, thread_id, command={"resume": value})
    print()
    await _finish(client, thread_id)


async def check(thread_id: str) -> None:
    client = get_client(url=LANGGRAPH_URL)
    await _finish(client, thread_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--feature", help="Feature request to plan")
    ap.add_argument("--repos", nargs="*", default=[], help="Repos the feature touches")
    ap.add_argument("--requester", default="", help="Who is asking (name/email) — shown in escalation DMs")
    ap.add_argument("--no-escalate", action="store_true",
                    help="Fast mode: never block on a human; plan with explicit assumptions")
    ap.add_argument("--thread", help="Existing thread id to check or resume")
    resume_action = ap.add_mutually_exclusive_group()
    resume_action.add_argument("--answer", help="The requester's answer to the planner's pending question")
    resume_action.add_argument("--ask-slack", action="store_true",
                               help="The requester doesn't know — escalate the pending question to Slack")
    ap.add_argument("--who", default="", help="Optional better hint at who would know (with --ask-slack)")
    args = ap.parse_args()

    if args.thread and args.answer:
        asyncio.run(resume(args.thread, {"answer": args.answer}))
    elif args.thread and args.ask_slack:
        asyncio.run(resume(args.thread, {"escalate": True, "who": args.who}))
    elif args.thread:
        asyncio.run(check(args.thread))
    elif args.feature:
        asyncio.run(start(args.feature, args.repos, args.requester, args.no_escalate))
    else:
        ap.error("provide --feature to start a run, or --thread to check/resume one")


if __name__ == "__main__":
    main()
