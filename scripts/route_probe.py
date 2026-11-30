"""Does a priority change reach request-time routing, and how long does it take? (run on the pool host)"""
import collections, json, os, sys, time, urllib.request, http.cookiejar
MODEL, WAIT = sys.argv[1], int(sys.argv[2])
A, B = int(sys.argv[3]), int(sys.argv[4])          # device ids; A gets prio 3, B gets prio 9
root = os.path.join(os.path.dirname(__file__), "..")
env = dict(l.strip().split("=", 1) for l in open(os.path.join(root, ".env")) if "=" in l and not l.startswith("#"))
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def cp(path, method="GET", body=None):
    return json.load(op.open(urllib.request.Request("http://127.0.0.1:8770" + path, json.dumps(body).encode() if body is not None else None, {"content-type": "application/json"}, method=method)))
cp("/api/login", "POST", {"password": env["MELLI_ADMIN_PASSWORD"]}); KEY = cp("/api/client-info")["api_key"]
def stored():
    r = urllib.request.Request("http://127.0.0.1:4000/model/info", headers={"Authorization": "Bearer " + env["LITELLM_MASTER_KEY"]})
    return {m["model_info"].get("device"): m["litellm_params"].get("order") for m in json.load(urllib.request.urlopen(r))["data"] if m["model_name"] == MODEL}
def ask():
    r = urllib.request.Request("http://127.0.0.1:4000/v1/chat/completions", json.dumps({"model": MODEL, "max_tokens": 2, "messages": [{"role": "user", "content": "ping"}]}).encode(), {"content-type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        resp = urllib.request.urlopen(r, timeout=120); h = dict(resp.headers); resp.read()
        return h.get("x-litellm-model-api-base", "?").split("//")[-1].split(":")[0]
    except urllib.error.HTTPError as ex:
        return f"HTTP{ex.code}"
try:
    cp(f"/api/devices/{A}", "PATCH", {"priority": 3}); cp(f"/api/devices/{B}", "PATCH", {"priority": 9})
    for t in range(0, WAIT + 1, 10):
        c = collections.Counter(ask() for _ in range(3))
        print(f"t+{t:>3}s stored orders={stored()}  3 requests -> {dict(c)}", flush=True)
        if t < WAIT: time.sleep(10)
finally:
    cp(f"/api/devices/{A}", "PATCH", {"priority": 5}); cp(f"/api/devices/{B}", "PATCH", {"priority": 5}); print("restored 5/5")
