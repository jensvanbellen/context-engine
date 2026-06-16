"""
LangGraph planning agent that sits between Unblocked and Claude Code.

Flow:
  frame → research ⇄ assess → (escalate_slack → wait_for_human → assess)* → write_plan → handoff

- research:        calls Unblocked MCP (context_research / context_get_urls) as LangChain tools
- assess:          LLM judge decides sufficient / re-ask Unblocked / escalate to a human
- escalate_slack:  finds the owning Slack user (from citations), DMs them, interrupts the graph
- wait_for_human:  resumes when the Slack reply arrives, folds it into findings
- write_plan:      synthesizes a per-repo implementation plan
- handoff:         writes plan.md and invokes Claude Code headless

Deps:
  pip install langgraph langchain-mcp-adapters langchain-anthropic slack_sdk
Env:
  ANTHROPIC_API_KEY, SLACK_BOT_TOKEN
Unblocked MCP is launched as a stdio server by the Unblocked CLI
(`curl -fsSL https://getunblocked.com/install-mcp.sh | bash` installs it).
"""

from __future__ import annotations

import asyncio
import json
import operator
import os
import subprocess
from typing import Annotated, Literal, TypedDict

from langchain_anthropic import ChatAnthropic
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from slack_sdk import WebClient

MODEL = "claude-opus-4-6"
MAX_RESEARCH_ROUNDS = 6


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #
class PlanState(TypedDict, total=False):
    feature_request: str
    repos: list[str]                       # repos the feature touches (from your dep graph)
    open_questions: list[str]              # what we still need answered
    findings: Annotated[list[dict], operator.add]  # [{q, answer, citations:[...]}], append-only
    rounds: int
    verdict: Literal["sufficient", "reask", "escalate"]
    escalation: dict                       # {question, slack_user_id, slack_channel}
    human_answers: Annotated[list[dict], operator.add]
    plan: str


# --------------------------------------------------------------------------- #
# Unblocked MCP tools  -> LangChain tools
# --------------------------------------------------------------------------- #
async def load_unblocked_tools():
    client = MultiServerMCPClient(
        {
            "unblocked": {
                # Unblocked CLI ships the MCP server over stdio.
                "command": "unblocked",
                "args": ["mcp", "serve"],   # confirm exact subcommand from `unblocked --help`
                "transport": "stdio",
            }
            # To run the Onyx prong instead, swap this block for Onyx's MCP server.
            # The graph below is substrate-agnostic.
        }
    )
    tools = await client.get_tools()       # exposes context_research, context_get_urls
    return {t.name: t for t in tools}


llm = ChatAnthropic(model=MODEL, temperature=0)
slack = WebClient(token=os.environ.get("SLACK_BOT_TOKEN", ""))


# --------------------------------------------------------------------------- #
# Nodes
# --------------------------------------------------------------------------- #
async def frame(state: PlanState) -> PlanState:
    """Decompose the feature request into concrete sub-questions to research."""
    prompt = (
        "Break this feature into the specific questions an engineer must answer "
        "before implementing it across the given repos. Return a JSON list of questions.\n\n"
        f"Feature: {state['feature_request']}\nRepos: {state.get('repos', [])}"
    )
    resp = await llm.ainvoke(prompt)
    try:
        questions = json.loads(resp.content)
    except json.JSONDecodeError:
        questions = [resp.content]
    return {"open_questions": questions, "rounds": 0}


async def research(state: PlanState, tools: dict) -> PlanState:
    """Ask Unblocked each open question; collect synthesized answers + citations."""
    context_research = tools["context_research"]
    new_findings = []
    for q in state["open_questions"]:
        result = await context_research.ainvoke({"query": q})  # synthesized answer + citations
        new_findings.append({"q": q, "answer": result})
    return {"findings": new_findings, "rounds": state["rounds"] + 1}


async def assess(state: PlanState) -> PlanState:
    """LLM judge: do we have enough to plan? If not, can Unblocked answer, or must a human?"""
    prompt = (
        "You are deciding whether we can write an implementation plan.\n"
        f"Feature: {state['feature_request']}\n"
        f"Findings so far: {json.dumps(state['findings'])[:8000]}\n"
        f"Human answers: {json.dumps(state.get('human_answers', []))}\n\n"
        "Respond as JSON: {verdict: 'sufficient'|'reask'|'escalate', "
        "open_questions: [..],  # remaining gaps if reask/escalate\n"
        "escalation: {question, who}  # only if escalate: the single blocking question "
        "and a hint at who would know (team/person/area)}"
    )
    raw = (await llm.ainvoke(prompt)).content
    try:
        out = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"assess node: LLM returned non-JSON response: {raw[:200]}") from exc
    # Safety valve: stop re-asking Unblocked forever.
    if out["verdict"] == "reask" and state["rounds"] >= MAX_RESEARCH_ROUNDS:
        out["verdict"] = "escalate"
    update: PlanState = {"verdict": out["verdict"]}
    if out["verdict"] in ("reask", "escalate"):
        update["open_questions"] = out.get("open_questions", [])
    if out["verdict"] == "escalate":
        update["escalation"] = out["escalation"]
    return update


async def escalate_slack(state: PlanState, tools: dict) -> PlanState:
    """Identify the owning Slack user from citations, DM them, then pause the graph."""
    esc = state["escalation"]

    # Find the owner. First try the citations already gathered (Slack threads carry authors);
    # otherwise ask Unblocked directly.
    owner = _owner_from_citations(state["findings"], esc["who"])
    if not owner:
        ans = await tools["context_research"].ainvoke(
            {"query": f"Who is the best person to ask about: {esc['question']}? "
                      f"Return their Slack handle or name."}
        )
        owner = _parse_owner(ans)

    user_id = _resolve_slack_user_id(owner)     # slack.users_lookupByEmail / users_list
    slack.chat_postMessage(
        channel=user_id,
        text=(f":wave: Working on *{state['feature_request']}* and hit a gap I can't answer "
              f"from our docs/code/Slack:\n\n> {esc['question']}\n\n"
              f"Could you point me in the right direction? Reply here and I'll fold it in."),
    )

    # Human-in-the-loop: pause until a reply is delivered back into the graph.
    reply = interrupt({"awaiting_reply_from": user_id, "question": esc["question"]})
    return {"human_answers": [{"q": esc["question"], "answer": reply}]}


async def write_plan(state: PlanState) -> PlanState:
    """Synthesize the full per-repo implementation plan from everything gathered."""
    prompt = (
        "Write a precise, per-repo implementation plan for this feature. "
        "Order steps by dependency. Cite the sources (PRs/docs/Slack) behind each decision.\n\n"
        f"Feature: {state['feature_request']}\nRepos: {state.get('repos', [])}\n"
        f"Findings: {json.dumps(state['findings'])[:12000]}\n"
        f"Human input: {json.dumps(state.get('human_answers', []))}"
    )
    return {"plan": (await llm.ainvoke(prompt)).content}


def handoff(state: PlanState) -> PlanState:
    """Write the plan and kick off Claude Code in headless mode against it."""
    with open("plan.md", "w") as f:
        f.write(state["plan"])
    subprocess.run(
        ["claude", "-p", "Implement the feature described in plan.md across the listed repos. "
                          "Open a draft PR per repo. Run tests and self-correct on failure."],
        check=False,
    )
    return {}


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #
def route(state: PlanState) -> Literal["research", "escalate_slack", "write_plan"]:
    return {"reask": "research", "escalate": "escalate_slack", "sufficient": "write_plan"}[
        state["verdict"]
    ]


# --------------------------------------------------------------------------- #
# Build the graph
# --------------------------------------------------------------------------- #
async def build_graph():
    tools = await load_unblocked_tools()

    g = StateGraph(PlanState)
    g.add_node("frame", frame)
    g.add_node("research", lambda s: research(s, tools))
    g.add_node("assess", assess)
    g.add_node("escalate_slack", lambda s: escalate_slack(s, tools))
    g.add_node("write_plan", write_plan)
    g.add_node("handoff", handoff)

    g.add_edge(START, "frame")
    g.add_edge("frame", "research")
    g.add_edge("research", "assess")
    g.add_conditional_edges("assess", route)
    g.add_edge("escalate_slack", "assess")   # resume → re-assess with the human's answer
    g.add_edge("write_plan", "handoff")
    g.add_edge("handoff", END)

    # Checkpointer is REQUIRED for interrupt()/resume to work.
    return g.compile(checkpointer=MemorySaver())


# --------------------------------------------------------------------------- #
# Helpers (stubs — wire to your data)
# --------------------------------------------------------------------------- #
def _owner_from_citations(findings, hint):    ...  # scan Slack/PR citations for an author
def _parse_owner(answer):                      ...  # pull a handle/name from Unblocked's text
def _resolve_slack_user_id(owner):             ...  # slack.users_lookupByEmail(...)


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
async def main():
    app = await build_graph()
    cfg = {"configurable": {"thread_id": "feature-123"}}

    # First pass — runs until it either finishes or interrupts for a Slack answer.
    result = await app.ainvoke(
        {"feature_request": "Add retry+backoff to the agent's tool-call layer",
         "repos": ["agent-core", "agent-tools", "shared-config"]},
        cfg,
    )

    # When the Slack reply comes in (via your Slack events webhook), resume:
    #   await app.ainvoke(Command(resume="<the human's reply text>"), cfg)

    print(result.get("plan", "<interrupted — awaiting Slack reply>"))


if __name__ == "__main__":
    asyncio.run(main())