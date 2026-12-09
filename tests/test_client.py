import json

import pytest
from pytest_httpx import HTTPXMock
from tinypilot_mcp.client import TinyPilotApiError, TinyPilotClient, TinyPilotOfflineError
from tinypilot_mcp.config import DeviceConfig, DefaultsConfig


@pytest.fixture
def device():
    return DeviceConfig(
        id="lab-01",
        base_url="http://127.0.0.1:48000",
        api_key="test-api-key",
    )


@pytest.fixture
def defaults():
    return DefaultsConfig(timeout_seconds=5)


def test_screenshot_sends_bearer_api_key(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/v1/screenshot",
        content=b"jpeg-bytes",
        headers={"Content-Type": "image/jpeg"},
    )
    client = TinyPilotClient(device, defaults)
    data, content_type = client.capture_screenshot()
    assert data == b"jpeg-bytes"
    assert content_type == "image/jpeg"
    req = httpx_mock.get_request()
    assert req.headers["Authorization"] == "Bearer test-api-key"


def test_screenshot_offline_204(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/v1/screenshot", status_code=204
    )
    client = TinyPilotClient(device, defaults)
    with pytest.raises(TinyPilotOfflineError):
        client.capture_screenshot()


def test_403_is_not_an_api_key_error(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/v1/screenshot",
        status_code=403,
        text="not allowed",
    )
    with pytest.raises(TinyPilotApiError, match="403") as exc:
        TinyPilotClient(device, defaults).capture_screenshot()
    assert "API key" not in str(exc.value)


def test_401_raises_api_key_error(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/v1/screenshot", status_code=401
    )
    client = TinyPilotClient(device, defaults)
    with pytest.raises(TinyPilotApiError, match="API key"):
        client.capture_screenshot()


def test_get_stream_state(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/state",
        json={
            "ok": True,
            "result": {
                "source": {
                    "online": True,
                    "resolution": {"width": 1920, "height": 1080},
                    "captured_fps": 30,
                }
            },
        },
    )
    client = TinyPilotClient(device, defaults)
    state = client.get_stream_state()
    assert state.online is True
    assert state.width == 1920
    assert state.height == 1080


def test_keystroke_maps_left_modifier(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(url="http://127.0.0.1:48000/api/v1/keystroke", status_code=200)
    TinyPilotClient(device, defaults).send_keystroke(
        {"code": "KeyA", "ctrlLeft": True, "key": "a"}
    )
    body = json.loads(httpx_mock.get_request().content)
    assert body["code"] == "KeyA"
    assert body["ctrlLeft"] is True
    assert "key" not in body


def test_wheel_delta_is_a_sign(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(url="http://127.0.0.1:48000/api/v1/mouseEvent", status_code=200)
    TinyPilotClient(device, defaults).mouse_event(
        {
            "relativeX": 0.5,
            "relativeY": 0.5,
            "buttons": 0,
            "verticalWheelDelta": -30,
            "horizontalWheelDelta": 4,
        }
    )
    body = json.loads(httpx_mock.get_request().content)
    assert body["verticalWheelDelta"] == -1
    assert body["horizontalWheelDelta"] == 1


def test_click_moves_presses_and_releases(httpx_mock: HTTPXMock, device, defaults, monkeypatch):
    monkeypatch.setattr("tinypilot_mcp.client._sleep", lambda _seconds: None)
    httpx_mock.add_response(url="http://127.0.0.1:48000/api/v1/mouseEvent", status_code=200)
    httpx_mock.add_response(url="http://127.0.0.1:48000/api/v1/mouseEvent", status_code=200)
    httpx_mock.add_response(url="http://127.0.0.1:48000/api/v1/mouseEvent", status_code=200)
    TinyPilotClient(device, defaults).click(0.5, 0.25, 1)
    buttons = [
        json.loads(request.content)["buttons"] for request in httpx_mock.get_requests()
    ]
    assert buttons == [0, 1, 0]


def test_mouse_sends_absolute_mode(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(url="http://127.0.0.1:48000/api/v1/mouseEvent", status_code=200)
    TinyPilotClient(device, defaults).mouse_event(
        {"relativeX": 0.5, "relativeY": 0.25, "buttons": 0, "mode": "absolute"}
    )
    body = json.loads(httpx_mock.get_request().content)
    assert body["mode"] == "ABSOLUTE"
    assert body["relativeX"] == 0.5


def test_press_sends_one_short_press(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/remotePowerSwitch/press",
        status_code=200,
    )
    TinyPilotClient(device, defaults).press_remote_power()
    body = json.loads(httpx_mock.get_request().content)
    assert body == {"press": "power"}


def test_power_404_does_not_ask_for_stream_state(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/remotePowerSwitch/press",
        status_code=404,
        json={"message": "missing"},
    )
    with pytest.raises(TinyPilotApiError, match="No Remote Power Switch"):
        TinyPilotClient(device, defaults).press_remote_power()
    assert httpx_mock.get_requests()[0].url.path.endswith("/press")


def test_power_409_does_not_poll(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/remotePowerSwitch/press",
        status_code=409,
        json={"message": "busy"},
    )
    with pytest.raises(TinyPilotApiError, match="Do not press again yet"):
        TinyPilotClient(device, defaults).press_remote_power()


def test_power_500_does_not_mention_usb(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/remotePowerSwitch/press",
        status_code=500,
        text="hid write failed",
    )
    with pytest.raises(TinyPilotApiError, match="may have been sent") as exc:
        TinyPilotClient(device, defaults).press_remote_power()
    assert "USB cable" not in str(exc.value)


def test_tls_error_says_to_set_verify_ssl_false(httpx_mock: HTTPXMock, device, defaults):
    import httpx

    httpx_mock.add_exception(
        httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
    )
    with pytest.raises(TinyPilotApiError, match="verify_ssl to false") as exc:
        TinyPilotClient(device, defaults).get_stream_state()
    assert "CA file" not in str(exc.value)


def test_power_timeout_does_not_mention_usb(httpx_mock: HTTPXMock, device, defaults):
    import httpx

    httpx_mock.add_exception(httpx.ConnectTimeout("timed out"))
    with pytest.raises(TinyPilotApiError, match="may have been sent") as exc:
        TinyPilotClient(device, defaults).press_remote_power()
    assert "USB cable" not in str(exc.value)


def test_poll_stops_early_when_online(device, defaults, monkeypatch):
    from tinypilot_mcp.client import StreamState

    monkeypatch.setattr("tinypilot_mcp.client._sleep", lambda _seconds: None)
    client = TinyPilotClient(device, defaults)
    calls = {"n": 0}

    def state():
        calls["n"] += 1
        return StreamState(online=calls["n"] >= 2, width=1920, height=1080)

    monkeypatch.setattr(client, "get_stream_state", state)
    online, seconds = client.poll_after_power()
    assert online == "true"
    assert seconds == 4
    assert calls["n"] == 2


def test_version(httpx_mock: HTTPXMock, device, defaults):
    httpx_mock.add_response(
        url="http://127.0.0.1:48000/api/version",
        json={"version": "3.5.0"},
    )
    assert TinyPilotClient(device, defaults).version() == {"version": "3.5.0"}
