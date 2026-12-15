# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An MCP server that lets Claude drive Vectorworks 2025 (Windows). Vectorworks' `vs` API only exists inside
Vectorworks' embedded Python, so the system is two processes:

```
Claude ──MCP stdio──▶ server.py (.venv, Python 3.11+) ──TCP 127.0.0.1:52525──▶ vectorworks/vw_bridge.py (inside Vectorworks)
```

## Commands

```powershell
# setup
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# test: the real server + real bridge against tests/fake_vs.py, no Vectorworks needed
.\.venv\Scripts\python.exe tests\test_e2e.py

# emergency stop for a running bridge
.\.venv\Scripts\python.exe stop_bridge.py
```

`tests/test_e2e.py` is a single sequential script (not pytest). Its checks share state, so you cannot run one
check on its own. It prints `ok  <check>` for each and `ALL PASSED` at the end, and it uses port 52599.

The server is registered for Claude Code by a local `.mcp.json` (gitignored; template in `.mcp.json.example`).
MCP servers only load when a session starts, so start a new session after you change `server.py`.

## Architecture

**Protocol:** one request per TCP connection. The client sends `{"cmd": ..., "args": {...}}` followed by a
newline, and the bridge answers `{"ok": true, "data": ...}` or `{"ok": false, "error": "<traceback>"}`.
`server._send` is the only client.

**Adding a capability** touches four places that must stay in sync:
1. `cmd_<name>(args)` in `vw_bridge.py`, registered in its `COMMANDS` dict.
2. An `@mcp.tool()` function in `server.py` that calls `_send("<name>", ...)`.
3. A stub for every new `vs` call in `tests/fake_vs.py`. It mimics real Vectorworks quirks, for example the
   swapped image width and height.
4. A check in `tests/test_e2e.py`.

Often no new command is needed: `vw_run_python` (`cmd_exec`) runs arbitrary code inside Vectorworks.

**The bridge blocks Vectorworks.** `vw_bridge.run()` is a long-running script: a socket accept loop with a
0.1 s timeout that calls `ProgressDlgYield` so the window keeps painting. It stops on the `stop` command, on
Cancel in the progress dialog, or after `IDLE_TIMEOUT_MIN` minutes idle. It is started via
`vectorworks/start_bridge.py`, which locates its own folder by searching, because the user's Vectorworks menu
command `exec`s it without setting `__file__`. Don't reintroduce a hard-coded path. The repo is public.

**`server.py` `INSTRUCTIONS`** is the Vectorworks API cheat sheet that every Claude session receives. It holds
only facts verified live in VW 2025. When you verify a new API fact, add it there.

## Constraints

- **`vw_bridge.py` runs on Vectorworks' embedded Python 3.9, stdlib only.** No `match`, no `X | Y` unions
  evaluated at runtime, no third-party imports. `server.py` is normal modern Python.
- **mcp is 2.x:** the class is `MCPServer` from `mcp.server.mcpserver` (FastMCP no longer exists). Raise
  `ToolError` (`BridgeError` subclasses it). Any other exception's message is hidden from the client.
- **Never write to stdout in `server.py`**: stdout is the MCP channel.
- **Vectorworks reports many API errors late.** A wrong call does not raise a Python exception. It queues a
  "Script error" dialog that only appears when the bridge stops. Mitigations already in place:
  - `GuardedVS` checks argument counts against each function's `__doc__` "Definition:" line, for code run
    through `vw_run_python`.
  - Bridge internals call `vs` through `_call()`, which swallows failures.
  - After a change, read the objects back to confirm it worked.
- **`cmd_snapshot` (the `vw_export_image` tool) quirks, verified live:**
  - Layers are copied into a temporary symbol, which needs `ResetObject` before rendering.
  - `CreateImgFromSymbolN` returns width and height swapped, so they are passed reversed.
  - Viewports (type 122) are skipped, because duplicating one queues a Script error.
  - The background comes out transparent; `server._flatten` fills it with Pillow.
- **Hot reload:** bridge code can be reloaded while it runs, with
  `importlib.reload(sys.modules['vw_bridge'])` through `vw_run_python`. A restart instead resets the
  `vw_run_python` namespace.

## Settings

- `PORT`, `IDLE_TIMEOUT_MIN` and `USE_PROGRESS_DIALOG` are constants at the top of `vw_bridge.py`.
- `server.py` reads `VW_MCP_PORT`, which must match `PORT`, and `VW_MCP_EXPORT_DIR` (default `exports/`,
  gitignored).
- Drawings (`*.vwx`) and generated images are gitignored. Keep it that way: the repo is public.
