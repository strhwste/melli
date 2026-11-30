"""Read-only: which loaded context does LiteLLM know for each deployment? (run on the pool host)"""
import json, os, urllib.request
env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(__file__), "..", ".env")) if "=" in l and not l.startswith("#"))
r = urllib.request.Request("http://127.0.0.1:4000/model/info", headers={"Authorization": "Bearer " + env["LITELLM_MASTER_KEY"]})
for m in sorted(json.load(urllib.request.urlopen(r, timeout=15))["data"], key=lambda m: (m["model_name"], m["model_info"].get("device") or "")):
    i = m["model_info"]
    if i.get("melli") and not i.get("placeholder") and not m["model_name"].startswith("local/"):
        print(f"  {m['model_name'][:46]:46} on {str(i.get('device')):18} loaded={i.get('loaded')!s:5} ctx={i.get('ctx')}")
