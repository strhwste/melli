"""Speech servers that Melli starts only on demand (melli/ondemand.py)."""
import asyncio, os, tempfile, time, unittest
from unittest import mock
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli import ondemand as od_mod


def setup_pool(status="offline"):
    db = DB(os.path.join(tempfile.mkdtemp(), "o.db"))
    e = Engine(db, {"data_dir": tempfile.mkdtemp()})
    did = db.x("INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,ssh_user) VALUES(?,?,?,?,?,?,?)",
               ("aa:bb:cc:00:00:01", "hoas", "HOAS", "192.168.1.5", "active", "rechner", "severin"))
    eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status,last_check) VALUES(?,?,?,?,?,?)",
               (did, "whisper", 8001, "http://192.168.1.5:8001", status, 0))
    db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,?)", (eid, "Systran/faster-whisper-base", 1))
    return db, e, eid


def names(sync):
    return sorted(v["model_name"] for v in sync.desired().values() if not v["model_info"].get("placeholder") and not v["model_name"].startswith("local/"))


class T(unittest.TestCase):
    def test_stopped_server_leaves_litellm_without_ondemand(self):
        db, e, eid = setup_pool("offline")
        self.assertEqual(names(Sync(e)), [])

    def test_stopped_ondemand_server_stays_registered_and_ignores_errors(self):
        db, e, eid = setup_pool("offline")
        e.ondemand.configure(eid, "melli-whisper", 10)
        self.assertEqual(names(Sync(e)), ["Systran/faster-whisper-base", "whisper-1"])
        for _ in range(3):                         # errors while it was off must not bench it for 5 minutes
            e.report_result("HOAS", "whisper-1", False, "Connection refused")
        self.assertIn("whisper-1", names(Sync(e)))

    def test_bad_container_name_and_idle(self):
        db, e, eid = setup_pool()
        with self.assertRaises(ValueError):
            e.ondemand.configure(eid, "x; rm -rf /", 10)
        with self.assertRaises(ValueError):
            e.ondemand.configure(eid, "melli-whisper", 0)
        e.ondemand.configure(eid, "melli-whisper", 5)
        e.ondemand.configure(eid, None)
        self.assertEqual(e.ondemand.ids(), set())

    def test_find_container_by_port_also_when_stopped(self):
        out = '/melli-whisper {"8000/tcp":[{"HostIp":"","HostPort":"8001"}]}\n/melli-hermes {"8642/tcp":[{"HostIp":"","HostPort":"8642"}]}\n/x null\n'
        self.assertEqual(od_mod.OnDemand.containers_on_port(out, 8001), ["melli-whisper"])
        self.assertEqual(od_mod.OnDemand.containers_on_port(out, 9999), [])

    def test_model_lookup(self):
        db, e, eid = setup_pool()
        e.ondemand.configure(eid, "melli-whisper", 10)
        self.assertEqual([r["id"] for r in e.ondemand.endpoints_for("whisper-1")], [eid])
        self.assertEqual([r["id"] for r in e.ondemand.endpoints_for("Systran/faster-whisper-base")], [eid])
        self.assertEqual(e.ondemand.endpoints_for("qwen3"), [])
        self.assertEqual(e.ondemand.endpoints_for("tts-1"), [])

    def test_idle_decision(self):
        db, e, eid = setup_pool("online")
        od = e.ondemand
        od.configure(eid, "melli-whisper", 10)
        now = time.time()
        od.last_used[eid] = now - 9 * 60
        self.assertFalse(od.due_for_stop(eid, now))
        od.last_used[eid] = now - 11 * 60
        self.assertTrue(od.due_for_stop(eid, now))
        od.active["r1"] = ([eid], now - 60)                 # a long transcription is still running
        self.assertFalse(od.due_for_stop(eid, now))
        od.end("r1", now)                                   # the idle time starts when it ends
        self.assertFalse(od.due_for_stop(eid, now + 60))
        self.assertTrue(od.due_for_stop(eid, now + 10 * 60))
        od.last_used.pop(eid)                               # after a Melli restart: full idle time first
        self.assertFalse(od.due_for_stop(eid, now))
        od.configure(eid, None)
        self.assertFalse(od.due_for_stop(eid, now + 10 ** 6))

    def test_two_requests_start_the_container_once(self):
        db, e, eid = setup_pool("offline")
        od = e.ondemand
        od.configure(eid, "melli-whisper", 10)
        up = {"v": False}
        calls = []

        async def fake_run(cfg, dev, cmd, timeout=30, input=None):
            calls.append(cmd)
            await asyncio.sleep(0.05)
            up["v"] = True
            return {"exit": 0, "stdout": "melli-whisper", "stderr": ""}

        async def fake_healthy(base):
            return up["v"]

        async def go():
            with mock.patch.object(od_mod.ssh, "run", fake_run), mock.patch.object(od, "healthy", fake_healthy):
                return await asyncio.gather(od.ensure("whisper-1", "a"), od.ensure("whisper-1", "b"))

        a, b = asyncio.run(go())
        self.assertTrue(a["ok"] and b["ok"])
        self.assertEqual(calls, ["docker start melli-whisper"])
        self.assertEqual(db.one("SELECT status FROM endpoints WHERE id=?", (eid,))["status"], "online")
        self.assertEqual(set(od.active), {"a", "b"})

    def test_start_timeout_and_ssh_failure_give_a_clear_error(self):
        db, e, eid = setup_pool("offline")
        od = e.ondemand
        od.configure(eid, "melli-whisper", 10)

        async def ok_run(cfg, dev, cmd, timeout=30, input=None):
            return {"exit": 0, "stdout": "", "stderr": ""}

        async def never(base):
            return False

        async def go():
            with mock.patch.object(od_mod.ssh, "run", ok_run), mock.patch.object(od, "healthy", never), \
                    mock.patch.object(od_mod, "START_TIMEOUT_S", 0.3):
                return await od.ensure("whisper-1", "x")

        r = asyncio.run(go())
        self.assertFalse(r["ok"])
        self.assertIn("antwortet aber", r["error"])
        self.assertNotIn("x", od.active)

        async def down(cfg, dev, cmd, timeout=30, input=None):
            raise OSError("no route")

        async def go2():
            with mock.patch.object(od_mod.ssh, "run", down), mock.patch.object(od, "healthy", never):
                return await od.ensure("whisper-1", "y")

        r = asyncio.run(go2())
        self.assertFalse(r["ok"])
        self.assertIn("SSH nicht erreichbar", r["error"])

    def test_idle_tick_stops_container(self):
        db, e, eid = setup_pool("online")
        od = e.ondemand
        od.configure(eid, "melli-whisper", 1)
        od.last_used[eid] = time.time() - 120
        calls = []

        async def fake_run(cfg, dev, cmd, timeout=30, input=None):
            calls.append(cmd)
            return {"exit": 0, "stdout": "", "stderr": ""}

        async def up(base):
            return True

        async def go():
            with mock.patch.object(od_mod.ssh, "run", fake_run), mock.patch.object(od, "healthy", up):
                await od.tick()

        asyncio.run(go())
        self.assertEqual(calls, ["docker stop melli-whisper"])
        self.assertEqual(db.one("SELECT status FROM endpoints WHERE id=?", (eid,))["status"], "offline")
        self.assertEqual(od.state[eid], "aus")


    def test_switching_off_remembers_the_container_name(self):
        db, e, eid = setup_pool()
        od = e.ondemand
        od.configure(eid, "melli-whisper", 10)
        self.assertEqual(od.last_container(eid), "melli-whisper")
        od.configure(eid, None)                                      # switch off
        self.assertEqual(od.ids(), set())                            # no longer managed
        self.assertEqual(od.last_container(eid), "melli-whisper")    # but the name is remembered
        od.configure(eid, od.last_container(eid), 10)                # back on with the remembered name
        self.assertEqual(od.conf(eid)["container"], "melli-whisper")

    def test_autostop_switch_per_service_keeps_containers_running(self):
        db, e, eid = setup_pool("online")
        od = e.ondemand
        od.configure(eid, "melli-whisper", 1)
        self.assertTrue(od.conf(eid)["autostop"])                         # on by default
        od.last_used[eid] = time.time() - 120
        self.assertTrue(od.due_for_stop(eid, time.time()))

        od.set_autostop(eid, False)
        self.assertFalse(od.conf(eid)["autostop"])
        self.assertFalse(od.due_for_stop(eid, time.time()))               # switch off: stays on

        calls = []

        async def fake_run(cfg, dev, cmd, timeout=30, input=None):
            calls.append(cmd)
            return {"exit": 0, "stdout": "", "stderr": ""}

        async def up(base):
            return True

        async def go():
            with mock.patch.object(od_mod.ssh, "run", fake_run), mock.patch.object(od, "healthy", up):
                await od.tick()

        asyncio.run(go())
        self.assertEqual(calls, [])                                       # the idle tick does not stop it either
        self.assertEqual(db.one("SELECT status FROM endpoints WHERE id=?", (eid,))["status"], "online")

        od.set_autostop(eid, True)
        self.assertTrue(od.due_for_stop(eid, time.time()))                # back on: the due stop fires again

    def test_autostop_setting_survives_disable_and_restart(self):
        db, e, eid = setup_pool()
        od = e.ondemand
        od.configure(eid, "melli-whisper", 10)
        od.set_autostop(eid, False)
        od.configure(eid, None)                                           # switch the service off
        od.configure(eid, "melli-whisper", 10)                            # and back on
        self.assertFalse(od.conf(eid)["autostop"])                        # the choice is kept
        e2 = Engine(db, {"data_dir": tempfile.mkdtemp()})                 # a restart sees the same db
        self.assertFalse(e2.ondemand.conf(eid)["autostop"])

    def test_global_autostop_switch_migrates_to_the_per_service_setting(self):
        db, e, eid = setup_pool()
        # an installation from before the per-service switch: no "autostop" in the config, global key present
        db.put(od_mod.KEY, {str(eid): {"container": "melli-whisper", "idle_min": 10, "last": "melli-whisper"}})
        db.put(od_mod.LEGACY_AUTOSTOP_KEY, False)
        e2 = Engine(db, {"data_dir": tempfile.mkdtemp()})                 # restart: migration runs once
        self.assertFalse(e2.ondemand.conf(eid)["autostop"])               # value carried over
        self.assertIsNone(db.get(od_mod.LEGACY_AUTOSTOP_KEY))             # old key removed
        e2.ondemand.set_autostop(eid, True)                               # per-service setting works afterwards
        self.assertTrue(e2.ondemand.conf(eid)["autostop"])
        e3 = Engine(db, {"data_dir": tempfile.mkdtemp()})                 # the migration does not run twice
        self.assertTrue(e3.ondemand.conf(eid)["autostop"])

    def test_set_autostop_needs_an_enabled_service(self):
        db, e, eid = setup_pool()
        with self.assertRaises(ValueError):
            e.ondemand.set_autostop(eid, False)                           # not configured yet
        e.ondemand.configure(eid, "melli-whisper", 10)
        e.ondemand.set_autostop(eid, False)
        self.assertFalse(e.ondemand.conf(eid)["autostop"])


if __name__ == "__main__":
    unittest.main()
