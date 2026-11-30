"""Which machine served what, and why? Breaks the stored call records down by device and decision (run on the pool host)."""
import os, sqlite3
db = sqlite3.connect(os.path.join(os.path.dirname(__file__), "..", "data", "melli.db")); db.row_factory = sqlite3.Row
print("== requests per device (all time)")
for r in db.execute("select device, count(*) n, sum(ok) ok, round(avg(tps),1) tps from calls group by device order by n desc"):
    print(f"  {r['device'] or '(none)':18} {r['n']:3} calls, {r['ok'] or 0:3} ok, median-ish tok/s {r['tps']}")
print("== Surface requests in detail")
for r in db.execute("select ts, client_ip, model_req, model_served, loaded, ok, substr(error,1,70) e, reason from calls where device like 'Surface%' order by ts"):
    print(f"  req={r['model_req']:6} served={r['model_served']:28} loaded={r['loaded']} ok={r['ok']} reason={r['reason']!r} err={r['e']!r}")
print("== requested model vs served model")
for r in db.execute("select model_req, model_served, count(*) n from calls group by model_req, model_served order by n desc"):
    print(f"  {r['model_req'][:34]:34} -> {r['model_served'][:36]:36} x{r['n']}")
