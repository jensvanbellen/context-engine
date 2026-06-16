# Architecture — the context-engine planning agent

The planner sits **between Unblocked and Claude Code**. Unblocked answers *why/who/when* about a
codebase (PRs, docs, Slack, issues, incidents); Claude Code does the *building*. The planner turns a
feature request into a researched, per-repo plan and hands it to a local Claude Code session.

Designed for **LangGraph Platform**. Local `langgraph dev` is the same code with env-swapped
transports — used only for demos.

## Flow

```
frame → research → compress ⇄ assess ─ sufficient → write_plan ⇄ verify_plan → END
            ▲                   │ reask → research
            │                   │ escalate
            │                   ▼
            │             ask_requester ── answered ──▶ assess
            │                   │ "I don't know — ask X"
            │                   ▼
            └─ assess ◀── await_human ◀── escalate_slack (DM owner; no owner → assess)
```

```
engineer ──/plan-feature──▶ run_planner.py ──SDK runs.stream──▶ planner graph
                                                                  │
                frame (repo overview) → research (Unblocked, parallel) → compress ⇄ assess
                                                                  │ escalate
                                                                  ▼
                                 ask_requester ──❓──▶ the engineer (often knows the answer)
                                                                  │ doesn't know
                                                                  ▼
                                                      escalate_slack ── DM ──▶ owner
                                                          record (user, dm_ts) → thread
owner thread-reply ─▶ Slack (events / socket) ─▶ resume.py ─SDK Command(resume)─▶ assess → …
   (sweeper: remind after 4h, timeout after 24h → resume with a stated assumption)
                                                                  │
run_planner.py ◀── state.plan ────────────────────────────────────┘
        └─ writes plans/<slug>.md → THIS Claude Code session implements it (local, no API)
```

## Nodes (`src/context_engine/graph.py`)

| Node | Contract |
|------|----------|
| `frame` | Pull a quick repo overview from Unblocked, then decompose the feature into `open_questions` grounded in real modules/conventions (structured output). |
| `research` | Ask Unblocked every open question **in parallel** (`asyncio.gather`). First round at `effort=high`; re-asks at `medium` with an instruction listing what's already known. Questions are deduped against `asked_questions`. |
| `compress` | When the un-digested findings exceed `FINDINGS_BUDGET_CHARS`, fold the older ones into an LLM digest (every URL preserved verbatim) instead of blind truncation. `findings` stays append-only; `digested_count` tracks what the digest covers. |
| `assess` | LLM judge → `sufficient` \| `reask` \| `escalate`. **Prefers stated assumptions over escalation** — minor gaps become entries in `assumptions` (surfaced in the plan for confirmation). Escalates only when a wrong guess would be destructive/expensive. Safety valve: after `MAX_RESEARCH_ROUNDS` reask flips to escalate. `no_escalate` converts any escalation into an explicit unconfirmed assumption. |
| `ask_requester` | `interrupt()` to the engineer who asked — they're in a live Claude Code session and often know the answer. Resumed with `{"answer": …}` (→ assess) or `{"escalate": true, "who": …}` (→ Slack). Pure interrupt node, no side effects. |
| `escalate_slack` | Resolve the owning expert (LLM extraction over citations, noreply/bot addresses filtered; fallback: ask Unblocked who knows), DM them **with the requester's name and up to 3 context URLs**, record `(user, dm_ts) → thread_id`. **Side-effects only** — runs once per escalation. **If no owner is found, it does not pause** — a fallback answer routes back to assess so the run can't deadlock. |
| `await_human` | `interrupt()` until the thread reply (or sweep timeout) arrives, then fold it into `human_answers`. Isolated from `escalate_slack` because an interrupt node re-executes from the top on resume — the DM/record must live outside it to avoid duplicates. |
| `write_plan` | Synthesize the plan as structured markdown: YAML frontmatter, `## Context`, `## Assumptions` (engineer must confirm), `## Steps` (per-repo, dependency-ordered checkboxes, each decision citing its source URL), `## When stuck, ask Unblocked`. |
| `verify_plan` | LLM critique against the research: citations real, paths not invented, steps ordered and complete. One revision pass max — first failure routes back to `write_plan` with concrete problems; the result then ships with `verification` notes attached. |

State is `PlanState` (TypedDict): `feature_request`, `repos`, `requester`, `no_escalate`,
`open_questions`, append-only `findings` / `asked_questions` / `human_answers` / `assumptions`,
`digest` + `digested_count`, `rounds`, `verdict`, `escalation`, `plan`, `plan_feedback`,
`plan_revisions`, `verification`.

**Why `verify_plan` is terminal:** execution must run on the engineer's local Claude Code, not the
API. The skeleton's server-side `claude -p` was removed. Delivery is the `/plan-feature` skill.

**Model tiers (`llm.py`):** `PLANNER_MODEL` (Opus) writes and verifies the plan;
`PLANNER_FAST_MODEL` (Sonnet) handles framing, assessment, compression and owner extraction.

## Escalation & resume

1. `assess` escalates → `ask_requester` pauses with the **requesting engineer first** (via the
   skill). They answer → straight back to assess; they don't know → `escalate_slack`.
2. `escalate_slack` DMs the owner (requester named, context URLs included, "reply in this
   thread") and records `(slack_user_id, dm_message_ts) → {thread_id, question, created_at}` in
   `escalation_store` — keyed per DM message, so one expert can hold many concurrent questions
   without overwrites. Then `await_human` `interrupt()`s — the run persists and pauses.
3. The owner replies **in the thread**. `slack_app.py` passes `(user, thread_ts)` to
   `resume.py::resume_from_reply`, which matches the exact escalation and issues
   `runs.create(thread_id, "planner", command={"resume": text})`. The store entry is popped
   only **after** the resume call succeeds, so a transient failure can't orphan the run. A
   top-level (non-thread) reply is accepted when it's unambiguous; otherwise the bot asks for a
   thread reply.
4. The **sweeper** (`resume.py::sweep_loop`, started by `slack_listener.py` and `server.py`)
   reminds the owner once after `ESCALATION_REMIND_AFTER_S` and, after `ESCALATION_TIMEOUT_S`,
   resumes the run with an explicit "no answer — proceed with a stated assumption".
5. If no owner can be resolved at all, `escalate_slack` skips the pause entirely and routes back
   to assess with a fallback answer — a run is never paused on an interrupt nothing can resume.

Owner resolution (`slack_owner.py`): LLM extraction over the Unblocked citations (authors of the
most relevant sources; noreply/bot addresses filtered), else ask Unblocked who would know, then
map to a Slack id via `users.lookupByEmail` (fallback: `users.list`).

## Demo vs. Platform — what swaps (config only, no graph-code change)

| Concern | Demo (`langgraph dev`) | Platform |
|---------|------------------------|----------|
| Checkpointer / persistence | In-memory (dev server) | Managed by Platform |
| Slack inbound + sweeper | Socket Mode (`slack_listener.py`, `SLACK_APP_TOKEN`) | HTTP `/slack/events` + lifespan sweeper (`server.py`, signing secret) |
| Unblocked MCP | Local desktop-app stdio server | Hosted MCP (`UNBLOCKED_MCP_URL`) |
| `LANGGRAPH_URL` | `http://localhost:2024` | deployment URL / loopback |

Both Slack paths share one Bolt app + handler (`slack_app.py`); both Unblocked transports are
selected by env in `unblocked.py`. The graph is compiled **without** a checkpointer so the dev
server / Platform inject persistence (required for `interrupt()`/resume).

## Running the demo

```bash
uv sync
cp .env.example .env          # fill ANTHROPIC_API_KEY, SLACK_* , Unblocked paths
langgraph dev                 # serves the planner at http://localhost:2024
python slack_listener.py      # (separate shell) Socket-Mode inbound + escalation sweeper
```
Then invoke `/plan-feature` from a Claude Code session in a target repo.
