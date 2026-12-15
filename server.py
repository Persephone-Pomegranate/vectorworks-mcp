"""Vectorworks MCP server.

Claude talks to this server over stdio (MCP). The server forwards each tool
call over a local socket to vectorworks/vw_bridge.py, which runs inside
Vectorworks and executes it with the `vs` API.

Never print to stdout here: stdout is the MCP channel. Log to stderr.
"""

import json
import os
import socket
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

HOST = "127.0.0.1"
PORT = int(os.environ.get("VW_MCP_PORT", "52525"))
EXPORT_DIR = os.environ.get(
    "VW_MCP_EXPORT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports"))

START_HINT = (
    "The Vectorworks bridge is not running. In Vectorworks choose "
    "Tools > Plug-ins > Run Script... and pick vectorworks/start_bridge.py "
    "from the 'vectorworks mcp' folder, then try again."
)

INSTRUCTIONS = """\
Controls a running Vectorworks 2025 (Windows) through a bridge script inside it.

If a tool says the bridge is not running, ask the user to start it in Vectorworks
(Tools > Plug-ins > Run Script... > start_bridge.py). Vectorworks is frozen while the
bridge runs, so call vw_stop_bridge when you finish a batch of work and the user
wants their app back.

Prefer vw_run_python for anything beyond listing/selecting/deleting. The code runs
inside Vectorworks with `vs` already imported; set `result = ...` to return data;
print() output is returned too. Helpers available in that code: valid(h),
obj_info(h), iter_layers(), iter_objects(layer_handle), by_uuid(uuid), to_json(v).
Variables you define persist between calls until the bridge stops.

Vectorworks API notes (verified on VW 2025):
- Nil handle check: valid(h)  (h != vs.Handle(0) and h is not None)
- Types (vs.GetTypeN): 2 line, 3 rect, 5 polygon, 6 arc, 10 text, 11 group, 14 image,
  15 symbol, 21 polyline, 24 extrude, 63 dimension, 68 wall, 71 solid, 81 light,
  86 plug-in object
- New objects take the ACTIVE class; set it explicitly with vs.SetClass(h, name).
  In Japanese VW the default "None" class is called 一般.
- Size of a 3D object: vs.Get3DInfo(h) -> (height, width, depth).
- Walk a layer: h = vs.FInLayer(vs.GetLayerByName(name)); ...; h = vs.NextObj(h)
- Walk layers: vs.FLayer() then vs.NextLayer(h)  (there is NO vs.NLayer).
- vs.GetName(h) returns 'none' for unnamed objects.
- Embedded Python is 3.9: no match statements, no `X | Y` type unions at runtime.
- vs.Layer(name) creates the layer if missing and makes it active.
- Extrude: vs.BeginXtrd(z1, z2); vs.ClosePoly(); vs.BeginPoly(); vs.AddPoint(p)...;
  vs.EndPoly(); vs.EndXtrd(); h = vs.LNewObj(). Document units, usually mm.
- vs.SubtractSolid(a, b) returns (result, newHandle); operands are consumed.
- Every vs function's __doc__ has its signature ("Definition: ..."): read it before
  using a function you have not used yet. In vw_run_python, `vs` is guarded: a call
  with too few arguments raises TypeError instead of a delayed Vectorworks
  "Script error" dialog. `vs_raw` is the unguarded module.
- Lights: vs.CreateLight(x, y, z, lightType, isOn, castShadow) (6 args, 0 =
  directional); vs.SetLightDirection(h, pan, tilt).
- Views: vs.DoMenuTextByName('Standard Views', n): 1 Top/Plan, 3 Front, 4 Right,
  9 Left Isometric, 10 Right Rear Isometric. Layer render mode:
  vs.SetLayerRenderMode(layer, 4, True, False) = Shaded.
- Images: use vw_export_image (no UI needed). Do not drive File > Export.
- Colours are 0-65535: vs.SetFPat(h, 1); vs.SetFillBack(h, (r*257, g*257, b*257)).
- vs.DelObject(h); vs.DSelectAll(); vs.SetSelect(h).
- Many vs errors do NOT raise Python exceptions; Vectorworks shows them in an error
  dialog when the bridge stops. Verify changes by reading objects back.

Etiquette: never save the user's .vwx unless asked; put generated geometry on a new
design layer rather than editing the user's layers; make generating code re-runnable.
"""

mcp = MCPServer("vectorworks", instructions=INSTRUCTIONS)


class BridgeError(ToolError):
    """Shown to Claude as the tool's error message (other exceptions are hidden)."""


def _send(cmd: str, args: dict | None = None, timeout: float = 120.0) -> Any:
    """Send one command to the bridge and return its data."""
    request = json.dumps({"cmd": cmd, "args": args or {}}) + "\n"
    try:
        sock = socket.create_connection((HOST, PORT), timeout=3)
    except (ConnectionRefusedError, TimeoutError, OSError):
        raise BridgeError(START_HINT) from None
    with sock:
        sock.settimeout(timeout)
        sock.sendall(request.encode("utf-8"))
        chunks = []
        try:
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
                if data.endswith(b"\n"):
                    break
        except TimeoutError:
            raise BridgeError(
                f"Vectorworks did not answer within {timeout:.0f} s. The command may "
                "still be running; check Vectorworks before retrying."
            ) from None
    raw = b"".join(chunks).decode("utf-8").strip()
    if not raw:
        raise BridgeError("The bridge closed the connection without an answer.")
    reply = json.loads(raw)
    if not reply.get("ok"):
        raise BridgeError(reply.get("error", "unknown bridge error"))
    return reply.get("data")


@mcp.tool()
def vw_status() -> dict:
    """Check that the Vectorworks bridge is running. Returns the Vectorworks
    version, its Python version and the open document's name."""
    return _send("ping", timeout=10)


@mcp.tool()
def vw_document_info() -> dict:
    """Describe the open document: active layer and class, units, every layer
    (type design/sheet, visibility, object count) and all class names."""
    return _send("document_info")


@mcp.tool()
def vw_list_objects(
    layer: str | None = None,
    selected_only: bool = False,
    type_name: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict:
    """List top-level objects with uuid, type, name, class, layer and bounding box.

    layer: only this layer (default: all layers).
    selected_only: only selected objects.
    type_name: one of line, rectangle, oval, polygon, arc, text, group, image,
      symbol, polyline, extrude, 3d_polygon, dimension, wall,
      solid, light, plugin_object, locus, symbol_definition.
    Unnamed objects have name "".
    limit/offset: paging; 'total' in the reply is the full match count.
    Use the uuids with vw_select_objects, vw_delete_objects or by_uuid() in
    vw_run_python.
    """
    return _send(
        "list_objects",
        {
            "layer": layer,
            "selected_only": selected_only,
            "type_name": type_name,
            "limit": limit,
            "offset": offset,
        },
    )


@mcp.tool()
def vw_select_objects(uuids: list[str], add_to_selection: bool = False) -> dict:
    """Select objects by uuid (from vw_list_objects). Clears the current
    selection first unless add_to_selection is true."""
    return _send("select", {"uuids": uuids, "add": add_to_selection})


@mcp.tool()
def vw_delete_objects(uuids: list[str]) -> dict:
    """Delete objects by uuid (from vw_list_objects). The user can undo in
    Vectorworks with Ctrl+Z after the bridge stops."""
    return _send("delete", {"uuids": uuids})


@mcp.tool()
def vw_run_python(code: str, timeout_seconds: float = 120.0) -> dict:
    """Run Python code inside Vectorworks, with `vs` imported.

    Set `result = <value>` to return data (lists, dicts, numbers, strings;
    handles become text, so return uuids via vs.GetObjectUuid(h) instead).
    print() output comes back as 'stdout'. If the code raised, 'error' holds
    the traceback. Variables persist between calls while the bridge runs.
    The drawing is redrawn after every call.
    """
    return _send("exec", {"code": code}, timeout=timeout_seconds)


@mcp.tool()
def vw_export_image(
    path: str,
    view: str = "left_iso",
    render: str | None = None,
    layers: list[str] | None = None,
    width: int = 2400,
    height: int = 1600,
    margin: int = 60,
    exclude_classes: list[str] | None = None,
    include_lights: bool = True,
    background: str | None = "white",
) -> dict:
    """Render layers straight to an image file, inside Vectorworks, with no UI.

    path: .png/.jpg file. A relative path goes into the project's 'exports' folder.
    view: plan (2D top/plan, for 2D drawings), front/south, back/north, left/west,
      right/east (elevations), top, right_iso (from SE), left_iso (from SW),
      right_rear_iso (NE), left_rear_iso (NW).
    render: renderworks (default for 3D views), fast_renderworks, shaded,
      hidden_line, wireframe (default for plan).
    layers: layer names to include (default: the active layer). Copies them into a
      temporary symbol, renders it, saves the file and deletes the symbol: the
      drawing is not changed.
    exclude_classes: classes to leave out (e.g. trees for a clean elevation).
    margin: empty border in pixels. include_lights: use the drawing's lights (gives
      sun shadows in Renderworks). background: colour to fill the transparent
      background with ("white", "#f0f0f0", ...), or None to keep it transparent.
    Returns the file path, size and pixel dimensions. Read the file to look at it.
    """
    if not os.path.isabs(path):
        path = os.path.join(EXPORT_DIR, path)
    args = {"path": os.path.normpath(path), "view": view, "layers": layers,
            "width": width, "height": height, "margin": margin,
            "exclude_classes": exclude_classes, "include_lights": include_lights}
    if render:
        args["render"] = render
    result = _send("snapshot", args, timeout=600)
    if background:
        result["background"] = _flatten(result["path"], background)
    return result


def _flatten(path: str, colour: str) -> str:
    """Put a transparent image on a solid background (Vectorworks leaves it clear)."""
    try:
        from PIL import Image
    except ImportError:
        return "kept transparent (Pillow is not installed)"
    try:
        with Image.open(path) as im:
            if im.mode not in ("RGBA", "LA", "P"):
                return "no transparency"
            im = im.convert("RGBA")
            base = Image.new("RGBA", im.size, colour)
            base.alpha_composite(im)
            fmt = "JPEG" if path.lower().endswith((".jpg", ".jpeg")) else None
            base.convert("RGB").save(path, fmt)
        return colour
    except Exception as e:  # never fail the export because of this step
        return f"kept transparent ({e})"


@mcp.tool()
def vw_stop_bridge() -> str:
    """Stop the bridge so the user gets Vectorworks back. Restarting it needs
    the user to run start_bridge.py again."""
    _send("stop", timeout=10)
    return "Bridge stopped. Vectorworks is usable again."


if __name__ == "__main__":
    mcp.run()
