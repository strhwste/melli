"""F22.1, F22.2, F22.4: organisation preset (aliases, locked settings, keys from environment variables)."""
import asyncio, json, logging, os, tempfile, unittest
import httpx
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import preset
from tests.test_profiles import FakeLiteLLM

YAML = """
settings:
  strategy_default: sparsam
  kwh_price: 0.4
  ssh: false
locked_settings: [ssh, kwh_price]
aliases:
  - name: org-guard
    models: [qwen3-4b]
    strategy: fest
    always_local: true
  - name: org-chat
    models: []
    strategy: qualitaet
keys:
  - alias: lokal
    env: MELLI_KEY_LOKAL
    local_only: true
  - alias: standard
    env: MELLI_KEY_STANDARD
"""


def setup(text=YAML, before=None):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "preset.yaml"), "w") as f:
        f.write(text)
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": d, "litellm_url": "http://litellm.test", "litellm_master_key": "k", "port": 8770}
    db = DB(os.path.join(d, "melli.db"))
    if before:
        before(db)
    pre = preset.load(cfg, env={})
    preset.apply_static(db, pre)
    e = Engine(db, cfg); s = Sync(e)
    fake = FakeLiteLLM()
    s.http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    c = TestClient(create_app(e, s)); c.post("/api/login", json={"password": "pw-test"})
    return c, db, cfg, s, fake, pre


class Load(unittest.TestCase):
    def test_no_file_and_broken_file_give_none(self):
        d = tempfile.mkdtemp()
        self.assertIsNone(preset.load({"data_dir": d}, env={}))
        p = os.path.join(d, "x.yaml")
        with open(p, "w") as f:
            f.write("aliases: [ {name: a, strategy: bogus} ]")
        with self.assertLogs("melli", "ERROR"):
            self.assertIsNone(preset.load({"data_dir": d}, env={"MELLI_PRESET": p}))
        with open(p, "w") as f:
            f.write("keys: [{alias: a, env: X, key: sk-in-file}]")          # values never in the file
        with self.assertLogs("melli", "ERROR"):
            self.assertIsNone(preset.load({"data_dir": d}, env={"MELLI_PRESET": p}))
        with open(p, "w") as f:
            f.write(": : :\n  - [")
        with self.assertLogs("melli", "ERROR"):
            self.assertIsNone(preset.load({"data_dir": d}, env={"MELLI_PRESET": p}))
        preset.apply_static(DB(os.path.join(d, "a.db")), None)                # no preset: harmless

    def test_settings_only_when_missing_locked_always(self):
        c, db, cfg, *_ = setup(before=lambda db: (db.put("strategy_default", "schnell"), db.put("kwh_price", 0.3)))
        self.assertEqual(db.get("strategy_default"), "schnell")              # admin's value stays
        self.assertEqual(db.get("kwh_price"), 0.4)                           # locked: preset wins
        self.assertIs(db.get("ssh"), False)
        db.put("app_patterns", None)                                         # an explicit null counts as set
        preset.apply_static(db, preset.check({"settings": {"app_patterns": [["a", "b"]]}}))
        self.assertIsNone(db.get("app_patterns"))
        self.assertEqual(db.get(preset.LOCKED), [])                          # lock list follows the file on every start


class Aliases(unittest.TestCase):
    def test_created_and_existing_keep_models_but_get_the_lock(self):
        c, db, *_ = setup(before=lambda db: db.x("INSERT INTO aliases(name,models,strategy) VALUES('org-guard','[\"mine\"]','schnell')"))
        got = {a["name"]: a for a in c.get("/api/aliases").json()}
        self.assertEqual(got["org-guard"]["models"], ["mine"]); self.assertEqual(got["org-guard"]["strategy"], "schnell")
        self.assertIs(got["org-guard"]["always_local"], True)
        self.assertIs(got["org-chat"]["always_local"], False); self.assertEqual(got["org-chat"]["strategy"], "qualitaet")

    def test_put_keeps_lock_refuses_delete_and_change(self):
        c, db, *_ = setup()
        ui = [{"name": "org-guard", "models": ["a"], "strategy": "fest"}, {"name": "org-chat", "models": ["b"], "strategy": "schnell"}]
        self.assertEqual(c.put("/api/aliases", json=ui).status_code, 200)
        g = db.one("SELECT * FROM aliases WHERE name='org-guard'")
        self.assertEqual(g["always_local"], 1); self.assertEqual(json.loads(g["models"]), ["a"])
        r = c.put("/api/aliases", json=[{"name": "org-chat", "models": ["changed"]}])                    # delete the locked one
        self.assertEqual(r.status_code, 403); self.assertIn("org-guard", r.json()["detail"])
        self.assertEqual(json.loads(db.one("SELECT models FROM aliases WHERE name='org-chat'")["models"]), ["b"])   # nothing written
        self.assertEqual(c.put("/api/aliases", json=[{**ui[0], "always_local": False}, ui[1]]).status_code, 403)
        self.assertEqual(c.put("/api/aliases", json=[*ui, {"name": "neu", "models": [], "always_local": True}]).status_code, 403)
        self.assertEqual(c.put("/api/aliases", json=[{**ui[0], "always_local": True}, ui[1]]).status_code, 200)   # same value is fine
        self.assertIsNone(db.one("SELECT * FROM aliases WHERE name='neu'"))


class Settings(unittest.TestCase):
    def test_locked_setting_refused_unchanged_passes(self):
        c, db, *_ = setup()
        s = c.get("/api/settings").json()
        self.assertEqual(s["locked_settings"], ["kwh_price", "ssh"])
        r = c.put("/api/settings", json={"kwh_price": 0.5})
        self.assertEqual(r.status_code, 403); self.assertIn("Vorlage", r.json()["detail"])
        self.assertEqual(db.get("kwh_price"), 0.4)
        r = c.put("/api/settings", json={"kwh_price": 0.4, "currency": "CHF"})                          # bundle with the same value
        self.assertEqual(r.status_code, 200); self.assertEqual(db.get("currency"), "CHF")
        self.assertEqual(c.put("/api/settings", json={"ssh": True}).status_code, 403)
        self.assertEqual(c.put("/api/settings", json={"strategy_default": "fest"}).status_code, 200)


class Keys(unittest.TestCase):
    def test_created_from_env_and_missing_env_is_a_hint(self):
        c, db, cfg, s, fake, pre = setup()
        env = {"MELLI_KEY_LOKAL": "sk-lokal-secret-123"}
        with self.assertLogs("melli", "INFO") as logs:
            asyncio.run(preset.ensure_keys(db, cfg, s, pre, env=env, tries=1, wait_s=0))
        self.assertNotIn("sk-lokal-secret-123", "\n".join(logs.output))
        gen = [b for m, p, b in fake.calls if p == "/key/generate"]
        self.assertEqual(len(gen), 1)
        self.assertEqual(gen[0]["key"], "sk-lokal-secret-123"); self.assertEqual(gen[0]["key_alias"], "lokal")
        self.assertEqual(gen[0]["metadata"]["local_only"], True); self.assertEqual(gen[0]["metadata"]["created_by"], "melli-preset")
        self.assertEqual(gen[0]["object_permission"], {"mcp_access_groups": ["melli-alle"]})          # like every normal key (F18.1)
        w = c.get("/api/settings").json()["preset_warnings"]
        self.assertEqual(len(w), 1); self.assertIn("MELLI_KEY_STANDARD", w[0])
        fake.calls.clear()                                                                              # second start: nothing new
        asyncio.run(preset.ensure_keys(db, cfg, s, pre, env={**env, "MELLI_KEY_STANDARD": "not-a-key"}, tries=1, wait_s=0))
        self.assertEqual([p for m, p, b in fake.calls if p == "/key/generate"], [])
        self.assertIn("sk-", db.get(preset.WARNINGS)[0])

    def test_existing_key_is_kept_but_made_local(self):
        c, db, cfg, s, fake, pre = setup()
        fake.keys.append({"token": "h-lokal", "key_alias": "lokal", "metadata": {"created_by": "admin"}})
        asyncio.run(preset.ensure_keys(db, cfg, s, pre, env={"MELLI_KEY_LOKAL": "sk-x", "MELLI_KEY_STANDARD": "sk-y"}, tries=1, wait_s=0))
        k = next(k for k in fake.keys if k["key_alias"] == "lokal")
        self.assertEqual(k["metadata"], {"created_by": "admin", "local_only": True})
        self.assertEqual([b["key_alias"] for m, p, b in fake.calls if p == "/key/generate"], ["standard"])
        self.assertEqual(db.get(preset.WARNINGS), [])

    def test_litellm_down_leaves_a_hint(self):
        c, db, cfg, s, fake, pre = setup()
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))))
        asyncio.run(preset.ensure_keys(db, cfg, s, pre, env={"MELLI_KEY_LOKAL": "sk-x", "MELLI_KEY_STANDARD": "sk-y"}, tries=2, wait_s=0))
        self.assertIn("LiteLLM", db.get(preset.WARNINGS)[-1])


if __name__ == "__main__":
    unittest.main()
