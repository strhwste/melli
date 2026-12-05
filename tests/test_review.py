"""Melli's weekly report: findings from the statistics, set against versions, issue drafts without names or content."""
import time, unittest, urllib.parse
from melli import review, version
from tests.test_api import make


class Report(unittest.TestCase):
    def setUp(self):
        self.c, self.e, self.db = make()
        self.now = time.time()
        version._recent[:] = []; version._cache = {"version": "0.1.0", "commit": "bbbbbbb", "date": "", "subject": "", "url": ""}
        self.db.x("INSERT INTO devices(display_name,state,mac,hardware) VALUES('Wohnzimmer','active','aa:bb:cc:dd:ee:01','RTX 3090')")
        self.db.x("INSERT INTO devices(display_name,state,mac,hardware) VALUES('SurfaceBook2025','active','aa:bb:cc:dd:ee:02','GTX 1060 Mobile')")
        n = 0
        def call(ago, ok=1, model="qwen-27b", dev="Wohnzimmer", err="", dur=5000, app="OpenCode", ua="opencode", req="auto", ctx=None):
            nonlocal n; n += 1
            self.db.x("""INSERT INTO calls(id,ts,end_ts,client_app,ua,model_req,model_served,device,ok,error,duration_ms,ttft_ms,prompt_tokens,ctx_loaded)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (f"c{n}", self.now - ago, self.now - ago + dur / 1000, app, ua, req, model, dev, ok, err, dur, dur // 2, 48000, ctx))
        self.call = call

    def tearDown(self):
        version._cache = None; version._recent[:] = []

    def keys(self, r):
        return {f["key"]: f for f in r["findings"]}

    def test_model_that_never_loads_and_names_stay_home(self):
        for i in range(3):
            self.call(3600 * (i + 1), ok=0, model="bonsai-27b", dev="SurfaceBook2025", err='Failed to load model "bonsai-27b"')
        f = self.keys(review.findings(self.e))["loadfail:SurfaceBook2025:bonsai-27b"]
        self.assertIn("3×", f["text"]); self.assertFalse(f["fixed_maybe"])
        self.assertEqual(f["action"], "hinweis"); self.assertNotIn("issue", f)                  # something for the household: never a GitHub draft

    def test_issue_drafts_only_for_melli_itself_and_without_names(self):
        self.call(3600, ok=0, model="inkling-2-mini", dev="SurfaceBook2025", err="request (18115 tokens) exceeds the available context size (8704 tokens)", ctx=8704)
        f = self.keys(review.findings(self.e))["ctxsmall:SurfaceBook2025:inkling-2-mini"]
        self.assertEqual(f["action"], "issue")
        self.assertNotIn("SurfaceBook2025", f["issue"]["title"] + f["issue"]["body"])        # public repository: machine names replaced
        self.assertIn("Rechner A (GTX 1060 Mobile)", f["issue"]["body"])
        self.assertIn(urllib.parse.quote_plus(f["issue"]["title"]), f["issue"]["url"])

    def test_a_later_version_marks_it_maybe_fixed(self):
        for i in range(4):
            self.call(5 * 86400 + i, ok=0, model="qwen-27b", dev="SurfaceBook2025", err="request (18469 tokens) exceeds the available context size (8192 tokens)", ctx=8192)
        version._recent[:] = [["c41e4310abc", time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.now - 4 * 86400)), "Kontext beachten"]]
        f = self.keys(review.findings(self.e))["ctxsmall:SurfaceBook2025:qwen-27b"]
        self.assertFalse(f["fixed_maybe"])                                                   # a newer version alone says nothing: no requests since
        for i in range(25):
            self.call(3 * 86400 - i * 60)
        r = review.findings(self.e)
        f = self.keys(r)["ctxsmall:SurfaceBook2025:qwen-27b"]
        self.assertTrue(f["fixed_maybe"]); self.assertEqual(f["since_versions"], ["c41e431"])
        self.assertIn("vielleicht schon behoben", f["issue"]["body"])
        self.assertEqual(r["findings"][-1]["key"], f["key"])                                   # behind the open ones

    def test_slow_machine_needs_enough_calls_and_a_real_share(self):
        for i in range(60):
            self.call(600 * i, dur=90000 if i % 3 == 0 else 5000)
        f = self.keys(review.findings(self.e))["slow:Wohnzimmer:qwen-27b"]
        self.assertIn("20 von 60", f["text"])
        self.db.x("DELETE FROM calls")
        for i in range(60):
            self.call(600 * i, dur=90000 if i % 10 == 0 else 5000)                             # 10 %: not worth a finding
        self.assertNotIn("slow:Wohnzimmer:qwen-27b", self.keys(review.findings(self.e)))

    def test_unknown_senders_and_rejected_names(self):
        for i in range(25):
            self.call(100 + i, app="Unbekannt", ua="okhttp/5.5.0")
        self.call(50, ok=0, req="whisper-1", model="whisper-1", dev="", err="400: Invalid model name passed in model=whisper-1")
        k = self.keys(review.findings(self.e))
        self.assertIn("okhttp", k["clients:unknown"]["text"]); self.assertEqual(k["clients:unknown"]["action"], "hinweis")
        self.assertEqual(k["name:whisper-1"]["action"], "issue")

    def test_ignore_and_version_note(self):
        for i in range(2):
            self.call(100 + i, ok=0, model="x-4b", dev="SurfaceBook2025", err="Failed to load model")
        self.assertEqual(self.c.get("/api/review").status_code, 401)                          # only after login
        self.c.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(self.c.post("/api/review/ignore", json={"key": "loadfail:SurfaceBook2025:x-4b"}).status_code, 200)
        f = self.keys(self.c.get("/api/review").json())["loadfail:SurfaceBook2025:x-4b"]
        self.assertTrue(f["ignored"])
        review.note_version(self.e); review.note_version(self.e)                              # once per new build, not per start
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM history WHERE kind='version'")["n"], 1)

    def test_about_lists_the_last_changes_newest_first(self):
        self.c.post("/api/login", json={"password": "pw-test"})
        version._recent[:] = [["a" * 40, "2026-12-04T10:00:00+01:00", "alt"], ["b" * 40, "2026-12-05T10:00:00+01:00", "neu"]]
        a = self.c.get("/api/about").json()
        self.assertEqual([x["subject"] for x in a["recent"]], ["neu", "alt"])

    def test_own_requests_are_recognised(self):
        from melli import calllog
        self.assertEqual(calllog.detect_app("melli-empfehlung"), "Melli selbst")
