import asyncio, os, tempfile, threading, time, unittest

REAL_SLEEP = time.sleep
from unittest import mock
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import main as melli_main

CFG = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k"}


class RestartTest(unittest.TestCase):
    def test_restart_needs_login_and_ends_the_process(self):
        db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
        e = Engine(db, dict(CFG)); app = create_app(e, Sync(e))
        ended = threading.Event()
        app.state.exit_process = ended.set
        with TestClient(app) as c:      # as a context manager the loop stays alive for the delayed exit
            self.assertEqual(c.post("/api/restart").status_code, 401)
            c.post("/api/login", json={"password": "pw-test"})
            r = c.post("/api/restart")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["ok"])
            self.assertFalse(ended.is_set())     # the answer goes out before the exit
            self.assertTrue(ended.wait(3))


class WatchdogTest(unittest.TestCase):
    def test_a_blocked_loop_ends_the_process(self):
        loop = asyncio.new_event_loop()
        fired = threading.Event()
        with mock.patch("time.sleep", lambda s: REAL_SLEEP(0.01)):
            melli_main.start_watchdog(loop, limit_s=0.05, exit_fn=fired.set)
            self.assertTrue(fired.wait(3))   # the loop never runs: nobody answers the pokes
        loop.close()

    def test_a_running_loop_keeps_the_process(self):
        loop = asyncio.new_event_loop()
        fired = threading.Event()
        with mock.patch("time.sleep", lambda s: REAL_SLEEP(0.01)):
            melli_main.start_watchdog(loop, limit_s=0.3, exit_fn=fired.set)
            loop.run_until_complete(asyncio.sleep(1.0))
        self.assertFalse(fired.is_set())
        loop.close()
