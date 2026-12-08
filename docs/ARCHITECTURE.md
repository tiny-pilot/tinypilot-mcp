# Architecture

## Overview

**Client-side MCP.** `tinypilot-mcp` runs on the user's machine next to the MCP host. It does not run on the TinyPilot appliance.

Requires TinyPilot Pro **3.5.0+**. Auth is a persistent API key from **System → Automation** (`Authorization: Bearer <API_KEY>`). An API key does not require an Automation License.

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
| `client.py` | Fleet wrapper around `tinypilot-sdk`. HTTP stays in the SDK |
| `coords.py` | Pixel ↔ relative coordinate conversion for tool replies |
| `session.py` | Active device, resolve `device_id`. Paste wait is inside the SDK |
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
| `input` | `tinypilot_select_device`, paste, keystroke, mouse |
| `power` | `tinypilot_press_remote_power` (off unless `devices.json` lists `power`; requires `read`) |

Tools not in configured capabilities are **not registered**.

## Boundaries

**In scope:** Client-side REST primitive wrapper, fleet config, paste timing, stream state, pixel mouse coords, workflow hints in tool layer, local log

**Out of scope:**

- Server-side MCP on the appliance
- tinypilot-connector orchestration
- Composite workflow tools
- CMDB, ITSM, runbooks, admin API
- Host-specific code
- Pre-3.5.0 devices
- Changing video settings or starting a firmware update (SDK methods, not tools)

**Linked separately:** tinypilot-ai-agent-skills (workflow; not bundled)

## Dependencies

- `mcp` — protocol server (FastMCP; `mcp<2`)
- `tinypilot-sdk` — HTTP client for one device (`tinypilot-sdk>=1.0,<2`)
- `pydantic` — config + tool input models

No ORM, no web framework, no CLI beyond `tinypilot-mcp` entry point.
