import asyncio, json, os, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from melli.db import DB
from melli.engine import Engine
from melli import oui, plugins


def fake_server(handler_map, port=0):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            r = handler_map.get(self.path)
            if r is None:
                self.send_response(404); self.end_headers(); return
            self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps(r).encode())
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


OLLAMA = {"/api/version": {"version": "0.6"}, "/api/tags": {"models": [{"name": "llama3:8b"}, {"name": "qwen:7b"}]},
          "/api/ps": {"models": [{"name": "llama3:8b"}]}}
LMS = {"/api/v0/models": {"data": [{"id": "qwen/qwen3", "state": "loaded", "max_context_length": 32768, "loaded_context_length": 8192},
                                   {"id": "gemma", "state": "not-loaded"}]}, "/v1/models": {"data": [{"id": "qwen/qwen3"}]}}


class T(unittest.TestCase):
    def setUp(self):
        self.db = DB(os.path.join(tempfile.mkdtemp(), "t.db"))
        self.e = Engine(self.db, {})

    def test_fingerprint_ollama_loaded_vs_available(self):
        srv = fake_server(OLLAMA)
        fp = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", srv.server_address[1]))
        srv.shutdown()
        self.assertEqual(fp.server_type, "ollama")
        self.assertEqual({m.id: m.loaded for m in fp.models}, {"llama3:8b": True, "qwen:7b": False})

    def test_fingerprint_xyntetik_vs_llamacpp(self):
        models = {"/v1/models": {"data": [{"id": "qwen4-35b-a3b"}]}}
        xy = fake_server({**models, "/health": {"status": "ok", "active_requests": 0, "requests": [], "rss_bytes": 123}, "/props": {}})
        lc = fake_server({**models, "/health": {"status": "ok"}, "/props": {"x": 1}})
        a = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", xy.server_address[1]))
        b = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", lc.server_address[1]))
        xy.shutdown(); lc.shutdown()
        self.assertEqual(a.server_type, "xyntetik")
        self.assertEqual(b.server_type, "llamacpp")

    def test_fingerprint_strata(self):
        def mk(state):   # recorded from a live Strata (shortened): /v1/models only, everything else 404
            return fake_server({"/v1/models": {"object": "list", "data": [{"id": "qwen4-35b-a3b-gsq-rco-iq3_xxs", "owned_by": "strata", "status": {"value": state},
                                "architecture": {"input_modalities": ["text", "image"]},
                                "context_length": 131072, "meta": {"n_ctx": 131072}}]}})
        up, sleeping = mk("loaded"), mk("unloaded")
        a = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", up.server_address[1]))
        b = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", sleeping.server_address[1]))
        docs = fake_server({"/v1/models": {"data": [{"id": "x"}]}, "/health": {"status": "ok", "loaded": True}, "/props": {"x": 1}})
        c = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", docs.server_address[1]))
        up.shutdown(); sleeping.shutdown(); docs.shutdown()
        self.assertEqual((a.server_type, a.models[0].loaded, a.models[0].context_length), ("strata", True, 131072))
        self.assertEqual((b.server_type, b.models[0].loaded), ("strata", False))
        self.assertIs(a.models[0].vision, True)                     # live: Strata reports input_modalities
        self.assertIsNone(plugins.Model("x").vision)
        self.assertEqual(c.server_type, "strata")

    def test_vision_rows(self):
        from melli import auto
        rows = [{"m": "text", "vision": 0}, {"m": "unk", "vision": None}, {"m": "vlm", "vision": 1}]
        self.assertEqual([r["m"] for r in auto.vision_rows(rows)[0]], ["vlm"])
        self.assertEqual([r["m"] for r in auto.vision_rows(rows[:2])[0]], ["unk"])
        out, note = auto.vision_rows(rows[:1])
        self.assertEqual([r["m"] for r in out], ["text"]); self.assertIn("Achtung", note)

    def test_fingerprint_lmstudio(self):
        srv = fake_server(LMS)
        fp = asyncio.run(plugins.fingerprint(self.e.http, "127.0.0.1", srv.server_address[1]))
        srv.shutdown()
        self.assertEqual(fp.server_type, "lmstudio")
        self.assertTrue(fp.models[0].loaded); self.assertFalse(fp.models[1].loaded)
        self.assertEqual(fp.models[0].loaded_context, 8192)

    def test_oui_classes(self):
        self.assertEqual(oui.classify("dc:a6:32:11:22:33")[1], "rechner")
        self.assertEqual(oui.classify("24:a1:60:11:22:33")[1], "iot")
        self.assertEqual(oui.classify("da:a1:19:11:22:33")[1], "mobil")  # locally administered
        self.assertEqual(oui.classify("00:11:22:33:44:55")[1], "unbekannt")

    def test_t7_device_recognized_by_mac_after_ip_change(self):
        d1, c1 = self.e.device_for("192.168.1.10", "dc:a6:32:11:22:33")
        d2, c2 = self.e.device_for("192.168.1.99", "dc:a6:32:11:22:33")
        self.assertTrue(c1); self.assertFalse(c2); self.assertEqual(d1["id"], d2["id"])

    def test_probe_creates_proposal_not_pool_member_n4(self):
        srv = fake_server(OLLAMA)
        port = srv.server_address[1]
        self.e.ports = lambda mobile=False: {port: "ollama"}
        d, _ = self.e.device_for("127.0.0.1", "dc:a6:32:11:22:33")
        found = asyncio.run(self.e.probe_device(d, "127.0.0.1"))
        srv.shutdown()
        self.assertEqual(len(found), 1)
        d = self.db.one("SELECT * FROM devices WHERE id=?", (d["id"],))
        self.assertEqual(d["state"], "proposed")
        self.assertEqual(self.e.route_check("llama3:8b")["online"], [])  # proposed is never routed

    def test_t8_ignore_forever_persists_across_restart(self):
        d, _ = self.e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        self.e.ignore(d["id"], forever=True)
        e2 = Engine(DB(self.db.path), {})
        d2 = e2.db.one("SELECT * FROM devices WHERE id=?", (d["id"],))
        self.assertEqual(d2["state"], "ignored")
        self.assertFalse(e2.should_probe(d2, True, time.time()))

    def test_smart_scan_backoff_and_iot_once(self):
        now = time.time()
        d, _ = self.e.device_for("10.0.0.7", "24:a1:60:00:00:01")  # IoT
        self.assertTrue(self.e.should_probe(d, True, now))        # first appearance
        self.e.schedule_next(d, False)
        d = self.db.one("SELECT * FROM devices WHERE id=?", (d["id"],))
        self.assertFalse(self.e.should_probe(d, False, now + 3600))  # IoT: not again within an hour
        self.assertTrue(self.e.should_probe(d, True, now + 3600))    # but on reappearance
        r, _ = self.e.device_for("10.0.0.8", "dc:a6:32:00:00:09")  # Rechner
        self.e.schedule_next(r, False)
        r = self.db.one("SELECT * FROM devices WHERE id=?", (r["id"],))
        self.assertTrue(self.e.should_probe(r, False, now + 61))

    def test_route_check_offline_names_device_f44(self):
        d, _ = self.e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        self.db.update("devices", "id", d["id"], state="active", display_name="pc-3090")
        eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "offline"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id) VALUES(?,?)", (eid, "qwen"))
        r = self.e.route_check("qwen")
        self.assertEqual(r["online"], []); self.assertEqual(r["offline"], ["pc-3090"])

    def test_arp_parse(self):
        from melli import net
        p = os.path.join(tempfile.mkdtemp(), "arp")
        open(p, "w").write("IP address HW type Flags HW address Mask Device\n192.168.1.5 0x1 0x2 aa:bb:cc:dd:ee:01 * eth0\n192.168.1.6 0x1 0x0 00:00:00:00:00:00 * eth0\n")
        self.assertEqual(net.arp_table(p), {"192.168.1.5": "aa:bb:cc:dd:ee:01"})

    def test_wol_packet(self):
        import socket
        from melli import net
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); s.settimeout(2)
        port = s.getsockname()[1]
        n = net.wake_on_lan("aa:bb:cc:dd:ee:ff", "127.0.0.1", port)
        data = s.recv(200)
        self.assertEqual(n, 102); self.assertEqual(data[:6], b"\xff" * 6); self.assertEqual(data[6:12], bytes.fromhex("aabbccddeeff"))


if __name__ == "__main__":
    unittest.main()
