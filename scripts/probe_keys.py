"""Read-only: what does LiteLLM return for /key/list? Secrets are masked. Run on the pool host."""
import json, os, urllib.request
env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(__file__), "..", ".env")) if "=" in l and not l.startswith("#"))
req = urllib.request.Request("http://127.0.0.1:4000/key/list?return_full_object=true&size=50", headers={"Authorization": "Bearer " + env["LITELLM_MASTER_KEY"]})
d = json.load(urllib.request.urlopen(req, timeout=15))
print("top-level keys:", sorted(d))
ks = d.get("keys") or []
print("n =", len(ks), "| type of first:", type(ks[0]).__name__ if ks else None)
for k in ks[:6]:
    if isinstance(k, dict):
        print({a: (str(b)[:14] + "…" if a in ("token", "key_name", "api_key") else b) for a, b in k.items() if a in ("token", "key_name", "key_alias", "created_at", "metadata", "models", "rpm_limit", "spend", "user_id")})
    else:
        print(str(k)[:14] + "…")
