# Context Engine — AI Agent Instructions

## What This Is

A **LangGraph planning agent** that turns a natural-language feature request into a per-repo implementation plan. It autonomously researches institutional context (PRs, docs, Slack, code history) via [Unblocked](https://unblocked.engineering), asks clarifying questions when needed, escalates to human experts over Slack when it's genuinely stuck, and produces a verified markdown plan.

**Execution is NOT part of this graph.** The plan is handed to the engineer's local Claude Code via the `/plan-feature` skill — no Anthropic API calls happen during implementation.

## Development Commands

```bash
uv sync                    # Install dependencies
uv run langgraph dev       # Start local dev server (http://localhost:2024)
uvx ruff format --check .  # Check formatting
uvx ruff check .           # Run linter
uvx ruff format .          # Format
uvx ruff check --fix .     # Auto-fix lint issues
```

The dev server mounts `langgraph.json` — it injects persistence automatically, which is what makes `interrupt()`/resume work. Do NOT add a checkpointer manually.

## Graph Architecture

```
frame → research → compress → assess
          ▲                     │ reask → research
          │                     │ sufficient → write_plan ⇄ verify_plan → END
          │                     │ escalate
          │                     ▼
          │               ask_requester ── answered ──▶ assess
          │                     │ escalate
          │                     ▼
          └── assess ◀── await_human ◀── escalate_slack
```

| Node | Role |
|---|---|
| `frame` | Repo overview via Unblocked, decompose into research questions |
| `research` | Ask Unblocked in parallel; first round at `high` effort, re-asks at `medium` with known-context hint |
| `compress` | LLM-compress older findings into a digest (URLs preserved) when over `FINDINGS_BUDGET_CHARS` — never truncate blindly |
| `assess` | LLM judge: `sufficient` / `reask` / `escalate`; prefers explicit assumptions over escalation |
| `ask_requester` | `interrupt()` — ask the engineer first; they're already in a live session |
| `escalate_slack` | Resolve owner, DM them, record `(user_id, ts, thread_id)` — **side-effects only, no interrupt** |
| `await_human` | `interrupt()` — pause until Slack reply or sweep timeout |
| `write_plan` | Synthesize per-repo plan as structured markdown |
| `verify_plan` | Critique the plan against findings; one revision pass max |

### Key Design Decisions

**Why `escalate_slack` and `await_human` are separate nodes:**
LangGraph re-executes the full node on resume (that's how `interrupt()` delivers the reply). Keeping the DM + record in a separate node ensures they happen exactly once per escalation — not once per resume.

**Why the graph compiles without a checkpointer:**
`build_graph().compile()` has no checkpointer argument. LangGraph dev server and Platform inject persistence. Adding one manually would double-persist and break resume.

**Fallback over deadlock:** If no owner can be found (or the DM/record fails), the escalation never pauses the run. Instead it inserts an explicit "no owner — plan with stated assumption" answer and falls back to `assess`. A run that pauses with nobody to resume it is a silent deadlock.

**Safety valve:** `MAX_RESEARCH_ROUNDS` (default 6) stops infinite `reask` loops before escalating.

## Prompt Injection Defense

Findings come from indexed PRs, docs, and Slack — content we don't control. Every prompt that interpolates findings uses the `_UNTRUSTED_NOTE` constant and fences content in `<research_findings>` / `<repo_overview>` tags. The plan these findings shape gets executed by an engineer's Claude Code, making the injection surface real (if unlikely).

Never remove `_UNTRUSTED_NOTE` from node prompts. Never interpolate raw findings without the fence tags.

## Environment Variables

Configured via `.env` (loaded by `langgraph.json`). Key settings in `src/context_engine/settings.py`:

| Variable | Default | Purpose |
|---|---|---|
| `PLANNER_MODEL` | `claude-opus-4-8` | Plan writing + verification (quality-critical) |
| `PLANNER_FAST_MODEL` | `claude-sonnet-4-6` | Framing, assessment, compression (cheap classification) |
| `MAX_RESEARCH_ROUNDS` | `6` | Unblocked re-ask limit before escalation |
| `FINDINGS_BUDGET_CHARS` | `24000` | Trigger threshold for compress node |
| `ESCALATION_TIMEOUT_S` | `86400` | After 24h resume with stated assumption |
| `LANGGRAPH_URL` | `http://localhost:2024` | Graph endpoint (used by skill + Slack resume) |
| `UNBLOCKED_MCP_URL` | `` | Hosted endpoint; if empty, launches local desktop app stdio server |

See `.env.example` for required values.

## Repository Structure

```
src/context_engine/
├── graph.py           # StateGraph definition — the planner logic
├── settings.py        # Central env-based config
├── llm.py             # Anthropic client helpers (get_llm, get_llm("fast"))
├── unblocked.py       # Loads Unblocked MCP tools (stdio or hosted)
├── slack_app.py       # Slack Bolt app (receives incoming DM replies)
├── slack_owner.py     # Owner resolution + DM helper
├── escalation_store.py # Tracks open escalations (user_id, ts, thread_id)
├── resume.py          # Sweep: reminds + times out open escalations
└── server.py          # FastAPI app (mounted by langgraph.json http.app)

skills/plan-feature/   # Claude Code /plan-feature skill
planner_agent_skeleton.py  # Standalone annotated skeleton — NOT the production graph
slack_listener.py      # Entry point for Bolt socket-mode listener
```

## `planner_agent_skeleton.py`

This is a **standalone annotated skeleton** showing the planner pattern for reference. It is NOT the production graph — `src/context_engine/graph.py` is. The skeleton simplifies several nodes to illustrate structure; it does not run `interrupt()` or connect to Slack.

## Code Quality Standards

- Formatter and linter: **Ruff** (config in `pyproject.toml`)
- No bare `json.loads()` on LLM output — always use `with_structured_output()` or wrap with try/except
- Nodes must be side-effect-free if they contain `interrupt()` — see escalation split above
- `async def` throughout (LangGraph runs nodes in asyncio)
- Structured-output Pydantic models live alongside graph nodes in `graph.py` for discoverability

## Common Troubleshooting

**`interrupt()` not working locally:** Make sure you're running `uv run langgraph dev`, not invoking the graph directly. Persistence (checkpointer) must be injected by the server.

**Unblocked returns empty results:** Check `UNBLOCKED_MCP_URL` vs local server. For the local Unblocked desktop app, the stdio server must be running (`/Applications/Unblocked.app/…/server.js`).

**Graph state not accumulating findings:** `findings` uses `Annotated[list[dict], operator.add]` — it is append-only across nodes. Never overwrite the full list; always return `{"findings": [new_item]}`.
