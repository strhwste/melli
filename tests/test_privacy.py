"""Datenschutz for `auto`: rules, the decision model's verdict, fail-closed, sticky conversations, local-only keys."""
import asyncio, json, unittest
import httpx
from melli import auto, privacy as P
from tests.test_api import make

CFG = {**P.DEFAULT, "words": ["Lina"]}


class Rules(unittest.TestCase):
    def test_clear_cases(self):
        hits = {t: P.rule_hit(CFG, t) for t in [
            "Meine IBAN ist DE89 3704 0044 0532 0130 00", "Karte 4111 1111 1111 1111", "schreib an max@beispiel.de", "Ruf an: +49 170 1234567",
            "Tel 0221 4567890", "mein Passwort ist Sommer2024", "key sk-abcdefghijklmnopqrstuv", "Lina hat Fieber"]}
        self.assertEqual(list(hits.values()), ["Finanzen", "Finanzen", "Kontaktdaten", "Kontaktdaten", "Kontaktdaten", "Zugangsdaten", "Zugangsdaten", "eigene Wortliste"])

    def test_no_false_alarm(self):
        for t in ["Wie geht es dir?", "Bestellnummer 1234 5678 9012 3456", "Was ist ein Passwort?", "Uhrzeit 12:30 am 04.12.2026", "def f(x): return x*2",
                  "Karolina ist ein schöner Name"]:
            self.assertIsNone(P.rule_hit(CFG, t), t)

    def test_only_ticked_categories_count(self):
        self.assertIsNone(P.rule_hit({**CFG, "categories": ["gesundheit"], "words": []}, "max@beispiel.de"))

    def test_whole_request_is_read(self):
        req = {"system": "Du hilfst.", "messages": [{"role": "user", "content": "Meine Mail: max@beispiel.de"}, {"role": "assistant", "content": "ok"},
                                                     {"role": "tool", "content": [{"type": "text", "text": "IBAN DE89 3704 0044 0532 0130 00"}]},
                                                     {"role": "user", "content": "Und jetzt ein Gedicht"}]}
        t = P.text_of(req)
        self.assertIn("max@beispiel.de", t); self.assertIn("DE89", t); self.assertIn("Gedicht", t)

    def test_question_follows_settings(self):
        q = P.question({**CFG, "categories": ["gesundheit"]})
        self.assertIn("Gesundheit", q["instructions"]); self.assertNotIn("Finanzen", q["instructions"])
        self.assertEqual(set(q["criteria"]), {"privat", "unbedenklich"})


class Verdict(unittest.TestCase):
    def test_only_a_sure_unbedenklich_clears(self):
        ok = {"choice": "unbedenklich", "probabilities": {"privat": 0.05, "unbedenklich": 0.95}, "confidence": 0.95}
        self.assertFalse(P.verdict(ok, CFG)[0])
        self.assertTrue(P.verdict({"choice": "unbedenklich", "probabilities": {"privat": 0.3, "unbedenklich": 0.7}}, CFG)[0])
        self.assertTrue(P.verdict({"choice": "privat", "probabilities": {"privat": 0.9, "unbedenklich": 0.1}}, CFG)[0])
        self.assertTrue(P.verdict(None, CFG)[0]); self.assertTrue(P.verdict("unbedenklich", CFG)[0])


class Decide(unittest.TestCase):
    def setUp(self):
        auto.STICKY.clear(); P._SEEN.clear()
        self.c, self.e, self.db = make()
        did = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state) VALUES('Surface','active','aa:bb:cc:dd:ee:09','frei')")
        eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "lmstudio", 1234, "http://s:1234", "online"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,kind) VALUES(?,?,1,'decision')", (eid, "d1-2b"))
        for m in ("small-4b", "big-27b"):
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,kind,context_length,loaded_context) VALUES(?,?,1,'',32768,32768)", (eid, m))
        self.sent, self.priv = [], {"choice": "unbedenklich", "probabilities": {"privat": 0.04, "unbedenklich": 0.96}, "confidence": 0.96}
        def h(req):
            body = json.loads(req.content); self.sent.append(body)
            a = {"kategorie": {"choice": "klein", "confidence": 0.9}}
            if "datenschutz" in body["questions"]:
                a["datenschutz"] = self.priv
            return httpx.Response(200, json={"answers": a})
        self.orig = auto.httpx.AsyncClient
        auto.httpx.AsyncClient = lambda *a, **k: self.orig(transport=httpx.MockTransport(h))

    def tearDown(self):
        auto.httpx.AsyncClient = self.orig

    def run_(self, req):
        return asyncio.run(auto.decide(self.e, req))

    def test_klug_asks_both_questions_in_one_call_and_reads_the_whole_conversation(self):
        self.db.put("auto_mode", "klug")
        req = {"messages": [{"role": "user", "content": "Mein Sohn hat Fieber"}, {"role": "assistant", "content": "Oh je."}, {"role": "user", "content": "Was tun?"}]}
        r = self.run_(req)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(set(self.sent[0]["questions"]), {"kategorie", "datenschutz"})
        self.assertIn("Fieber", self.sent[0]["state"])                  # not only the last message
        self.assertFalse(r["private"])

    def test_model_says_private_marks_the_request_local(self):
        self.db.put("auto_mode", "klug")
        self.priv = {"choice": "privat", "probabilities": {"privat": 0.93, "unbedenklich": 0.07}}
        req = {"messages": [{"role": "user", "content": "Mein Sohn hat Fieber, was tun?"}]}
        r = self.run_(req)
        self.assertTrue(r["private"]); self.assertIn("privat (93 %)", r["reason"])

    def test_rule_hit_needs_no_model_and_never_shows_the_data(self):
        self.db.put("auto_mode", "klug")
        req = {"messages": [{"role": "user", "content": "IBAN DE89 3704 0044 0532 0130 00 bitte prüfen"}]}
        r = self.run_(req)
        self.assertTrue(r["private"]); self.assertIn("Finanzen erkannt", r["reason"]); self.assertNotIn("DE89", r["reason"])
        self.assertNotIn("datenschutz", self.sent[0]["questions"])      # already decided: the size question alone

    def test_local_key_is_never_checked_and_stays_local(self):
        self.db.put("auto_mode", "klug")
        req = {"local_only": True, "messages": [{"role": "user", "content": "Wie spät ist es?"}]}
        r = self.run_(req)
        self.assertTrue(r["private"]); self.assertNotIn("datenschutz", self.sent[0]["questions"])

    def test_fail_closed_without_a_decision_model(self):
        self.db.put("auto_opts", {"allow_external": True})
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-mini','openrouter/x','lokal-sonst-extern',1)")
        self.db.x("UPDATE offers SET loaded=0 WHERE model_id='d1-2b'")
        self.db.x("DELETE FROM offers WHERE kind=''")                       # nothing local: the cloud would be next
        req = {"messages": [{"role": "user", "content": "Wie spät ist es?"}]}
        r = self.run_(req)
        self.assertTrue(r["private"]); self.assertIn("kein Decision-Modell", r["reason"]); self.assertIsNone(r["model"])

    def test_with_external_allowed_a_cleared_request_may_leave(self):
        self.db.put("auto_opts", {"allow_external": True})                 # „schnell“ mode: a separate check, only because the request would go out
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-mini','openrouter/x','lokal-sonst-extern',1)")
        self.db.x("DELETE FROM offers WHERE kind=''")                       # no local chat model to be had
        req = {"messages": [{"role": "user", "content": "Erklär mir Photosynthese"}]}
        r = self.run_(req)
        self.assertEqual(list(self.sent[-1]["questions"]), ["datenschutz"])
        self.assertFalse(r["private"]); self.assertIn("unbedenklich (96 %)", r["reason"])
        self.assertEqual(r["model"], "cloud-mini")

    def test_switched_off_with_cloud_allowed_still_stays_local(self):
        self.db.put("privacy", {"enabled": False}); self.db.put("auto_opts", {"allow_external": True})
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-mini','openrouter/x','lokal-sonst-extern',1)")
        self.db.x("DELETE FROM offers WHERE kind=''")
        r = self.run_({"messages": [{"role": "user", "content": "Erklär mir Photosynthese"}]})
        self.assertIsNone(r["model"]); self.assertIn("Datenschutzprüfung aus", r["reason"])

    def test_big_private_request_without_decision_model_never_goes_out(self):
        """the case the user named: decision model not loaded, a big task, no big local model -> the small local one, never the cloud"""
        self.db.put("auto_opts", {"allow_external": True}); self.db.put("auto_mode", "klug")
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-big','openrouter/big','lokal-sonst-extern',1)")
        self.db.x("UPDATE offers SET loaded=0 WHERE model_id IN ('d1-2b','big-27b')")
        self.db.x("DELETE FROM offers WHERE model_id='big-27b'")
        r = self.run_({"messages": [{"role": "user", "content": "Analysiere meine Krankenakte: " + "Befund " * 3000}]})
        self.assertEqual(r["model"], "small-4b"); self.assertTrue(r["private"]); self.assertNotIn("cloud-big", r["fallbacks"])

    def test_private_with_nothing_local_never_goes_out(self):
        self.db.put("auto_opts", {"allow_external": True})
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-mini','openrouter/x','lokal-sonst-extern',1)")
        self.db.x("DELETE FROM offers WHERE kind=''")
        self.priv = {"choice": "privat", "probabilities": {"privat": 0.9, "unbedenklich": 0.1}}
        for text in ("Mein Sohn hat Fieber, was tun?", "IBAN DE89 3704 0044 0532 0130 00"):
            auto.STICKY.clear()
            r = self.run_({"messages": [{"role": "user", "content": text}]})
            self.assertIsNone(r["model"]); self.assertNotIn("cloud-mini", r["fallbacks"]); self.assertIn("kein Rechner frei", r["reason"])

    def test_a_local_pick_gets_no_cloud_fallback_unless_cleared(self):
        self.db.put("auto_opts", {"allow_external": True})                 # local model picked: no extra check, so no cloud fallback either
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-mini','openrouter/x','lokal-sonst-extern',1)")
        r = self.run_({"messages": [{"role": "user", "content": "Erklär mir Photosynthese"}]})
        self.assertIn(r["model"], ("small-4b", "big-27b")); self.assertNotIn("cloud-mini", r["fallbacks"]); self.assertEqual(self.sent, [])

    def test_sticky_conversation_is_checked_again(self):
        self.db.put("auto_mode", "klug")
        first = [{"role": "user", "content": "Erklär mir Photosynthese"}]
        self.assertFalse(self.run_({"messages": first})["private"])
        req = {"messages": first + [{"role": "assistant", "content": "…"}, {"role": "user", "content": "Mein Passwort ist Sommer2024, merk es dir"}]}
        r = self.run_(req)
        self.assertEqual(r["reason"].split(" · ")[0], "gleiche Unterhaltung")
        self.assertTrue(r["private"])

    def test_switched_off_means_nothing_goes_out(self):
        self.db.put("privacy", {"enabled": False})
        self.db.put("auto_mode", "klug")
        req = {"messages": [{"role": "user", "content": "IBAN DE89 3704 0044 0532 0130 00"}]}
        r = self.run_(req)
        self.assertNotIn("datenschutz", self.sent[0]["questions"]); self.assertTrue(r["private"])   # check off = nothing cleared = no cloud


class Api(unittest.TestCase):
    def test_try_endpoint_uses_rules_without_a_model(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        r = c.post("/api/privacy/try", json={"text": "schreib an max@beispiel.de"}).json()
        self.assertEqual((r["private"], r["by"]), (True, "regel"))
        r = c.post("/api/privacy/try", json={"text": "Erklär mir Photosynthese"}).json()
        self.assertTrue(r["private"]); self.assertIn("Kein Decision-Modell", r["reason"])
        cats = c.get("/api/privacy/categories").json()
        self.assertIn("gesundheit", [x["key"] for x in cats["categories"]])


if __name__ == "__main__":
    unittest.main()


class Keep(unittest.TestCase):
    """The decision model is loaded explicitly by Melli (LM Studio drops on-demand loads at the next on-demand load), never at the cost of anything."""
    def setUp(self):
        auto._KEEP_TRIED.clear()
        self.c, self.e, self.db = make()
        self.did = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state,hardware) VALUES('Surface','active','aa:bb:cc:dd:ee:09','frei','GTX 1060 Mobile')")
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.did, "lmstudio", 1234, "http://s:1234", "online"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,kind,size_bytes) VALUES(?,?,0,'decision',1200000000)", (self.eid, "d1-2b"))
        self.chat = self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,kind,size_bytes) VALUES(?,?,1,'',2400000000)", (self.eid, "nemotron-4b"))

    def plan(self):
        return auto.decision_keep_plan(self.e)

    def test_loads_next_to_what_is_loaded(self):
        p = self.plan()                                                    # 6 GB, 2.4 loaded, d1 needs 1.2*1.1+1
        self.assertEqual((p["m"], p["dn"], p["base_url"]), ("d1-2b", "Surface", "http://s:1234"))

    def test_never_when_it_does_not_fit_or_sizes_are_unknown(self):
        self.db.x("UPDATE offers SET size_bytes=4000000000 WHERE model_id='nemotron-4b'")
        self.assertIsNone(self.plan())                                     # 6 - 4 = 2 GB < 2.32 GB: would need unloading, Melli does not
        self.db.x("UPDATE offers SET size_bytes=NULL WHERE model_id='nemotron-4b'")
        self.assertIsNone(self.plan())

    def test_never_when_loaded_busy_off_or_just_tried(self):
        self.db.put("decision_keep", False); self.assertIsNone(self.plan()); self.db.put("decision_keep", True)
        auto._KEEP_TRIED["Surface"] = __import__("time").time(); self.assertIsNone(self.plan()); auto._KEEP_TRIED.clear()
        self.db.x("UPDATE devices SET usage_state='belegt'"); self.assertIsNone(self.plan()); self.db.x("UPDATE devices SET usage_state='frei'")
        self.db.x("UPDATE offers SET loaded=1 WHERE model_id='d1-2b'"); self.assertIsNone(self.plan())

    def test_load_call_is_explicit(self):
        sent = []
        def h(req):
            sent.append((req.url.path, json.loads(req.content)))
            return httpx.Response(200, json={"type": "decision", "instance_id": "d1-2b", "status": "loaded"})
        orig = auto.httpx.AsyncClient
        auto.httpx.AsyncClient = lambda *a, **k: orig(transport=httpx.MockTransport(h))
        try:
            p = asyncio.run(auto.keep_decision_model(self.e))
        finally:
            auto.httpx.AsyncClient = orig
        self.assertEqual(p["m"], "d1-2b"); self.assertEqual(sent, [("/api/v1/models/load", {"model": "d1-2b", "eval_batch_size": 2048, "physical_batch_size": 2048})])
        self.assertIsNone(self.plan())                                     # cool-down: no second attempt right away

    def test_klug_request_without_a_loaded_decision_model_starts_the_load(self):
        self.db.put("auto_mode", "klug")
        called = []
        orig = auto.keep_decision_model
        async def fake(engine):
            called.append(1)
        auto.keep_decision_model = fake
        try:
            async def go():
                await auto.decide(self.e, {"messages": [{"role": "user", "content": "Hallo"}]})
                await asyncio.sleep(0)
            asyncio.run(go())
        finally:
            auto.keep_decision_model = orig
        self.assertEqual(called, [1])


class WholeRequest(unittest.TestCase):
    """The privacy check reads everything: system prompt, tool definitions, tool calls, tool results, every turn. Parts already judged are not asked again."""
    def setUp(self):
        P._SEEN.clear()

    def req(self, last="Und jetzt?"):
        return {"system": "Du bist ein Assistent. " + "Regeln. " * 900,                                  # ~7 KB system prompt, like agent apps send
                "tools": [{"type": "function", "function": {"name": "kalender_suche", "description": "Sucht Termine im Familienkalender"}}],
                "messages": [{"role": "user", "content": "Wann ist der Zahnarzt?"},
                             {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "kalender_suche", "arguments": '{"q": "Zahnarzt Lina"}'}}]},
                             {"role": "tool", "content": "Termin: Kieferorthopäde für Lina, Do 15 Uhr"},
                             {"role": "user", "content": last}]}

    def test_everything_is_read(self):
        t = P.text_of(self.req())
        for bit in ("Regeln.", "kalender_suche", "Familienkalender", "Zahnarzt Lina", "Kieferorthopäde", "Und jetzt?"):
            self.assertIn(bit, t)
        self.assertEqual(P.rule_hit({**CFG, "words": ["Lina"]}, t), "eigene Wortliste")       # a name only in a tool call still counts
        parts = P.chunks(self.req())
        self.assertGreater(len(parts), 1); self.assertTrue(all(len(p) <= 6000 for p in parts))
        self.assertEqual("".join(parts).replace("\n", ""), t.replace("\n", ""))

    def run_check(self, req, answer, deadline=3.0):
        asked = []
        async def ask(text):
            asked.append(text); return answer(text)
        return asyncio.run(P.model_check(ask, req, CFG, deadline)), asked

    def test_one_private_part_is_enough_and_is_remembered(self):
        ok = {"choice": "unbedenklich", "probabilities": {"unbedenklich": 0.97}}
        bad = {"choice": "privat", "probabilities": {"privat": 0.9, "unbedenklich": 0.1}}
        (private, why), asked = self.run_check(self.req(), lambda t: bad if "Kieferorthopäde" in t else ok)
        self.assertTrue(private); self.assertIn("privat", why)
        (private, why), asked = self.run_check(self.req(), lambda t: ok)
        self.assertTrue(private); self.assertEqual(asked, [])                                  # same request again: known private, no question at all
        (private, why), asked = self.run_check(self.req("Noch was?"), lambda t: bad if "Kieferorthopäde" in t else ok)
        self.assertTrue(private); self.assertEqual(asked, [])                                  # the private tool result is its own part, still known: no question

    def test_known_parts_are_not_asked_again(self):
        ok = {"choice": "unbedenklich", "probabilities": {"unbedenklich": 0.97}}
        (private, _), first = self.run_check(self.req(), lambda t: ok)
        self.assertFalse(private)
        (private, _), second = self.run_check(self.req("Danke, und morgen?"), lambda t: ok)
        self.assertFalse(private); self.assertEqual(len(second), 1); self.assertIn("morgen", second[0])   # only the part that changed

    def test_running_out_of_time_means_private(self):
        async def slow(text):
            await asyncio.sleep(0.4); return {"choice": "unbedenklich", "probabilities": {"unbedenklich": 0.99}}
        private, why = asyncio.run(P.model_check(slow, self.req(), CFG, 0.5))
        self.assertTrue(private); self.assertIn("in der Zeit geprüft", why)

    def test_the_rest_is_read_in_the_background_for_the_next_turn(self):
        ok = {"choice": "unbedenklich", "probabilities": {"unbedenklich": 0.99}}
        async def slow(text):
            await asyncio.sleep(0.3); return ok
        async def go():
            first = await P.model_check(slow, self.req(), CFG, 0.35)        # time for one part only
            await asyncio.sleep(1.5)                                          # background reads the rest
            async def fast(text):
                return ok
            second = await P.model_check(fast, self.req(), CFG, 3)
            return first, second
        (p1, w1), (p2, w2) = asyncio.run(go())
        self.assertTrue(p1); self.assertIn("nächste Nachricht", w1)
        self.assertFalse(p2)

    def test_small_batch_model_reads_in_pieces(self):
        import httpx
        calls = []
        async def ask(text):
            calls.append(len(text))
            if len(text) > P.SMALL:
                raise httpx.HTTPStatusError("500", request=httpx.Request("POST", "http://s"), response=httpx.Response(500, text='{"error": "input (921 tokens) is too large to process"}'))
            return {"choice": "unbedenklich", "probabilities": {"unbedenklich": 0.99}}
        private, why = asyncio.run(P.model_check(ask, {"messages": [{"role": "user", "content": "Erklär mir das. " * 200}]}, CFG, 5))
        self.assertFalse(private); self.assertGreater(len(calls), 2); self.assertTrue(all(n <= P.SMALL for n in calls[1:]))
