"""Fill a local dev database with a few fake machines so the UI can be looked at without a real pool. NOT for production data."""
import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from melli.db import DB

db = DB(os.path.join(sys.argv[1], "melli.db"))
now = time.time()
rows = [("Gaming-PC", "192.168.178.42", "dc:a6:32:00:00:01", "rechner", 8, "online", {"mem_used": 17000, "mem_total": 24576, "util": 71, "temp": 64}, [("qwen3.8-27b-uncensored-mtp", 1), ("gemma-4-26b-a4b", 0), ("qwen3.8-flash", 0)]),
        ("MacBook", "192.168.178.60", "dc:a6:32:00:00:02", "rechner", 5, "online", None, [("gemma-4-e4b", 1), ("qwen3.8-flash", 0)]),
        ("Surface", "192.168.178.175", "dc:a6:32:00:00:03", "rechner", 3, "offline", None, [("qwen3.5-2b-decision", 0)])]
for i, (name, ip, mac, klass, prio, status, gpu, models) in enumerate(rows):
    did = db.x("INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,priority,last_seen,present,has_server,gpu_stats,ssh_user) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (mac, name, name, ip, "active", klass, prio, now, int(status == "online"), 1, json.dumps(gpu) if gpu else "", "severin"))
    eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status,last_check) VALUES(?,?,?,?,?,?)", (did, "lmstudio", 1234, f"http://{ip}:1234", status, now))
    for m, loaded in models:
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,?)", (eid, m, loaded))
did = db.x("INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,last_seen,present,has_server) VALUES(?,?,?,?,?,?,?,?,?)", ("dc:a6:32:00:00:09", "Mini-Mac", "Mini-Mac", "192.168.178.77", "proposed", "rechner", now, 1, 1))
eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status,last_check) VALUES(?,?,?,?,?,?)", (did, "ollama", 11434, "http://192.168.178.77:11434", "online", now))
for m in ("llama3.1:8b", "qwen2.5:7b"):
    db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,0)", (eid, m))
db.put("client_key", "sk-demo-local-0000000000")
print("seeded")

# --- fake request history (local dev only) so the statistics page has something to show
import random
random.seed(7)
db.x("INSERT OR REPLACE INTO clients(ip,name,note) VALUES('192.168.178.79','Mac Mini','')")
db.x("INSERT OR REPLACE INTO clients(ip,name,note) VALUES('192.168.178.108','Gaming-PC','')")
db.update("devices", "id", 1, hardware="RTX 3090"); db.update("devices", "id", 2, hardware="Apple M-Serie (Max/Ultra)"); db.update("devices", "id", 3, hardware="Notebook (iGPU)")
profiles = [("192.168.178.79", "OpenCode", "", "OpenCode/0.9", 6, 3000, 900, 1), ("192.168.178.108", "hermes", "hermes", "OpenAI/Python 2.24.0", 4, 9000, 700, 1), ("192.168.178.60", "Claude Code", "", "claude-cli/1.0", 2, 14000, 1400, 1), ("192.168.178.61", "curl", "", "curl/8.7", 1, 200, 80, 0)]
devs = [("Gaming-PC", "RTX 3090", 52, "qwen3.8-27b-uncensored-mtp", 82432), ("MacBook", "Apple M-Serie (Max/Ultra)", 31, "gemma-4-e4b", 32768), ("Surface", "Notebook (iGPU)", 9, "qwen3.5-2b-decision", 8192)]
n = 0
for day in range(7 * 24):
    for _ in range(random.choice([0, 0, 1, 2, 3, 5]) if 8 <= day % 24 <= 22 else random.choice([0, 0, 0, 1])):
        ip, app, tag, ua, w, pin, pout, stream = random.choices(profiles, weights=[p[4] for p in profiles])[0]
        dev, hw, tps, model, ctxl = random.choices(devs, weights=[5, 3, 1])[0]
        t0 = now - day * 3600 - random.random() * 3600
        pt, ct = int(random.gauss(pin, pin / 3)) + 20, int(random.gauss(pout, pout / 3)) + 10
        ttft = int(300 + pt / 18 + random.random() * 400) if stream else None
        dur = (ttft or 0) + int(ct / (tps * random.uniform(.8, 1.2)) * 1000)
        reason = random.choice(["Modell geladen", "Modell geladen", "Modell geladen", "Modell verfügbar", "Modell geladen · Klassifikator: gross", "Modell geladen · Klassifikator: klein"])
        ok = random.random() > .03
        db.x("INSERT OR REPLACE INTO calls(id,ts,end_ts,client_ip,client_app,client_tag,ua,key_alias,model_req,model_served,device,hardware,loaded,reason,stream,tools,max_tokens,prompt_tokens,completion_tokens,ctx_loaded,duration_ms,ttft_ms,tps,ok,external,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (f"seed{n}", t0, t0 + dur / 1000, ip, app, tag, ua, "melli-default-client", model, model, dev, hw, int("geladen" in reason), reason, stream, int(app in ("hermes", "Claude Code")), 4096,
              pt if ok else 0, ct if ok else 0, ctxl, dur, ttft, round(ct / max(.2, (dur - (ttft or 0)) / 1000), 1) if ok else None, int(ok), 0, "" if ok else "Error code: 500"))
        n += 1
db.put("health_s", 100000); db.put("scan_interval", 100000); db.put("arp_poke", False)
print("seeded", n, "fake calls")
