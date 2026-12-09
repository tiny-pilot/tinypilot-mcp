from tinypilot_mcp.config import load_config
from tinypilot_mcp.session import Session


def test_session_reuses_one_client_per_device(sample_devices_json):
    session = Session(load_config(sample_devices_json))
    session.select_device("lab-01")
    assert session.client() is session.client()


def test_paste_buffer_reaches_the_client(sample_devices_json):
    cfg = load_config(sample_devices_json)
    session = Session(cfg)
    session.select_device("lab-01")

    client = session.client()

    assert client._paste_buffer_ms == cfg.defaults.paste_wait_buffer_ms


def test_paste_and_wait_does_not_sleep_again(sample_devices_json, monkeypatch):
    cfg = load_config(sample_devices_json)
    session = Session(cfg)
    calls = []

    class Fake:
        def paste(self, text, language="en-US"):
            calls.append((text, language))

    monkeypatch.setattr(session, "client", lambda device_id=None: Fake())
    session.paste_and_wait("hi", language="en-GB")

    assert calls == [("hi", "en-GB")]
