"""Ask the control plane what `auto` WOULD pick for the repo's test prompts. Sends nothing to any model (run on the pool host)."""
import json, os, urllib.request
root = os.path.join(os.path.dirname(__file__), "..")
env = dict(l.strip().split("=", 1) for l in open(os.path.join(root, ".env")) if "=" in l and not l.startswith("#"))
data = json.load(open(os.path.join(root, "melli", "auto_data.json"), encoding="utf8"))
print(f"{'expected':8} {'ms':>5}  {'chosen model':52} reason")
for text, truth in data["test"]:
    req = urllib.request.Request("http://127.0.0.1:8770/internal/decide", json.dumps({"dry": True, "messages": [{"role": "user", "content": text}]}).encode(), {"content-type": "application/json", "x-melli-internal": env["MELLI_INTERNAL_TOKEN"]})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    print(f"{truth:8} {d['ms']:>5}  {str(d['model']):52} {d['reason']}  | {text[:38]!r}")
