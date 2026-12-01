"""Agent installer helpers: system detection, PowerShell encoding, probe results, matching reports by MAC."""
import base64, os, tempfile, unittest
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app
from melli import agentinstall as A, usage


def make():
    cfg = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k", "port": 8770}
    db = DB(os.path.join(cfg["data_dir"], "a.db")); e = Engine(db, cfg)
    c = TestClient(create_app(e, Sync(e))); c.post("/api/login", json={"password": "pw-test"})
    return c, e, db


class T(unittest.TestCase):
    def test_detects_system_and_rejects_git_bash_uname(self):
        self.assertEqual(A.parse_uname(0, "Linux x86_64\n"), ("linux", "amd64"))
        self.assertEqual(A.parse_uname(0, "Darwin arm64"), ("darwin", "arm64"))
        self.assertEqual(A.parse_uname(0, "Linux aarch64"), ("linux", "arm64"))
        self.assertEqual(A.parse_uname(0, "MINGW64_NT-10.0 x86_64"), (None, None))         # Git for Windows: still Windows
        self.assertEqual(A.parse_uname(1, ""), (None, None))

    def test_powershell_runs_encoded_so_no_quoting_breaks(self):
        cmd = A.ps("Write-Output 'a \"b\" c'")
        b64 = cmd.rsplit(" ", 1)[1]
        self.assertEqual(base64.b64decode(b64).decode("utf-16-le"), "Write-Output 'a \"b\" c'")
        self.assertNotIn('"', cmd)

    def test_probe_results_are_explained(self):
        self.assertEqual(A._report_ok(0, '200 {"usage_state":"frei"}'), (True, ""))
        self.assertEqual(A._report_ok(0, ""), (True, ""))                                          # Windows build: exit code only
        self.assertIn("findet den Rechner nicht", A._report_ok(3, '404 {"detail":"unknown device"}')[1])
        self.assertIn("Schlüssel", A._report_ok(3, "401 {}")[1])
        self.assertIn("erreicht Melli nicht", A._report_ok(1, "report failed: dial tcp")[1])

    def test_token_only_in_the_conf_file_and_url_setting(self):
        c, e, db = make()
        t = A.conf_text("http://x:8770", "geheim")
        self.assertIn("MELLI_AGENT_TOKEN=geheim", t)
        c.put("/api/settings", json={"agent_url": "http://melli.local:8770/"})
        self.assertEqual(A.melli_url(e), "http://melli.local:8770")

    def test_report_finds_the_machine_by_any_mac(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="Anders benannt")
        r = usage.apply_report(e, {"hostname": "DESKTOP-XYZ", "macs": ["02:00:00:00:00:01", "DC:A6:32:AA:BB:CC"]})
        self.assertEqual(r["device_id"], d["id"])
        self.assertIsNotNone(db.get(f"report_at:{d['id']}"))

    def test_install_needs_ssh_user_and_device_shows_agent_state(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="PC")
        self.assertEqual(c.post(f"/api/devices/{d['id']}/agent").status_code, 400)
        dv = next(x for x in c.get("/api/devices").json() if x["id"] == d["id"])
        self.assertFalse(dv["agent_fresh"]); self.assertIsNone(dv["agent_installed"])


if __name__ == "__main__":
    unittest.main()
