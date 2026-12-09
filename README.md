# tinypilot-mcp

Host-agnostic MCP server for the [TinyPilot REST API](https://tinypilotkvm.com/pages/tinypilot-rest-api). Exposes fleet-aware KVM primitives for AI agent builders.

**Client-side:** runs on your machine next to Cursor (or other MCP hosts). Calls TinyPilot devices over the network.

## Requirements

- Python 3.11+
- TinyPilot Pro **3.5.0 or later**
- A persistent API key from **System → Automation** on each device (an API key does not require an Automation License)

## Quick start

```bash
pip install tinypilot-mcp
```

The devices file is a JSON file on the computer running this server. It is not stored on the TinyPilot. Each entry is one TinyPilot: an `id`, a `base_url`, and the API key from **System → Automation**. `defaults.capabilities` applies to every entry. The default is screenshots, keys, and clicks. Add `"power"` only when a TinyPilot Remote Power Switch is connected and an agent may send one short press to every TinyPilot in that file.

Create that file (edit `base_url`, `api_key`, and device ids):

```bash
curl -sSL https://raw.githubusercontent.com/tiny-pilot/tinypilot-mcp/master/examples/devices.json \
  -o ~/tinypilot-devices.json
chmod 600 ~/tinypilot-devices.json
```

Create an API key on each device under **System → Automation**, set `api_key` in
the config, and keep that file out of git.

Wire it into your MCP host — see [MCP host setup](#mcp-host-setup). Set
`TINYPILOT_DEVICES` to the **absolute path** of your `devices.json`. The server
logs to **stderr** only (stdio MCP transport).

Stock devices use a self-signed certificate. The example sets `verify_ssl` to false. Set it to true only when the device certificate is signed by a CA this computer trusts.

**No global install?** Set the MCP `command` to `uvx` and `args` to `["tinypilot-mcp"]`. Do not put `tinypilot-mcp` in both.

### Upgrading from 0.2

1. Upgrade the device to TinyPilot Pro **3.5.0+** and create an API key under **System → Automation**. An API key does not require an Automation License.
2. `pip install -U tinypilot-mcp` (1.0.0).
3. Put `api_key` on every device. Mouse is absolute only. Power is off unless `defaults.capabilities` includes `"power"`.
4. Restart the MCP server.

The blocks below assume `tinypilot-mcp` is on your PATH after `pip install`. To skip that install, use `"command": "uvx"` and `"args": ["tinypilot-mcp"]`.

## MCP host setup

After `pip install`, the command is `tinypilot-mcp` with no args. Without a global install, the command is `uvx` and the args are `["tinypilot-mcp"]`. Set `TINYPILOT_DEVICES` to your config path.

### Cursor

Edit `~/.cursor/mcp.json` (global) or `.cursor/mcp.json` (project):

```json
{
  "mcpServers": {
    "tinypilot": {
      "command": "tinypilot-mcp",
      "env": {
        "TINYPILOT_DEVICES": "/absolute/path/to/devices.json"
      }
    }
  }
}
```

### Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or the equivalent config path on your OS:

```json
{
  "mcpServers": {
    "tinypilot": {
      "command": "tinypilot-mcp",
      "env": {
        "TINYPILOT_DEVICES": "/absolute/path/to/devices.json"
      }
    }
  }
}
```

### Claude Code

Project scope — create `.mcp.json` in your repo root (shareable via git):

```json
{
  "mcpServers": {
    "tinypilot": {
      "type": "stdio",
      "command": "tinypilot-mcp",
      "env": {
        "TINYPILOT_DEVICES": "/absolute/path/to/devices.json"
      }
    }
  }
}
```

User scope — add the same entry under `mcpServers` in `~/.claude.json`, or run:

```bash
claude mcp add tinypilot --scope user -- tinypilot-mcp
```

Then set `TINYPILOT_DEVICES` in the server env via `claude mcp add-json` or by editing the config file directly.

### VS Code

Edit `.vscode/mcp.json` (workspace) or run **MCP: Open User Configuration**:

```json
{
  "servers": {
    "tinypilot": {
      "type": "stdio",
      "command": "tinypilot-mcp",
      "env": {
        "TINYPILOT_DEVICES": "/absolute/path/to/devices.json"
      }
    }
  }
}
```

Use **Agent mode** in Copilot Chat to invoke MCP tools.

## Tools

All tools use the `tinypilot_` prefix. Input tools accept optional `device_id`; if omitted, the active device from `tinypilot_select_device` is used.

| Tool | Access | Description |
|------|--------|-------------|
| `tinypilot_list_devices` | read | List devices from local config (no network call) |
| `tinypilot_select_device` | input | Set the active device for subsequent calls |
| `tinypilot_get_stream_state` | read | Online status and resolution. Not a picture of the screen |
| `tinypilot_capture_screenshot` | read | Capture target console; returns JPEG + metadata |
| `tinypilot_paste_text` | input | Paste text. Returns after the keystrokes have had time to land |
| `tinypilot_send_keystroke` | input | Send a single keystroke |
| `tinypilot_click` | input | One click. Fractions of the screenshot. The server moves, presses, and releases |
| `tinypilot_mouse_event` | input | Move, drag, or scroll. Scroll amounts are -1, 0, or 1. A normal click is `tinypilot_click` |
| `tinypilot_get_version` | read | Pro version |
| `tinypilot_get_network_status` | read | Network interfaces and addresses |
| `tinypilot_get_video_settings` | read | Saved video settings. Does not change them |
| `tinypilot_get_latest_release` | read | Latest Pro release the device knows about |
| `tinypilot_get_update_status` | read | Update status. Does not start an update |
| `tinypilot_get_remote_power_status` | read | Whether a TinyPilot Remote Power Switch is connected. Does not say if the computer is on, and does not press |
| `tinypilot_lan_monitor` | read | LAN monitor. `view` is `status`, `interfaces`, `devices`, `device`, or `events` |
| `tinypilot_press_remote_power` | power | One short press of the computer's power button through a TinyPilot Remote Power Switch, then a poll of up to 15 seconds. Off unless `devices.json` lists `power` |

`tinypilot_get_stream_state` reports whether video is online and the pixel size for mouse coordinates. Use **`tinypilot_capture_screenshot`** to read the screen. Stream state is not a picture.

For a click, call `tinypilot_click` with `relativeX` and `relativeY` as fractions of the screenshot, origin top-left. A number above 1 is a pixel of the video frame. The server moves, presses, and releases in that one call. `tinypilot_mouse_event` is for a move, a drag, or a scroll.

List, select, video status, the box reads, LAN monitor, and the power press return that text and the same facts as structured data. Paste, a keystroke, a click, and a mouse move return a short sentence. The screenshot returns the JPEG.

## Fleet workflow

There is no TinyPilot fleet API. Multiple devices are configured as URLs in `devices.json`. A typical agent loop:

1. **`tinypilot_list_devices`** — show configured ids, labels, aliases, and active device
2. **`tinypilot_select_device`** — pick the target by `device_id` (required before input)
3. **`tinypilot_capture_screenshot`** — read the screen. The newest screenshot is what is on the display
4. **Input** — paste or a keystroke for text. `tinypilot_click` for a click, using fractions of that screenshot
5. **`tinypilot_capture_screenshot`** again before the next input

`tinypilot_get_stream_state` says whether video is online and the pixel size. It is not a picture.

`tinypilot_paste_text` returns after the keystrokes have had time to land. The server waits about 0.1 seconds per character, plus `paste_wait_buffer_ms` from `devices.json`. Do not send a keystroke until paste returns. Screenshot, then press Enter if the text should be submitted.

MCP hosts load the server instructions at connect time. Input replies say to screenshot before the next input.

Screenshots are saved to `{output_dir}/screenshots/{device_id}-{timestamp}.jpg`. Actions are logged to `{output_dir}/actions.jsonl`. Set `output_dir` to an absolute path. A relative path is resolved from wherever the MCP host started the server, which is often not your home directory.

## Capability tiers

Set `defaults.capabilities` in `devices.json` to limit which tools are registered:

| Capability | Tools enabled |
|------------|---------------|
| `read` | `tinypilot_list_devices`, stream state, screenshot, version, network, video settings, latest release, update status, remote power status, LAN monitor |
| `input` | `tinypilot_select_device`, `tinypilot_paste_text`, `tinypilot_send_keystroke`, `tinypilot_click`, `tinypilot_mouse_event` |
| `power` | `tinypilot_press_remote_power` |

Default: `["read", "input"]`. `power` is off unless you add it, and it requires `read` in the same list. That setting covers every TinyPilot in the file. The press is one short press of the computer's power button through a TinyPilot Remote Power Switch. On a running computer that usually asks the operating system to shut down. On a computer that is off, it turns it on. The server does not hold the button. It does not check for a switch first: if none is connected, the tool says so and the 15-second wait does not run. Use `["read"]` for read-only diagnostics. This server does not change video settings or start a firmware update.

## Safety

**Validate on non-production hardware first.** Tool hints (`readOnlyHint`, `destructiveHint`) are hints for hosts, not a lock. Agents can send real keystrokes, clicks, and mouse events to a physical computer. Leave `power` out of `defaults.capabilities` unless a TinyPilot Remote Power Switch is connected and an agent should be able to press that button on every TinyPilot in the file.

## Development

From a git checkout:

```bash
git clone https://github.com/tiny-pilot/tinypilot-mcp.git
cd tinypilot-mcp
python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

Published on [PyPI](https://pypi.org/project/tinypilot-mcp/) as `tinypilot-mcp`.

AI agents changing this repo: read [AGENTS.md](AGENTS.md).

## Docs

- [Architecture](docs/ARCHITECTURE.md)
- [AGENTS.md](AGENTS.md) — scope and conventions for AI agents

## License

MIT — see [LICENSE](LICENSE).
