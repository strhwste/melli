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
        db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external,prompt_tokens,completion_tokens) VALUES(?,?,?,?,?,?,?,?,0,10,5)",
             (f"r{i}", now - 60, "10.0.0.9", "coder", "qwen-27b", "pc-3090", ms, ok))
    db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external,prompt_tokens,completion_tokens) VALUES(?,?,?,?,?,?,?,?,0,10,5)",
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


class Pool(unittest.TestCase):
    """Issue #21: pool numbers for Home Assistant and /api/status."""
    def test_status_has_pool_numbers_without_names(self):
        c, e, db, seen = make()
        r = c.get("/api/status", headers={"Authorization": f"Bearer {GOOD}"})
        p = r.json()["pool"]
        self.assertEqual(p["devices_online"], 1); self.assertEqual(p["devices_total"], 1)
        for k in ("tokens_today", "calls_today", "local_pct", "saved_24h", "saved_30d", "energy_cost_24h", "currency", "req_per_min"):
            self.assertIn(k, p)
        self.assertNotIn("devices", p); self.assertNotIn("recent", p)
        for secret in ("pc-3090", "10.0.0.5", "10.0.0.9"):
            self.assertNotIn(secret, r.text)

    def test_mqtt_pool_entities_and_states(self):
        from melli import ha, status
        c, e, db, seen = make()
        db.x("UPDATE calls SET prompt_tokens=100, completion_tokens=20, tps=30.0 WHERE id='r0'")
        p = status.pool(e, None, cache_s=0)
        self.assertEqual(p["devices"], [{"name": "pc-3090", "status": "online"}])
        st = ha.pool_states(p)
        self.assertEqual(st["melli/pool/devices_online"], "1")
        self.assertEqual(st["melli/pool/litellm"], "Fehler")      # no sync given: not "ok"
        self.assertIn(st["melli/pool/local_pct"], ("100.0", "None"))   # "None" only when today has no call yet (just after midnight)
        recent = json.loads(st["melli/pool/last_request/attr"])["recent"]
        self.assertLessEqual(len(recent), status.RECENT_N)
        self.assertTrue(all(set(x) == {"ts", "app", "model", "device", "tin", "tout", "tps", "ok", "external"} for x in recent))
        topics = dict(ha.pool_discovery("€"))
        tok = topics["homeassistant/sensor/melli_pool/tokens_today/config"]
        self.assertEqual(tok["state_class"], "total_increasing")
        self.assertEqual(tok["device"]["identifiers"], ["melli_pool"])
        online = topics["homeassistant/binary_sensor/melli_pool/online/config"]
        self.assertEqual(online["state_topic"], "melli/status"); self.assertNotIn("availability_topic", online)
        for t, v in st.items():
            self.assertIsInstance(v, str, t)

    def test_recent_attribute_stays_under_recorder_limit(self):
        from melli import ha
        big = [{"ts": 1, "app": "x" * 2000, "model": "m", "device": "d", "tin": 1, "tout": 1, "tps": 1, "ok": True, "external": False}] * 20
        self.assertLess(len(json.dumps({"recent": ha._fit(big)})), 16000)

    def test_today_starts_at_midnight_in_berlin_not_utc(self):
        from melli import status
        from datetime import datetime, timezone
        now = datetime(2026, 7, 1, 22, 30, tzinfo=timezone.utc).timestamp()   # 00:30 on 2 July in Berlin (summer time)
        self.assertEqual(status._midnight(now), datetime(2026, 7, 1, 22, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(status._midnight(now, "UTC"), datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(status._midnight(now, "Nirgendwo/Falsch"), status._midnight(now))

    def test_sleep_button_only_where_switch_off_is_safe(self):
        from unittest import mock
        from melli import ha
        d = {"id": 3, "display_name": "pc-3090", "device_class": "rechner", "status": "online", "endpoints": []}
        with mock.patch("melli.power.can_switch_off", return_value=(False, "nein")):
            self.assertFalse(any("/button/" in t for t, _ in ha.discovery(d)))
        with mock.patch("melli.power.can_switch_off", return_value=(True, "")):
            b = next(p for t, p in ha.discovery(d) if "/button/" in t)
        self.assertEqual(b["command_topic"], "melli/pc_3090_3/sleep/set")

    def test_sleep_press_uses_the_safe_switch_off(self):
        import asyncio
        from unittest import mock
        from melli import ha
        c, e, db, seen = make()
        did = db.one("SELECT id FROM devices WHERE display_name='pc-3090'")["id"]
        called = []

        class P:
            busy = {}
            async def switch_off(self, d, why="", manual=False):
                called.append((d["id"], why, manual))
        e.power = P()

        async def go(ok):
            with mock.patch("melli.power.can_switch_off", return_value=(ok, "")):
                r = ha.handle_sleep(e, f"pc_3090_{did}")
            await asyncio.sleep(0)
            return r
        self.assertFalse(asyncio.run(go(False))); self.assertEqual(called, [])
        self.assertTrue(asyncio.run(go(True))); self.assertEqual(called, [(did, "Home Assistant", True)])


if __name__ == "__main__":
    unittest.main()
