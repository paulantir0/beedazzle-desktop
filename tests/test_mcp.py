import asyncio
import os
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from beedazzle.library import Library


def test_agent_roundtrip(tmp_path):
    library = Library(tmp_path)
    src = library.add_demo()
    packaged = os.environ.get("BEEDAZZLE_TEST_SERVER")
    config = StdioServerParameters(
        command=packaged or sys.executable,
        args=[] if packaged else ["-m", "beedazzle.server"],
        env=dict(os.environ, BEEDAZZLE_LIBRARY=str(tmp_path)),
    )

    async def exercise():
        async with stdio_client(config) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = await client.list_tools()
            assert len(tools.tools) == 8

            async def call(tool, **args):
                response = await client.call_tool(tool, args)
                assert not response.is_error, response.content
                return response.structured_content

            assert (await call("list_artifacts"))["items"][0]["id"] == src["id"]
            assert (await call("inspect_artifact", artifact_id=src["id"]))["format"] == "GNU MO"
            assert (await call("find_strings", artifact_id=src["id"], query="Archive"))["items"]
            assert (await call("list_symbols", artifact_id=src["id"]))["items"] == []
            first = (await call("list_resources", artifact_id=src["id"]))["items"][0]
            params = {"artifact_id": src["id"], "resource_id": first["id"], "value": "New label"}
            preview = await call("preview_resource_edit", **params)
            edited = (await call("save_resource_copy", **params))["artifact"]
            assert edited["id"] == preview["sha256"]
            difference = await call("compare_artifacts", before_id=src["id"], after_id=edited["id"])
            assert not difference["identical"]
            assert difference["resource_change_count"] == 1
            assert (await client.call_tool("inspect_artifact", {"artifact_id": "/outside"})).is_error
            assert len(library.list()["items"]) == 2

    asyncio.run(exercise())
