"""SearXNG with one button (#5): settings that make the JSON API work, a real search before anything is registered,
MCP wrapper + LiteLLM search tool, and everything removed again."""
import json, os, tempfile, unittest
from unittest import mock
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import searxng as sx, ssh as sshmod


class Pure(unittest.TestCase):
    def test_settings_switch_on_json_and_off_the_limiter(self):
        y = sx.settings_yml("abc")
        self.assertIn("    - json\n", y); self.assertIn("limiter: false", y); self.assertIn('secret_key: "abc"', y)
        self.assertIn("use_default_settings: true", y)

    def test_start_command_keeps_existing_settings(self):
        cmd = sx.start_cmd("abc")
        self.assertIn("[ -s $HOME/.melli/searxng/settings.yml ] ||", cmd)       # a restart does not overwrite the secret
        self.assertIn("-p 9210:8080", cmd); self.assertIn("searxng/searxng", cmd)

    def test_search_tool_points_at_the_container(self):
        p = sx.search_tool_spec("10.0.0.7")["search_tool"]
        self.assertEqual((p["search_tool_name"], p["litellm_params"]), ("searxng", {"search_provider": "searxng", "api_base": "http://10.0.0.7:9210"}))


def make(search_ok=True, search_tools_known=True):
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://litellm.test", "litellm_master_key": "k", "port": 8770}
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, cfg); s = Sync(e)
    d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:07")
    db.update("devices", "id", d["id"], state="active", display_name="HOAS", ssh_user="severin")
    db.x("UPDATE devices SET last_ip='10.0.0.7' WHERE id=?", (d["id"],))
    calls = []

    def lite(req):
        body = json.loads(req.content) if req.content else {}
        calls.append((req.method, req.url.path, body))
        if req.method == "POST" and req.url.path == "/v1/mcp/server":
            return httpx.Response(201, json={"server_id": "s1", **body})
        if req.url.path.startswith("/search_tools"):
            if not search_tools_known:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"search_tool_id": "st1"})
        return httpx.Response(200, json=[])
    s.http = httpx.AsyncClient(transport=httpx.MockTransport(lite))
    e.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"results": []}) if search_ok else httpx.Response(403, text="forbidden")))
    c = TestClient(create_app(e, s)); c.post("/api/login", json={"password": "pw-test"})
    return c, d, calls


class Launch(unittest.TestCase):
    def setUp(self):
        self.cmds = []
        async def fake_run(cfg, dev, command, timeout=30):
            self.cmds.append(command); return {"exit": 0, "stdout": "", "stderr": ""}
        self.p = mock.patch.object(sshmod, "run", fake_run); self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_one_button_starts_both_and_registers_both(self):
        c, d, calls = make()
        r = c.post("/api/mcp/launch", json={"key": "searxng", "device_id": d["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("searxng/searxng", self.cmds[0])
        self.assertIn("mcp-searxng", self.cmds[1]); self.assertIn("SEARXNG_URL=http://10.0.0.7:9210", self.cmds[1])
        mcp = next(b for m, p, b in calls if p == "/v1/mcp/server" and m == "POST")
        self.assertEqual(mcp["url"], "http://10.0.0.7:9211/mcp"); self.assertFalse(mcp["allow_all_keys"]); self.assertEqual(mcp["mcp_access_groups"], ["melli-alle"])
        self.assertTrue(any(p == "/search_tools" for m, p, b in calls))
        self.assertTrue(next(x for x in c.get("/api/mcp/catalog").json()["entries"] if x["key"] == "searxng")["running"])
        c.delete("/api/mcp/s1")
        self.assertIn("docker rm -f melli-mcp-searxng melli-searxng", self.cmds[-1])
        self.assertTrue(any(m == "DELETE" and p == "/search_tools/st1" for m, p, b in calls))

    def test_nothing_is_registered_when_the_search_does_not_answer(self):
        c, d, calls = make(search_ok=False)
        with mock.patch.object(sx, "ready", mock.AsyncMock(return_value=(False, "JSON-Format ist abgeschaltet (settings.yml)"))):
            r = c.post("/api/mcp/launch", json={"key": "searxng", "device_id": d["id"]})
        self.assertEqual(r.status_code, 502); self.assertIn("JSON-Format", r.json()["detail"])
        self.assertFalse([p for m, p, b in calls if p == "/v1/mcp/server" and m == "POST"])

    def test_old_litellm_without_search_tools_still_gets_the_mcp_tool(self):
        c, d, calls = make(search_tools_known=False)
        r = c.post("/api/mcp/launch", json={"key": "searxng", "device_id": d["id"]})
        self.assertEqual(r.status_code, 200); self.assertIn("/v1/search", r.json()["note"])


if __name__ == "__main__":
    unittest.main()
