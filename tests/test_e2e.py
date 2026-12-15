"""End-to-end test without Vectorworks: real MCP server + real bridge, fake `vs`.

    .venv\\Scripts\\python.exe tests\\test_e2e.py
"""

import asyncio
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TEST_PORT = 52599

sys.path[:0] = [HERE, os.path.join(ROOT, "vectorworks"), ROOT]
os.environ["VW_MCP_PORT"] = str(TEST_PORT)

import fake_vs  # noqa: E402

sys.modules["vs"] = fake_vs
import vw_bridge  # noqa: E402
import server  # noqa: E402
from mcp import Client  # noqa: E402


def data(res):
    assert not res.is_error, res.content
    if res.structured_content is not None:
        return res.structured_content.get("result", res.structured_content)
    return json.loads(res.content[0].text)


async def main():
    async with Client(server.mcp) as c:
        # 1. Bridge not running -> helpful error
        res = await c.call_tool("vw_status", {})
        assert res.is_error and "Run Script" in res.content[0].text, res.content
        print("ok  not-running error")

        fake_vs.reset()
        outcome = {}
        t = threading.Thread(
            target=lambda: outcome.update(reason=vw_bridge.run(port=TEST_PORT, idle_timeout_min=1)),
            daemon=True,
        )
        t.start()
        time.sleep(0.3)

        tools = {t.name for t in (await c.list_tools()).tools}
        assert tools == {
            "vw_status", "vw_document_info", "vw_list_objects", "vw_select_objects",
            "vw_delete_objects", "vw_run_python", "vw_stop_bridge", "vw_export_image",
        }, tools
        print("ok  tools:", sorted(tools))

        st = data(await c.call_tool("vw_status", {}))
        assert st["document"] == "Test.vwx" and st["bridge_version"], st
        print("ok  status", st)

        info = data(await c.call_tool("vw_document_info", {}))
        assert info["layers"][0]["objects"] == 2 and info["active_layer"] == "Design Layer-1", info
        assert info["classes"] == ["None", "Walls"]
        print("ok  document_info")

        objs = data(await c.call_tool("vw_list_objects", {"type_name": "rectangle"}))
        assert objs["total"] == 2 and objs["objects"][0]["type_name"] == "rectangle", objs
        uuids = [o["uuid"] for o in objs["objects"]]
        print("ok  list_objects", uuids)

        bad = await c.call_tool("vw_list_objects", {"layer": "Nope"})
        assert bad.is_error and "no layer named" in bad.content[0].text
        print("ok  unknown layer error")

        sel = data(await c.call_tool("vw_select_objects", {"uuids": [uuids[0], "uuid-missing"]}))
        assert sel == {"selected": [uuids[0]], "missing": ["uuid-missing"]}, sel
        only = data(await c.call_tool("vw_list_objects", {"selected_only": True}))
        assert only["total"] == 1
        print("ok  select")

        code = (
            "vs.Layer('Claude')\n"
            "vs.Rect((0, 0), (10, 10))\n"
            "h = vs.LNewObj()\n"
            "vs.SetName(h, 'box')\n"
            "saved = vs.GetObjectUuid(h)\n"
            "print('made', vs.GetName(h))\n"
            "result = {'uuid': saved, 'info': obj_info(h), 'h': h}\n"
        )
        r = data(await c.call_tool("vw_run_python", {"code": code}))
        assert r["stdout"].strip() == "made box" and r["result"]["info"]["layer"] == "Claude", r
        assert isinstance(r["result"]["h"], str)  # handles come back as text
        print("ok  run_python create")

        r = data(await c.call_tool("vw_run_python", {"code": "result = saved"}))
        assert r["result"] == r["result"] and r["result"].startswith("uuid-")
        print("ok  run_python persistent variables")

        r = data(await c.call_tool("vw_run_python", {"code": "print('before')\n1/0"}))
        assert "ZeroDivisionError" in r["error"] and r["stdout"] == "before\n", r
        print("ok  run_python traceback")

        r = data(await c.call_tool("vw_run_python", {"code": "vs.CreateLight((0, 0), 1000, 0)"}))
        assert "takes 6 argument(s), got 3" in r.get("error", ""), r
        r = data(await c.call_tool("vw_run_python", {"code": "result = vs_raw is not vs"}))
        assert r["result"] is True
        print("ok  signature guard")

        out_png = os.path.join(HERE, "_out", "snap.png")
        if os.path.exists(out_png):
            os.remove(out_png)
        r = data(await c.call_tool("vw_export_image", {"path": out_png, "layers": ["Design Layer-1"],
                                                        "view": "left_iso", "width": 800, "height": 500}))
        assert r["pixels"] == [800, 500] and r["objects"] == 2 and r["view"] == 10 and r["render"] == 12, r
        assert not fake_vs.symbols and not fake_vs.images, "temporary symbol/image not cleaned up"
        bad = await c.call_tool("vw_export_image", {"path": out_png, "view": "sideways"})
        assert bad.is_error and "unknown view" in bad.content[0].text
        bad = await c.call_tool("vw_export_image", {"path": "C:/x/notes.txt"})
        assert bad.is_error and "absolute file path ending" in bad.content[0].text
        print("ok  export image")

        d = data(await c.call_tool("vw_delete_objects", {"uuids": [uuids[1]]}))
        assert d["deleted"] == [uuids[1]]
        left = data(await c.call_tool("vw_list_objects", {"layer": "Design Layer-1"}))
        assert left["total"] == 1
        print("ok  delete")

        page = data(await c.call_tool("vw_list_objects", {"limit": 1, "offset": 1}))
        assert page["total"] == 2 and page["returned"] == 1
        print("ok  paging")

        assert fake_vs.redraws[0] > 0
        stop = await c.call_tool("vw_stop_bridge", {})
        assert not stop.is_error
        t.join(5)
        assert not t.is_alive() and outcome["reason"] == "stopped by Claude", outcome
        print("ok  stop ->", outcome["reason"])

        res = await c.call_tool("vw_status", {})
        assert res.is_error
        print("ok  not running after stop")

    print("\nALL PASSED")


asyncio.run(main())
