"""F22.8: GET /api/status for other programs (API key or login, counts only, no addresses)."""
import json, os, tempfile, time, unittest
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app

CFG = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://litellm.test", "litellm_master_key": "k"}
GOOD = "sk-good-key"


def make():
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, dict(CFG)); s = Sync(e)
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path == "/key/info":
            if req.headers.get("authorization") == f"Bearer {GOOD}":
                return httpx.Response(200, json={"key": "hashed", "info": {"key_alias": "app", "blocked": None, "expires": None}})
            return httpx.Response(401, json={"error": {"message": "Authentication Error"}})
        return httpx.Response(404)

    s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c = TestClient(create_app(e, s))
    # one machine with two models, one alias over both
    d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
    db.update("devices", "id", d["id"], state="active", display_name="pc-3090")
    eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://10.0.0.5:1234", "online"))
    db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "qwen-27b"))
    db.x("INSERT INTO aliases(name,models) VALUES(?,?)", ("coder", json.dumps(["qwen-27b", "missing-model"])))
    db.x("INSERT INTO aliases(name,models) VALUES(?,?)", ("nowhere", json.dumps(["missing-model"])))
    now = time.time()
    for i, (ok, ms) in enumerate([(1, 1000), (1, 2000), (1, 3000), (0, None)]):
        db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external) VALUES(?,?,?,?,?,?,?,?,0)",
             (f"r{i}", now - 60, "10.0.0.9", "coder", "qwen-27b", "pc-3090", ms, ok))
    db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external) VALUES(?,?,?,?,?,?,?,?,0)",
         ("old", now - 7200, "10.0.0.9", "coder", "qwen-27b", "pc-3090", 9000, 1))
    return c, e, db, seen


class T(unittest.TestCase):
    def test_401_without_auth_or_with_bad_key(self):
        c, e, db, seen = make()
        self.assertEqual(c.get("/api/status").status_code, 401)
        self.assertEqual(c.get("/api/status", headers={"Authorization": "Bearer sk-wrong"}).status_code, 401)
        self.assertEqual(c.get("/api/status", headers={"Authorization": "Basic abc"}).status_code, 401)

    def test_valid_key_shape_and_cache(self):
        c, e, db, seen = make()
        r = c.get("/api/status", headers={"Authorization": f"Bearer {GOOD}"})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["devices_online"], 1)
        self.assertTrue(j["version"])
        a = {x["name"]: x for x in j["aliases"]}
        self.assertEqual(a["coder"]["available"], True)
        self.assertEqual(a["coder"]["models"], ["qwen-27b"])
        self.assertEqual(a["coder"]["machines"], 1)
        self.assertEqual(a["coder"]["requests_1h"], 4)             # the call two hours ago does not count
        self.assertEqual(a["coder"]["error_rate"], 0.25)
        self.assertEqual(a["coder"]["p50_ms"], 2000)
        self.assertFalse(a["coder"]["always_local"])
        self.assertEqual(a["nowhere"], {"name": "nowhere", "available": False, "models": [], "machines": 0, "p50_ms": None,
                                        "error_rate": None, "requests_1h": 0, "always_local": False})
        # no addresses, no device names
        for secret in ("pc-3090", "10.0.0.5", "10.0.0.9", "dc:a6"):
            self.assertNotIn(secret, r.text)
        # the key is sent only as a header, never in the URL
        self.assertEqual(len(seen), 1)
        self.assertNotIn(GOOD, str(seen[0].url))
        # second call within a minute: answered from the cache
        self.assertEqual(c.get("/api/status", headers={"Authorization": f"Bearer {GOOD}"}).status_code, 200)
        self.assertEqual(len(seen), 1)

    def test_admin_session_works_without_key(self):
        c, e, db, seen = make()
        c.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(c.get("/api/status").status_code, 200)
        self.assertEqual(seen, [])

    def test_always_local_column_is_reported_when_present(self):
        c, e, db, seen = make()
        cols = {r["name"] for r in db.q("PRAGMA table_info(aliases)")}
        if "always_local" not in cols:
            db.x("ALTER TABLE aliases ADD COLUMN always_local INTEGER DEFAULT 0")
        db.x("UPDATE aliases SET always_local=1 WHERE name='coder'")
        c.post("/api/login", json={"password": "pw-test"})
        a = {x["name"]: x for x in c.get("/api/status").json()["aliases"]}
        self.assertTrue(a["coder"]["always_local"])
        self.assertFalse(a["nowhere"]["always_local"])

    def test_expired_key_detection(self):
        from melli import status
        self.assertTrue(status._expired({"expires": "2000-01-01T00:00:00Z"}))
        self.assertFalse(status._expired({"expires": None}))


if __name__ == "__main__":
    unittest.main()
