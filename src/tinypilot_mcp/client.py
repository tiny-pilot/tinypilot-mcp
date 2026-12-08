from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass

import httpx

from tinypilot_mcp.config import DefaultsConfig, DeviceConfig
from tinypilot_mcp.errors import invalid_api_key

_LANGUAGES = ("en-US", "en-GB", "de-DE")
POWER_WAIT_SECONDS = 15
POWER_POLL_SECONDS = 2
CLICK_SETTLE_SECONDS = 0.05


class TinyPilotApiError(Exception):
    pass


class TinyPilotOfflineError(TinyPilotApiError):
    pass


class _DeviceError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class _AuthError(_DeviceError):
    pass


class _Unreachable(_DeviceError):
    pass


@dataclass(frozen=True)
class StreamState:
    online: bool
    width: int
    height: int
    captured_fps: int | None = None


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


class TinyPilotClient:
    """One device in the local devices file. Talks to that TinyPilot directly."""

    def __init__(self, device: DeviceConfig, defaults: DefaultsConfig) -> None:
        if not device.api_key:
            raise ValueError("api_key is required")
        if not device.base_url:
            raise ValueError("base_url is required")
        self._device = device
        self._base_url = device.base_url.rstrip("/")
        self._verify = (
            device.verify_ssl if device.verify_ssl is not None else defaults.verify_ssl
        )
        self._timeout = (
            device.timeout_seconds
            if device.timeout_seconds is not None
            else defaults.timeout_seconds
        )
        self._paste_buffer_ms = defaults.paste_wait_buffer_ms

    @property
    def device_id(self) -> str:
        return self._device.id

    def get_stream_state(self) -> StreamState:
        return self._call("Stream state", self._stream_state)

    def capture_screenshot(self) -> tuple[bytes, str]:
        try:
            response = self._send("GET", "/api/v1/screenshot")
        except _DeviceError as exc:
            raise self._fail("Screenshot", exc) from exc
        if response.status_code == 204:
            raise TinyPilotOfflineError("video offline")
        return response.content, "image/jpeg"

    def send_keystroke(self, payload: dict) -> None:
        self._call(
            "Keystroke",
            self._send,
            "POST",
            "/api/v1/keystroke",
            json={
                "code": payload["code"],
                "ctrlLeft": bool(payload.get("ctrlLeft")),
                "ctrlRight": bool(payload.get("ctrlRight")),
                "altLeft": bool(payload.get("altLeft")),
                "altRight": bool(payload.get("altRight")),
                "shiftLeft": bool(payload.get("shiftLeft")),
                "shiftRight": bool(payload.get("shiftRight")),
                "metaLeft": bool(payload.get("metaLeft")),
                "metaRight": bool(payload.get("metaRight")),
            },
        )

    def mouse_event(self, payload: dict) -> None:
        self._call(
            "Mouse event",
            self._send,
            "POST",
            "/api/v1/mouseEvent",
            json={
                "buttons": int(payload.get("buttons", 0)),
                "relativeX": payload["relativeX"],
                "relativeY": payload["relativeY"],
                "verticalWheelDelta": _wheel(payload.get("verticalWheelDelta", 0)),
                "horizontalWheelDelta": _wheel(payload.get("horizontalWheelDelta", 0)),
                "mode": "ABSOLUTE",
            },
        )

    def click(self, x: float, y: float, button: int = 1) -> None:
        if button not in (1, 2, 4):
            raise ValueError("button must be 1, 2, or 4")
        for buttons in (0, button, 0):
            self.mouse_event(
                {
                    "relativeX": x,
                    "relativeY": y,
                    "buttons": buttons,
                    "verticalWheelDelta": 0,
                    "horizontalWheelDelta": 0,
                }
            )
            _sleep(CLICK_SETTLE_SECONDS)

    def paste(self, text: str, language: str = "en-US") -> None:
        if language not in _LANGUAGES:
            raise ValueError("language must be en-US, en-GB, or de-DE")
        self._call(
            "Paste",
            self._send,
            "POST",
            "/api/v1/paste",
            json={"text": text, "language": language},
        )
        # ponytail: the device returns before the keystrokes finish. The sleep
        # is the stand-in. A later device completion signal stays inside paste().
        _sleep((100 * len(text) + self._paste_buffer_ms) / 1000)

    def version(self) -> dict:
        return self._call("Version", self._get_json, "/api/version")

    def network_status(self) -> dict:
        return self._call("Network", self._get_json, "/api/network/status")

    def video_settings(self) -> dict:
        return self._call("Video settings", self._get_json, "/api/settings/video")

    def latest_release(self) -> dict:
        return self._call("Latest release", self._get_json, "/api/latestRelease")

    def update_status(self) -> dict:
        return self._call("Update status", self._get_json, "/api/update")

    def remote_power_status(self) -> dict:
        return self._call(
            "Remote power", self._get_json, "/api/remotePowerSwitch/status"
        )

    def press_remote_power(self) -> None:
        try:
            self._send(
                "POST",
                "/api/remotePowerSwitch/press",
                json={"press": "power"},
            )
        except _AuthError as exc:
            raise self._fail("Remote power", exc) from exc
        except _Unreachable as exc:
            raise TinyPilotApiError(_press_maybe_sent(self.device_id)) from exc
        except _DeviceError as exc:
            if exc.status_code == 404:
                raise TinyPilotApiError(
                    f"No Remote Power Switch is connected to {self.device_id}. Tell the human."
                ) from exc
            if exc.status_code == 409:
                raise TinyPilotApiError(
                    "The switch is busy. Do not press again yet."
                ) from exc
            if exc.status_code is not None and exc.status_code >= 500:
                raise TinyPilotApiError(_press_maybe_sent(self.device_id)) from exc
            raise self._fail("Remote power", exc) from exc

    def poll_after_power(self) -> tuple[str, int]:
        waited = 0
        online = "false"
        while waited < POWER_WAIT_SECONDS:
            step = min(POWER_POLL_SECONDS, POWER_WAIT_SECONDS - waited)
            _sleep(step)
            waited += step
            try:
                state = self.get_stream_state()
            except TinyPilotApiError:
                return "unknown", waited
            if state.online:
                return "true", waited
            online = "false"
        return online, waited

    def lan_monitor(
        self,
        view: str,
        *,
        monitored: bool = False,
        lan_device_id: str | None = None,
        limit: int | None = None,
        since: str | None = None,
    ) -> dict:
        if view == "status":
            return self._call("LAN monitor", self._get_json, "/api/lanMonitor/status")
        if view == "interfaces":
            return self._call(
                "LAN monitor", self._get_json, "/api/lanMonitor/interfaces"
            )
        if view == "devices":
            params = {"monitored": "true"} if monitored else None
            return self._call(
                "LAN monitor",
                self._get_json,
                "/api/lanMonitor/devices",
                params=params,
            )
        if view == "device":
            if not lan_device_id:
                raise ValueError("lan_device_id is required when view is device")
            if lan_device_id in ("", ".", "..") or "/" in lan_device_id:
                raise ValueError("lan_device_id must be a single path segment")
            quoted = urllib.parse.quote(lan_device_id, safe="")
            return self._call(
                "LAN monitor",
                self._get_json,
                f"/api/lanMonitor/devices/{quoted}",
            )
        if view == "events":
            params: dict[str, str] = {}
            if limit is not None:
                params["limit"] = str(limit)
            if lan_device_id is not None:
                params["deviceId"] = lan_device_id
            if since is not None:
                params["since"] = since
            return self._call(
                "LAN monitor",
                self._get_json,
                "/api/lanMonitor/events",
                params=params or None,
            )
        raise ValueError("view must be status, interfaces, devices, device, or events")

    def _stream_state(self) -> StreamState:
        payload = self._get_json("/state")
        if not payload.get("ok"):
            raise _DeviceError("Stream state response missing ok=true")
        source = payload.get("result", {}).get("source", {})
        resolution = source.get("resolution", {})
        width = resolution.get("width")
        height = resolution.get("height")
        if width is None or height is None:
            raise _DeviceError("Stream state missing source.resolution width/height")
        fps = source.get("captured_fps")
        return StreamState(
            online=bool(source.get("online")),
            width=int(width),
            height=int(height),
            captured_fps=int(fps) if fps is not None else None,
        )

    def _get_json(self, path: str, *, params: dict[str, str] | None = None) -> dict:
        response = self._send("GET", path, params=params)
        if not response.content:
            return {}
        try:
            body = response.json()
        except ValueError as exc:
            raise _DeviceError(
                "Expected a JSON object",
                status_code=response.status_code,
            ) from exc
        if not isinstance(body, dict):
            raise _DeviceError(
                "Expected a JSON object",
                status_code=response.status_code,
            )
        return body

    def _send(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        try:
            with httpx.Client(
                verify=self._verify,
                timeout=self._timeout,
                follow_redirects=False,
                headers={"Authorization": f"Bearer {self._device.api_key}"},
            ) as http:
                response = http.request(
                    method,
                    f"{self._base_url}{path}",
                    json=json,
                    params=params,
                )
        except httpx.TransportError as exc:
            raise _Unreachable(str(exc)) from exc
        if response.status_code >= 300:
            raise self._error(response)
        return response

    def _error(self, response: httpx.Response) -> _DeviceError:
        message = _message(response)
        lowered = message.lower()
        if response.status_code == 401 or "invalid or revoked" in lowered or (
            "no api key" in lowered
        ) or "not authorized" in lowered:
            return _AuthError(message, status_code=response.status_code)
        return _DeviceError(message, status_code=response.status_code)

    def _call(self, action: str, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except _DeviceError as exc:
            raise self._fail(action, exc) from exc

    def _fail(self, action: str, exc: _DeviceError) -> TinyPilotApiError:
        if isinstance(exc, _AuthError):
            return TinyPilotApiError(invalid_api_key(self.device_id))
        if exc.status_code is None:
            message = f"{action} failed: {exc.message}"
            lowered = exc.message.lower()
            if "certificate" in lowered or "ssl" in lowered or "tls" in lowered:
                message += (
                    " A human must set verify_ssl to false, or to a CA file, for this device."
                )
            return TinyPilotApiError(message)
        return TinyPilotApiError(
            f"{action} failed ({exc.status_code}): {exc.message}"
        )


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict) and "message" in body:
        return str(body["message"])
    return response.text


def _wheel(value: object) -> int:
    """The device accepts -1, 0, or 1. Models often send a browser pixel delta."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    if number > 0:
        return 1
    if number < 0:
        return -1
    return 0


def _press_maybe_sent(device_id: str) -> str:
    return f"The press may have been sent to {device_id}. Do not press again."
