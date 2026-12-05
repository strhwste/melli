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


class FromTag(unittest.TestCase):
    """The release number comes from the newest git tag: releasing = setting a tag, nothing to edit by hand."""
    def test_describe(self):
        self.assertEqual(version.from_describe("v0.1.1"), ("0.1.1", 0))
        self.assertEqual(version.from_describe("v0.1.1-3-g7c68ca7"), ("0.1.1", 3))
        self.assertEqual(version.from_describe("v0.2.0-rc.1-12-gabc1234"), ("0.2.0-rc.1", 12))
        self.assertEqual(version.from_describe(""), ("", 0))
        self.assertEqual(version.from_describe("7c68ca7"), ("", 0))                       # no tag at all: fall back

    def test_tag_wins_over_the_package_number(self):
        f = version.HERE / "_build.json"; had = f.read_text() if f.exists() else None
        try:
            f.write_text(json.dumps({"commit": "abcdef1234", "describe": "v9.8.7-2-gabcdef1"})); version._cache = None
            i = version.info()
            self.assertEqual((i["version"], i["ahead"]), ("9.8.7", 2))
            f.write_text(json.dumps({"commit": "abcdef1234"})); version._cache = None
            self.assertEqual(version.info()["version"], __version__)
        finally:
            f.unlink(missing_ok=True) if had is None else f.write_text(had); version._cache = None
