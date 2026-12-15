"""SQLite persistence (stdlib sqlite3). Everything survives restarts (N9)."""
import json, sqlite3, threading, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(
  id INTEGER PRIMARY KEY AUTOINCREMENT, mac TEXT, hostname TEXT DEFAULT '', display_name TEXT DEFAULT '',
  last_ip TEXT, priority INTEGER DEFAULT 5, state TEXT DEFAULT 'proposed', wol_enabled INTEGER DEFAULT 0,
  auto_wake INTEGER DEFAULT 0, ssh_user TEXT DEFAULT '', ssh_port INTEGER DEFAULT 22, last_seen REAL DEFAULT 0,
  device_class TEXT DEFAULT 'unbekannt', vendor TEXT DEFAULT '', scan_policy TEXT DEFAULT 'auto',
  next_probe_at REAL DEFAULT 0, probe_misses INTEGER DEFAULT 0, tailscale_name TEXT DEFAULT '', tailscale_ip TEXT DEFAULT '',
  sleep_after_min INTEGER, gpu_stats TEXT DEFAULT '', tokens_per_sec REAL, ha_power_entity TEXT DEFAULT '',
  usage_state TEXT DEFAULT 'frei', battery_percent REAL, on_ac_power INTEGER, usage_reason TEXT DEFAULT '',
  ignore_once INTEGER DEFAULT 0, has_server INTEGER DEFAULT 0, present INTEGER DEFAULT 0, ssh_host_key TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS endpoints(
  id INTEGER PRIMARY KEY AUTOINCREMENT, device_id INTEGER, server_type TEXT, port INTEGER, base_url TEXT,
  status TEXT DEFAULT 'offline', last_check REAL DEFAULT 0, error TEXT DEFAULT '', UNIQUE(device_id, port)
);
CREATE TABLE IF NOT EXISTS offers(
  endpoint_id INTEGER, model_id TEXT, loaded INTEGER DEFAULT 1, context_length INTEGER, litellm_deployment_id TEXT,
  loaded_context INTEGER, measured_load_seconds REAL, last_used REAL, PRIMARY KEY(endpoint_id, model_id)
);
CREATE TABLE IF NOT EXISTS aliases(name TEXT PRIMARY KEY, models TEXT, strategy TEXT DEFAULT 'schnell', external_rule TEXT DEFAULT 'lokal');
CREATE TABLE IF NOT EXISTS quick_actions(name TEXT PRIMARY KEY, command TEXT, device_ids TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, device_id INTEGER, kind TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS externals(name TEXT PRIMARY KEY, litellm_model TEXT, api_base TEXT DEFAULT '', rule TEXT DEFAULT 'lokal-sonst-extern', enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, model TEXT, status TEXT DEFAULT 'running', total INTEGER, done INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, created REAL, note TEXT DEFAULT '', max_tokens INTEGER DEFAULT 512);
CREATE TABLE IF NOT EXISTS job_items(job_id INTEGER, idx INTEGER, prompt TEXT, result TEXT, status TEXT DEFAULT 'pending', PRIMARY KEY(job_id, idx));
CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, ts REAL, end_ts REAL, client_ip TEXT, client_app TEXT, client_tag TEXT, ua TEXT, key_alias TEXT, model_req TEXT, model_served TEXT,
  device TEXT, hardware TEXT, loaded INTEGER, reason TEXT, stream INTEGER, tools INTEGER, max_tokens INTEGER, prompt_tokens INTEGER, completion_tokens INTEGER, ctx_loaded INTEGER,
  duration_ms INTEGER, ttft_ms INTEGER, tps REAL, ok INTEGER, external INTEGER, error TEXT, why TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS calls_ts ON calls(ts);
CREATE TABLE IF NOT EXISTS clients(ip TEXT PRIMARY KEY, name TEXT, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS power_samples(device_id INTEGER, ts REAL, watts REAL);
CREATE INDEX IF NOT EXISTS power_samples_dev_ts ON power_samples(device_id, ts);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, model TEXT, device TEXT, reason TEXT, external INTEGER DEFAULT 0);
"""


class DB:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        cols = {r[1] for r in self.c.execute("PRAGMA table_info(offers)")}
        if "size_bytes" not in cols:
            self.c.execute("ALTER TABLE offers ADD COLUMN size_bytes INTEGER")
        if "kind" not in cols:
            self.c.execute("ALTER TABLE offers ADD COLUMN kind TEXT DEFAULT ''")
        if "vision" not in cols:
            self.c.execute("ALTER TABLE offers ADD COLUMN vision INTEGER")              # NULL = unknown
        ccols = {r[1] for r in self.c.execute("PRAGMA table_info(calls)")}
        if ccols and "why" not in ccols:
            self.c.execute("ALTER TABLE calls ADD COLUMN why TEXT DEFAULT ''")
        acols = {r[1] for r in self.c.execute("PRAGMA table_info(aliases)")}
        if "always_local" not in acols:             # F22.2: requests to this alias never leave the own network
            self.c.execute("ALTER TABLE aliases ADD COLUMN always_local INTEGER DEFAULT 0")
        dcols = {r[1] for r in self.c.execute("PRAGMA table_info(devices)")}
        for col, typ in (("hardware", "TEXT DEFAULT ''"), ("watts_idle", "REAL"), ("watts_load", "REAL"), ("ha_switch_entity", "TEXT DEFAULT ''"), ("wake_via", "TEXT DEFAULT 'wol'"), ("mem_gb", "REAL")):
            if col not in dcols:
                self.c.execute(f"ALTER TABLE devices ADD COLUMN {col} {typ}")
        acols = {r[1] for r in self.c.execute("PRAGMA table_info(aliases)")}
        if "always_local" not in acols:
            self.c.execute("ALTER TABLE aliases ADD COLUMN always_local INTEGER DEFAULT 0")
        self.c.commit()

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.c.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        r = self.q(sql, args)
        return r[0] if r else None

    def x(self, sql, args=()):
        with self.lock:
            cur = self.c.execute(sql, args)
            self.c.commit()
            return cur.lastrowid

    def update(self, table, id_col, id_val, **kw):
        if not kw:
            return
        cols = ", ".join(f"{k}=?" for k in kw)
        self.x(f"UPDATE {table} SET {cols} WHERE {id_col}=?", (*kw.values(), id_val))

    # settings
    def get(self, key, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def put(self, key, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value)))

    def delete(self, key):
        self.x("DELETE FROM settings WHERE key=?", (key,))

    def log(self, device_id, kind, detail=""):
        self.x("INSERT INTO history(ts,device_id,kind,detail) VALUES(?,?,?,?)", (time.time(), device_id, kind, detail))
