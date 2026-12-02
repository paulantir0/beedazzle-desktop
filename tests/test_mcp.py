import asyncio
import os
import sys
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from beedazzle import save_lab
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
            assert len(tools.tools) == 14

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
            binary = library.import_file(Path(__file__).parent / "fixtures/labels.dll")
            dispatch = (await call("list_shortcuts", artifact_id=binary["id"]))["items"][0]
            assert (await call("explain_app_behavior", artifact_id=binary["id"]))[
                "menu_matched_bindings"
            ] == 2
            edit = {"artifact_id": binary["id"], "binding_id": dispatch["id"], "shortcut": "F8"}
            conflict = await client.call_tool("preview_shortcut_remap", {**edit, "shortcut": "Ctrl+K"})
            assert conflict.is_error and "already assigned" in conflict.content[0].text
            planned = await call("preview_shortcut_remap", **edit)
            actual = await call("save_shortcut_copy", **edit)
            assert actual["artifact"]["id"] == planned["sha256"]
            assert not (await call("save_lab_status"))["ready"]
            if archive := os.environ.get("BEEDAZZLE_TEST_EDITOR"):
                library.import_file(archive)
                assert (await call("save_lab_status"))["ready"]
                observed = await call(
                    "test_save_behavior",
                    trim_trailing_spaces=True,
                    ensure_final_newline=True,
                    samples=["  \n\t\n", "one\t \nβ  "],
                )
                report = observed["report"]
                assert report["verified"] and report["saves_observed"] == 30
                assert report["outputs"]["defaults"][-2] == "  \n\t\n"
                assert report["outputs"]["replay"][-1] == "one\nβ\n"
                assert report["default_rules_matching_observations"] == ["preserve"]
                assert report["runtime_sha256"] == save_lab.runtime()["sha256"]
                print("Sublime build", report["build"], "observed", report["saves_observed"], "saves")

    asyncio.run(exercise())
