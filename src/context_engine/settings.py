"""Central settings, loaded from the environment (.env via langgraph.json / dotenv)."""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

# Planning models — direct Anthropic API. Execution never touches the API (local Claude Code).
# MODEL writes/verifies the plan (quality-critical); FAST_MODEL handles framing, assessment,
# compression and owner extraction (cheap classification/decomposition work).
MODEL = os.environ.get("PLANNER_MODEL", "claude-opus-4-8")
FAST_MODEL = os.environ.get("PLANNER_FAST_MODEL", "claude-sonnet-4-6")

# Safety valve: stop re-asking Unblocked forever before escalating to a human.
MAX_RESEARCH_ROUNDS = int(os.environ.get("MAX_RESEARCH_ROUNDS", "6"))

# Findings context budget. Beyond this, older findings are LLM-compressed into a digest
# (URLs preserved) instead of being blindly truncated mid-citation.
FINDINGS_BUDGET_CHARS = int(os.environ.get("FINDINGS_BUDGET_CHARS", "24000"))
KEEP_RECENT_FINDINGS = int(os.environ.get("KEEP_RECENT_FINDINGS", "4"))

# Escalation lifecycle: remind the owner once after REMIND_AFTER seconds; after TIMEOUT
# seconds resume the run with an explicit "no answer — plan with stated assumptions".
ESCALATION_REMIND_AFTER_S = int(os.environ.get("ESCALATION_REMIND_AFTER_S", str(4 * 3600)))
ESCALATION_TIMEOUT_S = int(os.environ.get("ESCALATION_TIMEOUT_S", str(24 * 3600)))

# Where the graph is reachable (used by the Slack resume helper and the skill).
LANGGRAPH_URL = os.environ.get("LANGGRAPH_URL", "http://localhost:2024")
PLANNER_GRAPH_ID = "planner"

# Slack (DMs only).
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN", "")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN", "")
SLACK_SIGNING_SECRET = os.environ.get("SLACK_SIGNING_SECRET", "")

# Unblocked MCP transport. If UNBLOCKED_MCP_URL is set we use the hosted (Platform) endpoint;
# otherwise we launch the local desktop-app stdio server (demo).
UNBLOCKED_MCP_URL = os.environ.get("UNBLOCKED_MCP_URL", "")
UNBLOCKED_MCP_NODE = os.environ.get("UNBLOCKED_MCP_NODE")
UNBLOCKED_MCP_SERVER = os.environ.get(
    "UNBLOCKED_MCP_SERVER", "/Applications/Unblocked.app/Contents/Resources/cli/server.js"
)
UNBLOCKED_MCP_CLIENT = os.environ.get("UNBLOCKED_MCP_CLIENT", "mcpContextEngine")
