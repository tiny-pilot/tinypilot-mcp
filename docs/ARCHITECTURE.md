# Architecture

## Overview

**Client-side MCP.** `tinypilot-mcp` runs on the user's machine next to the MCP host. It does not run on the TinyPilot appliance.

Requires a TinyPilot Voyager running TinyPilot Pro **3.5.0 or later**. Auth is a persistent API key from **System → API Keys** (`Authorization: Bearer <API_KEY>`). An API key does not require an Automation License.

```
┌─────────────────────────────────────────────────────────┐
│  MCP host (Cursor, Claude Desktop, Claude Code, …)      │
│  (user's machine)                                       │
└───────────────────────────┬─────────────────────────────┘
                            │ stdio (JSON-RPC)
┌───────────────────────────▼─────────────────────────────┐
│  tinypilot-mcp (user's machine)                         │
│  ┌─────────────┐  ┌──────────┐  ┌──────────────────┐  │
│  │ server.py   │  │ session  │  │ config.py        │  │
│  │ (tools)     │──│ state    │──│ devices.json     │  │
│  └──────┬──────┘  └──────────┘  └──────────────────┘  │
│         │                                               │
│  ┌──────▼──────┐                ┌───────────────┐     │
│  │ client.py   │                │ action_log    │     │
│  └──────┬──────┘                └───────────────┘     │
└─────────┼───────────────────────────────────────────────┘
          │ HTTPS + Bearer API key per device
┌─────────▼───────────────────────────────────────────────┐
│  TinyPilot device A    TinyPilot device B    …          │
│  GET  /api/v1/screenshot                                │
│  GET  /state                                            │
│  POST /api/v1/keystroke | mouseEvent | paste            │
└─────────────────────────────────────────────────────────┘
```

There is **no central TinyPilot fleet API**. Multiple devices = multiple URLs + API keys in local config.

## Module responsibilities

| Module | Responsibility |
|--------|----------------|
| `config.py` | Load/validate `devices.json`; required `api_key` per device; capability flags |
| `client.py` | Talks to one TinyPilot's API for the tools this server exposes |
| `coords.py` | Pixel ↔ relative coordinate conversion for tool replies |
| `session.py` | Active device, resolve `device_id`. Paste wait is inside the client |
| `errors.py` | Agent-facing error message strings |
| `action_log.py` | Append-only JSONL audit hook (no paste content, no API keys) |
| `server.py` | FastMCP registration, instructions, tool handlers |
| `tools/annotations.py` | `readOnlyHint`, `destructiveHint`, etc. |

## Session state (in-process)

- `active_device_id` — set by `tinypilot_select_device`
- Config loaded once at startup from `TINYPILOT_DEVICES`

## Tool layers

| Capability | Tools |
|------------|-------|
| `read` | list, stream state, screenshot, version, network, video settings, latest release, update status, remote power status, LAN monitor |
| `input` | `tinypilot_select_device`, paste, keystroke, click, mouse |
| `power` | `tinypilot_press_remote_power` (off unless `devices.json` lists `power`; requires `read`) |

Tools not in configured capabilities are **not registered**.

## Boundaries

**In scope:** Client-side device API client, fleet config, paste timing, stream state, click and mouse, workflow hints in the tool layer, local log

**Out of scope:**

- Server-side MCP on the appliance
- tinypilot-connector orchestration
- Paste-then-Enter bundles and runbooks
- CMDB, ITSM, admin API
- Host-specific code
- Pre-3.5.0 devices
- Changing video settings, starting a firmware update, or holding the power button
- Pointing customers at tinypilot-ai-agent-skills until that repo matches this server

## Dependencies

- `mcp` — protocol server (FastMCP; `mcp<2`)
- `httpx` — device API calls (`httpx>=0.28,<1`)
- `pydantic` — config + tool input models

No ORM, no web framework, no CLI beyond `tinypilot-mcp` entry point.
