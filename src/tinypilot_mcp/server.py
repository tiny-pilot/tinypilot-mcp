from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, Field

from tinypilot_mcp.action_log import log_action
from tinypilot_mcp.client import (
    StreamState,
    TinyPilotApiError,
    TinyPilotClient,
    TinyPilotOfflineError,
)
from tinypilot_mcp.config import load_config
from tinypilot_mcp.coords import format_coord_summary, pixel_to_relative
from tinypilot_mcp.errors import hid_disconnected, video_offline
from tinypilot_mcp.session import Session
from tinypilot_mcp.tools.annotations import READ_ONLY, SELECT, WRITE

WORKFLOW_INSTRUCTIONS = """\
TinyPilot KVM automation. Use screenshot → act → verify on every step.

1. Call tinypilot_list_devices. Before any input, call tinypilot_select_device if that tool is present. Read tools take device_id themselves. If select is absent, this server has no keyboard, mouse, or paste.
2. Read the target screen only with tinypilot_capture_screenshot. The newest screenshot is the screen. Name only what is visible in it. Do not invent a taskbar, menu, or control that is not in the image. tinypilot_get_stream_state is online or offline, and the pixel size. It is not a picture of the screen.
3. Prefer paste or a keystroke. Mouse is absolute. Coordinates are fractions of the screenshot, from 0.0 to 1.0, origin top-left. A number above 1 is a pixel of the video frame. Hosts shrink the image, so pixels measured on the resized image miss the real screen.
4. Click with tinypilot_click. One call moves, presses, and releases. Do not screenshot during that call. tinypilot_mouse_event is for a move, a drag, or a scroll. Scroll amounts are -1, 0, or 1. A later move while the button is still down drags. After paste, after a keystroke, and after a click, screenshot before the next input.
5. Version, network, video settings, latest release, update status, and LAN monitor describe the TinyPilot box. They do not show the target screen and they do not change the box. tinypilot_get_remote_power_status reports whether a TinyPilot Remote Power Switch is connected (available). It does not say whether the target computer is on, and it does not press.
6. If tinypilot_press_remote_power is present, call it only after the human has asked to power that computer on or off. Do not call it because video is offline or a screenshot is black. It sends one short press on the Remote Power Switch, the same as a short press of the computer's power button, then polls for up to 15 seconds. On a running computer that usually asks the operating system to shut down. On a computer that is off, it turns it on. When it returns, follow its text. Do not call it again because the screen is black. If the tool is absent, this server cannot press the power button.
7. This server cannot apply video settings, start a firmware update, or hold the power button.
"""

VERIFY_NEXT = (
    "Next: call tinypilot_capture_screenshot to verify before sending more input."
)

mcp = FastMCP("tinypilot", instructions=WORKFLOW_INSTRUCTIONS)
_session: Session | None = None


def get_session() -> Session:
    global _session
    if _session is None:
        _session = Session(load_config())
    return _session


class SelectDeviceInput(BaseModel):
    device_id: str = Field(description="Device id from tinypilot_list_devices")


class DeviceOverride(BaseModel):
    device_id: str | None = Field(
        default=None,
        description=(
            "Target device id. Uses active device from tinypilot_select_device if omitted."
        ),
    )


class PasteInput(DeviceOverride):
    text: str = Field(description="Text to paste as keystrokes")
    language: str = Field(
        default="en-US",
        description="Target keyboard layout: en-US, en-GB, or de-DE. Not the language of the words.",
    )


class KeystrokeInput(DeviceOverride):
    code: str = Field(
        description=(
            "KeyboardEvent code such as KeyA, Digit1, Enter, F11, or ArrowDown. "
            "Ctrl+Alt+Delete is code Delete with ctrlLeft and altLeft."
        )
    )
    ctrlLeft: bool = False
    ctrlRight: bool = False
    altLeft: bool = False
    altRight: bool = False
    shiftLeft: bool = False
    shiftRight: bool = False
    metaLeft: bool = False
    metaRight: bool = False


class MouseInput(DeviceOverride):
    relativeX: float | None = Field(
        default=None,
        ge=0.0,
        description="X as a fraction 0.0-1.0 of the screenshot, or a video-frame pixel if above 1. Omit if using pixel_x/pixel_y.",
    )
    relativeY: float | None = Field(
        default=None,
        ge=0.0,
        description="Y as a fraction 0.0-1.0 of the screenshot, origin top, or a video-frame pixel if above 1. Omit if using pixel_x/pixel_y.",
    )
    pixel_x: int | None = Field(
        default=None,
        ge=0,
        description="Pixel X from stream resolution (tinypilot_get_stream_state). Use with pixel_y.",
    )
    pixel_y: int | None = Field(
        default=None,
        ge=0,
        description="Pixel Y from stream resolution (tinypilot_get_stream_state). Use with pixel_x.",
    )
    buttons: int = Field(description="MouseEvent.buttons bitmask")
    verticalWheelDelta: int = 0
    horizontalWheelDelta: int = 0


class ClickInput(DeviceOverride):
    relativeX: float | None = Field(
        default=None,
        ge=0.0,
        description="X as a fraction 0.0-1.0 of the screenshot, or a video-frame pixel if above 1.",
    )
    relativeY: float | None = Field(
        default=None,
        ge=0.0,
        description="Y as a fraction 0.0-1.0 of the screenshot, origin top, or a video-frame pixel if above 1.",
    )
    pixel_x: int | None = Field(
        default=None,
        ge=0,
        description="Pixel X of the video frame. Use with pixel_y.",
    )
    pixel_y: int | None = Field(
        default=None,
        ge=0,
        description="Pixel Y of the video frame. Use with pixel_x.",
    )
    button: Literal[1, 2, 4] = Field(
        default=1,
        description="1 is left, 2 is right, 4 is middle.",
    )


class LanMonitorInput(DeviceOverride):
    view: Literal["status", "interfaces", "devices", "device", "events"]
    monitored: bool = Field(
        default=False,
        description="When view is devices, false returns every discovered device and true returns only monitored devices.",
    )
    lan_device_id: str | None = Field(
        default=None,
        description="Id from the devices view. Required when view is device. Optional filter when view is events.",
    )
    limit: int | None = None
    since: str | None = Field(
        default=None,
        description="ISO-8601 timestamp. Only used when view is events.",
    )


def _format_stream_state(state: StreamState, device_id: str) -> str:
    fps = f" captured_fps={state.captured_fps}" if state.captured_fps is not None else ""
    return (
        f"device_id={device_id} online={str(state.online).lower()} "
        f"resolution={state.width}x{state.height}{fps}"
    )


def _resolve_mouse_coords(
    client: TinyPilotClient, mouse_input: MouseInput | ClickInput
) -> tuple[float, float, StreamState | None]:
    has_relative = mouse_input.relativeX is not None and mouse_input.relativeY is not None
    has_pixel = mouse_input.pixel_x is not None and mouse_input.pixel_y is not None
    if has_relative and has_pixel:
        raise ValueError(
            "Provide either relativeX/relativeY or pixel_x/pixel_y, not both."
        )
    if not has_relative and not has_pixel:
        raise ValueError(
            "Missing coordinates. Provide relativeX/relativeY (0.0-1.0) or "
            "pixel_x/pixel_y from tinypilot_get_stream_state."
        )

    if has_pixel:
        assert mouse_input.pixel_x is not None and mouse_input.pixel_y is not None
        state = client.get_stream_state()
        rel_x, rel_y = pixel_to_relative(
            mouse_input.pixel_x, mouse_input.pixel_y, state.width, state.height
        )
        return rel_x, rel_y, state

    assert mouse_input.relativeX is not None and mouse_input.relativeY is not None
    if mouse_input.relativeX > 1.0 or mouse_input.relativeY > 1.0:
        state = client.get_stream_state()
        rel_x, rel_y = pixel_to_relative(
            int(mouse_input.relativeX),
            int(mouse_input.relativeY),
            state.width,
            state.height,
        )
        return rel_x, rel_y, state
    try:
        state = client.get_stream_state()
    except TinyPilotApiError:
        state = None
    return mouse_input.relativeX, mouse_input.relativeY, state


def _read_json(session: Session, tool: str, device_id: str | None, fn):
    try:
        client = session.client(device_id)
        body = fn(client)
    except ValueError as exc:
        message = str(exc)
        log_action(
            session.config.action_log,
            device_id=device_id,
            tool=tool,
            success=False,
            detail=message,
        )
        return _tool_error(message)
    except TinyPilotApiError as exc:
        message = str(exc)
        log_action(
            session.config.action_log,
            device_id=device_id or session.active_device_id,
            tool=tool,
            success=False,
            detail=message,
        )
        return _tool_error(message)
    log_action(
        session.config.action_log,
        device_id=client.device_id,
        tool=tool,
        success=True,
    )
    return _tool_result(json.dumps(body), body)


def _tool_result(text: str, data: dict) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent=data,
    )


def _tool_error(message: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        isError=True,
    )


def _is_hid_error(message: str) -> bool:
    lowered = message.lower()
    return "(500)" in message or "hid" in lowered


def _format_input_api_error(exc: TinyPilotApiError) -> str:
    message = str(exc)
    return hid_disconnected(message) if _is_hid_error(message) else message


def power_result(device_id: str, online: str, seconds: int) -> str:
    return (
        f"Short press sent to the Remote Power Switch on {device_id}. Do not press again.\n"
        "This is the same as a short press of the computer's power button. "
        "On a running computer that usually asks the operating system to shut down. "
        "On a computer that was off, it turns on.\n"
        f"online={online} after {seconds}s.\n"
        "Next: if online, call tinypilot_capture_screenshot once. "
        "If not, call tinypilot_get_stream_state. "
        "If it is still offline after about 2 minutes, tell the human.\n"
        "A black screen or online=false is normal during boot or shutdown. "
        "It is not a failed press and it is not a reason to press again."
    )


def _register_tools(session: Session, server: FastMCP | None = None) -> None:
    target = mcp if server is None else server
    caps = session.config.defaults.capabilities

    @target.resource(
        "tinypilot://devices",
        name="tinypilot_devices",
        description="Configured TinyPilot fleet from local config.",
        mime_type="application/json",
    )
    def tinypilot_devices_resource() -> dict[str, list[dict[str, object]]]:
        return {
            "devices": [
                {
                    "id": device.id,
                    "label": device.label,
                    "aliases": device.aliases,
                    "base_url": device.base_url,
                }
                for device in session.config.devices
            ]
        }

    @target.tool(name="tinypilot_list_devices", title="List TinyPilots", annotations=READ_ONLY)
    def tinypilot_list_devices():
        """List configured devices from local config. Call before tinypilot_select_device."""
        lines = []
        active = session.active_device_id
        for device in session.config.devices:
            mark = " (active)" if device.id == active else ""
            aliases = f" aliases={device.aliases}" if device.aliases else ""
            lines.append(
                f"- {device.id}{mark}: {device.label or device.id} @ {device.base_url}{aliases}"
            )
        log_action(
            session.config.action_log,
            device_id=active,
            tool="tinypilot_list_devices",
            success=True,
        )
        text = "\n".join(lines) if lines else "No devices configured."
        return _tool_result(
            text,
            {
                "devices": [
                    {
                        "id": device.id,
                        "label": device.label or device.id,
                        "base_url": device.base_url,
                        "active": device.id == active,
                    }
                    for device in session.config.devices
                ]
            },
        )

    if "input" in caps:

        @target.tool(
            name="tinypilot_select_device",
            title="Select TinyPilot",
            annotations=SELECT,
        )
        def tinypilot_select_device(input: SelectDeviceInput):
            """Set active device for subsequent calls. Required before any input tool."""
            try:
                device = session.select_device(input.device_id)
            except ValueError as exc:
                log_action(
                    session.config.action_log,
                    device_id=input.device_id,
                    tool="tinypilot_select_device",
                    success=False,
                    detail=str(exc),
                )
                return _tool_error(str(exc))
            message = f"Active device: {device.id} ({device.label or device.id}) @ {device.base_url}"
            log_action(
                session.config.action_log,
                device_id=device.id,
                tool="tinypilot_select_device",
                success=True,
            )
            return _tool_result(
                f"{message} Next: call tinypilot_capture_screenshot to observe the console.",
                {
                    "id": device.id,
                    "label": device.label or device.id,
                    "base_url": device.base_url,
                },
            )

    if "read" in caps:

        @target.tool(
            name="tinypilot_get_stream_state",
            title="Video status",
            annotations=READ_ONLY,
        )
        def tinypilot_get_stream_state(input: DeviceOverride | None = None):
            """Online or offline, and width and height for mouse coordinates. Not a picture of the screen. After a power press, you may poll this for about 2 minutes. If it is still offline, tell the human. Do not press power again."""
            device_id = input.device_id if input else None
            try:
                client = session.client(device_id)
                state = client.get_stream_state()
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=device_id,
                    tool="tinypilot_get_stream_state",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=device_id or session.active_device_id,
                    tool="tinypilot_get_stream_state",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)

            resolved_id = client.device_id
            message = _format_stream_state(state, resolved_id)
            log_action(
                session.config.action_log,
                device_id=resolved_id,
                tool="tinypilot_get_stream_state",
                success=True,
            )
            return _tool_result(
                message,
                {
                    "device_id": resolved_id,
                    "online": state.online,
                    "width": state.width,
                    "height": state.height,
                    "captured_fps": state.captured_fps,
                },
            )

        @target.tool(
            name="tinypilot_capture_screenshot",
            title="Screenshot",
            annotations=READ_ONLY,
        )
        def tinypilot_capture_screenshot(input: DeviceOverride | None = None):
            """JPEG of the target screen. This is the only way to read the UI. Call it before deciding where to click, and after paste, a keystroke, or a mouse button-up."""
            device_id = input.device_id if input else None
            try:
                client = session.client(device_id)
                data, content_type = client.capture_screenshot()
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=device_id,
                    tool="tinypilot_capture_screenshot",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotOfflineError:
                resolved_id = device_id or session.active_device_id or "unknown"
                message = video_offline(resolved_id)
                log_action(
                    session.config.action_log,
                    device_id=resolved_id,
                    tool="tinypilot_capture_screenshot",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=device_id or session.active_device_id,
                    tool="tinypilot_capture_screenshot",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)

            resolved_id = client.device_id
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            output_dir = session.config.output_dir / "screenshots"
            output_dir.mkdir(parents=True, exist_ok=True)
            path = output_dir / f"{resolved_id}-{timestamp}.jpg"
            path.write_bytes(data)
            log_action(
                session.config.action_log,
                device_id=resolved_id,
                tool="tinypilot_capture_screenshot",
                success=True,
                detail=str(path),
            )
            metadata = (
                f"device_id={resolved_id} path={path} captured_at={timestamp} online=true "
                "This JPEG is the current screen. Coordinates are 0.0-1.0 of this frame, "
                "origin top-left. Name only what is visible. Do not invent a control that "
                "is not in the image."
            )
            try:
                state = client.get_stream_state()
                metadata += f" resolution={state.width}x{state.height}"
            except TinyPilotApiError:
                pass
            encoded = base64.standard_b64encode(data).decode("ascii")
            return [
                {"type": "text", "text": metadata},
                {"type": "image", "data": encoded, "mimeType": content_type},
            ]

        @target.tool(name="tinypilot_get_version", title="Pro version", annotations=READ_ONLY)
        def tinypilot_get_version(input: DeviceOverride | None = None):
            """Pro version on the TinyPilot box, not the target screen."""
            device_id = input.device_id if input else None
            return _read_json(session, "tinypilot_get_version", device_id, lambda c: c.version())

        @target.tool(
            name="tinypilot_get_network_status",
            title="Network",
            annotations=READ_ONLY,
        )
        def tinypilot_get_network_status(input: DeviceOverride | None = None):
            """Network interfaces and addresses on the TinyPilot box, not the target screen."""
            device_id = input.device_id if input else None
            return _read_json(
                session, "tinypilot_get_network_status", device_id, lambda c: c.network_status()
            )

        @target.tool(
            name="tinypilot_get_video_settings",
            title="Video settings",
            annotations=READ_ONLY,
        )
        def tinypilot_get_video_settings(input: DeviceOverride | None = None):
            """Saved video settings on the TinyPilot box. This does not change them and it does not show the target screen."""
            device_id = input.device_id if input else None
            return _read_json(
                session,
                "tinypilot_get_video_settings",
                device_id,
                lambda c: c.video_settings(),
            )

        @target.tool(
            name="tinypilot_get_latest_release",
            title="Latest release",
            annotations=READ_ONLY,
        )
        def tinypilot_get_latest_release(input: DeviceOverride | None = None):
            """Latest Pro release the TinyPilot box knows about. This does not show the target screen."""
            device_id = input.device_id if input else None
            return _read_json(
                session, "tinypilot_get_latest_release", device_id, lambda c: c.latest_release()
            )

        @target.tool(
            name="tinypilot_get_update_status",
            title="Update status",
            annotations=READ_ONLY,
        )
        def tinypilot_get_update_status(input: DeviceOverride | None = None):
            """Update status of the TinyPilot box. This does not start an update and it does not show the target screen."""
            device_id = input.device_id if input else None
            return _read_json(
                session, "tinypilot_get_update_status", device_id, lambda c: c.update_status()
            )

        @target.tool(
            name="tinypilot_get_remote_power_status",
            title="Power switch",
            annotations=READ_ONLY,
        )
        def tinypilot_get_remote_power_status(input: DeviceOverride | None = None):
            """Whether a TinyPilot Remote Power Switch is connected. available=true means a switch is attached. It does not say whether the target computer is on. This does not press the button."""
            device_id = input.device_id if input else None
            return _read_json(
                session,
                "tinypilot_get_remote_power_status",
                device_id,
                lambda c: c.remote_power_status(),
            )

        @target.tool(name="tinypilot_lan_monitor", title="LAN monitor", annotations=READ_ONLY)
        def tinypilot_lan_monitor(input: LanMonitorInput):
            """LAN monitor on the TinyPilot box, not the target screen. view is status, interfaces, devices, device, or events. lan_device_id comes from the devices view. monitored=false returns every discovered device. monitored=true returns only monitored devices. since is an ISO-8601 timestamp."""
            return _read_json(
                session,
                "tinypilot_lan_monitor",
                input.device_id,
                lambda c: c.lan_monitor(
                    input.view,
                    monitored=input.monitored,
                    lan_device_id=input.lan_device_id,
                    limit=input.limit,
                    since=input.since,
                ),
            )

    if "input" in caps:

        @target.tool(name="tinypilot_paste_text", title="Paste text", annotations=WRITE)
        def tinypilot_paste_text(input: PasteInput):
            """Type text through the keyboard. language is the target keyboard layout (en-US, en-GB, or de-DE), not the language of the words. A newline in the text presses Enter. The call blocks for about 0.1 seconds per character plus paste_wait_buffer_ms. Keep one paste under 400 characters so it returns before the agent times out. If it times out, do not paste the same text again."""
            resolved_id: str | None = None
            try:
                client = session.client(input.device_id)
                resolved_id = client.device_id
                session.paste_and_wait(
                    input.text,
                    device_id=input.device_id,
                    language=input.language,
                )
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=input.device_id,
                    tool="tinypilot_paste_text",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = _format_input_api_error(exc)
                log_action(
                    session.config.action_log,
                    device_id=resolved_id or input.device_id or session.active_device_id,
                    tool="tinypilot_paste_text",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            log_action(
                session.config.action_log,
                device_id=resolved_id,
                tool="tinypilot_paste_text",
                success=True,
                detail=f"len={len(input.text)}",
            )
            return (
                f"Pasted {len(input.text)} characters to {resolved_id}. {VERIFY_NEXT}"
            )

        @target.tool(name="tinypilot_send_keystroke", title="Send key", annotations=WRITE)
        def tinypilot_send_keystroke(input: KeystrokeInput):
            """One key. code is a KeyboardEvent code such as KeyA, Digit1, Enter, F11, or ArrowDown. Modifiers are the boolean fields. Ctrl+Alt+Delete is code Delete with ctrlLeft and altLeft. Do not send the letter itself or a chord like ctrl+c."""
            payload = input.model_dump(exclude={"device_id"}, exclude_none=True)
            resolved_id: str | None = None
            try:
                client = session.client(input.device_id)
                resolved_id = client.device_id
                client.send_keystroke(payload)
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=input.device_id,
                    tool="tinypilot_send_keystroke",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = _format_input_api_error(exc)
                log_action(
                    session.config.action_log,
                    device_id=resolved_id or input.device_id or session.active_device_id,
                    tool="tinypilot_send_keystroke",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            log_action(
                session.config.action_log,
                device_id=resolved_id,
                tool="tinypilot_send_keystroke",
                success=True,
            )
            return f"Keystroke sent to {resolved_id}. {VERIFY_NEXT}"

        @target.tool(name="tinypilot_click", title="Click", annotations=WRITE)
        def tinypilot_click(input: ClickInput):
            """One click. Prefer relativeX and relativeY as fractions of the screenshot, 0.0 to 1.0, origin top-left. A number above 1 is a pixel of the video frame. button is 1 left, 2 right, or 4 middle. This call moves, presses, and releases. Do not screenshot during the call. Screenshot before you aim and after the click."""
            resolved_id: str | None = None
            try:
                client = session.client(input.device_id)
                resolved_id = client.device_id
                rel_x, rel_y, _state = _resolve_mouse_coords(client, input)
                client.click(rel_x, rel_y, input.button)
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=input.device_id,
                    tool="tinypilot_click",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = _format_input_api_error(exc)
                log_action(
                    session.config.action_log,
                    device_id=resolved_id or input.device_id or session.active_device_id,
                    tool="tinypilot_click",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            log_action(
                session.config.action_log,
                device_id=resolved_id,
                tool="tinypilot_click",
                success=True,
            )
            return (
                f"Clicked {resolved_id} at ({rel_x:.3f}, {rel_y:.3f}) "
                f"button={input.button}. {VERIFY_NEXT}"
            )

        @target.tool(name="tinypilot_mouse_event", title="Move mouse", annotations=WRITE)
        def tinypilot_mouse_event(input: MouseInput):
            """Absolute move, drag, or scroll. For a normal click use tinypilot_click. relativeX and relativeY are fractions of the screenshot, 0.0 to 1.0. A number above 1 is a video-frame pixel. Scroll deltas are -1, 0, or 1. Leaving buttons at 1 and moving again drags."""
            resolved_id: str | None = None
            try:
                client = session.client(input.device_id)
                resolved_id = client.device_id
                rel_x, rel_y, state = _resolve_mouse_coords(client, input)
                payload = {
                    "relativeX": rel_x,
                    "relativeY": rel_y,
                    "buttons": input.buttons,
                    "verticalWheelDelta": input.verticalWheelDelta,
                    "horizontalWheelDelta": input.horizontalWheelDelta,
                    "mode": "absolute",
                }
                client.mouse_event(payload)
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=input.device_id,
                    tool="tinypilot_mouse_event",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = _format_input_api_error(exc)
                log_action(
                    session.config.action_log,
                    device_id=resolved_id or input.device_id or session.active_device_id,
                    tool="tinypilot_mouse_event",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            log_action(
                session.config.action_log,
                device_id=resolved_id,
                tool="tinypilot_mouse_event",
                success=True,
            )
            width = state.width if state else None
            height = state.height if state else None
            coords = format_coord_summary(rel_x, rel_y, width, height)
            return f"Mouse event sent to {resolved_id}. {coords} {VERIFY_NEXT}"

    if "power" in caps:

        @target.tool(
            name="tinypilot_press_remote_power",
            title="Short power press",
            annotations=WRITE,
        )
        def tinypilot_press_remote_power(input: DeviceOverride | None = None):
            """Send one short press on the TinyPilot Remote Power Switch, then watch video for up to 15 seconds. This is the same as a short press of the computer's power button. Call this only after the human has asked to power this computer on or off. On a running computer that usually asks the operating system to shut down. On a computer that is off, this turns it on. Do not call it because video is offline or a screenshot is black. Do not call it again when it returns."""
            device_id = input.device_id if input else None
            try:
                client = session.client(device_id)
                client.press_remote_power()
                online, seconds = client.poll_after_power()
            except ValueError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=device_id,
                    tool="tinypilot_press_remote_power",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            except TinyPilotApiError as exc:
                message = str(exc)
                log_action(
                    session.config.action_log,
                    device_id=device_id or session.active_device_id,
                    tool="tinypilot_press_remote_power",
                    success=False,
                    detail=message,
                )
                return _tool_error(message)
            log_action(
                session.config.action_log,
                device_id=client.device_id,
                tool="tinypilot_press_remote_power",
                success=True,
            )
            text = power_result(client.device_id, online, seconds)
            return _tool_result(
                text,
                {"device_id": client.device_id, "online": online, "seconds": seconds},
            )


def run() -> None:
    session = get_session()
    _register_tools(session)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run()
