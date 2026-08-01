# context-engine

A LangGraph **planning agent** that sits between [Unblocked](https://getunblocked.com) (institutional
context) and **Claude Code** (execution). It turns a feature request into a researched, per-repo
implementation plan and hands it to an engineer's local Claude Code session.

```
frame → research ⇄ assess → (escalate_slack → await_human → resume → assess)* → write_plan → END
```

- **research** asks Unblocked (`context_research`) the questions an engineer must answer first.
- **assess** judges whether we can plan, should re-ask Unblocked, or must ask a human.
- **escalate_slack** DMs the owning person and pauses until they reply.
- **write_plan** synthesizes the plan (with cited sources + a "when stuck, ask Unblocked" block).

The Anthropic API is used for **planning only**. The plan is executed on the engineer's **local
Claude Code** (no API for execution).

## Quickstart (demo)

```bash
uv sync
cp .env.example .env        # fill ANTHROPIC_API_KEY, SLACK_* tokens, Unblocked paths
langgraph dev               # planner at http://localhost:2024
python slack_listener.py    # (separate shell) Socket-Mode inbound for escalation replies
```

Then, from a Claude Code session in a target repo, use the `/plan-feature` skill
(`skills/plan-feature/`) to describe what you want built.

## Docs

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — end-to-end design, nodes, escalation/resume, demo vs. Platform.
- [`docs/DISTRIBUTION.md`](docs/DISTRIBUTION.md) — how plans reach local Claude Code, company rollout, Platform cutover.

## Layout

```
src/context_engine/
  graph.py            # the planner StateGraph (frame/research/assess/escalate/write_plan)
  llm.py              # Anthropic planning LLM
  unblocked.py        # Unblocked MCP tools (stdio demo / hosted Platform)
  slack_owner.py      # owner resolution + DM (DMs only)
  slack_app.py        # shared Bolt app + DM handler
  resume.py           # resume a paused run from a Slack reply
  server.py           # FastAPI app (Slack /events) — mounted by langgraph.json on Platform
  escalation_store.py # pending {slack_user -> thread} map
  settings.py
slack_listener.py     # demo-only Socket-Mode inbound
skills/plan-feature/  # the Claude Code skill (trigger + delivery)
langgraph.json        # graph + http app registration
```

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for
copyright information.
