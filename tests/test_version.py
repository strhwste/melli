"""The dashboard shows which Melli runs: release number and the commit it was built from."""
import json, unittest
from melli import version, __version__


class Version(unittest.TestCase):
    def setUp(self):
        version._cache = None
        self.f = version.HERE / "_build.json"
        self.had = self.f.read_text() if self.f.exists() else None
        self.git = version._git

    def tearDown(self):
        if self.had is None:
            self.f.unlink(missing_ok=True)
        else:
            self.f.write_text(self.had)
        version._cache = None; version._git = self.git

    def test_build_file_wins(self):
        self.f.write_text(json.dumps({"commit": "c41e4310abcdef", "date": "2026-12-04T23:10:00+01:00", "subject": "auto: bessere Ersatzmodelle"}))
        i = version.info()
        self.assertEqual(i["version"], __version__); self.assertEqual(i["commit"], "c41e431")
        self.assertEqual(i["subject"], "auto: bessere Ersatzmodelle"); self.assertTrue(i["url"].endswith("/commit/c41e4310abcdef"))

    def test_without_build_file_and_git_still_answers(self):
        self.f.unlink(missing_ok=True)
        version._git = lambda: {}
        i = version.info()
        self.assertEqual(i["version"], __version__); self.assertEqual(i["commit"], "")

    def test_health_carries_it(self):
        from tests.test_api import make
        c, e, db = make()
        h = c.get("/api/health").json()
        self.assertEqual(h["version"], __version__); self.assertIn("commit", h["build"])
