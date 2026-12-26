"""Optional MCP client checks for a running application."""

from contextlib import asynccontextmanager


@asynccontextmanager
async def connect_mcp(url: str, *, bearer: str | None = None):
    """Use only the caller-supplied MCP identity. Never retry a tool call."""
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    async with httpx2.AsyncClient(
        headers=headers, follow_redirects=False, trust_env=False, timeout=30
    ) as http:
        transport = streamable_http_client(url, http_client=http)
        async with Client(transport, cache=None) as client:
            yield client
