"""Tool filter (#5): per key, only the tools that fit the question reach the model; used tools stay; anything wrong -> all tools."""
import asyncio, importlib.util, json, os, sys, tempfile, types, unittest
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import toolfilter

WORDS = ["licht", "wetter", "kalender", "musik", "heizung", "tür", "kamera", "staubsauger", "rollladen", "steckdose", "garage", "alarm", "timer", "einkauf", "notiz"]


def fake_embeddings(req: httpx.Request):
    """one dimension per word: a text points at the words it contains"""
    texts = json.loads(req.content)["input"]
    data = [{"index": i, "embedding": [1.0 if w in t.lower() else 0.0 for w in WORDS] + [0.01]} for i, t in enumerate(texts)]
    return httpx.Response(200, json={"data": data})


TOOLS = [{"name": f"Hass{w.capitalize()}", "description": f"Steuert {w}"} for w in WORDS]
CFG = {"model": "emb", "base_url": "http://emb.test/v1"}


class Select(unittest.TestCase):
    def setUp(self):
        toolfilter._VEC.clear()
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(fake_embeddings))

    def run_(self, *a, **kw):
        return asyncio.run(toolfilter.select(self.http, CFG, *a, **kw))

    def test_keeps_the_fitting_tools_in_original_order(self):
        r = self.run_("Mach das Licht im Wohnzimmer an und sag mir das Wetter", TOOLS, 2)
        self.assertEqual([TOOLS[i]["name"] for i in r["keep"]], ["HassLicht", "HassWetter"]); self.assertEqual(r["of"], 15)

    def test_used_tools_always_stay(self):
        r = self.run_("und jetzt das Licht", TOOLS, 1, used=["HassNotiz"])
        self.assertEqual({TOOLS[i]["name"] for i in r["keep"]}, {"HassLicht", "HassNotiz"})

    def test_few_tools_or_no_question_keep_all(self):
        self.assertEqual(self.run_("Licht", TOOLS[:3], 12)["keep"], [0, 1, 2])
        self.assertEqual(len(self.run_("   ", TOOLS, 2)["keep"]), 15)

    def test_tool_vectors_are_cached(self):
        calls = []
        def counting(req):
            calls.append(len(json.loads(req.content)["input"])); return fake_embeddings(req)
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(counting))
        self.run_("Licht", TOOLS, 2); self.run_("Wetter", TOOLS, 2)
        self.assertEqual(calls, [15, 1, 1])                          # second request: only the question


def hook():
    for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
        sys.modules.setdefault(mod, types.ModuleType(mod))
    sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
    spec = importlib.util.spec_from_file_location("hook", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class HookShapes(unittest.TestCase):
    def test_tool_shapes_and_question(self):
        m = hook()
        self.assertEqual(m.tool_name({"type": "function", "function": {"name": "a", "description": "x"}}), ("a", "x"))   # OpenAI
        self.assertEqual(m.tool_name({"name": "b", "description": "y", "input_schema": {}}), ("b", "y"))                  # Anthropic
        self.assertEqual(m.last_user_text({"messages": [{"role": "user", "content": "alt"}, {"role": "assistant", "content": "x"}, {"role": "user", "content": [{"type": "text", "text": "neu"}]}]}), "neu")
        msgs = [{"role": "assistant", "tool_calls": [{"function": {"name": "HassLicht"}}]}, {"role": "assistant", "content": [{"type": "tool_use", "name": "HassTimer"}]}]
        self.assertEqual(m.used_tools({"messages": msgs}), ["HassLicht", "HassTimer"])

    def test_control_unreachable_keeps_all_tools(self):
        m = hook(); m.CP = "http://127.0.0.1:9"
        d = {"messages": [{"role": "user", "content": "Licht"}], "tools": [{"name": f"t{i}"} for i in range(20)]}
        self.assertEqual(len(asyncio.run(m.filter_tools(d))["tools"]), 20)


class Route(unittest.TestCase):
    def make(self):
        cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://litellm.test", "litellm_master_key": "k", "port": 8770}
        db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
        e = Engine(db, cfg); s = Sync(e)
        e.http = httpx.AsyncClient(transport=httpx.MockTransport(fake_embeddings))
        return TestClient(create_app(e, s)), db

    def test_internal_route(self):
        toolfilter._VEC.clear()
        c, db = self.make()
        body = {"query": "Licht an", "tools": TOOLS, "used": []}
        r = c.post("/internal/toolfilter", json=body, headers={"x-melli-internal": "tok"}).json()
        self.assertEqual(len(r["keep"]), 15); self.assertIn("kein Embedding", r["note"])            # nothing set up: all tools
        db.put("decision_embedding", CFG); db.put("tool_filter", {"top_k": 3})
        r = c.post("/internal/toolfilter", json=body, headers={"x-melli-internal": "tok"}).json()
        self.assertEqual(len(r["keep"]), 3); self.assertIn(WORDS.index("licht"), r["keep"])
        self.assertEqual(c.post("/internal/toolfilter", json=body).status_code, 401)


if __name__ == "__main__":
    unittest.main()
