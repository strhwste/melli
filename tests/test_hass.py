"""Home Assistant plugs: reading watts, the plug list, and measured energy in the stats."""
import asyncio, json, os, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync, save_secret
from melli.api import create_app
from melli import hass, calllog

TEMPLATE_OUT = {"switches": [
    {"entity_id": "switch.melli_pc_1_wake", "name": "PC Aufwecken", "state": "off", "device": "PC", "area": "", "power": []},          # Melli's own: hidden
    {"entity_id": "switch.licht", "name": "Licht", "state": "on", "device": "Lampe", "area": "Flur", "power": []},
    {"entity_id": "switch.steckdose_gaming", "name": "Steckdose Gaming-PC", "state": "on", "device": "Steckdose Gaming-PC", "area": "Büro", "power": ["sensor.gaming_leistung"]}],
    "power": [{"entity_id": "sensor.gaming_leistung", "name": "Leistung", "state": "0.25", "unit": "kW", "device": "Steckdose Gaming-PC", "area": "Büro"},
              {"entity_id": "sensor.zaehler", "name": "Zähler NAS", "state": "unavailable", "unit": "W", "device": "", "area": ""}]}


def fake_ha(token="t0k"):
    seen = []

    class H(BaseHTTPRequestHandler):
        def _ok(self, body):
            self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(json.dumps(body).encode())

        def _auth(self):
            if self.headers.get("Authorization") != f"Bearer {token}":
                self.send_response(401); self.end_headers(); return False
            return True

        def do_GET(self):
            seen.append(self.path)
            if not self._auth(): return
            if self.path == "/api/config": return self._ok({"location_name": "Zuhause", "version": "2026.11.0"})
            if self.path == "/api/states/sensor.gaming_leistung": return self._ok({"state": "0.25", "attributes": {"unit_of_measurement": "kW"}})
            if self.path == "/api/states/switch.steckdose_gaming": return self._ok({"state": "on", "attributes": {}})
            self.send_response(404); self.end_headers()

        def do_POST(self):
            if not self._auth(): return
            n = int(self.headers.get("content-length", 0)); body = json.loads(self.rfile.read(n))
            assert "device_entities" in body["template"]
            self.send_response(200); self.send_header("content-type", "text/plain"); self.end_headers(); self.wfile.write(json.dumps(TEMPLATE_OUT).encode())

        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def make():
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k"}
    db = DB(os.path.join(cfg["data_dir"], "a.db")); e = Engine(db, cfg); s = Sync(e)
    c = TestClient(create_app(e, s)); c.post("/api/login", json={"password": "pw-test"})
    return c, e, db


class T(unittest.TestCase):
    def test_watts_and_address_helpers(self):
        self.assertEqual(hass.watts("0.25", "kW"), 250.0); self.assertEqual(hass.watts("12.5", "W"), 12.5)
        self.assertIsNone(hass.watts("unavailable")); self.assertIsNone(hass.watts(None))
        self.assertEqual(hass.base_from_mcp_url("http://127.0.0.1:8123/api/mcp"), "http://127.0.0.1:8123")
        self.assertEqual(hass.base_from_mcp_url(""), "")

    def test_token_only_goes_to_home_assistant(self):
        self.assertTrue(hass.looks_like_ha("Home Assistant", "")); self.assertTrue(hass.looks_like_ha("homeassistant", "http://x/api/mcp"))
        self.assertTrue(hass.looks_like_ha("", "http://127.0.0.1:8123/api/mcp")); self.assertTrue(hass.looks_like_ha("", "http://ha.local/mcp_server/sse"))
        self.assertFalse(hass.looks_like_ha("github", "http://10.0.0.9:9000/api/mcp"))                         # some other server under /api/mcp never gets the token
        servers = [{"alias": "github", "url": "http://10.0.0.9:9000/api/mcp"}, {"alias": "wetter", "url": "http://10.0.0.7:8123/api/mcp"},
                   {"alias": "homeassistant", "url": "http://192.168.178.55:8123/api/mcp"}]
        self.assertEqual(hass.pick_ha_server(servers), "http://192.168.178.55:8123")                          # the name wins over an address that merely looks like HA
        self.assertEqual(hass.pick_ha_server(servers[:2]), "http://10.0.0.7:8123")
        self.assertEqual(hass.pick_ha_server(servers[:1]), "")

    def test_measured_energy_holds_each_sample_but_not_across_gaps(self):
        wh, cov = hass.measured_wh([(0, 100.0), (30, 200.0), (60, 100.0)], 0, 90)
        self.assertAlmostEqual(wh, (30 * 100 + 30 * 200 + 30 * 100) / 3600); self.assertEqual(cov, 90)
        wh, cov = hass.measured_wh([(0, 100.0), (1000, 100.0)], 0, 1030)      # 1000 s hole: only GAP_S after the first sample counts
        self.assertEqual(cov, hass.GAP_S + 30)
        wh, cov = hass.measured_wh([(-20, 100.0)], 0, 60)                       # a sample just before the window counts from the window start
        self.assertEqual(cov, 60)

    def test_plug_list_test_and_reading_with_token(self):
        srv, seen = fake_ha()
        c, e, db = make()
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        self.assertEqual(c.get("/api/ha").json()["has_token"], False)
        self.assertEqual(c.get("/api/ha/plugs").status_code, 502)                        # no token: clear error, no crash
        c.put("/api/settings", json={"ha_url": url})
        self.assertEqual(c.put("/api/secrets/ha", json={"token": "falsch"}).status_code, 200)
        t = c.post("/api/ha/test").json(); self.assertFalse(t["ok"]); self.assertIn("401", t["error"])
        c.put("/api/secrets/ha", json={"token": "t0k"})
        t = c.post("/api/ha/test").json(); self.assertTrue(t["ok"]); self.assertEqual(t["name"], "Zuhause")
        p = c.get("/api/ha/plugs").json()
        self.assertEqual([s["entity_id"] for s in p["switches"]], ["switch.steckdose_gaming", "switch.licht"])   # plugs with a meter first, Melli's own switch hidden
        self.assertEqual(p["switches"][0]["power"], [{"entity_id": "sensor.gaming_leistung", "w": 250.0}])
        self.assertIsNone(next(x for x in p["power"] if x["entity_id"] == "sensor.zaehler")["w"])
        self.assertNotIn("t0k", json.dumps(c.get("/api/ha").json()) + json.dumps(c.get("/api/settings").json()))  # the token never comes back

        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="Gaming-PC")
        self.assertEqual(c.patch(f"/api/devices/{d['id']}", json={"ha_switch_entity": "switch.steckdose_gaming", "ha_power_entity": "sensor.gaming_leistung"}).status_code, 200)
        self.assertEqual(c.get("/api/ha/plugs").json()["assigned"]["switch.steckdose_gaming"]["name"], "Gaming-PC")
        asyncio.run(e.hass.read_once())
        dev = next(x for x in c.get("/api/devices").json() if x["id"] == d["id"])
        self.assertEqual((dev["power_now"]["w"], dev["power_now"]["on"]), (250.0, True))
        self.assertEqual(db.one("SELECT watts FROM power_samples WHERE device_id=?", (d["id"],))["watts"], 250.0)
        srv.shutdown()

    def test_stats_use_measured_watts_where_samples_exist(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="Gaming-PC", hardware="RTX 3090")
        db.x("INSERT INTO history(ts,device_id,kind,detail) VALUES(?,?,?,?)", (1000.0, d["id"], "online", ""))
        est = calllog.stats(e, "1h", now=4600.0)["devices"][0]
        self.assertEqual(est["source"], "geschätzt")
        for t in range(1000, 4600, 30):
            db.x("INSERT INTO power_samples(device_id,ts,watts) VALUES(?,?,?)", (d["id"], float(t), 60.0))
        m = calllog.stats(e, "1h", now=4600.0)["devices"][0]
        self.assertEqual(m["source"], "gemessen"); self.assertEqual(m["measured_pct"], 100)
        self.assertAlmostEqual(m["kwh"], 60 * 3600 / 3600 / 1000, places=4)                 # 60 W for one hour = 0.06 kWh, not the 25 W preset
        db.x("DELETE FROM power_samples WHERE ts>=2800")                                       # half the hour measured, the rest estimated
        h = calllog.stats(e, "1h", now=4600.0)["devices"][0]
        self.assertEqual(h["source"], "teils gemessen")
        cov = (2770 - 1000) + hass.GAP_S                                                        # last sample at 2770 holds for GAP_S, then the hole begins
        self.assertAlmostEqual(h["kwh"] * 1000, cov * 60 / 3600 + est["kwh"] * 1000 * (1 - cov / 3600), delta=0.05)
        db.update("devices", "id", d["id"], hardware="", watts_idle=None, watts_load=None)            # half measured and nothing to estimate the rest with
        st = calllog.stats(e, "1h", now=4600.0)
        self.assertIsNone(st["devices"][0]["kwh"]); self.assertFalse(st["kpi"]["energy_complete"])    # unknown, not "the other half was 0 W"
        db.x("INSERT INTO power_samples(device_id,ts,watts) SELECT device_id, ts+1800, watts FROM power_samples WHERE device_id=?", (d["id"],))
        self.assertEqual(calllog.stats(e, "1h", now=4600.0)["devices"][0]["source"], "gemessen")       # fully measured: no hardware needed at all

    def test_plug_without_power_meter_is_still_read(self):
        srv, seen = fake_ha()
        c, e, db = make()
        c.put("/api/settings", json={"ha_url": f"http://127.0.0.1:{srv.server_address[1]}"}); c.put("/api/secrets/ha", json={"token": "t0k"})
        d, _ = e.device_for("10.0.0.6", "dc:a6:32:aa:bb:cd"); db.update("devices", "id", d["id"], state="active", display_name="NAS")
        ig, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:ce"); db.update("devices", "id", ig["id"], state="ignored", ha_power_entity="sensor.gaming_leistung")
        c.patch(f"/api/devices/{d['id']}", json={"ha_switch_entity": "switch.steckdose_gaming"})
        asyncio.run(e.hass.read_once())
        self.assertEqual(e.hass.now[d["id"]], {"w": None, "ts": e.hass.now[d["id"]]["ts"], "on": True})
        self.assertNotIn(ig["id"], e.hass.now)                                                         # ignored machines are not polled
        self.assertIsNone(db.one("SELECT 1 x FROM power_samples"))
        srv.shutdown()


if __name__ == "__main__":
    unittest.main()
