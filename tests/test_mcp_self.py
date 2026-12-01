"""Melli as an MCP server: protocol, token, the two levels (lesen / handeln), the switch that registers it in LiteLLM."""
import json, os, tempfile, unittest
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync, save_secret, load_secrets
from melli.api import create_app
from melli import mcp_server, net

TOK = "mcp-test-token"


def make():
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://litellm.test", "litellm_master_key": "k", "port": 8770}
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, cfg); s = Sync(e)
    servers = []                                     # fake LiteLLM MCP server list

    def lite(req: httpx.Request):
        if req.url.path == "/v1/mcp/server" and req.method == "GET":
            return httpx.Response(200, json=servers)
        if req.url.path == "/v1/mcp/server" and req.method == "POST":
            sv = {**json.loads(req.content), "server_id": "sid-1"}; servers.append(sv); return httpx.Response(200, json=sv)
        if req.url.path == "/v1/mcp/server" and req.method == "PUT":
            b = json.loads(req.content); servers[:] = [{**x, **b} if x["server_id"] == b["server_id"] else x for x in servers]; return httpx.Response(200, json=b)
        if req.url.path.startswith("/v1/mcp/server/") and req.method == "DELETE":
            servers[:] = [x for x in servers if x["server_id"] != req.url.path.rsplit("/", 1)[1]]; return httpx.Response(200, json={})
        return httpx.Response(404, json={})
    s.http = httpx.AsyncClient(transport=httpx.MockTransport(lite))
    d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:01")
    db.update("devices", "id", d["id"], state="active", display_name="Gaming-PC", wol_enabled=1)
    eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://10.0.0.7:1234", "online"))
    db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "qwen3-8b"))
    db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,0)", (eid, "gemma-27b"))
    return TestClient(create_app(e, s)), e, db, cfg, servers, d


def rpc(c, method, params=None, id=1, tok=TOK):
    msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {}), **({"id": id} if id is not None else {})}
    return c.post("/mcp", json=msg, headers={"Authorization": f"Bearer {tok}", "Accept": "application/json, text/event-stream"})


def call(c, name, args=None):
    r = rpc(c, "tools/call", {"name": name, "arguments": args or {}}).json()["result"]
    return r["isError"], r["content"][0]["text"]


class T(unittest.TestCase):
    def test_needs_own_token(self):
        c, e, db, cfg, *_ = make()
        self.assertEqual(rpc(c, "tools/list").status_code, 401)                    # no token yet: closed
        save_secret(cfg, mcp_server.TOKEN_SECRET, TOK)
        self.assertEqual(rpc(c, "tools/list", tok="wrong").status_code, 401)
        self.assertEqual(rpc(c, "tools/list", tok="tok").status_code, 401)          # the internal token does not open it
        self.assertEqual(rpc(c, "tools/list").status_code, 200)
        self.assertEqual(c.get("/mcp").status_code, 405)                            # no SSE stream, allowed by the spec

    def test_protocol_shapes(self):
        c, e, db, cfg, *_ = make()
        save_secret(cfg, mcp_server.TOKEN_SECRET, TOK)
        r = rpc(c, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        self.assertEqual(r.headers["content-type"], "application/json")
        res = r.json()["result"]
        self.assertEqual(res["protocolVersion"], "2025-03-26"); self.assertIn("tools", res["capabilities"]); self.assertEqual(res["serverInfo"]["name"], "melli")
        n = rpc(c, "notifications/initialized", id=None)
        self.assertEqual((n.status_code, n.content), (202, b""))
        self.assertEqual(rpc(c, "ping").json()["result"], {})
        self.assertEqual(rpc(c, "nope").json()["error"]["code"], -32601)
        self.assertEqual(rpc(c, "tools/call", {"name": "nope"}).json()["error"]["code"], -32602)
        batch = c.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/initialized"}], headers={"Authorization": f"Bearer {TOK}"}).json()
        self.assertEqual(len(batch), 1)

    def test_read_tools(self):
        c, e, db, cfg, *_ = make()
        save_secret(cfg, mcp_server.TOKEN_SECRET, TOK)
        names = {t["name"] for t in rpc(c, "tools/list").json()["result"]["tools"]}
        self.assertIn("pool_status", names); self.assertNotIn("wake_machine", names)
        err, text = call(c, "pool_status")
        self.assertFalse(err, text)
        m = json.loads(text)["machines"][0]
        self.assertEqual((m["name"], m["status"], m["loaded_models"], m["can_wake"]), ("Gaming-PC", "an", ["qwen3-8b"], True))
        self.assertNotIn("ssh_host_key", text); self.assertNotIn("mac", m)                       # only chosen fields
        models = {x["model"]: x for x in json.loads(call(c, "models")[1])["models"]}
        self.assertEqual(models["qwen3-8b"]["loaded_on"], ["Gaming-PC"]); self.assertEqual(models["gemma-27b"]["loaded_on"], [])
        for name, args in (("current_load", {}), ("statistics", {"range": "7d"}), ("recent_events", {"machine": "gaming"}), ("recent_requests", {}), ("jobs", {})):
            err, text = call(c, name, args); self.assertFalse(err, f"{name}: {text}")
        err, text = call(c, "machine_models", {"machine": "Drucker"})
        self.assertTrue(err); self.assertIn("Gaming-PC", text)                                  # tells the model which names exist

    def test_actions_only_when_allowed(self):
        c, e, db, cfg, servers, d = make()
        save_secret(cfg, mcp_server.TOKEN_SECRET, TOK)
        db.update("devices", "id", d["id"], present=0)
        db.x("UPDATE endpoints SET status='offline'")
        sent = []; orig = net.wake_on_lan; net.wake_on_lan = lambda mac, bc: sent.append(mac)
        try:
            err, text = call(c, "wake_machine", {"machine": "gaming-pc"})                      # off: refused even when called directly
            self.assertTrue(err); self.assertIn("ausgeschaltet", text); self.assertEqual(sent, [])
            c.post("/api/login", json={"password": "pw-test"})
            c.put("/api/mcp-self", json={"actions": True})
            self.assertIn("wake_machine", {t["name"] for t in rpc(c, "tools/list").json()["result"]["tools"]})
            err, text = call(c, "wake_machine", {"machine": "gaming-pc"})
            self.assertFalse(err, text); self.assertEqual(sent, ["dc:a6:32:aa:bb:01"])
            self.assertTrue(any(h["kind"] == "mcp-ki" and "wake_machine" in h["detail"] for h in db.q("SELECT * FROM history")))   # the user sees what the AI did
            db.update("devices", "id", d["id"], device_class="mobil")
            err, text = call(c, "wake_machine", {"machine": "Gaming-PC"})
            self.assertTrue(err); self.assertEqual(len(sent), 1)                                # phones are never woken: the UI's check holds
        finally:
            net.wake_on_lan = orig

    def test_switch_registers_in_litellm(self):
        c, e, db, cfg, servers, d = make()
        self.assertEqual(c.get("/api/mcp-self").status_code, 401)
        c.post("/api/login", json={"password": "pw-test"})
        self.assertFalse(c.get("/api/mcp-self").json()["enabled"])
        r = c.put("/api/mcp-self", json={"enabled": True}).json()
        self.assertTrue(r["enabled"]); self.assertEqual(len(servers), 1)
        sv = servers[0]
        self.assertEqual((sv["alias"], sv["url"], sv["auth_type"]), ("melli", "http://127.0.0.1:8770/mcp", "bearer_token"))
        tok = load_secrets(cfg)[mcp_server.TOKEN_SECRET]
        self.assertEqual(sv["credentials"]["auth_value"], tok); self.assertNotEqual(tok, cfg["internal_token"])
        c.put("/api/mcp-self", json={"enabled": True})                                       # idempotent: updates, no second entry
        self.assertEqual(len(servers), 1)
        self.assertEqual(rpc(c, "tools/list", tok=tok).status_code, 200)
        self.assertFalse(c.put("/api/mcp-self", json={"enabled": False}).json()["enabled"])
        self.assertEqual(servers, [])


if __name__ == "__main__":
    unittest.main()
