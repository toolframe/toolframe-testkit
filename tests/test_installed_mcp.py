"""Optional exercise of the public Streamable HTTP entrance in an owned home."""

import asyncio
import os
import zipfile
from pathlib import Path

import pytest


@pytest.mark.installed_core
def test_reading_list_on_installed_core(request):
    wheels = [
        os.environ.get(name)
        for name in (
            "TOOLFRAME_TESTKIT_MCP_WHEEL",
            "TOOLFRAME_TESTKIT_READING_LIST_WHEEL",
        )
    ]
    if not all(wheels):
        pytest.skip("Supply the MCP provider and reading list example wheels")
    app = request.getfixturevalue("toolframe_application")
    for identifier, wheel in zip(("mcp", "reading-list"), wheels, strict=True):
        app.install_plugin(Path(wheel), plugin_id=identifier, enable=True)
        app.wait_for_plugin(identifier)

    async def exercise():
        async with app.mcp_client() as client:
            (tool,) = (await client.list_tools()).tools
            assert tool.name == "reading-list__list"
            uri = tool.meta["ui"]["resourceUri"]
            assert uri == "ui://reading-list/list.html"
            resources = (await client.list_resources()).resources
            assert uri in {r.uri for r in resources}
            (page,) = (await client.read_resource(uri)).contents
            assert page.mime_type == "text/html;profile=mcp-app"
            with zipfile.ZipFile(wheels[1]) as example:
                assert page.text.encode() == example.read("reading_list/list.html")
            assert "explore" in {p.name for p in (await client.list_prompts()).prompts}
            prompt = await client.get_prompt("explore", {"topic": "oceans"})
            assert "oceans" in prompt.messages[0].content.text
            result = await client.call_tool(tool.name, {})
            assert (
                result.structured_content["books"][0]["title"] in result.content[0].text
            )
            marker = result.meta["testMarker"]
            assert marker not in str(result.structured_content) + str(result.content)

    asyncio.run(exercise())
