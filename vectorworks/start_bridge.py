# Run this from Vectorworks: Tools > Plug-ins > Run Script... > start_bridge.py
# (or from a menu command, see README). It loads vw_bridge.py from this
# folder (fresh each time) and starts it.
import importlib
import os
import sys


def _bridge_folder():
    candidates = []
    try:
        candidates.append(os.path.dirname(os.path.abspath(__file__)))
    except NameError:
        pass  # exec'd from a menu command that did not set __file__
    candidates.extend(p for p in sys.path if p)
    home = os.path.expanduser("~")
    for docs in (os.path.join("OneDrive", "Documents"), "Documents"):
        for name in ("vectorworks mcp", "vectorworks-mcp"):
            candidates.append(os.path.join(home, docs, name, "vectorworks"))
    for folder in candidates:
        if os.path.isfile(os.path.join(folder, "vw_bridge.py")):
            return folder
    return None


folder = _bridge_folder()
if folder is None:
    import vs

    vs.AlrtDialog(
        "Claude MCP bridge: cannot find vw_bridge.py. In your menu command, "
        "pass __file__ when you exec start_bridge.py (see README)."
    )
else:
    if folder not in sys.path:
        sys.path.insert(0, folder)

    import vw_bridge  # noqa: E402

    importlib.reload(vw_bridge)
    vw_bridge.run()
