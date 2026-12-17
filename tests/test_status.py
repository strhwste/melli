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
NUMBERS = "sk-may-read-numbers"      # key with the right "Status lesen"


def make():
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, dict(CFG)); s = Sync(e)
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path == "/key/info":
            if req.headers.get("authorization") == f"Bearer {GOOD}":
                return httpx.Response(200, json={"key": "hashed", "info": {"key_alias": "app", "blocked": None, "expires": None}})
            if req.headers.get("authorization") == f"Bearer {NUMBERS}":
                return httpx.Response(200, json={"key": "hashed2", "info": {"key_alias": "ha", "metadata": {"melli_status": True}}})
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
        db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external,loaded,prompt_tokens,completion_tokens) VALUES(?,?,?,?,?,?,?,?,0,0,10,5)",
             (f"r{i}", now - 60, "10.0.0.9", "coder", "qwen-27b", "pc-3090", ms, ok))
    db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external,loaded,prompt_tokens,completion_tokens) VALUES(?,?,?,?,?,?,?,?,0,0,10,5)",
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
        self.assertEqual([r.url.path for r in seen if r.url.path == "/key/info"], [])     # no key check; the price list may be asked for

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
        self.assertNotIn("pool", c.get("/api/status", headers={"Authorization": f"Bearer {GOOD}"}).json())     # costs only with the right
        r = c.get("/api/status", headers={"Authorization": f"Bearer {NUMBERS}"})
        p = r.json()["pool"]
        self.assertEqual(p["devices_online"], 1); self.assertEqual(p["devices_total"], 1)
        for k in ("tokens_today", "calls_today", "local_pct", "saved_today", "saved_30d", "energy_cost_today", "currency", "running", "req_per_min"):
            self.assertIn(k, p)
        for k in ("devices", "recent", "live", "history"):                  # they hold names
            self.assertNotIn(k, p)
        for secret in ("pc-3090", "10.0.0.5", "10.0.0.9"):
            self.assertNotIn(secret, r.text)

    def test_mqtt_pool_entities_and_states(self):
        from melli import ha, status
        c, e, db, seen = make()
        db.x("UPDATE calls SET prompt_tokens=100, completion_tokens=20, tps=30.0 WHERE id='r0'")
        p = status.pool(e, None, cache_s=0)
        self.assertEqual(p["devices"], [{"name": "pc-3090", "status": "online", "state": "ready", "paused": False, "running": 0, "loaded": ["qwen-27b"], "wake": False}])
        st = ha.pool_states(p)
        self.assertEqual(st["melli/pool/devices_online"], "1")
        self.assertEqual(st["melli/pool/litellm"], "Fehler")      # no sync given: not "ok"
        self.assertIn(st["melli/pool/local_pct"], ("100.0", "None"))   # "None" only when today has no call yet (just after midnight)
        recent = json.loads(st["melli/pool/last_request/attr"])["recent"]
        self.assertLessEqual(len(recent), status.RECENT_N)
        self.assertTrue(all(set(x) == {"ts", "app", "model", "device", "tin", "tout", "tps", "ok", "external"} for x in recent))
        topics = dict(ha.pool_discovery("€"))
        for t, cfg in topics.items():                             # every entity carries its key: the dashboard card finds it by that
            key = t.split("/")[3]
            self.assertEqual(json.loads(st[cfg["json_attributes_topic"]])["melli_key"], key)
            if key != "online":
                self.assertIn(cfg["state_topic"], st)
        tok = topics["homeassistant/sensor/melli_pool/tokens_today/config"]
        self.assertEqual(tok["state_class"], "total_increasing")
        self.assertEqual(tok["device"]["identifiers"], ["melli_pool"])
        online = topics["homeassistant/binary_sensor/melli_pool/online/config"]
        self.assertEqual(online["state_topic"], "melli/status"); self.assertNotIn("availability_topic", online)
        for t, v in st.items():
            self.assertIsInstance(v, str, t)

    CATALOG = [{"id": "x/qwen-27b", "name": "Q", "in": 1.0, "out": 2.0, "ctx": 1, "params": 27}]

    def test_savings_use_the_comparison_models_never_the_example_price(self):
        from melli import openrouter, status
        c, e, db, seen = make()
        now = time.time()
        db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,duration_ms,ok,external,loaded,prompt_tokens,completion_tokens) VALUES('big',?,'10.0.0.9','coder','my-own','pc-3090',1000,1,0,0,2000000,1000000)", (now - 3,))
        p = status.pool(e, None, now=now, cache_s=0, models=self.CATALOG)
        self.assertIsNone(p["saved_30d"]); self.assertEqual(p["priced_pct_30d"], 0.0)          # practically nothing has a price: unknown, not "saved nothing"
        db.put("openrouter_map", {"my-own": "x/qwen-27b"})
        p = status.pool(e, None, now=now, cache_s=0, models=self.CATALOG)
        self.assertAlmostEqual(p["api_cost_30d"], 4.0, places=2)                               # 2M in at 1 + 1M out at 2; the example price would say 21
        self.assertEqual(p["saved_30d"], round(p["api_cost_30d"] - p["energy_cost_30d"], 2)); self.assertEqual(p["priced_pct_30d"], 100.0)
        same = openrouter.savings(db, self.CATALOG, e.s("openrouter_map"), 0, 1.0, now - 30 * 86400)
        self.assertEqual(round(same["openrouter_cost"], 2), p["api_cost_30d"])                  # same calculation as the statistics page
        db.put("usd_rate", 0.5)
        self.assertAlmostEqual(status.pool(e, None, now=now, cache_s=0, models=self.CATALOG)["api_cost_30d"], 2.0, places=2)
        p = status.pool(e, None, now=now, cache_s=0, models=None)                              # no price list: unknown, not a guess
        self.assertIsNone(p["saved_30d"]); self.assertIsNone(p["saved_today"]); self.assertIsNotNone(p["energy_cost_30d"])

    def test_history_per_hour_day_and_app(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from melli import status
        c, e, db, seen = make()
        db.x("DELETE FROM calls")
        B = ZoneInfo("Europe/Berlin")
        at = lambda d, h, m=0: datetime(2026, 12, d, h, m, tzinfo=B).timestamp()
        def call(i, ts, tok, app="OpenCode", ok=1, tps=None, ttft=None):
            db.x("INSERT INTO calls(id,ts,client_ip,client_app,model_req,model_served,device,ok,external,loaded,prompt_tokens,completion_tokens,tps,ttft_ms) VALUES(?,?,?,?,'m','m','pc',?,0,0,?,0,?,?)",
                 (str(i), ts, "10.0.0.9", app, ok, tok, tps, ttft))
        call(1, at(17, 0, 10), 100, tps=40.0, ttft=800)       # 23:10 UTC the day before: today in Berlin
        call(2, at(17, 14), 50, app="Unbekannt", tps=20.0, ttft=1200)
        call(3, at(17, 14, 5), 999, ok=0)                     # failed: not counted
        call(4, at(16, 10), 70); call(5, at(16, 20), 30)      # yesterday, before and after this time of day
        call(6, at(4, 12), 7); call(7, at(3, 12), 5)          # first day of the window, one day too old
        h = status.history(db, at(17, 15))
        self.assertEqual((h["hour"], h["hours"][0], h["hours"][14], sum(h["hours"])), (15, 100, 50, 150))
        self.assertEqual((h["hours_yesterday"][10], h["hours_yesterday"][20], h["yesterday_same_time"]), (70, 30, 70))
        self.assertEqual((len(h["days"]), h["days"][0], h["days"][-2], h["days"][-1]), (14, 7, 100, 150))
        self.assertEqual(h["apps"], [{"name": "OpenCode", "tokens": 100}, {"name": "10.0.0.9", "tokens": 50}])
        self.assertEqual((h["tps"], h["ttft_ms"]), (30.0, 1200))
        for i in range(6):
            call(f"a{i}", at(17, 9), 10 + i, app=f"App {i}")
        h = status.history(db, at(17, 15))
        self.assertEqual(len(h["apps"]), 5); self.assertEqual(h["apps"][-1]["name"], "")         # the rest in one line
        self.assertEqual(sum(a["tokens"] for a in h["apps"]), sum(h["hours"]))

    def test_savings_trend_compares_with_the_same_time_yesterday(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from melli import status
        c, e, db, seen = make()
        now = datetime(2026, 12, 17, 15, tzinfo=ZoneInfo("Europe/Berlin")).timestamp()
        db.x("DELETE FROM calls")
        ins = lambda i, ts, tin: db.x("INSERT INTO calls(id,ts,client_ip,model_req,model_served,device,ok,external,loaded,prompt_tokens,completion_tokens) VALUES(?,?,'x','qwen-27b','qwen-27b','pc-3090',1,0,0,?,0)", (i, ts, tin))
        ins("a", now - 3600, 5_000_000)
        self.assertIsNone(status.pool(e, None, now=now, cache_s=0, models=self.CATALOG)["saved_yesterday"])      # nothing recorded yesterday: no arrow
        ins("old", now - 3 * 86400, 1); ins("b", now - 86400 - 3600, 2_000_000); ins("c", now - 86400 + 3600, 9_000_000)
        p = status.pool(e, None, now=now, cache_s=0, models=self.CATALOG)
        self.assertAlmostEqual(p["saved_yesterday"], 2.0, places=1)      # only until 15:00, not the 9 million after
        self.assertAlmostEqual(p["saved_today"], 5.0, places=1)

    def test_services_ready_on_demand_off(self):
        from melli import status
        c, e, db, seen = make()
        did = db.one("SELECT id FROM devices WHERE display_name='pc-3090'")["id"]
        get = lambda: status.services(e, e.devices_view(), set())
        self.assertEqual(get(), {"llm": "ready"})
        w = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "whisper", 8001, "http://10.0.0.5:8001", "offline"))
        self.assertEqual(get(), {"llm": "ready", "stt": "off"})
        db.put("ondemand", {str(w): {"container": "melli-whisper", "idle_min": 10}})
        self.assertEqual(get()["stt"], "on_demand")
        db.x("UPDATE endpoints SET status='offline' WHERE server_type='lmstudio'"); db.update("devices", "id", did, present=0)
        self.assertEqual(get(), {"llm": "off", "stt": "off"})             # the machine itself is off: nothing can start the container
        db.update("devices", "id", did, auto_wake=1, wol_enabled=1, mac="dc:a6:32:aa:bb:cc")
        self.assertEqual(get()["llm"], "on_demand")                      # Melli wakes the machine for a request
        db.update("devices", "id", did, state="paused")
        self.assertEqual(get(), {})

    def test_live_requests_and_wake_attribute(self):
        from melli import ha, status
        c, e, db, seen = make()
        e.flow.event({"id": "q", "kind": "start", "client": "OpenCode · Laptop", "model": "auto"}, now=time.time())
        self.assertEqual(status.live(e), [])                             # not sent to a machine yet
        e.flow.event({"id": "q", "kind": "dispatch", "device": "pc-3090", "served": "qwen-27b"})
        l = status.live(e)
        self.assertEqual([(x["app"], x["model"], x["device"]) for x in l], [("OpenCode", "qwen-27b", "pc-3090")])
        self.assertEqual(ha.pool_states(status.pool(e, None, cache_s=0))["melli/pool/running"], "1")
        e.flow.event({"id": "q", "kind": "end", "ok": True})
        self.assertEqual(status.live(e), [])
        d = next(x for x in e.devices_view() if x["display_name"] == "pc-3090")
        topics = {t: p for t, p in ha.discovery(d) if "/switch/" in t}
        attr = json.loads(ha.states(d)[next(iter(topics.values()))["json_attributes_topic"]])
        self.assertEqual(attr, {"melli_key": "wake", "machine": "pc-3090"})

    def test_savings_unknown_when_no_used_model_has_a_price(self):
        from melli import status
        c, e, db, seen = make()
        p = status.pool(e, None, cache_s=0, models=[{"id": "x/other-8b", "name": "O", "in": 1.0, "out": 2.0, "ctx": 1, "params": 8}])
        self.assertIsNone(p["saved_30d"]); self.assertEqual(p["priced_pct_30d"], 0.0)

    def test_prices_arriving_later_replace_the_cached_unknown(self):
        from melli import status
        c, e, db, seen = make()
        self.assertIsNone(status.pool(e, None, models=None)["saved_30d"])
        self.assertIsNotNone(status.pool(e, None, models=self.CATALOG)["saved_30d"])

    def test_three_power_states(self):
        from melli.power import power_state
        now, ips = 1000000.0, {"10.0.0.1"}
        d = {"status": "offline", "last_ip": "10.0.0.5", "present": 1, "last_seen": now - 30}
        self.assertEqual(power_state({**d, "status": "online"}, now, ips), "ready")
        self.assertEqual(power_state(d, now, ips), "on")
        self.assertEqual(power_state({**d, "present": 0}, now, ips), "off")
        self.assertEqual(power_state({**d, "last_seen": now - 86400}, now, ips), "off")         # "present" left over from before a restart
        self.assertEqual(power_state({**d, "present": 0, "last_ip": "10.0.0.1"}, now, ips), "on")   # Melli itself runs there

    def test_hermes_sensor_only_where_melli_runs_hermes(self):
        import asyncio
        from types import SimpleNamespace as N
        from melli import ha, status
        c, e, db, seen = make()
        code = [200]
        sync = N(http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(code[0] if r.url.path == "/health" else 404))))
        self.assertIsNone(asyncio.run(status.hermes_running(e, sync)))
        self.assertFalse(any("hermes" in t for t, _ in ha.pool_discovery()))
        db.put("hermes", {"device_id": db.one("SELECT id FROM devices WHERE display_name='pc-3090'")["id"]})
        self.assertTrue(asyncio.run(status.hermes_running(e, sync)))
        code[0] = 502
        self.assertFalse(asyncio.run(status.hermes_running(e, sync)))
        self.assertTrue(any("/hermes/" in t for t, _ in ha.pool_discovery(hermes=True)))

    def test_outdated_entities_are_taken_back(self):
        from melli import ha
        old = "homeassistant/sensor/melli_pool/saved_24h/config"
        keep = "homeassistant/sensor/melli_pc_1/status/config"
        gone = "homeassistant/switch/melli_alt_2/wake/config"
        known = {old: {"state_topic": "melli/pool/saved_24h"}, keep: {"state_topic": "melli/pc_1/status"},
                 gone: {"state_topic": "melli/alt_2/status"}, "homeassistant/binary_sensor/melli_pool/x/config": {"state_topic": "melli/status"}}
        out = ha.outdated(known, {keep}, {"melli/pc_1/status"})
        self.assertEqual(set(out), {old, "melli/pool/saved_24h", gone, "melli/alt_2/status", "homeassistant/binary_sensor/melli_pool/x/config"})
        self.assertTrue(ha.is_ours(old)); self.assertFalse(ha.is_ours("homeassistant/sensor/0x00158d/temperature/config"))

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
