"""Live 18.12., HOAS short of memory: Melli and LiteLLM stalled for seconds. Servers that answered in 2 ms counted as offline, every flip took
their models out of LiteLLM and back, a request that waited meanwhile got 400. LiteLLM's retry left dead requests "running" for 15 min
(every new one waited 120 s), and one OpenCode conversation bigger than Strata's 12 MiB locked the model for everyone."""
import asyncio, json, time, unittest
import httpx
from melli import plugins
from tests.test_api import make

H = {"x-melli-internal": "tok"}


class FakePlugin:
    def __init__(self):
        self.up = True

    async def health(self, c, base):
        if not self.up:
            raise httpx.ConnectTimeout("stalled")
        return True

    async def list_models(self, c, base):
        return []


class Hysteresis(unittest.TestCase):
    def setUp(self):
        self.c, self.e, self.db = make()
        d, _ = self.e.device_for("10.0.0.7", "dc:a6:32:aa:bb:01")
        self.db.update("devices", "id", d["id"], state="active", display_name="Wohnzimmer")
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "strata", 47832, "http://w:47832", "online"))
        self.p = FakePlugin()
        self.orig = plugins.by_type
        plugins.by_type = lambda t: self.p

    def tearDown(self):
        plugins.by_type = self.orig

    def check(self):
        e = self.db.one("""SELECT e.*, d.state AS dstate, d.device_class AS dclass, d.display_name AS dname FROM endpoints e JOIN devices d ON d.id=e.device_id
                           WHERE e.id=?""", (self.eid,))
        asyncio.run(self.e.check_endpoint(e))
        return self.db.one("SELECT status FROM endpoints WHERE id=?", (self.eid,))["status"]

    def test_one_missed_check_is_not_offline(self):
        self.p.up = False
        self.assertEqual(self.check(), "online")
        self.assertEqual(self.check(), "offline")             # the second miss in a row counts

    def test_a_good_check_in_between_starts_over(self):
        self.p.up = False; self.check()
        self.p.up = True; self.assertEqual(self.check(), "online")
        self.p.up = False; self.assertEqual(self.check(), "online")

    def test_back_online_at_once(self):
        self.p.up = False; self.check(); self.check()
        self.p.up = True
        self.assertEqual(self.check(), "online")

    def test_setting_one_is_the_old_behaviour(self):
        self.db.put("offline_after", 1)
        self.p.up = False
        self.assertEqual(self.check(), "offline")


class WaitForTheModel(unittest.TestCase):
    """A model the sync took out of LiteLLM (or has not brought back): never send into the 400."""
    def setUp(self):
        self.c, self.e, self.db = make()
        for i, name in enumerate(["big-27b", "mid-12b", "small-4b"]):
            d, _ = self.e.device_for(f"10.0.2.{i+5}", f"dc:a6:32:dd:bb:0{i}")
            self.db.update("devices", "id", d["id"], state="active", priority=5, display_name=f"m{i}")
            eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context) VALUES(?,?,?,?,?)", (eid, name, 1, 32768, 32768))
        self.db.put("auto_opts", {"max_queue": 1})
        self.db.put("waitroom", {"enabled": True, "max_wait_s": 120})
        self.wr = self.e.waitroom
        self.all = {n for m in ("big-27b", "mid-12b", "small-4b") for n in (m, "local/" + m)}
        self.e.litellm_models = self.all - {"big-27b", "local/big-27b"}

    def test_auto_switches_to_a_served_model(self):
        r = self.wr.admit({"id": "a", "model": "big-27b", "auto": True}, now=1000)
        self.assertTrue(r["go"]); self.assertEqual(r["model"], "mid-12b")          # the biggest that is there
        self.assertIn("nicht in LiteLLM eingetragen", r["note"])

    def test_a_local_request_stays_local(self):
        r = self.wr.admit({"id": "a", "model": "local/big-27b", "auto": True}, now=1000)
        self.assertEqual(r["model"], "local/mid-12b")

    def test_a_named_model_waits_until_it_is_back(self):
        r = self.wr.admit({"id": "a", "model": "big-27b"}, now=1000)
        self.assertFalse(r["go"])
        q = [x for x in self.e.flow.snapshot()["requests"] if x["id"] == "a"][0]
        self.assertEqual(q["state"], "queued"); self.assertIn("wieder eingetragen", q["note"])
        self.e.litellm_models = self.all
        r = self.wr.admit({"id": "a", "model": "big-27b"}, now=1001)
        self.assertTrue(r["go"]); self.assertEqual(r["device"], "m0"); self.assertIsNone(r["model"])

    def test_after_the_longest_wait_it_goes_anyway(self):
        self.wr.admit({"id": "a", "model": "big-27b"}, now=1000)
        r = self.wr.admit({"id": "a", "model": "big-27b"}, now=1121)
        self.assertTrue(r["go"]); self.assertIn("trotzdem gesendet", r["note"])

    def test_also_with_the_waiting_room_switched_off(self):
        self.db.put("waitroom", None)
        r = self.wr.admit({"id": "a", "model": "big-27b", "auto": True}, now=1000)
        self.assertEqual((r["go"], r["model"]), (True, "mid-12b"))
        self.assertFalse(self.wr.admit({"id": "b", "model": "big-27b"}, now=1000)["go"])
        self.assertEqual(self.wr.admit({"id": "c", "model": "mid-12b"}, now=1000), {"go": True})    # off and nothing wrong: as before

    def test_names_the_pool_does_not_register_are_never_held(self):
        self.assertTrue(self.wr.admit({"id": "a", "model": "gpt-4o"}, now=1000)["go"])

    def test_nothing_known_yet_holds_nothing(self):
        self.e.litellm_models = None
        self.db.put("waitroom", None)
        self.assertEqual(self.wr.admit({"id": "a", "model": "big-27b"}, now=1000), {"go": True})

    def test_a_model_left_out_on_purpose_is_not_waited_for(self):
        self.db.x("UPDATE endpoints SET status='offline' WHERE device_id=(SELECT id FROM devices WHERE display_name='m0')")
        self.assertTrue(self.wr.admit({"id": "a", "model": "big-27b"}, now=1000)["go"])       # machine off: the normal path (wake) decides
        self.db.x("UPDATE endpoints SET status='online'")
        err = "litellm.InternalServerError: Connection error"
        self.e.report_result("m0", "big-27b", False, err); self.e.report_result("m0", "big-27b", False, err)
        self.assertTrue(self.wr.admit({"id": "b", "model": "big-27b"}, now=1000)["go"])       # broken: no use waiting

    def test_switch_on_a_busy_machine_keeps_local_too(self):
        self.e.litellm_models = self.all
        self.e.flow.event({"id": "busy", "kind": "start", "model": "x"}); self.e.flow.event({"id": "busy", "kind": "dispatch", "device": "m0"})
        r = self.wr.admit({"id": "a", "model": "local/big-27b", "auto": True, "cat": "mittel"}, now=1000)
        self.assertEqual(r["model"], "local/mid-12b")                              # before: plain "mid-12b", the request lost its local pin


class TimedOutDelete(unittest.TestCase):
    def test_a_timed_out_delete_counts_as_gone(self):
        from melli.litellm_sync import Sync
        c, e, db = make()
        s = Sync(e)
        state = {"melli-d-9-old-abc123": {"model_name": "weg", "litellm_params": {}}}

        def handler(req):
            if req.url.path == "/model/info":
                return httpx.Response(200, json={"data": [{"model_name": v["model_name"], "model_info": {"id": k}, "litellm_params": v["litellm_params"]}
                                                          for k, v in state.items()]})
            if req.url.path == "/model/delete":
                state.clear()                                                      # goes through, but the answer is too late
                raise httpx.ReadTimeout("slow", request=req)
            return httpx.Response(200, json={})
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with self.assertRaises(RuntimeError):
            asyncio.run(s.sync_once())
        self.assertNotIn("weg", e.litellm_models)


class GoneWhileDeleting(unittest.TestCase):
    def test_auto_does_not_see_a_model_while_its_delete_runs(self):
        """Live 19.12. 08:00: the delete took over 30 s on a stalled HOAS, Hermes was routed to the model meanwhile and got 400."""
        from melli.litellm_sync import Sync
        c, e, db = make()
        s = Sync(e)
        state = {"melli-d-9-old-abc123": {"model_name": "weg", "litellm_params": {}}, "melli-d-9-old-t-abc123": {"model_name": "local/weg", "litellm_params": {}}}
        seen = []

        def handler(req):
            if req.url.path == "/model/info":
                return httpx.Response(200, json={"data": [{"model_name": v["model_name"], "model_info": {"id": k}, "litellm_params": v["litellm_params"]}
                                                          for k, v in state.items()]})
            if req.url.path == "/model/delete":
                seen.append(set(e.litellm_models))                                  # what `auto` sees while LiteLLM is still deleting
                state.pop(json.loads(req.content)["id"], None)
            return httpx.Response(200, json={})
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        asyncio.run(s.sync_once())
        self.assertEqual(len(seen), 2)
        self.assertTrue(all("weg" not in x and "local/weg" not in x for x in seen))


class RetryIsNotRunning(unittest.TestCase):
    def setUp(self):
        self.c, self.e, self.db = make()

    def test_a_retry_after_the_failure_does_not_hold_the_machine(self):
        f = self.e.flow
        f.event({"id": "r1", "kind": "start", "model": "auto"})
        f.event({"id": "r1", "kind": "dispatch", "device": "Wohnzimmer"})
        self.assertEqual(f.inflight(), {"Wohnzimmer": 1})
        f.event({"id": "r1", "kind": "end", "ok": False, "error": "Request failed"})
        f.event({"id": "r1", "kind": "dispatch", "device": "Wohnzimmer"})          # LiteLLM's retry; its failure is never reported
        self.assertEqual(f.inflight(), {})
        self.assertEqual([x["state"] for x in f.snapshot()["requests"]], ["failed"])
        f.gc(time.time() + 60)
        self.assertIn("r1", f.reqs)                                                # kept a while: a retry that succeeds is still recorded

    def test_a_retry_that_succeeds_is_recorded(self):
        for k in ({"kind": "start", "model": "auto"}, {"kind": "dispatch", "device": "W"}, {"kind": "end", "ok": False, "error": "Request failed"},
                  {"kind": "dispatch", "device": "W"}, {"kind": "end", "ok": True, "device": "W", "model": "m"}):
            self.c.post("/internal/flow", json={"id": "r2", **k}, headers=H)
        self.assertEqual(self.db.one("SELECT ok FROM calls WHERE id='r2'")["ok"], 1)


class TooBigIsNotBroken(unittest.TestCase):
    def setUp(self):
        self.c, self.e, self.db = make()
        d, _ = self.e.device_for("10.0.0.7", "dc:a6:32:aa:bb:01")
        self.db.update("devices", "id", d["id"], state="active", display_name="Wohnzimmer")
        for st, port, model in (("strata", 47832, "qwen-strata"), ("lmstudio", 1234, "qwen-lms")):
            eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], st, port, f"http://w:{port}", "online"))
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, model))

    def fail(self, rid, model, chars):
        self.c.post("/internal/flow", json={"kind": "start", "id": rid, "model": "auto", "chars": chars}, headers=H)
        self.c.post("/internal/flow", json={"kind": "dispatch", "id": rid, "device": "Wohnzimmer"}, headers=H)
        self.c.post("/internal/flow", json={"kind": "end", "id": rid, "ok": False, "device": "Wohnzimmer", "model": model,
                                            "error": "litellm.InternalServerError: InternalServerError: OpenAIException - Request failed "}, headers=H)

    def test_too_big_for_strata_does_not_lock_the_model(self):
        self.fail("a", "qwen-strata", 13_000_000); self.fail("b", "local/qwen-strata", 13_000_000)
        self.assertFalse(self.e.is_bad("Wohnzimmer", "qwen-strata"))
        err = self.db.one("SELECT error FROM calls WHERE id='a'")["error"]
        self.assertIn("zu groß für Strata", err); self.assertIn("Request failed", err)

    def test_small_requests_still_count(self):
        self.fail("a", "qwen-strata", 20_000); self.fail("b", "qwen-strata", 20_000)
        self.assertTrue(self.e.is_bad("Wohnzimmer", "qwen-strata"))

    def test_servers_without_a_known_limit_still_count(self):
        self.fail("a", "qwen-lms", 13_000_000); self.fail("b", "qwen-lms", 13_000_000)
        self.assertTrue(self.e.is_bad("Wohnzimmer", "qwen-lms"))

    def test_note_names_size_and_limit(self):
        n = self.e.too_big("Wohnzimmer", "qwen-strata", 9_000_000)
        self.assertIn("etwa 8,6 MB", n); self.assertIn("höchstens 12 MB", n)
        self.assertEqual(self.e.too_big("Wohnzimmer", "qwen-strata", 5_000_000), "")
