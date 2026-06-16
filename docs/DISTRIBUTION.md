# Distribution — getting plans into engineers' local Claude Code

How the planner reaches the company, and why **execution never uses the Anthropic API**.

## The model: one skill, both trigger and delivery

The whole interaction is a single Claude Code skill, `plan-feature` (`skills/plan-feature/`):

1. An engineer, in a Claude Code session inside a target repo, describes a feature.
2. The skill calls the planner over the LangGraph SDK (`run_planner.py`), which runs the
   Unblocked-backed research/assess loop server-side (Anthropic API, planning only).
3. The skill receives the finished plan in the run's state, writes `plan.md` into the working dir,
   and **the same Claude Code session implements it** with its normal tools.

No Slack hand-delivery, no separate CLI, no second `claude` process, no API call for execution.
The plan never leaves the engineer's machine. Execution runs on the engineer's own Claude Code
(their subscription) — zero API spend for building.

```
describe feature ─▶ /plan-feature ─▶ planner (API, planning) ─▶ plan.md ─▶ same session builds it
```

## Why execution stays local

Decided explicitly: the Anthropic API is for **planning only**. Engineers already run Claude Code,
so execution should use it directly. This keeps API cost bounded to planning and means the plan is
implemented in the engineer's real working context, with their local tools and repo state.

## Escalation pauses are transparent

If the planner needs a human (an owner DM'd on Slack), the run pauses and the skill reports the
blocking question and who was asked. The owner's reply resumes the run server-side; the engineer
re-runs the skill with the thread id to pick up the finished plan. Nothing is fabricated in the gap.

## The execution-time Unblocked link (required)

Every machine running the skill **must have the Unblocked MCP configured** in Claude Code (engineers
already connect it globally; optionally add a project `.mcp.json` pointing at the local Unblocked
desktop-app stdio server). This is not optional polish — it is what makes the plan a living document:

- `write_plan` cites the source URLs behind each decision, and
- every plan ends with a **"When stuck, ask Unblocked"** block instructing the executor to call
  `context_research` / `context_get_urls` whenever it is confused, has lost context, or hits context
  bloat — instead of guessing or re-running the whole planner.

The plan is a starting point; Unblocked is the executor's standing fallback for detail it lacks.

## Rolling it out company-wide

- **Skill distribution:** ship `skills/plan-feature/` to engineers' shared `~/.claude/skills`
  (or as a Claude Code plugin / internal marketplace entry). It carries `SKILL.md` + `run_planner.py`.
- **Unblocked:** ensure each engineer has the Unblocked MCP connected (same server they already use).
- **Pointing at the planner:** set `LANGGRAPH_URL`. Demo → `http://localhost:2024`; after deploy →
  the Platform deployment URL. That single env var is the demo→prod switch for consumers.

## Platform cutover (after demos)

Deploying the planner to LangGraph Platform changes only configuration:

1. Deploy the graph (it already ships `langgraph.json` with `http.app` → `server.py`, so the Slack
   `/slack/events` webhook deploys with it).
2. Point Slack's Events API at `https://<deployment>/slack/events`; stop running `slack_listener.py`
   (Socket Mode was the laptop-only shortcut).
3. Set `UNBLOCKED_MCP_URL` to Unblocked's hosted MCP (the desktop-app stdio server doesn't exist on
   the server).
4. Update engineers' `LANGGRAPH_URL` to the deployment.

No graph code changes — the demo-vs-Platform differences are all env/config.
