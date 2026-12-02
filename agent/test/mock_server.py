"""Tiny stand-in for the Melli control plane: accepts ONE agent report, validates it, exits 0 (valid) or 1 (invalid)/timeout.
Used by CI to prove that the macOS and Windows builds actually run and send a sane report."""
import json, socketserver, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

TOKEN, PORT = sys.argv[1], int(sys.argv[2])
result = {"ok": False, "why": "no request"}


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        try:
            if self.path != "/api/agent/report":
                raise ValueError("wrong path " + self.path)
            if self.headers.get("x-melli-agent") != TOKEN:
                raise ValueError("bad token")
            r = json.loads(body)
            if not r.get("hostname"):
                raise ValueError("no hostname")
            for banned in ("window", "process", "title"):          # F15.6: never leak window titles or process lists
                if any(banned in k for k in r):
                    raise ValueError("privacy: unexpected field " + banned)
            result.update(ok=True, why="", report=r)
            code, out = 200, {"device_id": 1, "usage_state": "frei"}
        except Exception as ex:
            result.update(ok=False, why=str(ex)); code, out = 400, {"detail": str(ex)}
        self.send_response(code); self.send_header("content-type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps(out).encode())
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def log_message(self, *a):
        pass


class Server(HTTPServer):
    def server_bind(self):
        # HTTPServer.server_bind looks up the host name of 127.0.0.1 in DNS; on the macOS CI runners that takes
        # longer than the agent waits, and the port is not listening yet, so the agent timed out. We need no name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]


srv = Server(("127.0.0.1", PORT), H)
open(sys.argv[3], "w").close() if len(sys.argv) > 3 else None   # tells CI that the port is listening
t = threading.Timer(25, srv.shutdown); t.start()
srv.serve_forever(); t.cancel()
print(json.dumps({k: v for k, v in result.items() if k != "report"} | {"fields": sorted(result.get("report", {}))}))
sys.exit(0 if result["ok"] else 1)
