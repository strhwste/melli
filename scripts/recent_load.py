"""Who is loading the pool right now and how big are the requests? (run on the pool host)"""
import json, os, sqlite3, subprocess, time
root = os.path.dirname(__file__)
db = sqlite3.connect(os.path.join(root, "..", "data", "melli.db")); db.row_factory = sqlite3.Row
now = time.time()
print("== in flight right now (flow tracker)")
flow = json.loads(subprocess.run(["python3", os.path.join(root, "api_get.py"), "/api/flow"], capture_output=True, text=True).stdout)
print("   inflight per device:", flow["inflight"])
for r in flow["requests"]:
    if r["state"] in ("running", "waiting", "routing"):
        print(f"   {r['state']:8} {r['client'][:36]:36} -> {r['device']}  model={str(r['model'])[:30]} age={r['age']}s")
print("\n== last 60 minutes by sender (client ip / app)")
for r in db.execute("select client_ip, client_app, count(*) n, sum(ok) ok, round(avg(prompt_tokens)) avg_in, max(prompt_tokens) max_in, round(avg(duration_ms)/1000.0,1) avg_s, round(max(duration_ms)/1000.0,1) max_s from calls where ts>? group by client_ip, client_app order by n desc", (now - 3600,)):
    print(f"   {r['client_ip'] or '(none)':16} {r['client_app'][:22]:22} n={r['n']:3} ok={r['ok']:3} prompt avg={r['avg_in']:>7} max={r['max_in']:>7}  duration avg={r['avg_s']}s max={r['max_s']}s")
print("\n== device share in the last 60 minutes")
for r in db.execute("select device, count(*) n, round(avg(duration_ms)/1000.0,1) avg_s from calls where ts>? group by device order by n desc", (now - 3600,)):
    print(f"   {r['device'] or '(none)':18} n={r['n']:3} avg duration {r['avg_s']}s")
print("\n== slowest 6 requests of the last hour")
for r in db.execute("select ts, client_ip, client_app, model_served, device, prompt_tokens, completion_tokens, duration_ms, ttft_ms, tps, stream from calls where ts>? order by duration_ms desc limit 6", (now - 3600,)):
    print(f"   {time.strftime('%H:%M:%S', time.localtime(r['ts']))} {r['client_ip']:15} {r['client_app'][:14]:14} {r['model_served'][:22]:22} {r['device'][:10]:10} in={r['prompt_tokens']:6} out={r['completion_tokens']:5} dur={r['duration_ms']/1000:.1f}s ttft={r['ttft_ms']} tps={r['tps']}")
