"""Live 18.12.: a model came back from "broken" in Melli's view while LiteLLM, slow on a busy HOAS, did not serve it yet. `auto` chose it
anyway and every request got 400 "Invalid model name". And one add that kept failing held back the whole sync for a quarter of an hour."""
import asyncio, json, time, unittest
import httpx
from melli import auto
from melli.litellm_sync import Sync, group
from tests.test_api import make


def ask(e):
    auto.STICKY.clear()
    return asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "Hallo"}]}))


class Pool:
    """Two machines, one model each: "alpha-8b" (priority 9, the first choice) and "beta-8b" (priority 1)."""
    def setUp(self):
        auto.STICKY.clear()
        self.c, self.e, self.db = make()
        for name, prio, model in (("Wohnzimmer", 9, "alpha-8b"), ("Buero", 1, "beta-8b")):
            did = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state,priority) VALUES(?,?,?,?,?)",
                            (name, "active", f"aa:bb:cc:dd:ee:0{prio}", "frei", prio))
            eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)",
                            (did, "lmstudio", 1234, f"http://{name.lower()}:1234", "online"))
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context) VALUES(?,?,1,32768,32768)", (eid, model))


class AutoOnlyServed(Pool, unittest.TestCase):
    def test_nothing_known_yet_changes_nothing(self):
        self.e.litellm_models = None                       # sync has not read LiteLLM yet (start, tests): no filter
        self.assertEqual(ask(self.e)["model"], "alpha-8b")

    def test_model_missing_in_litellm_is_not_chosen(self):
        self.e.litellm_models = {"beta-8b", "local/beta-8b", "auto"}
        r = ask(self.e)
        self.assertEqual(r["model"], "beta-8b")
        self.assertNotIn("alpha-8b", r["fallbacks"])          # nor as a second choice: that would be the same 400

    def test_missing_local_twin_counts_as_missing(self):
        self.e.litellm_models = {"alpha-8b", "beta-8b", "local/beta-8b"}     # a private request would go to local/alpha-8b
        self.assertEqual(ask(self.e)["model"], "beta-8b")

    def test_served_model_is_chosen_again(self):
        self.e.litellm_models = {"alpha-8b", "local/alpha-8b", "beta-8b", "local/beta-8b"}
        self.assertEqual(ask(self.e)["model"], "alpha-8b")


class FakeLiteLLM:
    def __init__(self):
        self.state, self.calls, self.fail_new, self.timeout_new, self.gone = {}, [], set(), set(), set()

    def handler(self, req):
        body = json.loads(req.content) if req.content else {}
        if req.url.path == "/model/info":
            return httpx.Response(200, json={"data": [{"model_name": v["model_name"], "model_info": {"id": k}, "litellm_params": v["litellm_params"]}
                                                      for k, v in self.state.items()]})
        if req.url.path == "/model/new":
            name = body["model_name"]; self.calls.append(("new", name))
            if name in self.timeout_new:
                raise httpx.ReadTimeout("slow", request=req)
            if name in self.fail_new:
                return httpx.Response(500, json={"error": {"message": "Failed to add model to db. Check your server logs for more details."}})
            self.state[body["model_info"]["id"]] = body
            return httpx.Response(200, json={})
        if req.url.path == "/model/delete":
            self.calls.append(("delete", self.state.get(body["id"], {}).get("model_name", body["id"])))
            if body["id"] in self.gone:                    # an earlier, timed-out delete went through after all
                self.state.pop(body["id"], None)
                return httpx.Response(400, json={"error": {"message": f"Model with id={body['id']} not found in db"}})
            self.state.pop(body["id"], None)
            return httpx.Response(200, json={})
        return httpx.Response(404)


class SyncKeepsGoing(Pool, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.ll = FakeLiteLLM()
        self.s = Sync(self.e)
        self.s.http = httpx.AsyncClient(transport=httpx.MockTransport(self.ll.handler))

    def names(self):
        return sorted(v["model_name"] for v in self.ll.state.values())

    def test_one_failing_add_does_not_hold_back_the_others(self):
        self.ll.fail_new = {"alpha-8b"}
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(self.s.sync_once())
        self.assertIn("model/new", str(cm.exception))
        self.assertIn("beta-8b", self.names()); self.assertIn("local/beta-8b", self.names()); self.assertIn("local/alpha-8b", self.names())
        self.assertNotIn("alpha-8b", self.names())
        self.assertNotIn("alpha-8b", self.e.litellm_models)   # `auto` knows: not there
        self.assertIn("beta-8b", self.e.litellm_models)
        self.assertEqual(ask(self.e)["model"], "beta-8b")
        self.ll.fail_new = set()
        asyncio.run(self.s.sync_once())                    # next round heals it
        self.assertIn("alpha-8b", self.e.litellm_models)
        self.assertEqual(ask(self.e)["model"], "alpha-8b")

    def test_timeout_on_add_goes_on_too(self):
        self.ll.timeout_new = {"local/alpha-8b"}
        with self.assertRaises(RuntimeError):
            asyncio.run(self.s.sync_once())
        self.assertIn("alpha-8b", self.names()); self.assertIn("beta-8b", self.names())
        self.assertEqual(ask(self.e)["model"], "beta-8b")    # without its twin, "alpha-8b" is not ready yet

    def test_failed_replacement_keeps_the_old_deployment(self):
        asyncio.run(self.s.sync_once())
        old = {k for k, v in self.ll.state.items() if v["model_name"] == "alpha-8b"}
        self.db.x("UPDATE devices SET priority=8 WHERE display_name='Wohnzimmer'")    # order changes -> new deployment ids
        self.ll.fail_new = {"alpha-8b"}
        with self.assertRaises(RuntimeError):
            asyncio.run(self.s.sync_once())
        self.assertEqual({k for k, v in self.ll.state.items() if v["model_name"] == "alpha-8b"}, old)   # old one stays, group never empty
        self.assertNotIn(("delete", "alpha-8b"), self.ll.calls)
        self.assertIn(("delete", "local/alpha-8b"), self.ll.calls)                       # its twin was replaced fine

    def test_delete_of_something_already_gone_counts_as_done(self):
        asyncio.run(self.s.sync_once())
        self.ll.gone = {k for k, v in self.ll.state.items() if v["model_name"] in ("alpha-8b", "local/alpha-8b")}
        self.db.x("UPDATE endpoints SET status='offline' WHERE base_url='http://wohnzimmer:1234'")
        asyncio.run(self.s.sync_once())                    # no exception
        self.assertNotIn("alpha-8b", self.e.litellm_models)
        self.assertEqual(self.s.last_error, "")

    def test_broken_model_returns_only_after_litellm_has_it(self):
        asyncio.run(self.s.sync_once())
        self.assertEqual(ask(self.e)["model"], "alpha-8b")
        err = "litellm.InternalServerError: InternalServerError: OpenAIException - Request failed "
        self.e.report_result("Wohnzimmer", "alpha-8b", False, err); self.e.report_result("Wohnzimmer", "alpha-8b", False, err)
        asyncio.run(self.s.sync_once())                    # broken: removed from LiteLLM
        self.assertNotIn("alpha-8b", self.names())
        self.e.bad[("Wohnzimmer", "alpha-8b")]["until"] = time.time() - 1     # five minutes later
        self.ll.fail_new = {"alpha-8b"}                       # LiteLLM does not take it back yet
        self.assertEqual(ask(self.e)["model"], "beta-8b")    # before the fix: "alpha-8b" -> 400 Invalid model name
        with self.assertRaises(RuntimeError):
            asyncio.run(self.s.sync_once())
        self.assertEqual(ask(self.e)["model"], "beta-8b")
        self.ll.fail_new = set()
        asyncio.run(self.s.sync_once())
        self.assertEqual(ask(self.e)["model"], "alpha-8b")


class Group(unittest.TestCase):
    def test_group_drops_only_the_hash(self):
        self.assertEqual(group("melli-d-17-59d2bb1b5d-221c8a"), "melli-d-17-59d2bb1b5d")
        self.assertEqual(group("melli-d-17-59d2bb1b5d-t-e6a826"), "melli-d-17-59d2bb1b5d-t")
        self.assertEqual(group("melli-d-auto-c1700d"), "melli-d-auto")
