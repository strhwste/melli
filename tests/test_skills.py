"""Skills (#5): Melli shows LiteLLM's skill catalog and adds to it, with the newer Skills Hub, the v1.83 plugin marketplace, or neither."""
import base64, json, os, tempfile, unittest
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli.skills import git_source


class Source(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(git_source("org/repo"), {"source": "github", "repo": "org/repo"})
        self.assertEqual(git_source("https://git.local/x.git"), {"source": "url", "url": "https://git.local/x.git"})
        self.assertEqual(git_source("org/repo", "/plugins/a/"), {"source": "git-subdir", "url": "https://github.com/org/repo.git", "path": "plugins/a"})


def make(mode):
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://litellm.test", "litellm_master_key": "k", "port": 8770}
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, cfg); s = Sync(e)
    calls = []

    def lite(req):
        p = req.url.path
        calls.append((req.method, p, req))
        hub, mkt = p.startswith("/skill-hub"), p.startswith("/claude-code/plugins")
        if (hub and mode != "hub") or (mkt and mode == "none"):
            return httpx.Response(404, json={"detail": "Not Found"})
        if req.method == "GET" and p == "/skill-hub/skills":
            if int(req.url.params.get("limit", 50)) > 100:
                return httpx.Response(422, json={"detail": "limit"})       # as in LiteLLM main
            return httpx.Response(200, json={"skills": [{"name": "haus-regeln", "description": "So arbeiten wir", "version": "1.0", "visibility": "public"}]})
        if req.method == "GET" and p == "/claude-code/plugins":
            return httpx.Response(200, json={"plugins": [{"id": "1", "name": "haus-regeln", "description": "x", "enabled": True, "source": {"source": "github", "repo": "org/r"}}], "count": 1})
        if p == "/skill-hub/skills/upload":
            return httpx.Response(200, json={"name": "neu"})
        if req.method == "POST" and mkt:
            return httpx.Response(200, json={"status": "success"})
        return httpx.Response(200, json={})
    s.http = httpx.AsyncClient(transport=httpx.MockTransport(lite))
    c = TestClient(create_app(e, s)); c.post("/api/login", json={"password": "pw-test"})
    return c, calls


ZIP = base64.b64encode(b"PK\x03\x04" + b"0" * 20).decode()


class Hub(unittest.TestCase):
    def test_list_upload_delete(self):
        c, calls = make("hub")
        r = c.get("/api/skills").json()
        self.assertEqual(r["mode"], "hub"); self.assertEqual(r["skills"][0]["name"], "haus-regeln"); self.assertTrue(r["marketplace"].endswith("/claude-code/marketplace.json"))
        r = c.post("/api/skills/upload", json={"filename": "neu.zip", "data": ZIP})
        self.assertEqual(r.status_code, 200, r.text); self.assertEqual(r.json()["name"], "neu")
        up = next(q for m, p, q in calls if p == "/skill-hub/skills/upload")
        self.assertIn(b'name="file"; filename="neu.zip"', up.content); self.assertTrue(up.headers["content-type"].startswith("multipart/form-data"))
        self.assertEqual(c.delete("/api/skills/haus-regeln").status_code, 200)
        self.assertTrue(any(m == "DELETE" and p == "/skill-hub/skills/haus-regeln" for m, p, q in calls))

    def test_upload_rejects_non_zip(self):
        c, _ = make("hub")
        r = c.post("/api/skills/upload", json={"filename": "a.txt", "data": base64.b64encode(b"hallo").decode()})
        self.assertEqual(r.status_code, 400)


class Marketplace(unittest.TestCase):
    def test_list_git_delete_and_no_upload(self):
        c, calls = make("marketplace")
        r = c.get("/api/skills").json()
        self.assertEqual(r["mode"], "marketplace"); self.assertEqual(r["skills"][0]["source"]["repo"], "org/r")
        r = c.post("/api/skills/git", json={"name": "haus-regeln", "repo": "org/r", "description": "So arbeiten wir"})
        self.assertEqual(r.status_code, 200, r.text)
        body = json.loads(next(q for m, p, q in calls if m == "POST" and p == "/claude-code/plugins").content)
        self.assertEqual(body, {"name": "haus-regeln", "source": {"source": "github", "repo": "org/r"}, "description": "So arbeiten wir"})
        self.assertEqual(c.post("/api/skills/upload", json={"filename": "a.zip", "data": ZIP}).status_code, 501)
        self.assertEqual(c.post("/api/skills/git", json={"name": "Haus Regeln", "repo": "org/r"}).status_code, 400)
        c.delete("/api/skills/haus-regeln")
        self.assertTrue(any(m == "DELETE" and p == "/claude-code/plugins/haus-regeln" for m, p, q in calls))


class Old(unittest.TestCase):
    def test_old_litellm(self):
        c, _ = make("none")
        self.assertEqual(c.get("/api/skills").json()["mode"], "")
        self.assertEqual(c.post("/api/skills/git", json={"name": "a", "repo": "org/r"}).status_code, 501)


if __name__ == "__main__":
    unittest.main()
