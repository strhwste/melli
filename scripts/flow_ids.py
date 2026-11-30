"""Print the in-flight requests with ids twice, 25 s apart, to see which ones are really still running (run on the pool host)."""
import json, os, subprocess, sys, time
root = os.path.dirname(__file__)
def snap():
    f = json.loads(subprocess.run(["python3", os.path.join(root, "api_get.py"), "/api/flow"], capture_output=True, text=True).stdout)
    return {r["id"]: r for r in f["requests"] if r["state"] in ("running", "waiting", "routing")}, f["inflight"]
a, ia = snap(); print("t=0  inflight", ia, "ids", {k[:6]: (v["state"], round(v["age"])) for k, v in a.items()})
time.sleep(25)
b, ib = snap(); print("t=25 inflight", ib, "ids", {k[:6]: (v["state"], round(v["age"])) for k, v in b.items()})
print("still the same requests:", sorted(k[:6] for k in a if k in b), "| finished meanwhile:", sorted(k[:6] for k in a if k not in b), "| new:", sorted(k[:6] for k in b if k not in a))
