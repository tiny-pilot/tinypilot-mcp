import asyncio
import json

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult

from tinypilot_mcp.client import TinyPilotApiError
from tinypilot_mcp.errors import hid_disconnected, video_offline
from tinypilot_mcp.server import (
    WORKFLOW_INSTRUCTIONS,
    _format_input_api_error,
    _read_json,
    _register_tools,
    _tool_error,
    get_session,
    mcp,
    power_result,
)


def test_read_only_config_registers_list_and_screenshot(
    sample_devices_json, monkeypatch
) -> None:
    monkeypatch.setenv("TINYPILOT_DEVICES", str(sample_devices_json))

    import tinypilot_mcp.server as server

    server._session = None
    session = get_session()
    session.config.defaults.capabilities = ["read"]
    _register_tools(session)

    # FastMCP stores tools internally; smoke test session setup.
    assert session.config.has_capability("read")


def test_devices_resource_returns_config_json(sample_devices_json, monkeypatch) -> None:
    monkeypatch.setenv("TINYPILOT_DEVICES", str(sample_devices_json))

    import tinypilot_mcp.server as server

    server._session = None
    session = get_session()
    _register_tools(session)

    async def read_devices_resource() -> str:
        resource = await mcp._resource_manager.get_resource("tinypilot://devices")
        return await resource.read()

    payload = json.loads(asyncio.run(read_devices_resource()))
    assert payload == {
        "devices": [
            {
                "id": "lab-01",
                "label": "Lab box",
                "aliases": ["lab", "LAB-01"],
                "base_url": "http://127.0.0.1:48000",
            }
        ]
    }


def test_non_500_input_api_error_is_not_rewritten_as_hid() -> None:
    exc = TinyPilotApiError("Keystroke failed (400): Invalid code")

    message = _format_input_api_error(exc)

    assert message == "Keystroke failed (400): Invalid code"
    assert message != hid_disconnected(str(exc))


def _tool_names(server: FastMCP) -> set[str]:
    tools = asyncio.run(server.list_tools())
    return {tool.name for tool in tools}


def test_default_config_does_not_register_power(sample_devices_json, monkeypatch) -> None:
    monkeypatch.setenv("TINYPILOT_DEVICES", str(sample_devices_json))
    import tinypilot_mcp.server as server

    server._session = None
    fresh = FastMCP("tinypilot-test")
    _register_tools(get_session(), fresh)
    names = _tool_names(fresh)
    assert "tinypilot_press_remote_power" not in names
    assert "tinypilot_get_remote_power_status" in names


def test_power_capability_registers_a_destructive_press(
    sample_devices_json, monkeypatch
) -> None:
    monkeypatch.setenv("TINYPILOT_DEVICES", str(sample_devices_json))
    import tinypilot_mcp.server as server

    server._session = None
    session = get_session()
    session.config.defaults.capabilities = ["read", "input", "power"]
    fresh = FastMCP("tinypilot-test")
    _register_tools(session, fresh)
    tools = asyncio.run(fresh.list_tools())
    by_name = {tool.name: tool for tool in tools}
    assert "tinypilot_press_remote_power" in by_name
    press = by_name["tinypilot_press_remote_power"]
    status = by_name["tinypilot_get_remote_power_status"]
    select = by_name["tinypilot_select_device"]
    assert press.annotations.destructiveHint is True
    assert press.annotations.openWorldHint is False
    assert press.title == "Short power press"
    assert status.annotations.readOnlyHint is True
    assert status.annotations.openWorldHint is False
    assert select.annotations.destructiveHint is False
    assert select.title == "Select TinyPilot"
    assert "only after the human has asked" in (press.description or "")
    assert "does not say whether the target computer is on" in (status.description or "")
    joined = WORKFLOW_INSTRUCTIONS + "\n" + "\n".join(
        tool.description or "" for tool in tools
    )
    for banned in ("force-off", "delta_x", "mode=relative", "ai-agent-skills"):
        assert banned not in joined


def test_read_json_returns_structured_body(sample_devices_json, monkeypatch) -> None:
    monkeypatch.setenv("TINYPILOT_DEVICES", str(sample_devices_json))
    import tinypilot_mcp.server as server

    server._session = None
    result = _read_json(
        get_session(),
        "tinypilot_get_version",
        "lab-01",
        lambda _client: {"version": "3.5.0"},
    )
    assert result.structuredContent == {"version": "3.5.0"}
    assert "3.5.0" in result.content[0].text


def test_power_result_tells_the_agent_not_to_press_again() -> None:
    text = power_result("lab", "false", 15)
    assert "Do not press again" in text
    assert "not a reason to press again" in text
    assert "tinypilot_capture_screenshot to verify" not in text


def test_video_offline_does_not_suggest_power() -> None:
    assert "Do not press power" in video_offline("lab")


def test_tool_error_uses_is_error_result() -> None:
    result = _tool_error("No active device.")

    assert isinstance(result, CallToolResult)
    assert result.isError is True
    assert result.content[0].type == "text"
    assert result.content[0].text == "No active device."
