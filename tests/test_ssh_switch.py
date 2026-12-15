"""F22.7: one switch (MELLI_SSH / setting `ssh`) turns off everything that reaches other machines over SSH or Ansible."""
import asyncio, os, tempfile, time, unittest
from unittest import mock
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
from melli import ssh, setup, power
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app

CFG = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k"}
DEV = {"id": 1, "last_ip": "192.0.2.1", "ssh_port": 22, "ssh_user": "u", "ssh_host_key": "SHA256:x", "display_name": "pc",
       "state": "active", "wake_via": "plug", "ha_switch_entity": "switch.a", "ha_power_entity": "sensor.a", "device_class": "rechner"}


def make(**cfg):
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, {**CFG, **cfg}); s = Sync(e)
    c = TestClient(create_app(e, s))
    c.post("/api/login", json={"password": "pw-test"})
    did = db.x("INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,ssh_user,ssh_host_key) VALUES(?,?,?,?,?,?,?,?)",
               ("aa:bb:cc:00:00:09", "pc", "pc", "192.0.2.1", "active", "rechner", "u", "SHA256:x"))
    return c, e, db, did


class T(unittest.TestCase):
    def tearDown(self):
        ssh.bind(None)                  # the switch is process-wide: do not leak "off" into other tests

    def test_helper_reads_env_and_setting(self):
        ssh.bind(None)
        with mock.patch.dict(os.environ, {"MELLI_SSH": "off"}):
            self.assertFalse(ssh.ssh_enabled())       # unbound and no cfg: the environment still counts
        self.assertTrue(ssh.ssh_enabled({}))
        self.assertTrue(ssh.ssh_enabled({"ssh": "on"}))
        for off in ("off", "OFF", "aus", "false", False, "0"):
            self.assertFalse(ssh.ssh_enabled({"ssh": off}), off)
        db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
        e = Engine(db, {**CFG, "ssh": "off"})
        ssh.bind(e.s)
        self.assertFalse(ssh.ssh_enabled())            # MELLI_SSH=off without a setting
        db.put("ssh", "on")
        self.assertTrue(ssh.ssh_enabled())             # the setting wins
        db.put("ssh", "off")
        self.assertFalse(ssh.ssh_enabled({"ssh": "on"}))

    def test_config_reads_melli_ssh(self):
        from melli import config
        with mock.patch.dict(os.environ, {"MELLI_SSH": "off", "MELLI_DATA": tempfile.mkdtemp()}):
            self.assertEqual(config.load()["ssh"], "off")
        with mock.patch.dict(os.environ, {"MELLI_DATA": tempfile.mkdtemp()}):
            os.environ.pop("MELLI_SSH", None)
            self.assertEqual(config.load()["ssh"], "on")

    def test_low_level_functions_raise_when_off(self):
        ssh.bind(None)
        cfg = {"ssh": "off", "data_dir": tempfile.mkdtemp()}
        with mock.patch.object(ssh.asyncssh, "connect") as conn, mock.patch.object(ssh.asyncssh, "get_server_host_key") as hk:
            with self.assertRaises(ssh.SshDisabled):
                asyncio.run(ssh.run(cfg, DEV, "uname"))
            with self.assertRaises(ssh.SshDisabled):
                asyncio.run(ssh.connect(cfg, DEV))

            async def first_line():
                return await setup.run(cfg, DEV, "setup.yml", ["tmux"], True, "http://x:4000").__anext__()
            with self.assertRaises(ssh.SshDisabled):
                asyncio.run(first_line())
            conn.assert_not_called(); hk.assert_not_called()
        self.assertIsInstance(ssh.SshDisabled(), PermissionError)

    def test_routes_answer_403_when_off(self):
        c, e, db, did = make(ssh="off")
        about = c.get("/api/about").json()
        self.assertIs(about["ssh"], False)
        calls = [("post", f"/api/devices/{did}/ssh/trust", {"fingerprint": "x"}), ("get", f"/api/devices/{did}/ssh/fingerprint", None),
                 ("post", f"/api/devices/{did}/actions/tmux-Sitzungen", {}), ("post", f"/api/devices/{did}/setup", {"bausteine": ["tmux"]}),
                 ("post", f"/api/devices/{did}/inventory", None), ("post", f"/api/devices/{did}/agent", None), ("delete", f"/api/devices/{did}/agent", None),
                 ("post", "/api/mcp/launch", {"key": "x", "device_id": did}), ("post", "/api/mcp/install", {"kind": "npm", "device_id": did}),
                 ("post", "/api/hermes/start", {}), ("post", "/api/hermes/stop", None), ("delete", "/api/hermes", None), ("get", "/api/ssh/public-key", None)]
        for method, path, body in calls:
            r = getattr(c, method)(path, **({"json": body} if body is not None else {}))
            self.assertEqual(r.status_code, 403, path)
            self.assertIn("SSH ist in dieser Installation abgeschaltet", r.json()["detail"], path)
        db.put("mcp_launched", {"sv1": {"key": "x", "device_id": did, "container": "melli-mcp-x"}})
        self.assertEqual(c.delete("/api/mcp/sv1").status_code, 403)          # its container could not be removed
        self.assertIn("sv1", db.get("mcp_launched"))
        self.assertEqual(c.get("/api/setup/bausteine").json(), {})
        with c.websocket_connect(f"/ws/terminal/{did}") as ws:
            self.assertIn("abgeschaltet", ws.receive_text())
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_text()

    def test_ondemand_switch_on_needs_ssh_but_switching_off_works(self):
        c, e, db, did = make(ssh="off")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "whisper", 8001, "http://192.0.2.1:8001", "online"))
        self.assertEqual(c.put(f"/api/ondemand/{eid}", json={"enabled": True, "container": "melli-whisper"}).status_code, 403)
        self.assertEqual(c.put(f"/api/ondemand/{eid}", json={"enabled": False}).status_code, 200)

    def test_setting_switch_and_401_first(self):
        c, e, db, did = make()
        self.assertIs(c.get("/api/about").json()["ssh"], True)
        self.assertEqual(c.put("/api/settings", json={"ssh": "off"}).status_code, 200)
        self.assertEqual(c.get("/api/settings").json()["ssh"], "off")
        self.assertIs(c.get("/api/about").json()["ssh"], False)
        self.assertEqual(c.get("/api/ssh/public-key").status_code, 403)
        c.post("/api/logout")
        anon = TestClient(c.app)
        self.assertEqual(anon.get("/api/ssh/public-key").status_code, 401)     # no hint about the switch without login

    def test_background_jobs_skip_quietly(self):
        db = DB(os.path.join(tempfile.mkdtemp(), "o.db"))
        e = Engine(db, {"data_dir": tempfile.mkdtemp(), "ssh": "off"})
        ssh.bind(e.s)
        ok, why = power.can_switch_off(DEV)
        self.assertFalse(ok); self.assertIn("SSH ist abgeschaltet", why)
        did = db.x("INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,ssh_user) VALUES(?,?,?,?,?,?,?)",
                   ("aa:bb:cc:00:00:01", "hoas", "HOAS", "192.0.2.5", "active", "rechner", "u"))
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status,last_check) VALUES(?,?,?,?,?,?)",
                   (did, "whisper", 8001, "http://192.0.2.5:8001", "online", 0))
        od = e.ondemand
        od.configure(eid, "melli-whisper", 1)
        od.last_used[eid] = time.time() - 120
        calls = []

        async def fake_run(*a, **k):
            calls.append(a); return {"exit": 0, "stdout": "", "stderr": ""}

        async def up(base):
            return True

        async def down(base):
            return False

        async def go():
            with mock.patch.object(ssh, "run", fake_run), mock.patch.object(od, "healthy", up):
                await od.tick()
            row = {"id": eid, "device_id": did, "base_url": "http://192.0.2.5:8001", "dname": "HOAS"}
            with mock.patch.object(ssh, "run", fake_run), mock.patch.object(od, "healthy", down):
                return await od._ensure_one(row)

        r = asyncio.run(go())
        self.assertEqual(calls, [])
        self.assertFalse(r["ok"]); self.assertIn("SSH ist abgeschaltet", r["error"])


if __name__ == "__main__":
    unittest.main()
