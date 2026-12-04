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
        auto.STICKY.clear()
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

    def test_switched_off(self):
        self.db.put("privacy", {"enabled": False})
        self.db.put("auto_mode", "klug")
        req = {"messages": [{"role": "user", "content": "IBAN DE89 3704 0044 0532 0130 00"}]}
        r = self.run_(req)
        self.assertNotIn("datenschutz", self.sent[0]["questions"]); self.assertFalse(r["private"])
        self.assertTrue(self.run_({"local_only": True, "messages": [{"role": "user", "content": "x"}]})["private"])   # the key still counts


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
