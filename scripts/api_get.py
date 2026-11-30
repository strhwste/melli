"""GET an authenticated control-plane endpoint and print the JSON (run on the pool host): python3 scripts/api_get.py /api/network"""
import json, os, sys, urllib.request, http.cookiejar
env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(__file__), "..", ".env")) if "=" in l and not l.startswith("#"))
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
op.open(urllib.request.Request("http://127.0.0.1:8770/api/login", json.dumps({"password": env["MELLI_ADMIN_PASSWORD"]}).encode(), {"content-type": "application/json"}))
print(json.dumps(json.load(op.open("http://127.0.0.1:8770" + sys.argv[1])), indent=1, ensure_ascii=False))
