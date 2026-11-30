"""Real-request routing test (run on the pool host). Attribution comes from LiteLLM response headers, not from Melli's own log.
Sends tiny requests (max_tokens 2) to a model that is ALREADY loaded on the devices under test."""
import concurrent.futures as cf, json, os, sys, time, urllib.request, http.cookiejar, collections

MODEL = sys.argv[1]
DEVS = {int(x.split(":")[0]): x.split(":")[1] for x in sys.argv[2:]}   # id:label
root = os.path.join(os.path.dirname(__file__), "..")
env = dict(l.strip().split("=", 1) for l in open(os.path.join(root, ".env")) if "=" in l and not l.startswith("#"))
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def cp(path, method="GET", body=None):
    req = urllib.request.Request("http://127.0.0.1:8770" + path, json.dumps(body).encode() if body is not None else None, {"content-type": "application/json"}, method=method)
    return json.load(op.open(req))
cp("/api/login", "POST", {"password": env["MELLI_ADMIN_PASSWORD"]})
KEY = cp("/api/client-info")["api_key"]
IPS = {d["id"]: d["last_ip"] for d in cp("/api/devices")}

def ask(i):
    req = urllib.request.Request("http://127.0.0.1:4000/v1/chat/completions", json.dumps({"model": MODEL, "max_tokens": 2, "messages": [{"role": "user", "content": f"ping {i}"}]}).encode(),
                                 {"content-type": "application/json", "Authorization": "Bearer " + KEY})
    t = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=170)
        h = {k.lower(): v for k, v in r.headers.items()}; r.read()
        base = h.get("x-litellm-model-api-base", "?")
        return base.split("//")[-1].split(":")[0], round(time.time() - t, 1), h
    except Exception as ex:
        return f"ERR {type(ex).__name__}", round(time.time() - t, 1), {}

def run(label, n, parallel):
    t0 = time.time()
    with cf.ThreadPoolExecutor(parallel) as ex:
        res = list(ex.map(ask, range(n)))
    c = collections.Counter(r[0] for r in res)
    name = lambda ip: next((DEVS[i] for i, a in IPS.items() if a == ip and i in DEVS), ip)
    print(f"{label}: {dict((name(k), v) for k, v in c.items())}  per-request seconds={[r[1] for r in res]}  wall={round(time.time()-t0,1)}s", flush=True)
    return res

def prio(a, b):
    ids = list(DEVS)
    cp(f"/api/devices/{ids[0]}", "PATCH", {"priority": a}); cp(f"/api/devices/{ids[1]}", "PATCH", {"priority": b}); time.sleep(8)

first = ask(0)
print("response headers that mention routing:", {k: v for k, v in first[2].items() if "litellm" in k or "melli" in k}, flush=True)
ids = list(DEVS)
try:
    prio(5, 5);  run(f"1) equal prio 5/5, 6 sequential", 6, 1)
    prio(9, 3);  run(f"2a) {DEVS[ids[0]]}=9 {DEVS[ids[1]]}=3, 6 sequential", 6, 1)
    prio(3, 9);  run(f"2b) {DEVS[ids[0]]}=3 {DEVS[ids[1]]}=9, 6 sequential", 6, 1)
    prio(5, 5);  run("3) equal prio, 4 PARALLEL", 4, 4)
finally:
    prio(5, 5); print("priorities restored to 5/5")
