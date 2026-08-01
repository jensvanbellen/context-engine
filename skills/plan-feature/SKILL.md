---
name: plan-feature
description: Turn a feature request into a researched, per-repo implementation plan. Calls the context-engine planning agent (Unblocked-backed research + Slack escalation), writes a slug-named plan under plans/, and hands it to THIS Claude Code session to implement. Trigger when the user describes a feature/change they want built and asks for a plan or to implement it.
license: Apache-2.0
---

# plan-feature

This skill is the single touchpoint for the context-engine planner. It is both the **trigger**
and the **delivery**: it calls the planning agent, receives the finished plan, writes it under
`plans/`, and then the current Claude Code session implements it. Planning uses the Anthropic API
server-side; **execution stays here, in this local session — never via the API.**

## When to use
- The user describes a feature or change and wants it planned and/or implemented.
- The user wants to answer a question the planner asked, or resume/check a paused plan.

## Prerequisites
- The planner graph is reachable at `LANGGRAPH_URL` (demo: `langgraph dev` → `http://localhost:2024`).
- The Unblocked MCP is configured in this session (so you can self-serve context during execution).

## Steps

1. **Gather inputs.** From the user's message, extract:
   - the feature request (one clear paragraph),
   - the repos it touches (if the user didn't say, ask, or infer from the working directory), and
   - who is asking (use their name/email, e.g. from `git config user.email`) — this is shown in
     any escalation DM so experts know who the question is for.

2. **Run the planner.** From the repo root:
   ```bash
   python skills/plan-feature/run_planner.py --feature "<request>" --repos <repo1> <repo2> \
       --requester "<name or email>"
   ```
   It streams progress and blocks until the planner finishes or pauses. If the user wants a
   quick draft and explicitly doesn't want anyone pinged, add `--no-escalate` — the planner
   then never blocks on a human and states its assumptions in the plan instead.

3. **Handle the outcome.**
   - **Plan written** (`✅ Plan written to plans/<slug>.md`): note the printed path, read the
     plan, and proceed to step 4. If the output shows `⚠️ plan reviewer flagged problems`,
     read those notes too and treat the affected steps with extra care.
   - **The planner asks YOU a question** (`❓ ...`): it pauses with the requester first because
     the user often knows the answer — that beats an hours-long Slack round-trip. Ask the user
     the printed question, then:
     ```bash
     # the user answered:
     python skills/plan-feature/run_planner.py --thread <thread_id> --answer "<their answer>"
     # the user doesn't know:
     python skills/plan-feature/run_planner.py --thread <thread_id> --ask-slack --who "<their hint, if any>"
     ```
   - **Paused on Slack** (`⏸ Run paused`): tell the user which question went to whom. The run
     resumes automatically when the expert replies (a reminder is sent after a few hours; after
     the timeout the planner proceeds with a stated assumption). Re-check later with:
     ```bash
     python skills/plan-feature/run_planner.py --thread <thread_id>
     ```
     Do not fabricate the missing information — wait for the plan.

4. **Validate the plan against the working tree.** The planner researched an *index* of the
   code; your checkout may have drifted. Before implementing, check that the files, modules and
   functions the plan references actually exist here (quick Glob/Grep pass). On a mismatch,
   don't guess: call `context_research` / `context_get_urls` on the cited sources to reconcile,
   and note the deviation as you implement.

5. **Confirm the Assumptions section with the user.** The plan lists every assumption the
   planner made. Surface them to the user before (or as) you implement the steps they affect.

6. **Implement the plan in THIS session.** The `## Steps` section is a per-repo checkbox list —
   work through it in order with your normal tools (Edit, Bash, etc.), ticking `- [x]` as you
   complete steps so progress survives a session restart. Do **not** shell out to another
   `claude` process and do **not** call the Anthropic API — you are the executor.

7. **When stuck, ask Unblocked.** The plan ends with a "When stuck, ask Unblocked" section. Honor it:
   if you are confused, have lost context, or a step is underspecified, call the Unblocked MCP tools
   (`context_research` for a question, `context_get_urls` for a cited link) to pull the specific
   detail you need before continuing — rather than guessing or re-running the planner.
