"""Load Unblocked MCP tools (context_research, context_get_urls) as LangChain tools.

Transport is selected from the environment:
- Demo: the local Unblocked desktop-app stdio server (node + server.js).
- Platform: a hosted MCP endpoint (UNBLOCKED_MCP_URL) — no desktop app on the server.

Tools are loaded lazily and cached, so importing the graph stays synchronous (langgraph
dev / Platform import the graph module without an event loop).
"""

from __future__ import annotations

from langchain_mcp_adapters.client import MultiServerMCPClient

from . import settings

_TOOLS_CACHE: dict[str, object] | None = None


def _server_config() -> dict:
    if settings.UNBLOCKED_MCP_URL:
        # Hosted MCP (Platform). Streamable HTTP transport.
        return {
            "unblocked": {
                "url": settings.UNBLOCKED_MCP_URL,
                "transport": "streamable_http",
            }
        }
    # Local desktop-app stdio server (demo).
    return {
        "unblocked": {
            "command": settings.UNBLOCKED_MCP_NODE,
            "args": [settings.UNBLOCKED_MCP_SERVER, "--client", settings.UNBLOCKED_MCP_CLIENT],
            "transport": "stdio",
        }
    }


async def load_unblocked_tools() -> dict[str, object]:
    """Return {tool_name: tool}. Cached after the first call."""
    global _TOOLS_CACHE
    if _TOOLS_CACHE is None:
        client = MultiServerMCPClient(_server_config())
        tools = await client.get_tools()
        _TOOLS_CACHE = {t.name: t for t in tools}
    return _TOOLS_CACHE
