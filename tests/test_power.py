"""Waking over a plug and the careful switch-off: never cut power on a running machine."""
import asyncio, json, os, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest import mock
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import power as P


class FakeHA:
    def __init__(self, w=120.0):
        self.states = {"sensor.pc_w": {"state": str(w), "attributes": {"unit_of_measurement": "W"}}, "switch.pc": {"state": "on", "attributes": {}}}
        self.calls = []
        me = self

        class H(BaseHTTPRequestHandler):
            def _ok(self, b):
                self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(json.dumps(b).encode())
            def do_GET(self):
                k = self.path.rsplit("/", 1)[-1]
                if k in me.states: return self._ok(me.states[k])
                self.send_response(404); self.end_headers()
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                me.calls.append((self.path, body.get("entity_id")))
                if self.path.startswith("/api/services/switch/turn_"):
                    me.states[body["entity_id"]]["state"] = "on" if self.path.endswith("turn_on") else "off"
                return self._ok([])
            def log_message(self, *a): pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def set_w(self, w): self.states["sensor.pc_w"]["state"] = str(w)
    def plug(self): return self.states["switch.pc"]["state"]


def make(w=120.0):
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k"}
    db = DB(os.path.join(cfg["data_dir"], "a.db")); e = Engine(db, cfg); s = Sync(e)
    c = TestClient(create_app(e, s)); c.post("/api/login", json={"password": "pw-test"})
    ha = FakeHA(w)
    c.put("/api/settings", json={"ha_url": ha.url}); c.put("/api/secrets/ha", json={"token": "t"})
    d, _ = e.device_for("10.9.9.5", "dc:a6:32:aa:bb:cc")
    db.update("devices", "id", d["id"], state="active", display_name="Gaming-PC", device_class="rechner", ssh_user="sev", wol_enabled=1,
              ha_switch_entity="switch.pc", ha_power_entity="sensor.pc_w", wake_via="both")
    return c, e, db, ha, d["id"]


def dev(db, did): return db.one("SELECT * FROM devices WHERE id=?", (did,))


class T(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(P, "PLUG_TO_WOL_S", 0), mock.patch.object(P, "CHECK_EVERY_S", 0.01), mock.patch.object(P, "SHUTDOWN_WAIT_S", 1)]
        for x in self.p: x.start()

    def tearDown(self):
        for x in self.p: x.stop()

    def test_who_may_be_woken_and_switched_off(self):
        base = {"mac": "aa", "wol_enabled": 1, "ha_switch_entity": "switch.pc", "ha_power_entity": "sensor.pc_w", "ssh_user": "sev", "device_class": "rechner", "last_ip": "10.9.9.5"}
        self.assertTrue(P.can_wake({**base, "wake_via": "wol"})); self.assertTrue(P.can_wake({**base, "mac": "", "wake_via": "plug"}))
        self.assertFalse(P.can_wake({**base, "mac": "", "wake_via": "wol"})); self.assertFalse(P.can_wake({**base, "ha_switch_entity": "", "wol_enabled": 0, "wake_via": "both"}))
        self.assertTrue(P.can_switch_off({**base, "wake_via": "both"})[0])
        self.assertFalse(P.can_switch_off({**base, "wake_via": "wol"})[0])                                  # Melli could not switch it back on
        self.assertIn("misst keinen Strom", P.can_switch_off({**base, "wake_via": "plug", "ha_power_entity": ""})[1])
        self.assertIn("SSH", P.can_switch_off({**base, "wake_via": "plug", "ssh_user": ""})[1])
        self.assertIn("Home Assistant", P.can_switch_off({**base, "wake_via": "plug", "last_ip": "127.0.0.1"})[1])   # never the pool host
        self.assertTrue(P.is_pool_host({"last_ip": "192.168.1.2"}, {"192.168.1.2"}))

    def test_wake_plug_first_then_wol_and_route_check_offers_plug_only_machines(self):
        c, e, db, ha, did = make(w=1.0)
        db.update("devices", "id", did, auto_wake=1)
        ha.states["switch.pc"]["state"] = "off"
        with mock.patch("melli.net.wake_on_lan") as wol:
            self.assertEqual(c.post(f"/api/devices/{did}/wake").json()["steps"], ["plug", "wol"])
            self.assertEqual(ha.plug(), "on"); wol.assert_called_once()
            db.update("devices", "id", did, wake_via="plug", mac=None)
            self.assertEqual(c.post(f"/api/devices/{did}/wake").json()["steps"], ["plug"]); self.assertEqual(wol.call_count, 1)
            db.update("devices", "id", did, wake_via="wol", mac="dc:a6:32:aa:bb:cc")
            self.assertEqual(c.post(f"/api/devices/{did}/wake").json()["steps"], ["wol"])
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "lmstudio", 1234, "http://x", "offline"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "qwen"))
        db.update("devices", "id", did, wake_via="plug", mac=None, wol_enabled=0)
        self.assertEqual([w["name"] for w in e.route_check("qwen")["wake"]], ["Gaming-PC"])                  # no MAC, but a plug: still wakeable
        self.assertEqual(c.patch(f"/api/devices/{did}", json={"wake_via": "zauber"}).status_code, 400)

    def test_switch_off_only_after_shutdown_and_low_watts(self):
        c, e, db, ha, did = make(w=120.0)
        async def fake_ssh(cfg, d, cmd, timeout=30, input=None):
            if cmd == "uname -s": return {"exit": 0, "stdout": "Linux\n", "stderr": ""}
            self.assertIn("poweroff", cmd); ha.set_w(1.5); return {"exit": 0, "stdout": "", "stderr": ""}
        with mock.patch("melli.ssh.run", fake_ssh):
            r = asyncio.run(e.power.switch_off(dev(db, did), "Test"))
        self.assertTrue(r["ok"], r); self.assertEqual(ha.plug(), "off")
        self.assertEqual(ha.calls[-1], ("/api/services/switch/turn_off", "switch.pc"))

    def test_plug_stays_on_when_watts_stay_high_or_sudo_is_missing(self):
        c, e, db, ha, did = make(w=120.0)
        async def stays_on(cfg, d, cmd, timeout=30, input=None):
            return {"exit": 0, "stdout": "Linux" if cmd == "uname -s" else "", "stderr": ""}
        with mock.patch("melli.ssh.run", stays_on):
            r = asyncio.run(e.power.switch_off(dev(db, did), "Test"))
        self.assertFalse(r["ok"]); self.assertIn("120 W", r["note"]); self.assertEqual(ha.plug(), "on")
        self.assertEqual(db.one("SELECT kind FROM history WHERE device_id=? ORDER BY ts DESC LIMIT 1", (did,))["kind"], "auto-off-failed")
        async def no_sudo(cfg, d, cmd, timeout=30, input=None):
            if cmd == "uname -s": return {"exit": 0, "stdout": "Linux", "stderr": ""}
            return {"exit": 1, "stdout": "", "stderr": "sudo: a password is required"}
        e.power.failed_at.clear()
        with mock.patch("melli.ssh.run", no_sudo):
            r = asyncio.run(e.power.switch_off(dev(db, did), "Test"))
        self.assertEqual(r["note"], P.SUDO_HINT); self.assertEqual(ha.plug(), "on")

    def test_never_while_a_request_runs_and_a_wake_cancels_the_cut(self):
        c, e, db, ha, did = make(w=120.0)
        e.flow.inflight = lambda now=None: {"Gaming-PC": 1}
        self.assertFalse(asyncio.run(e.power.switch_off(dev(db, did), "Test"))["ok"]); self.assertEqual(ha.plug(), "on")
        e.flow.inflight = lambda now=None: {}
        async def slow(cfg, d, cmd, timeout=30, input=None):
            if cmd == "uname -s": return {"exit": 0, "stdout": "Linux", "stderr": ""}
            return {"exit": 0, "stdout": "", "stderr": ""}
        async def scenario():
            t = asyncio.create_task(e.power.switch_off(dev(db, did), "Test"))
            await asyncio.sleep(0.05)
            with mock.patch("melli.net.wake_on_lan"):
                await e.power.wake(dev(db, did), "Anfrage")                       # a request needs the machine while it shuts down
            ha.set_w(1.0)
            return await t
        with mock.patch("melli.ssh.run", slow):
            r = asyncio.run(scenario())
        self.assertFalse(r["ok"]); self.assertIn("Abgebrochen", r["note"]); self.assertEqual(ha.plug(), "on")

    def test_idle_timer_respects_use_and_skips_machines_already_off(self):
        c, e, db, ha, did = make(w=120.0)
        db.update("devices", "id", did, sleep_after_min=30)
        now = time.time()
        db.x("INSERT INTO history(ts,device_id,kind,detail) VALUES(?,?,?,?)", (now - 3600, did, "online", ""))
        e.hass.now[did] = {"w": 120.0, "on": True, "ts": now}
        self.assertFalse(e.power.due(dev(db, did), now))                                            # no agent: nobody knows if someone is gaming on it
        db.put(f"report_at:{did}", now - 60)
        self.assertTrue(e.power.due(dev(db, did), now))
        self.assertFalse(e.power.due(dev(db, did), now + 1800))                                     # agent silent for half an hour: no longer trusted
        db.x("INSERT INTO calls(id,ts,end_ts,device) VALUES(?,?,?,?)", ("c1", now - 600, now - 590, "Gaming-PC"))
        self.assertFalse(e.power.due(dev(db, did), now))                                            # used 10 minutes ago
        db.put(f"report_at:{did}", now + 1790)
        self.assertTrue(e.power.due(dev(db, did), now + 1800))
        db.update("devices", "id", did, usage_state="benutzt")
        self.assertFalse(e.power.due(dev(db, did), now + 1800))                                     # someone is at the machine
        db.update("devices", "id", did, usage_state="frei")
        e.hass.now[did] = {"w": 2.0, "on": True, "ts": now}
        self.assertFalse(e.power.due(dev(db, did), now + 1800))                                     # already off or asleep: leave it
        e.hass.now[did] = {"w": 120.0, "on": True, "ts": now}
        db.update("devices", "id", did, ssh_user="")
        self.assertFalse(e.power.due(dev(db, did), now + 1800))

    def test_agent_report_marks_the_machine_as_watched_and_windows_gets_a_warning(self):
        from melli import usage
        c, e, db, ha, did = make(w=120.0)
        self.assertFalse(P.agent_fresh(db, did))
        usage.apply_report(e, {"mac": "dc:a6:32:aa:bb:cc"})
        self.assertTrue(P.agent_fresh(db, did))
        cmds = []
        async def win(cfg, d, cmd, timeout=30, input=None):
            cmds.append(cmd)
            if cmd == "uname -s": return {"exit": 1, "stdout": "", "stderr": "'uname' is not recognized"}
            ha.set_w(1.0); return {"exit": 0, "stdout": "", "stderr": ""}
        with mock.patch("melli.ssh.run", win):
            self.assertTrue(asyncio.run(e.power.switch_off(dev(db, did), "Test"))["ok"])
        self.assertTrue(cmds[1].startswith("shutdown /s /t 60 /c"))                                 # Windows: one minute warning, cancellable

    def test_wake_timeout_says_whether_the_machine_has_power(self):
        c, e, db, ha, did = make(w=85.0)
        n = asyncio.run(e.power.diagnose_no_server(dev(db, did)))
        self.assertIn("hat Strom (85 W)", n); self.assertIn("automatische Anmeldung", n)
        ha.set_w(0.5)
        self.assertIn("nicht angegangen", asyncio.run(e.power.diagnose_no_server(dev(db, did))))

    def test_suspend_only_where_wake_on_lan_can_bring_it_back(self):
        from melli.power import can_suspend
        ok = {"ssh_user": "u", "mac": "aa:bb:cc:dd:ee:ff", "wol_enabled": 1, "wake_via": "wol", "device_class": "rechner", "last_ip": "10.9.9.9"}
        with mock.patch("melli.power._own_ips_cached", return_value={"10.9.9.1"}), mock.patch("melli.ssh.ssh_enabled", return_value=True):
            self.assertTrue(can_suspend(ok)[0])
            for bad in ({"mac": ""}, {"wol_enabled": 0}, {"wake_via": "plug"}, {"ssh_user": ""}, {"device_class": "mobil"}, {"last_ip": "10.9.9.1"}):
                self.assertFalse(can_suspend({**ok, **bad})[0], bad)

    def test_suspend_command_per_system_and_errors(self):
        from melli import power as pwm
        logged = []
        eng = SimpleNamespace(flow=SimpleNamespace(inflight=lambda: busy), cfg={}, db=SimpleNamespace(log=lambda *a: logged.append(a)), bus=None)
        busy, d, p = {}, {"id": 1, "display_name": "pc"}, pwm.Power(eng)
        sent = []

        def fake(os_, result):
            async def run(cfg, dev, cmd, timeout=30, input=None):
                if cmd == "uname -s":
                    return {"exit": 0, "stdout": os_} if os_ else {"exit": 1, "stdout": ""}
                sent.append(cmd)
                if isinstance(result, Exception):
                    raise result
                return result
            return run
        with mock.patch("melli.power.can_suspend", return_value=(True, "")):
            for os_, want in (("Linux", "systemctl suspend"), ("Darwin", "pmset sleepnow"), ("", "SetSuspendState")):
                with mock.patch("melli.ssh.run", fake(os_, ConnectionError("weg"))):       # the line drops: that is the machine falling asleep
                    self.assertTrue(asyncio.run(p.suspend(d, "Test"))["ok"])
                self.assertIn(want, sent[-1])
            with mock.patch("melli.ssh.run", fake("Linux", {"exit": 1, "stdout": "", "stderr": "sudo: a password is required"})):
                r = asyncio.run(p.suspend(d))
            self.assertFalse(r["ok"]); self.assertIn("Auto-Schlaf", r["note"])
            busy["pc"] = 1; n = len(sent)
            self.assertFalse(asyncio.run(p.suspend(d))["ok"]); self.assertEqual(len(sent), n)   # never while a request runs

    def test_switch_off_api_explains_why_not(self):
        c, e, db, ha, did = make()
        db.update("devices", "id", did, ssh_user="")
        r = c.post(f"/api/devices/{did}/switch-off")
        self.assertEqual(r.status_code, 400); self.assertIn("SSH", r.json()["detail"])
        dv = next(x for x in c.get("/api/devices").json() if x["id"] == did)
        self.assertFalse(dv["switch_off_ok"]); self.assertIn("SSH", dv["switch_off_why"])


if __name__ == "__main__":
    unittest.main()
