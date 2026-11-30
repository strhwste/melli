"""Compare model lists of devices to spot duplicates (LAN vs Tailscale entry of the same machine)."""
import json, os, sys, urllib.request, http.cookiejar
env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(__file__), "..", ".env")) if "=" in l and not l.startswith("#"))
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
op.open(urllib.request.Request("http://127.0.0.1:8770/api/login", json.dumps({"password": env["MELLI_ADMIN_PASSWORD"]}).encode(), {"content-type": "application/json"}))
devs = json.load(op.open("http://127.0.0.1:8770/api/devices"))
sets = {}
for d in devs:
    ms = {m["model_id"] for e in d["endpoints"] if e["server_type"] == "lmstudio" for m in e["models"]}
    if ms:
        sets[f"{d['display_name']} ({d['last_ip']}, {d['state']})"] = ms
names = list(sets)
for i, a in enumerate(names):
    for b in names[i + 1:]:
        inter, union = sets[a] & sets[b], sets[a] | sets[b]
        print(f"{a}  vs  {b}: {len(inter)}/{len(union)} models identical ({100*len(inter)//max(1,len(union))}%)")
for d in devs:
    if d["state"] in ("proposed",) or "Mac" in d["display_name"]:
        print("info:", d["display_name"], d["last_ip"], d["mac"], d.get("tailscale_name"), d.get("tailscale_ip"), d["state"])
