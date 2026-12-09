NO_ACTIVE_DEVICE = (
    "No active device. Call tinypilot_list_devices, then tinypilot_select_device "
    "with a device_id before sending input."
)


def unknown_device(device_id: str, valid_ids: list[str]) -> str:
    ids = ", ".join(valid_ids) if valid_ids else "(none configured)"
    return (
        f"device_id '{device_id}' not in config. "
        f"Valid ids: {ids}. Call tinypilot_list_devices."
    )


def video_offline(device_id: str) -> str:
    return (
        f"Video stream offline for device '{device_id}'. "
        "The display may be asleep, the target may be off, or HDMI may be disconnected. "
        "One harmless key or mouse move may wake a sleeping display. "
        "If it stays offline, tell the human. Do not press power because video is offline."
    )


def hid_disconnected(detail: str) -> str:
    return (
        f"Could not forward input to target: {detail}. "
        "Check the USB cable and that the target is running."
    )


def invalid_api_key(device_id: str) -> str:
    return (
        f"API key rejected for device '{device_id}'. "
        "Check api_key in devices.json, or create/revoke keys under "
        "System → API Keys (TinyPilot Voyager running TinyPilot Pro 3.5.0 or later)."
    )
