"""Vectorworks side of the Claude MCP bridge.

This file runs INSIDE Vectorworks (its embedded Python). Do not run it with
normal Python. Start it from Vectorworks with:

    Tools > Plug-ins > Run Script...  ->  start_bridge.py

While it runs, it listens on 127.0.0.1:PORT for commands from the MCP server
(server.py) and executes them with the `vs` module. Vectorworks is busy while
the bridge runs; a progress dialog with a Cancel button lets you stop it.
The bridge also stops when Claude calls vw_stop_bridge, or after
IDLE_TIMEOUT_MIN minutes without any command.

Stdlib only, and written to work on older Python 3 versions too.
"""

import contextlib
import io
import json
import os
import re
import socket
import struct
import sys
import time
import traceback

import vs

BRIDGE_VERSION = "0.2.0"
HOST = "127.0.0.1"
PORT = 52525
IDLE_TIMEOUT_MIN = 30
USE_PROGRESS_DIALOG = True
POLL_SECONDS = 0.1
MAX_REQUEST_BYTES = 50 * 1024 * 1024
MAX_STDOUT_CHARS = 100000

TYPE_NAMES = {
    2: "line",
    3: "rectangle",
    4: "oval",
    5: "polygon",
    6: "arc",
    10: "text",
    11: "group",
    14: "image",  # pictures; seen live on a photo layer in VW 2025
    15: "symbol",
    16: "symbol_definition",
    17: "locus",
    21: "polyline",
    24: "extrude",  # verified live: BeginXtrd/EndXtrd makes type 24
    25: "3d_polygon",
    31: "layer",
    63: "dimension",
    68: "wall",
    71: "solid",
    81: "light",
    86: "plugin_object",
}
TYPE_IDS = dict((v, k) for k, v in TYPE_NAMES.items())

# Variables defined by vw_run_python code survive between calls while the
# bridge runs.
_session_ns = {}

# Image export (snapshot). Codes verified live in VW 2025 with
# CreateImgFromSymbolN.
VIEW_CODES = {
    "plan": 0, "top_plan": 0,
    "front": 3, "south": 3, "back": 4, "north": 4,
    "left": 5, "west": 5, "right": 6, "east": 6,
    "top": 7, "bottom": 8,
    "right_iso": 9, "se_iso": 9, "left_iso": 10, "sw_iso": 10,
    "right_rear_iso": 11, "ne_iso": 11, "left_rear_iso": 12, "nw_iso": 12,
}
RENDER_CODES = {"wireframe": 0, "shaded": 4, "hidden_line": 6,
                "fast_renderworks": 11, "renderworks": 12}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")
SNAP_SYMBOL = "__mcp_snapshot"


# ------------------------------------------------- vs signature guard
# Vectorworks does not raise on a wrong number of arguments: it queues a
# "Script error" that only shows when the script (the bridge) ends. Code run
# through vw_run_python gets this guarded `vs`, which checks each call
# against the "Definition:" line of the function's own __doc__ first and
# raises a normal Python TypeError instead.

_DEF_RE = re.compile(r"Definition:.*?\bvs\.(\w+)\((.*?)\)\s*$", re.S)
_sig_cache = {}


def _signature(name, fn):
    if name in _sig_cache:
        return _sig_cache[name]
    sig = None
    doc = getattr(fn, "__doc__", None) or ""
    m = _DEF_RE.search(doc.strip())
    if m and "..." not in m.group(2):
        inner = m.group(2).strip()
        params = [p.strip() for p in inner.split(",") if p.strip()] if inner else []
        sig = (len(params), "vs.%s(%s)" % (name, ", ".join(params)))
    _sig_cache[name] = sig
    return sig


def _arg_counts(args):
    """(count as given, count with numeric tuples expanded to coordinates)."""
    flat = 0
    for a in args:
        if isinstance(a, (tuple, list)) and a and \
                all(isinstance(x, (int, float)) for x in a):
            flat += len(a)
        else:
            flat += 1
    return len(args), flat


class GuardedVS(object):
    """Stand-in for the vs module that validates argument counts."""

    def __init__(self, module):
        self._vs = module

    def __getattr__(self, name):
        attr = getattr(self._vs, name)
        if not callable(attr) or isinstance(attr, type):
            return attr
        sig = _signature(name, attr)
        if sig is None:
            return attr
        expected, text = sig

        def checked(*args):
            given, flat = _arg_counts(args)
            # Points may be passed as one tuple or as 2-3 separate numbers, so
            # only block what is certainly wrong: too few values even with
            # tuples expanded, or more than 3 numbers per documented argument.
            if flat < expected or given > 3 * max(expected, 1):
                raise TypeError("%s takes %d argument(s), got %d. Nothing was "
                                "sent to Vectorworks." % (text, expected, given))
            return attr(*args)
        checked.__name__ = name
        checked.__doc__ = attr.__doc__
        return checked

    def __dir__(self):
        return dir(self._vs)


guarded_vs = GuardedVS(vs)


# ---------------------------------------------------------------- helpers

def _call(name, *args):
    """Call vs.<name>(*args); return None if it is missing or fails."""
    fn = getattr(vs, name, None)
    if fn is None:
        return None
    try:
        return fn(*args)
    except Exception:
        return None


def valid(h):
    """True if h is a real (non-nil) Vectorworks handle."""
    if h is None:
        return False
    try:
        return h != vs.Handle(0)
    except Exception:
        return bool(h)


def to_json(value, _depth=0):
    """Convert a value to something json.dumps accepts."""
    if _depth > 20:
        return repr(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple, set)):
        return [to_json(v, _depth + 1) for v in value]
    if isinstance(value, dict):
        return dict((str(k), to_json(v, _depth + 1)) for k, v in value.items())
    return repr(value)


def iter_layers():
    h = vs.FLayer()
    while valid(h):
        yield h
        h = vs.NextLayer(h)  # (vs has no NLayer)


def iter_objects(layer):
    """Top-level objects on a layer handle."""
    h = vs.FInLayer(layer)
    while valid(h):
        yield h
        h = vs.NextObj(h)


def layer_type(layer):
    t = _call("GetObjectVariableInt", layer, 154)
    return {1: "design", 2: "sheet"}.get(t, t)


def layer_name_of(h):
    lay = _call("GetLayer", h)
    return _call("GetLName", lay) if valid(lay) else None


def obj_info(h):
    """A JSON-friendly summary of one object."""
    t = _call("GetTypeN", h)
    name = _call("GetName", h) or ""
    if name == "none":  # VW 2025 returns 'none' for unnamed objects
        name = ""
    info = {
        "uuid": _call("GetObjectUuid", h),
        "type": t,
        "type_name": TYPE_NAMES.get(t, "type_%s" % t),
        "name": name,
        "class": _call("GetClass", h),
        "layer": layer_name_of(h),
        "selected": bool(_call("Selected", h)),
    }
    bbox = _call("GetBBox", h)
    if bbox:
        info["bbox"] = to_json(bbox)
    if t == 86:
        rec = _call("GetParametricRecord", h)
        if valid(rec):
            info["plugin"] = _call("GetName", rec)
    elif t == 10:
        info["text"] = _call("GetText", h)
    elif t == 2:
        info["start"] = to_json(_call("GetSegPt1", h))
        info["end"] = to_json(_call("GetSegPt2", h))
    elif t == 15:
        info["symbol"] = _call("GetSDName", h)
    return info


def by_uuid(uuid):
    h = _call("GetObjectByUuid", uuid)
    return h if valid(h) else None


def _redraw():
    _call("ReDrawAll")


# --------------------------------------------------------------- commands

def cmd_ping(args):
    return {
        "bridge_version": BRIDGE_VERSION,
        "vectorworks_version": to_json(_call("GetVersion")),
        "python": sys.version.split()[0],
        "document": _call("GetFName"),
    }


def cmd_document_info(args):
    active = _call("ActLayer")
    active_name = _call("GetLName", active) if valid(active) else None
    layers = []
    for lay in iter_layers():
        name = _call("GetLName", lay)
        vis = _call("GetLVis", lay)
        layers.append({
            "name": name,
            "type": layer_type(lay),
            "visibility": {0: "visible", -1: "hidden", 2: "grayed"}.get(vis, vis),
            "objects": sum(1 for _ in iter_objects(lay)),
            "active": name == active_name,
        })
    classes = []
    n = _call("ClassNum") or 0
    for i in range(1, n + 1):
        classes.append(_call("ClassList", i))
    return {
        "document": _call("GetFName"),
        "active_layer": active_name,
        "active_class": _call("ActiveClass"),
        "units": to_json(_call("GetUnits")),
        "layers": layers,
        "classes": classes,
    }


def cmd_list_objects(args):
    layer = args.get("layer")
    selected_only = bool(args.get("selected_only"))
    type_name = args.get("type_name")
    limit = int(args.get("limit") or 200)
    offset = int(args.get("offset") or 0)

    if type_name is not None and type_name not in TYPE_IDS:
        raise ValueError("unknown type_name %r; use one of %s"
                         % (type_name, sorted(TYPE_IDS)))
    want_type = TYPE_IDS.get(type_name)

    if layer:
        lay = _call("GetLayerByName", layer)
        if not valid(lay):
            raise ValueError("no layer named %r" % layer)
        layers = [lay]
    else:
        layers = list(iter_layers())

    matches = []
    for lay in layers:
        for h in iter_objects(lay):
            if selected_only and not _call("Selected", h):
                continue
            if want_type is not None and _call("GetTypeN", h) != want_type:
                continue
            matches.append(h)
    page = matches[offset:offset + limit]
    return {
        "total": len(matches),
        "offset": offset,
        "returned": len(page),
        "objects": [obj_info(h) for h in page],
    }


def cmd_select(args):
    uuids = args.get("uuids") or []
    if not args.get("add"):
        _call("DSelectAll")
    found, missing = [], []
    for u in uuids:
        h = by_uuid(u)
        if h is None:
            missing.append(u)
        else:
            vs.SetSelect(h)
            found.append(u)
    _redraw()
    return {"selected": found, "missing": missing}


def cmd_delete(args):
    deleted, missing = [], []
    for u in args.get("uuids") or []:
        h = by_uuid(u)
        if h is None:
            missing.append(u)
        else:
            vs.DelObject(h)
            deleted.append(u)
    _redraw()
    return {"deleted": deleted, "missing": missing}


def _code(value, table, what):
    if isinstance(value, int):
        return value
    key = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    if key not in table:
        raise ValueError("unknown %s %r; use one of %s or an integer code"
                         % (what, value, sorted(table)))
    return table[key]


def _png_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return list(struct.unpack(">II", head[16:24]))
    except Exception:
        pass
    return None


def cmd_snapshot(args):
    """Render layers to an image file without any UI: copy them into a
    temporary symbol, CreateImgFromSymbolN, ExportImageFile, clean up."""
    path = args.get("path") or ""
    if not os.path.isabs(path) or os.path.splitext(path)[1].lower() not in IMAGE_EXTS:
        raise ValueError("path must be an absolute file path ending in one of %s"
                         % (IMAGE_EXTS,))
    view = _code(args.get("view", "left_iso"), VIEW_CODES, "view")
    render = _code(args.get("render") or ("wireframe" if view == 0 else "renderworks"),
                   RENDER_CODES, "render")
    width = max(16, min(8000, int(args.get("width") or 2400)))
    height = max(16, min(8000, int(args.get("height") or 1600)))
    margin = int(args.get("margin", 4))
    exclude = set(args.get("exclude_classes") or [])
    include_lights = bool(args.get("include_lights"))
    layers = args.get("layers")
    if not layers:
        act = vs.ActLayer()
        layers = [vs.GetLName(act)]

    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)

    old = vs.GetObject(SNAP_SYMBOL)
    if valid(old):
        vs.DelObject(old)
    vs.BeginSym(SNAP_SYMBOL)
    vs.Locus(0, 0)            # a symbol needs content when it is created
    vs.EndSym()
    sd = vs.GetObject(SNAP_SYMBOL)
    placeholder = vs.FInSymDef(sd)
    img = None
    copied = 0
    try:
        for ln in layers:
            lay = vs.GetLayerByName(ln)
            if not valid(lay):
                raise ValueError("no layer named %r" % ln)
            for o in list(iter_objects(lay)):
                t = vs.GetTypeN(o)
                if t == 122:      # viewports cannot be duplicated (queues a Script error)
                    continue
                if t == 81 and not include_lights:
                    continue
                if exclude and vs.GetClass(o) in exclude:
                    continue
                vs.CreateDuplicateObject(o, sd)
                copied += 1
        if copied == 0:
            raise ValueError("nothing to export on layers %s" % (layers,))
        if valid(placeholder):
            vs.DelObject(placeholder)
        vs.ResetObject(sd)     # without this the image only shows the locus
        # VW 2025 returns the image with width and height swapped, so pass
        # them the other way round to get width x height pixels.
        img = vs.CreateImgFromSymbolN(SNAP_SYMBOL, height, width, margin,
                                      render, view, 0)
        if not valid(img):
            raise RuntimeError("Vectorworks could not render this view. 2D-only "
                               "layers need view 'plan'; 3D-only layers need a 3D view.")
        if os.path.exists(path):
            os.remove(path)
        ok = vs.ExportImageFile(img, path)
    finally:
        if valid(img):
            vs.DelObject(img)
        if valid(sd):
            vs.DelObject(sd)
    if not ok or not os.path.exists(path):
        raise RuntimeError("ExportImageFile did not write %s" % path)
    return {"path": path, "bytes": os.path.getsize(path), "pixels": _png_size(path),
            "objects": copied, "layers": layers, "view": view, "render": render}


def cmd_exec(args):
    code = args.get("code") or ""
    ns = _session_ns
    if not ns:
        ns.update({
            "vs": guarded_vs,
            "vs_raw": vs,
            "valid": valid,
            "obj_info": obj_info,
            "iter_layers": iter_layers,
            "iter_objects": iter_objects,
            "by_uuid": by_uuid,
            "to_json": to_json,
            "__name__": "__mcp__",
        })
    ns["result"] = None
    buf = io.StringIO()
    error = None
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<claude>", "exec"), ns)
    except Exception:
        error = traceback.format_exc()
    _redraw()
    out = buf.getvalue()
    if len(out) > MAX_STDOUT_CHARS:
        out = out[:MAX_STDOUT_CHARS] + "\n... (output truncated)"
    reply = {"stdout": out, "result": to_json(ns.get("result"))}
    if error:
        reply["error"] = error
    return reply


COMMANDS = {
    "ping": cmd_ping,
    "document_info": cmd_document_info,
    "list_objects": cmd_list_objects,
    "select": cmd_select,
    "delete": cmd_delete,
    "exec": cmd_exec,
    "snapshot": cmd_snapshot,
}


# ------------------------------------------------------------- the server

class _StatusUi(object):
    """Progress dialog with Cancel (keeps Vectorworks painting), or a plain
    message window if the progress dialog API is unavailable."""

    def __init__(self, enabled, port):
        self.dialog = False
        text = ("Claude MCP bridge is running on port %d. "
                "Vectorworks is busy until it stops." % port)
        if enabled:
            try:
                vs.ProgressDlgOpen("Claude MCP bridge (port %d)" % port, True)
                # The meter line is short; longer text gets cut off.
                vs.ProgressDlgSetMeter("Running - Cancel to stop")
                vs.ProgressDlgStart(100.0, 1000000)
                self.dialog = True
            except Exception:
                self.dialog = False
        if not self.dialog:
            _call("Message", text)

    def tick(self):
        if self.dialog:
            _call("ProgressDlgYield", 1)

    def cancelled(self):
        return bool(self.dialog and _call("ProgressDlgHasCancel"))

    def close(self):
        if self.dialog:
            _call("ProgressDlgEnd")
            _call("ProgressDlgClose")
        else:
            _call("ClrMessage")


def _read_request(conn):
    chunks, size = [], 0
    while True:
        data = conn.recv(65536)
        if not data:
            break
        nl = data.find(b"\n")
        if nl >= 0:
            chunks.append(data[:nl])
            break
        chunks.append(data)
        size += len(data)
        if size > MAX_REQUEST_BYTES:
            raise ValueError("request too large")
    return json.loads(b"".join(chunks).decode("utf-8"))


def _handle(conn, state):
    try:
        conn.settimeout(30)
        try:
            req = _read_request(conn)
            cmd = req.get("cmd")
            if cmd == "stop":
                state["stop"] = True
                reply = {"ok": True, "data": {"stopped": True}}
            elif cmd in COMMANDS:
                data = COMMANDS[cmd](req.get("args") or {})
                reply = {"ok": True, "data": data}
            else:
                reply = {"ok": False, "error": "unknown command %r" % cmd}
        except Exception:
            reply = {"ok": False, "error": traceback.format_exc()}
        payload = json.dumps(reply, ensure_ascii=False) + "\n"
        conn.sendall(payload.encode("utf-8"))
    except Exception:
        pass  # client went away; nothing to report to
    finally:
        try:
            conn.close()
        except Exception:
            pass


def run(port=PORT, idle_timeout_min=IDLE_TIMEOUT_MIN,
        use_progress_dialog=USE_PROGRESS_DIALOG):
    """Serve commands until stopped. Blocks Vectorworks while running."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        srv.bind((HOST, port))
    except OSError:
        srv.close()
        _call("AlrtDialog", "Claude MCP bridge: port %d is already in use. "
                            "Is the bridge already running?" % port)
        return "port_in_use"
    srv.listen(8)
    srv.settimeout(POLL_SECONDS)

    state = {"stop": False}
    ui = _StatusUi(use_progress_dialog, port)
    last_activity = time.time()
    reason = "stopped by Claude"
    try:
        while not state["stop"]:
            ui.tick()
            if ui.cancelled():
                reason = "cancelled in Vectorworks"
                break
            if idle_timeout_min and \
                    time.time() - last_activity > idle_timeout_min * 60:
                reason = "idle timeout"
                break
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            _handle(conn, state)
            last_activity = time.time()
    finally:
        srv.close()
        ui.close()
        _redraw()
    return reason
