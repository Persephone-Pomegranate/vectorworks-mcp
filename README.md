# Vectorworks MCP

Lets Claude read and build things in Vectorworks 2025 directly, instead of clicking through the UI.

```
Claude  ──MCP (stdio)──▶  server.py  ──socket 127.0.0.1:52525──▶  vw_bridge.py (inside Vectorworks, uses `vs`)
```

Vectorworks' `vs` module only exists inside Vectorworks, so there are two parts:

| File | Runs in | Job |
|---|---|---|
| `server.py` | normal Python (`.venv`) | The MCP server Claude talks to |
| `vectorworks/vw_bridge.py` | Vectorworks | Listens for commands and runs them with `vs` |
| `vectorworks/start_bridge.py` | Vectorworks | What you run to start the bridge |
| `stop_bridge.py` | normal Python | Emergency stop from a terminal |

## Using it

1. Open your drawing in Vectorworks.
2. Start the bridge: **Tools > Plug-ins > Run Script...** > `vectorworks\start_bridge.py`
   (or your menu command / shortcut, see below).
   A "Claude MCP bridge (port 52525)" window appears. Vectorworks is busy while it is open.
3. Ask Claude to do things in Vectorworks.
4. When done, Claude calls `vw_stop_bridge`, or you click **Cancel** in the progress window.
   It also stops by itself after 30 minutes with no commands.

If Vectorworks shows "A Script error has occurred" when the bridge stops, click
**View Error Output**: some Vectorworks errors only appear then.

## Tools

| Tool | What it does |
|---|---|
| `vw_status` | Is the bridge running? Vectorworks version, open document |
| `vw_document_info` | Layers, classes, units, active layer/class |
| `vw_list_objects` | Objects with uuid, type, class, layer, bounding box (filter by layer/type/selection) |
| `vw_select_objects` / `vw_delete_objects` | By uuid |
| `vw_run_python` | Run any `vs` code inside Vectorworks; returns `result` and `print` output |
| `vw_export_image` | Render layers to a PNG/JPG (Renderworks views, elevations, 2D plans) with no menus or screen control |
| `vw_stop_bridge` | Give Vectorworks back to you |

`vw_export_image` copies the chosen layers into a temporary symbol, renders it with
`CreateImgFromSymbolN`, saves it with `ExportImageFile`, deletes the symbol, and then
fills the transparent background with white. Relative paths go into `exports\`.

In `vw_run_python`, `vs` is checked against each function's documented signature, so a
call with missing arguments fails at once with a Python error instead of a delayed
"A Script error has occurred" dialog. `vs_raw` is the unchecked module.

## Setup

Needs Windows, Vectorworks 2025 and Python 3.11 or newer.

```powershell
git clone https://github.com/Persephone-Pomegranate/vectorworks-mcp.git
cd vectorworks-mcp
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Register the server with Claude: copy `.mcp.json.example` to `.mcp.json` and replace
`C:\path\to\vectorworks-mcp` with your folder. That covers Claude Code sessions opened in
this folder. For the Claude desktop **chat** (not Code), add the same `vectorworks` entry to
`%APPDATA%\Claude\claude_desktop_config.json` under `"mcpServers"`.

## Optional: a menu command and shortcut in Vectorworks

So you don't have to go through Run Script each time: in **Tools > Plug-ins > Plug-in
Manager > Custom Plug-ins**, create a **Menu Command** with a Python script, and make its
whole script this (with your path):

```python
p = r"C:\path\to\vectorworks-mcp\vectorworks\start_bridge.py"
exec(open(p, encoding="utf-8").read(), {"__file__": p})
```

Add it to a menu and give it a shortcut in **Tools > Workspaces > Edit Current Workspace**
(press Tab after typing the shortcut key, or it is not saved). Because the command only
loads `start_bridge.py`, changes to the bridge code need no change in Vectorworks.

## Test without Vectorworks

```powershell
.\.venv\Scripts\python.exe tests\test_e2e.py
```

Runs the real server and bridge against a fake `vs` module.

## Settings

In `vectorworks/vw_bridge.py`: `PORT`, `IDLE_TIMEOUT_MIN`, and `USE_PROGRESS_DIALOG`.
Set that last one to `False` if the progress window causes errors (a plain message is shown instead).
If you change the port, set the environment variable `VW_MCP_PORT` for `server.py` too.

## License

MIT, see [LICENSE](LICENSE).
