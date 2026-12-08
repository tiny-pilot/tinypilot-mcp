from __future__ import annotations

import time

from tinypilot_sdk import Client, StreamState
from tinypilot_sdk.errors import AuthError, DeviceUnreachable, TinyPilotError, VideoOffline

from tinypilot_mcp.config import DefaultsConfig, DeviceConfig
from tinypilot_mcp.errors import invalid_api_key


class TinyPilotApiError(Exception):
    pass


class TinyPilotOfflineError(TinyPilotApiError):
    pass


POWER_WAIT_SECONDS = 15
POWER_POLL_SECONDS = 2


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


class TinyPilotClient:
    """Fleet wrapper. HTTP lives in tinypilot-sdk."""

    def __init__(self, device: DeviceConfig, defaults: DefaultsConfig) -> None:
        self._device = device
        verify = (
            device.verify_ssl if device.verify_ssl is not None else defaults.verify_ssl
        )
        timeout = (
            device.timeout_seconds
            if device.timeout_seconds is not None
            else defaults.timeout_seconds
        )
        self._sdk = Client(
            device.base_url,
            device.api_key,
            verify=verify,
            timeout=timeout,
            paste_buffer_ms=defaults.paste_wait_buffer_ms,
        )

    @property
    def device_id(self) -> str:
        return self._device.id

    def get_stream_state(self) -> StreamState:
        return self._call("Stream state", self._sdk.stream_state)

    def capture_screenshot(self) -> tuple[bytes, str]:
        try:
            data = self._sdk.screenshot()
        except VideoOffline as exc:
            raise TinyPilotOfflineError("video offline") from exc
        except TinyPilotError as exc:
            raise self._fail("Screenshot", exc) from exc
        return data, "image/jpeg"

    def send_keystroke(self, payload: dict) -> None:
        self._call(
            "Keystroke",
            self._sdk.keystroke,
            payload["code"],
            ctrl_left=bool(payload.get("ctrlLeft")),
            ctrl_right=bool(payload.get("ctrlRight")),
            alt_left=bool(payload.get("altLeft")),
            alt_right=bool(payload.get("altRight")),
            shift_left=bool(payload.get("shiftLeft")),
            shift_right=bool(payload.get("shiftRight")),
            meta_left=bool(payload.get("metaLeft")),
            meta_right=bool(payload.get("metaRight")),
        )

    def mouse_event(self, payload: dict) -> None:
        self._call(
            "Mouse event",
            self._sdk.mouse,
            payload["relativeX"],
            payload["relativeY"],
            buttons=int(payload.get("buttons", 0)),
            vertical_wheel=int(payload.get("verticalWheelDelta", 0)),
            horizontal_wheel=int(payload.get("horizontalWheelDelta", 0)),
            mode=payload.get("mode", "absolute"),
        )

    def paste(self, text: str, language: str = "en-US") -> None:
        self._call("Paste", self._sdk.paste, text, language=language)

    def version(self) -> dict:
        return self._call("Version", self._sdk.version)

    def network_status(self) -> dict:
        return self._call("Network", self._sdk.network_status)

    def video_settings(self) -> dict:
        return self._call("Video settings", self._sdk.video_settings)

    def latest_release(self) -> dict:
        return self._call("Latest release", self._sdk.latest_release)

    def update_status(self) -> dict:
        return self._call("Update status", self._sdk.update_status)

    def remote_power_status(self) -> dict:
        return self._call("Remote power", self._sdk.remote_power_status)

    def press_remote_power(self) -> None:
        try:
            self._sdk.press_remote_power("power")
        except AuthError as exc:
            raise self._fail("Remote power", exc) from exc
        except DeviceUnreachable as exc:
            raise TinyPilotApiError(_press_maybe_sent(self.device_id)) from exc
        except TinyPilotError as exc:
            if exc.status_code == 404:
                raise TinyPilotApiError(
                    f"No power switch is connected to {self.device_id}. Tell the human."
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
            return self._call("LAN monitor", self._sdk.lan_monitor_status)
        if view == "interfaces":
            return self._call("LAN monitor", self._sdk.lan_monitor_interfaces)
        if view == "devices":
            return self._call(
                "LAN monitor", self._sdk.lan_monitor_devices, monitored=monitored
            )
        if view == "device":
            if not lan_device_id:
                raise ValueError("lan_device_id is required when view is device")
            return self._call("LAN monitor", self._sdk.lan_monitor_device, lan_device_id)
        if view == "events":
            return self._call(
                "LAN monitor",
                self._sdk.lan_monitor_events,
                limit=limit,
                device_id=lan_device_id,
                since=since,
            )
        raise ValueError(
            "view must be status, interfaces, devices, device, or events"
        )

    def _call(self, action: str, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except TinyPilotError as exc:
            raise self._fail(action, exc) from exc

    def _fail(self, action: str, exc: TinyPilotError) -> TinyPilotApiError:
        if isinstance(exc, AuthError):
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


def _press_maybe_sent(device_id: str) -> str:
    return f"The press may have been sent to {device_id}. Do not press again."
