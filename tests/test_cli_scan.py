import asyncio, json, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from melli.__main__ import scan, subnet_hosts, main


class FakeOllama(BaseHTTPRequestHandler):
    def do_GET(self):
        body = {"/api/version": {"version": "0.5.0"}, "/api/tags": {"models": [{"name": "llama3:8b"}]}, "/api/ps": {"models": []}}.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(data)

    def log_message(self, *a):
        pass


class T(unittest.TestCase):
    def test_scan_uses_the_app_recognition(self):
        srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            res = asyncio.run(scan(["127.0.0.1"], ports={port: "x"}))
        finally:
            srv.shutdown()
        self.assertEqual(res, [{"host": "127.0.0.1", "port": port, "type": "ollama", "models": ["llama3:8b"]}])

    def test_nothing_found_and_usage(self):
        self.assertEqual(asyncio.run(scan(["127.0.0.1"], ports={1: "x"})), [])
        self.assertEqual(subnet_hosts("10.0.0.0/30"), ["10.0.0.1", "10.0.0.2"])
        self.assertEqual(main([]), 2)
