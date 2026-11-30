"""Why is the 30-day energy figure so high? Prints the per-device inputs of the estimate (run on the pool host)."""
import json, os, sqlite3, subprocess, sys, time
db = sqlite3.connect(os.path.join(os.path.dirname(__file__), "..", "data", "melli.db")); db.row_factory = sqlite3.Row
now = time.time()
first_hist = db.execute("select min(ts) t from history").fetchone()["t"]
first_call = db.execute("select min(ts) t from calls").fetchone()["t"]
print(f"first history event : {time.strftime('%Y-%m-%d %H:%M', time.localtime(first_hist)) if first_hist else None}  ({(now-first_hist)/3600:.1f} h ago)" if first_hist else "no history")
print(f"first call record   : {time.strftime('%Y-%m-%d %H:%M', time.localtime(first_call)) if first_call else None}")
print("password events     :", [dict(r) for r in db.execute("select ts, kind from history where kind like 'password%' order by ts")] or "none recorded")
out = subprocess.run(["python3", os.path.join(os.path.dirname(__file__), "api_get.py"), "/api/stats?range=30d"], capture_output=True, text=True).stdout
st = json.loads(out)
print(f"\n30-day energy: {st['kpi']['energy_kwh']} kWh, cost {st['kpi']['energy_cost']}")
for d in st["devices"]:
    print(f"  {d['device']:18} hw={d['hardware']!r:22} online={d['online_s']/3600:7.1f} h  active={d['active_s']/3600:6.2f} h  idle={d['idle_w']} W load={d['load_w']} W  -> {d['kwh']} kWh")
