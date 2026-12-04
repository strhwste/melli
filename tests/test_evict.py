"""auto may make room: unload models nobody used lately so a better-fitting one can be loaded. Never what is in use."""
import asyncio, time, unittest
from melli import auto
from tests.test_api import make

GB = 1_000_000_000


class MakeRoom(unittest.TestCase):
    def setUp(self):
        auto.STICKY.clear()
        self.c, self.e, self.db = make()
        self.did = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state,hardware,priority) VALUES('Wohnzimmer','active','aa:bb:cc:dd:ee:01','frei','RTX 3090',5)")
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.did, "lmstudio", 1234, "http://w:1234", "online"))
        for m, loaded, size, kind in [("small-2b", 1, 1.5, ""), ("mid-14b", 1, 9, ""), ("big-32b", 0, 19, "")]:
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes,kind,context_length,loaded_context) VALUES(?,?,?,?,?,32768,?)",
                      (self.eid, m, loaded, int(size * GB), kind, 32768 if loaded else None))
        self.unloaded = []
        from melli import modelctl
        self.orig_unload, self.orig_cls = modelctl.unload, auto.classify
        async def unload(c, st, base, model):
            self.unloaded.append((st, base, model)); return 1
        modelctl.unload = unload
        async def cls(http, cfg, text):
            return "gross", 0.9
        auto.classify = cls
        self.db.put("decision_embedding", {"model": "text-embedding-x", "base_url": "http://unused"})

    def tearDown(self):
        from melli import modelctl
        modelctl.unload, auto.classify = self.orig_unload, self.orig_cls

    def run_(self, dry=False):
        auto.STICKY.clear()
        return asyncio.run(auto.decide(self.e, {"messages": [{"role": "user", "content": "Schwere Aufgabe"}]}, dry=dry))

    def test_unloads_an_idle_model_to_load_the_fitting_one(self):
        r = self.run_()                                                  # 24 GB: 10.5 loaded, the 32B needs 19*1.1+1 = 21.9
        self.assertEqual(r["model"], "big-32b"); self.assertTrue(r["loading"])
        self.assertEqual(self.unloaded, [("lmstudio", "http://w:1234", "mid-14b")])             # the biggest idle one, only as much as needed
        self.assertIn("mid-14b auf Wohnzimmer entladen", r["reason"])
        self.assertEqual(self.db.one("SELECT loaded FROM offers WHERE model_id='mid-14b'")["loaded"], 0)
        self.assertIn("dafür mid-14b entladen", r["detail"])

    def test_dry_run_only_says_what_it_would_do(self):
        r = self.run_(dry=True)
        self.assertIn("würde dafür mid-14b auf Wohnzimmer entladen", r["reason"]); self.assertEqual(self.unloaded, [])

    def test_never_unloads_a_model_in_use(self):
        self.db.x("INSERT INTO calls(id,ts,end_ts,device,model_served,ok) VALUES('c1',?,?,'Wohnzimmer','local/mid-14b',1)", (time.time() - 300, time.time() - 240))
        r = self.run_()                                                  # Hermes asked the 14B five minutes ago: it stays, so the 32B cannot come
        self.assertEqual(r["model"], "mid-14b"); self.assertEqual(self.unloaded, [])

    def test_used_long_ago_may_go(self):
        self.db.x("INSERT INTO calls(id,ts,end_ts,device,model_served,ok) VALUES('c1',?,?,'Wohnzimmer','mid-14b',1)", (time.time() - 3600, time.time() - 3500))
        self.assertEqual(self.run_()["model"], "big-32b")

    def test_switched_off_or_unknown_sizes_mean_no_unloading(self):
        self.db.put("auto_opts", {"make_room": False})
        self.assertEqual(self.run_()["model"], "mid-14b")
        self.db.put("auto_opts", {})
        self.db.x("UPDATE offers SET size_bytes=NULL WHERE model_id='small-2b'")
        r = self.run_()
        self.assertEqual(self.unloaded, [])
        self.assertNotIn("entladen", r["reason"])

    def test_embedding_model_is_protected_and_the_decision_model_goes_last(self):
        self.db.x("UPDATE offers SET loaded=0 WHERE model_id IN ('small-2b','mid-14b')")
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes,kind) VALUES(?,?,1,?,'decision')", (self.eid, "d1-2b", int(1.2 * GB)))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes,kind) VALUES(?,?,1,NULL,'')", (self.eid, "text-embedding-x"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes,kind) VALUES(?,?,1,?,'')", (self.eid, "old-7b", int(2 * GB)))
        rows = auto.available_rows(self.e)
        big = next(r for r in rows if r["m"] == "big-32b")
        plan = auto.evict_plan(self.e, big, auto.opts(self.e))           # 24 - (1.2 + 0.5 + 2) = 20.3 < 21.9: old-7b alone is enough
        self.assertEqual([x["m"] for x in plan], ["old-7b"])
        self.db.x("UPDATE offers SET size_bytes=? WHERE model_id='big-32b'", (int(20.4 * GB),))   # needs 23.44: old-7b (22.3) is not enough, then d1-2b (23.5)
        big = next(r for r in auto.available_rows(self.e) if r["m"] == "big-32b")
        self.assertEqual([x["m"] for x in auto.evict_plan(self.e, big, auto.opts(self.e))], ["old-7b", "d1-2b"])

    def test_busy_machine_is_left_alone(self):
        self.e.flow.inflight = lambda: {"Wohnzimmer": 1}
        r = self.run_()
        self.assertEqual(r["model"], "mid-14b"); self.assertEqual(self.unloaded, [])


if __name__ == "__main__":
    unittest.main()


class Speech(unittest.TestCase):
    def test_speech_servers_get_room_but_are_never_counted_as_loaded(self):
        c, e, db = make()
        did = db.x("INSERT INTO devices(display_name,state,mac,usage_state,hardware) VALUES('Surface','active','aa:bb:cc:dd:ee:02','frei','GTX 1060 Mobile')")
        lms = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "lmstudio", 1234, "http://s:1234", "online"))
        wh = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "whisper", 8000, "http://s:8000", "online"))
        for m in ("Systran/faster-whisper-small", "deepdml/faster-whisper-large-v3-turbo-ct2"):
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (wh, m))       # speech servers report every installed model as loaded
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes) VALUES(?,?,1,?)", (lms, "small-2b", int(1.2 * GB)))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes) VALUES(?,?,0,?)", (lms, "mid-4b", int(2.4 * GB)))
        self.assertEqual([x["m"] for x in auto._loaded_on(e, did)], ["small-2b"])
        self.assertAlmostEqual(auto.speech_reserve(e, did), 1.6)                             # the biggest model of the one Whisper server
        mid = next(r for r in auto.available_rows(e) if r["m"] == "mid-4b")
        # 6 GB - 1.2 loaded - 1.6 kept for Whisper = 3.2 < 3.64 needed: the idle 2B has to make room, Whisper is never unloaded
        self.assertEqual([x["m"] for x in auto.evict_plan(e, mid, auto.opts(e))], ["small-2b"])
        db.x("DELETE FROM offers WHERE endpoint_id=?", (wh,))
        self.assertEqual(auto.evict_plan(e, mid, auto.opts(e)), [])                          # without Whisper it fits next to the 2B


class Fallbacks(unittest.TestCase):
    """What LiteLLM tries after the first model fails, and the second attempt after a failed load."""
    def setUp(self):
        auto.STICKY.clear(); auto.RETRIED.clear()
        self.c, self.e, self.db = make()
        self.w = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state,hardware,priority) VALUES('Wohnzimmer','active','aa:bb:cc:dd:ee:01','frei','RTX 3090',5)")
        self.s = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state,hardware,priority) VALUES('Surface','active','aa:bb:cc:dd:ee:02','frei','GTX 1060 Mobile',5)")
        we = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.w, "lmstudio", 1234, "http://w:1234", "online"))
        se = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.s, "lmstudio", 1234, "http://s:1234", "online"))
        for eid, m, loaded, size, kind in [(we, "big-27b", 1, 17, ""), (se, "small-2b", 1, 1.5, ""), (se, "d1-2b", 1, 1.5, "decision"),
                                           (se, "bonsai-27b", 0, 4.7, ""), (se, "mid-4b", 0, 2.4, "")]:
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes,kind,context_length) VALUES(?,?,?,?,?,262144)", (eid, m, loaded, int(size * GB), kind))
        from melli import modelctl
        self.orig = modelctl.load, modelctl.unload
        self.loads, self.unloads = [], []
        async def load(c, st, base, model, context=None, extra=None):
            self.loads.append((model, context))
        async def unload(c, st, base, model):
            self.unloads.append(model); return 1
        modelctl.load, modelctl.unload = load, unload

    def tearDown(self):
        from melli import modelctl
        modelctl.load, modelctl.unload = self.orig

    def test_free_machines_first_never_the_decision_model(self):
        rows = auto.available_rows(self.e)
        self.assertNotIn("d1-2b", [r["m"] for r in rows])
        self.assertEqual(auto.second_choices(self.e, rows, "bonsai-27b", {}), ["big-27b", "small-2b"])          # bigger loaded first
        self.assertEqual(auto.second_choices(self.e, rows, "bonsai-27b", {"Wohnzimmer": 1}), ["small-2b", "big-27b"])  # busy PC last (live: timed out)

    def test_nothing_loaded_free_then_one_that_surely_fits(self):
        rows = auto.available_rows(self.e)
        out = auto.second_choices(self.e, rows, "x", {"Wohnzimmer": 1, "Surface": 1})
        self.assertEqual(out, ["big-27b", "small-2b"])                    # loadable models need a free machine too: nothing to add

    def test_sticky_conversation_has_fallbacks_too(self):
        req = {"messages": [{"role": "user", "content": "Hallo"}]}
        auto.STICKY[auto.convo_key(req["messages"])] = ("small-2b", time.time())
        r = asyncio.run(auto.decide(self.e, req))
        self.assertEqual(r["reason"][:19], "gleiche Unterhaltung"[:19]); self.assertTrue(r["fallbacks"])

    def test_retry_with_small_context_when_it_fits(self):
        self.db.x("UPDATE offers SET loaded=0 WHERE model_id='small-2b'")
        self.e.report_result("Surface", "mid-4b", False, 'Failed to load model "mid-4b"')
        self.assertTrue(self.e.is_bad("Surface", "mid-4b"))
        self.assertEqual(asyncio.run(auto.retry_small_context(self.e, "Surface", "mid-4b")), "geladen")
        self.assertEqual(self.loads, [("mid-4b", 8192)])
        self.assertFalse(self.e.is_bad("Surface", "mid-4b"))
        self.assertEqual(self.db.one("SELECT loaded, loaded_context FROM offers WHERE model_id='mid-4b'")["loaded_context"], 8192)
        self.assertEqual(asyncio.run(auto.retry_small_context(self.e, "Surface", "mid-4b")), "schon versucht")

    def test_no_retry_when_it_cannot_fit_or_size_unknown(self):
        # bonsai 4.7 GB on 6 GB next to the 2B and d1 (both recently idle, but needs 5.24 > 6 - 0 only after unloading both)
        self.db.x("INSERT INTO calls(id,ts,end_ts,device,model_served,ok) VALUES('c1',?,?,'Surface','small-2b',1)", (time.time() - 60, time.time() - 50))
        self.assertEqual(asyncio.run(auto.retry_small_context(self.e, "Surface", "bonsai-27b")), "passt nicht")
        self.assertEqual(self.loads, []); self.assertEqual(self.unloads, [])
        self.db.x("UPDATE offers SET size_bytes=NULL WHERE model_id='mid-4b'")
        self.assertEqual(asyncio.run(auto.retry_small_context(self.e, "Surface", "mid-4b")), "Größe unbekannt")

    def test_busy_machine_gets_no_retry(self):
        self.e.flow.inflight = lambda: {"Surface": 1}
        self.assertEqual(asyncio.run(auto.retry_small_context(self.e, "Surface", "mid-4b")), "Rechner beschäftigt")
