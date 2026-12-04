"""Access profiles (#5): child keys with their own MCP rights, guardrails per request through the hook, servers in the group "melli-alle"."""
import importlib.util, json, os, sys, tempfile, types, unittest
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import profiles


def hook():
    for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
        sys.modules.setdefault(mod, types.ModuleType(mod))
    sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
    spec = importlib.util.spec_from_file_location("hook", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class FakeLiteLLM:
    """Keys, MCP servers, tools and guardrails, just enough of LiteLLM's admin API."""
    def __init__(self):
        self.keys = [{"token": "h-default", "key_alias": "melli-default-client", "metadata": {"created_by": "melli"}},
                     {"token": "h-partner", "key_alias": "stinson-p1", "metadata": {"partner": "p1"}}]
        self.servers = [{"server_id": "s1", "server_name": "homeassistant", "alias": "homeassistant", "allow_all_keys": True},
                        {"server_id": "s2", "server_name": "melli", "alias": "melli", "allow_all_keys": True}]
        self.tools = [{"name": "homeassistant-GetLiveContext", "description": "Zustand"},
                      {"name": "homeassistant-HassTurnOff", "description": "Ausschalten"},
                      {"name": "homeassistant-calendar_delete", "description": "Termin löschen", "annotations": {"destructiveHint": True}},
                      {"name": "melli-pool_status", "description": "Pool", "annotations": {"readOnlyHint": True}},
                      {"name": "melli-wake_machine", "description": "Wecken", "annotations": {"readOnlyHint": False}}]
        self.guardrails = []
        self.calls = []

    def __call__(self, req: httpx.Request):
        p, m = req.url.path, req.method
        body = json.loads(req.content) if req.content else {}
        self.calls.append((m, p, body))
        if p == "/key/list":
            return httpx.Response(200, json={"keys": self.keys})
        if p == "/key/generate":
            k = {"token": "h-" + body["key_alias"], "key_alias": body["key_alias"], "metadata": body.get("metadata") or {}, "object_permission": body.get("object_permission")}
            self.keys.append(k); return httpx.Response(200, json={"key": "sk-" + body["key_alias"]})
        if p == "/key/update":
            for k in self.keys:
                if k["token"] == body["key"]:
                    k.update({x: v for x, v in body.items() if x != "key"})
            return httpx.Response(200, json={})
        if p == "/v1/mcp/server" and m == "GET":
            return httpx.Response(200, json=self.servers)
        if p == "/v1/mcp/server" and m == "PUT":
            for s in self.servers:
                if s["server_id"] == body["server_id"]:
                    s.update(body)
            return httpx.Response(200, json=body)
        if p == "/v1/mcp/server/health":
            return httpx.Response(200, json=[])
        if p == "/v1/mcp/tools":
            return httpx.Response(200, json={"tools": self.tools})
        if p == "/guardrails/list":
            return httpx.Response(200, json={"guardrails": [{"guardrail_name": g} for g in self.guardrails]})
        if p == "/guardrails" and m == "POST":
            self.guardrails.append(body["guardrail"]["guardrail_name"]); return httpx.Response(200, json=body["guardrail"])
        return httpx.Response(404, json={})


def make():
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://litellm.test", "litellm_master_key": "k", "port": 8770}
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, cfg); s = Sync(e)
    fake = FakeLiteLLM()
    s.http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    c = TestClient(create_app(e, s))
    c.post("/api/login", json={"password": "pw-test"})
    return c, db, fake


class Pure(unittest.TestCase):
    def test_child_permission_keeps_only_servers_with_tools(self):
        p = profiles.kid_permission({"homeassistant": ["GetLiveContext"], "melli": []})
        self.assertEqual(p["mcp_servers"], ["homeassistant"])
        self.assertEqual(p["mcp_tool_permissions"], {"homeassistant": ["GetLiveContext"]})
        self.assertEqual(p["mcp_access_groups"], [])                              # never the open group
        self.assertEqual(profiles.kid_permission({})["mcp_servers"], [])         # no tools at all: explicitly no server

    def test_child_key_is_always_local_and_gets_the_note(self):
        b = profiles.key_body({"alias": "Mia", "profile": "kind", "local_only": False, "tools": {"homeassistant": ["GetLiveContext"]}, "guardrails": ["melli-kinderschutz"]})
        self.assertTrue(b["metadata"]["local_only"])
        self.assertEqual(b["metadata"]["melli_guardrails"], ["melli-kinderschutz"])
        self.assertIn("Kind", b["metadata"]["melli_hint"])
        self.assertEqual(b["object_permission"]["mcp_servers"], ["homeassistant"])
        normal = profiles.key_body({"alias": "laptop"})
        self.assertEqual(normal["object_permission"], {"mcp_access_groups": ["melli-alle"]})

    def test_read_only_preselection(self):
        by = profiles.tools_by_server(FakeLiteLLM().tools, ["homeassistant", "melli"])
        ro = {(s, t["name"]): t["read_only"] for s, ts in by.items() for t in ts}
        self.assertTrue(ro[("homeassistant", "GetLiveContext")])                  # name reads
        self.assertFalse(ro[("homeassistant", "HassTurnOff")])                    # name acts
        self.assertFalse(ro[("homeassistant", "calendar_delete")])                # annotation: destructive
        self.assertTrue(ro[("melli", "pool_status")])                             # annotation wins
        self.assertFalse(ro[("melli", "wake_machine")])

    def test_longest_server_name_wins(self):
        by = profiles.tools_by_server([{"name": "home-assistant-x"}], ["home", "home-assistant"])
        self.assertEqual(by["home-assistant"][0]["name"], "x"); self.assertEqual(by["home"], [])


class Hook(unittest.TestCase):
    def test_guardrails_and_note_go_into_the_request(self):
        m = hook()
        meta = {"melli_guardrails": ["melli-kinderschutz"], "melli_hint": "Du sprichst mit einem Kind."}
        d = m.apply_profile({"messages": [{"role": "user", "content": "hi"}], "guardrails": ["other"]}, meta, "acompletion")
        self.assertEqual(d["guardrails"], ["other", "melli-kinderschutz"])
        self.assertEqual(d["messages"][0], {"role": "system", "content": "Du sprichst mit einem Kind."})
        d = m.apply_profile({"messages": [{"role": "system", "content": "Sei kurz."}, {"role": "user", "content": "hi"}]}, meta, "acompletion")
        self.assertEqual(d["messages"][0]["content"], "Du sprichst mit einem Kind.\n\nSei kurz."); self.assertEqual(len(d["messages"]), 2)
        d = m.apply_profile({"system": "Sei kurz.", "messages": []}, meta, "anthropic_messages")
        self.assertTrue(d["system"].startswith("Du sprichst mit einem Kind."))
        d = m.apply_profile({"system": [{"type": "text", "text": "x"}], "messages": []}, meta, "anthropic_messages")
        self.assertEqual(d["system"][0]["text"], "Du sprichst mit einem Kind.")

    def test_normal_keys_are_untouched(self):
        m = hook()
        d = {"messages": [{"role": "user", "content": "hi"}]}
        self.assertEqual(m.apply_profile(dict(d), {}, "acompletion"), d)


class Api(unittest.TestCase):
    def test_migration_moves_servers_into_the_group_and_grants_normal_keys_first(self):
        c, db, fake = make()
        r = c.get("/api/profiles/options").json()
        self.assertTrue(all(not s["allow_all_keys"] and s["mcp_access_groups"] == ["melli-alle"] for s in fake.servers))
        default = next(k for k in fake.keys if k["token"] == "h-default")
        self.assertEqual(default["object_permission"], {"mcp_access_groups": ["melli-alle"]})
        partner = next(k for k in fake.keys if k["token"] == "h-partner")
        self.assertNotIn("object_permission", partner)                            # a partner shares models, never tools
        first_put = next(i for i, x in enumerate(fake.calls) if x[0] == "PUT")
        last_grant = max(i for i, x in enumerate(fake.calls) if x[1] == "/key/update")
        self.assertLess(last_grant, first_put)                                      # keys before servers: nobody loses a tool in between
        n = len(fake.calls); c.get("/api/profiles/options")
        self.assertFalse([x for x in fake.calls[n:] if x[1] == "/key/update"])     # only once
        self.assertEqual([s["name"] for s in r["servers"]], ["homeassistant", "melli"])

    def test_create_child_key_with_guardrail(self):
        c, db, fake = make()
        self.assertFalse(c.get("/api/profiles/options").json()["kid_guard"])
        self.assertEqual(c.post("/api/guardrails/kinderschutz").status_code, 200)
        self.assertEqual(fake.guardrails, ["melli-kinderschutz"])
        spec = next(x[2] for x in fake.calls if x[1] == "/guardrails")["guardrail"]["litellm_params"]
        self.assertEqual(spec["guardrail"], "litellm_content_filter"); self.assertFalse(spec["default_on"])
        self.assertIn("harm_toxic_abuse_de", [x["category"] for x in spec["categories"]])
        r = c.post("/api/keys", json={"alias": "Mia", "profile": "kind", "tools": {"homeassistant": ["GetLiveContext"]}, "guardrails": ["melli-kinderschutz"]}).json()
        self.assertEqual(r["profile"], "kind"); self.assertTrue(r["local_only"])
        k = next(k for k in fake.keys if k["key_alias"] == "Mia")
        self.assertEqual(k["object_permission"]["mcp_servers"], ["homeassistant"])
        listed = next(x for x in c.get("/api/keys").json() if x["alias"] == "Mia")
        self.assertEqual((listed["profile"], listed["guardrails"], listed["tools"]), ("kind", ["melli-kinderschutz"], {"homeassistant": ["GetLiveContext"]}))

    def test_change_rights_of_a_child_key_only(self):
        c, db, fake = make()
        c.post("/api/keys", json={"alias": "Mia", "profile": "kind", "tools": {}})
        r = c.put("/api/keys/h-Mia/rights", json={"tools": {"melli": ["pool_status"]}, "guardrails": [], "hint": False})
        self.assertEqual(r.status_code, 200)
        k = next(k for k in fake.keys if k["key_alias"] == "Mia")
        self.assertEqual(k["object_permission"]["mcp_tool_permissions"], {"melli": ["pool_status"]})
        self.assertEqual(k["metadata"]["melli_hint"], ""); self.assertTrue(k["metadata"]["local_only"])
        self.assertEqual(c.put("/api/keys/h-default/rights", json={"tools": {}}).status_code, 400)

    def test_old_litellm_says_so(self):
        c, db, fake = make()
        fake.__class__ = type("Old", (FakeLiteLLM,), {"__call__": lambda self, req: httpx.Response(404, json={}) if req.url.path == "/guardrails" else FakeLiteLLM.__call__(self, req)})
        r = c.post("/api/guardrails/kinderschutz")
        self.assertEqual(r.status_code, 501); self.assertIn("LiteLLM aktualisieren", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
