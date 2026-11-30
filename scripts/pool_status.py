"""Prints the pool state from the control plane API (run on the pool host: python3 scripts/pool_status.py)."""
import json, os, sys, urllib.request, http.cookiejar

env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(__file__), "..", ".env")) if "=" in l and not l.startswith("#"))
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
op.open(urllib.request.Request("http://127.0.0.1:8770/api/login", json.dumps({"password": env["MELLI_ADMIN_PASSWORD"]}).encode(), {"content-type": "application/json"}))
get = lambda p: json.load(op.open("http://127.0.0.1:8770" + p))
for d in get("/api/devices"):
    if d["state"] not in ("active", "paused", "proposed"):
        continue
    print(f"[{d['id']}] {d['display_name']} {d['last_ip']} state={d['state']} status={d['status']} prio={d['priority']} usage={d['usage_state']} gpu={d.get('gpu_stats') or '-'}")
    for e in d["endpoints"]:
        loaded = [m for m in e["models"] if m["loaded"]]
        print(f"    {e['server_type']}:{e['port']} {e['status']} models={len(e['models'])} loaded={len(loaded)}")
        for m in loaded:
            print(f"      LOADED {m['model_id']} ctx={m.get('loaded_context')}/{m.get('context_length')}")
