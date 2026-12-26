"""Live 26.12.: Strata was found while it had no model yet, stayed a plain "openai" server with 8000 tokens of context, and every larger request
got 400. The same day two hanging MCP servers made every LiteLLM model change time out, and a running machine stayed out of the pool for minutes."""
import asyncio, json, unittest
import httpx
from melli import plugins
from tests.test_api import make
from tests.test_sync_gap import FakeLiteLLM, Pool, ask
from melli.litellm_sync import Sync

MODEL = {"id": "qwen-q3", "owned_by": "strata", "status": {"value": "loaded"}, "context_length": 1048576}


class Retype(unittest.TestCase):
    def setUp(self):
        self.c, self.e, self.db = make()
        self.data, self.hits, self.slow = [], 0, 0
        def h(req):
            self.hits += 1
            if req.url.path != "/v1/models":
                return httpx.Response(404, text="Not found")
            if self.slow:
                self.slow -= 1
                raise httpx.ReadTimeout("slow", request=req)
            return httpx.Response(200, json={"object": "list", "data": self.data})
        self.e.http = httpx.AsyncClient(transport=httpx.MockTransport(h))
        self.did = self.db.x("INSERT INTO devices(display_name,state,usage_state,last_ip) VALUES('W','active','frei','w')")

    def add(self, typ):
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,47832,'http://w:47832','online')", (self.did, typ))

    def check(self):
        return asyncio.run(self.e.check_endpoint({**self.db.one("SELECT * FROM endpoints WHERE id=?", (self.eid,)), "dname": "W", "dstate": "active"}))

    def typ(self):
        return self.db.one("SELECT server_type t FROM endpoints WHERE id=?", (self.eid,))["t"]

    def test_strata_is_recognised_once_it_has_a_model(self):
        self.assertEqual(asyncio.run(plugins.fingerprint(self.e.http, "w", 47832)).server_type, "openai")     # how it went wrong
        self.add("openai"); self.check()
        self.assertEqual(self.typ(), "openai")
        self.data = [MODEL]
        self.assertTrue(self.check())
        self.assertEqual(self.typ(), "strata")
        self.assertEqual(self.e.route_check("qwen-q3", 50000)["have"], 1048576)
        self.assertIsNone(self.e.route_check("qwen-q3", 50000)["context_short"])

    def test_already_wrong_endpoint_heals_with_unchanged_models(self):
        self.add("openai"); self.data = [MODEL]
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,'qwen-q3',1)", (self.eid,))
        self.assertIsNotNone(self.e.route_check("qwen-q3", 50000)["context_short"])                         # the 400
        self.check()
        self.assertEqual(self.typ(), "strata")

    def test_a_real_openai_server_stays_and_is_not_asked_every_round(self):
        self.add("openai"); self.data = [{"id": "gemma"}]
        self.check(); self.assertEqual(self.typ(), "openai")
        self.hits = 0
        self.check()
        self.assertEqual(self.hits, 2)                 # health + model list only

    def test_one_slow_answer_does_not_lose_a_known_type(self):
        self.add("strata"); self.data = [MODEL]
        real, n = plugins.fingerprint, []
        async def first_misses(c, host, port):
            n.append(1)
            return plugins.ProbeResult("openai", [plugins.Model("qwen-q3")]) if len(n) == 1 else await real(c, host, port)
        class W:
            def close(self): pass
        async def conn(*a): return None, W()
        o = asyncio.open_connection
        plugins.fingerprint, asyncio.open_connection = first_misses, conn
        try:
            asyncio.run(self.e.probe_device(self.db.one("SELECT * FROM devices WHERE id=?", (self.did,)), only_ports=[47832]))
        finally:
            plugins.fingerprint, asyncio.open_connection = real, o
        self.assertEqual(self.typ(), "strata")


class SyncReleasesEarly(Pool, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.ll = FakeLiteLLM(); self.s = Sync(self.e)
        self.hook = lambda body: None
        def h(req):
            if req.url.path == "/model/new":
                body = json.loads(req.content); self.hook(body)
            return self.ll.handler(req)
        self.s.http = httpx.AsyncClient(transport=httpx.MockTransport(h))

    def test_model_is_usable_while_the_round_still_runs(self):
        seen = []
        self.hook = lambda body: seen.append((body["model_name"], set(self.e.litellm_models or ())))
        asyncio.run(self.s.sync_once())
        self.assertTrue(any({"alpha-8b", "local/alpha-8b"} <= s and "beta-8b" not in s for _, s in seen), seen)     # with its twin, before the next model

    def test_missing_models_come_before_replacements(self):
        asyncio.run(self.s.sync_once())
        self.ll.state = {k: v for k, v in self.ll.state.items() if not v["model_name"].endswith("beta-8b")}
        self.db.x("UPDATE devices SET priority=8 WHERE display_name='Wohnzimmer'")
        self.ll.calls.clear()
        asyncio.run(self.s.sync_once())
        new = [n for c, n in self.ll.calls if c == "new"]
        self.assertEqual({n.removeprefix("local/") for n in new[:2]}, {"beta-8b"}); self.assertGreater(len(new), 2)

    def test_timed_out_add_that_went_through_counts(self):
        def through(body):
            self.ll.state[body["model_info"]["id"]] = body
            raise httpx.ReadTimeout("slow")
        self.hook = through
        asyncio.run(self.s.sync_once())                # no error: everything is there
        self.assertLessEqual({"alpha-8b", "local/alpha-8b", "beta-8b", "local/beta-8b"}, self.e.litellm_models)
        self.assertEqual(ask(self.e)["model"], "alpha-8b")

    def test_add_that_shows_up_late_is_picked_up_by_the_next_look(self):
        late = []
        def slow(body):
            for b in late: self.ll.state[b["model_info"]["id"]] = b
            late[:] = [body]
            raise httpx.ReadTimeout("slow")
        self.hook = slow
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(self.s.sync_once())
        self.assertEqual(str(cm.exception).count("model/new"), 1)       # only the last one is still unseen


if __name__ == "__main__":
    unittest.main()
