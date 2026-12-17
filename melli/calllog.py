"""Per-request records and the numbers built from them (stats page): who asked, what ran where, how fast, how much context,
why that machine, and what it cost to run vs. what a reference API would have cost.
Energy is an ESTIMATE from the hardware profile until a power meter (Home Assistant) is connected."""
import re, statistics, time

# ---------------------------------------------------------------- who is asking
DEFAULT_APP_PATTERNS = [
    ["opencode", "OpenCode"], ["claude-cli|claude-code|claude code|anthropic/", "Claude Code"], ["hermes", "Hermes"], ["cursor", "Cursor"],
    ["continue", "Continue"], ["open-webui|openwebui", "Open WebUI"], ["aider", "Aider"], ["cline|roo", "Cline"], ["zed", "Zed"],
    ["litellm", "LiteLLM"], ["openai/js|openai-node|node-fetch|axios", "OpenAI-SDK (JS)"], ["openai/python|x-stainless", "OpenAI-SDK (Python)"],
    ["^melli-", "Melli selbst"], ["python-requests|httpx|aiohttp|urllib", "Python-Skript"], ["curl", "curl"],
]


# keys Melli made for its own services: the key says who is asking, their User-Agent only says "OpenAI SDK"
KEY_APPS = {"hermes": "Hermes"}


def detect_app(ua: str, tag: str = "", patterns=None, key_alias: str = "") -> str:
    """The X-Melli-Client header wins (the user decides), then a key Melli made for one of its services, then the User-Agent patterns, otherwise unknown."""
    if tag:
        return tag.strip()[:40]
    if (key_alias or "") in KEY_APPS:
        return KEY_APPS[key_alias]
    u = (ua or "").lower()
    for pat, name in (patterns or DEFAULT_APP_PATTERNS):
        try:
            if re.search(pat, u):
                return name
        except re.error:
            continue
    return "Unbekannt"


def resolve_name(db, ip: str) -> str:
    """Who is this address? 1. a name the admin gave it, 2. the pool host itself, 3. a known device (its LAN or Tailscale address), else the address."""
    if not ip:
        return "unbekannt"
    r = db.one("SELECT name FROM clients WHERE ip=?", (ip,))
    if r and r["name"]:
        return r["name"]
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
        if a.is_loopback or (a in ipaddress.ip_network("172.16.0.0/12") and str(a).endswith(".1")):
            return "HOAS (dieser Rechner)"          # requests from the pool host itself reach LiteLLM through the Docker gateway
    except ValueError:
        pass
    d = db.one("SELECT display_name FROM devices WHERE (last_ip=? OR tailscale_ip=?) AND state IN ('active','paused','proposed')", (ip, ip))
    if d:
        return d["display_name"]
    try:
        if ipaddress.ip_address(ip) in ipaddress.ip_network("172.16.0.0/12"):
            return "HOAS (dieser Rechner)"          # a container on the pool host (Hermes, MCP servers): Docker hands out a new address on every restart
    except ValueError:
        pass
    return ip


def app_of(r: dict) -> str:
    """The app of a stored call; rows from before KEY_APPS was known are named by their key too."""
    if not r.get("client_tag") and (r.get("key_alias") or "") in KEY_APPS:
        return KEY_APPS[r["key_alias"]]
    return r["client_app"]


def client_label(db, ip: str, app: str) -> str:
    name = resolve_name(db, ip)
    return f"{app} · {name}" if app and app != "Unbekannt" else name


# ---------------------------------------------------------------- hardware -> power (rough estimates, editable per device)
PRESETS = {  # name: (idle W, load W): typical whole-GPU/board figures, NOT measurements of your machine
    "RTX 4090": (25, 380), "RTX 3090": (25, 330), "RTX 4080": (20, 250), "RTX 4070 Ti": (15, 200), "RTX 4070": (15, 180), "RTX 3080": (22, 290), "RTX 3070": (15, 200),
    "RTX 3060": (12, 150), "RTX 2080 Ti": (20, 240), "GTX 1080 Ti": (15, 230), "GTX 1060": (8, 100), "GTX 1060 Mobile": (7, 70), "RTX 4080 Laptop": (12, 130),
    "RTX 4060 Laptop": (8, 80), "AMD RX 7900 XTX": (20, 330), "DGX Spark": (35, 140), "Apple M-Serie (Max/Ultra)": (8, 60), "Apple M-Serie (Pro)": (6, 40),
    "Mac mini (M-Serie)": (5, 35), "Notebook (iGPU)": (8, 45), "Intel iGPU (UHD/Iris)": (4, 15), "Mini-PC (nur CPU)": (5, 20), "Raspberry Pi 5": (3, 8),
}


def watts_for(dev: dict):
    """(idle, load) from the device's own numbers, else its hardware preset, else (None, None)."""
    if dev.get("watts_idle") is not None and dev.get("watts_load") is not None:
        return float(dev["watts_idle"]), float(dev["watts_load"])
    hw = (dev.get("hardware") or "").lower().strip()
    if not hw:
        return None, None
    for name, w in PRESETS.items():                                            # 1. exact name
        if name.lower() == hw:
            return w
    inside = [(len(n), w) for n, w in PRESETS.items() if n.lower() in hw]       # 2. a preset name inside what the user typed: the longest wins ("GTX 1060 Mobile" over "GTX 1060")
    if inside:
        return max(inside)[1]
    for name, w in PRESETS.items():                                            # 3. what the user typed is a part of a preset name
        if hw in name.lower():
            return w
    return None, None


# ---------------------------------------------------------------- recording
def record(engine, req: dict, end: dict, now=None):
    """Called when a request ends. `req` is the in-flight entry (identity, device, reason), `end` the final event (usage, timings)."""
    db = engine.db
    now = now or time.time()
    dur = end.get("duration_ms")
    ttft = end.get("ttft_ms")
    ct = int(end.get("completion_tokens") or 0)
    gen_ms = (dur - ttft) if (dur and ttft and dur > ttft) else dur
    tps = round(ct / (gen_ms / 1000.0), 1) if (ct and gen_ms and gen_ms >= 150) else None
    dev = db.one("SELECT hardware FROM devices WHERE display_name=?", (req.get("device") or "",)) if req.get("device") else None
    loaded_ctx = None
    if req.get("device"):
        o = db.one("""SELECT o.loaded_context c FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                      WHERE d.display_name=? AND o.model_id=? ORDER BY o.loaded DESC LIMIT 1""", (req["device"], end.get("model") or req.get("served") or req.get("model", "")))
        loaded_ctx = o["c"] if o else None
    patterns = engine.s("app_patterns", None) or DEFAULT_APP_PATTERNS
    ip = req.get("ip") or end.get("ip") or ""                 # fall back to what the end event saw
    ua = req.get("ua") or end.get("ua") or ""
    app = detect_app(ua, req.get("tag", ""), patterns, req.get("key_alias", ""))
    if not req.get("stream"):
        ttft = None                                           # without streaming there is no first token: the answer arrives in one piece
    reason = req.get("reason") or ""
    if req.get("decision"):
        reason = (reason + " · " if reason else "") + req["decision"]
    t0 = req.get("t0") or now
    db.x("""INSERT OR REPLACE INTO calls(id,ts,end_ts,client_ip,client_app,client_tag,ua,key_alias,model_req,model_served,device,hardware,loaded,reason,stream,tools,
            max_tokens,prompt_tokens,completion_tokens,ctx_loaded,duration_ms,ttft_ms,tps,ok,external,error,why)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
         (req["id"], t0, now, ip, app, req.get("tag", ""), ua[:200], req.get("key_alias", ""), req.get("model", ""),
          end.get("model") or req.get("served") or req.get("model", ""), req.get("device") or "", (dev or {}).get("hardware", ""), int(bool(req.get("loaded"))),
          reason, int(bool(req.get("stream"))), int(bool(req.get("tools"))), int(req.get("max_tokens") or 0), int(end.get("prompt_tokens") or 0), ct,
          loaded_ctx, dur, ttft, tps, int(bool(end.get("ok"))), int(bool(req.get("external"))), (end.get("error") or "")[:300], (req.get("why") or "")[:1200]))


# ---------------------------------------------------------------- aggregation
RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
CTX_BUCKETS = [(0, 1024, "< 1k"), (1024, 4096, "1–4k"), (4096, 8192, "4–8k"), (8192, 16384, "8–16k"), (16384, 32768, "16–32k"), (32768, 65536, "32–64k"), (65536, 10 ** 9, "> 64k")]


def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


# Older hook/auto versions wrote German without umlauts ("verfuegbar"). Fixed at the source, and translated here for what is
# already stored or still comes from a LiteLLM that has not been restarted yet.
_UMLAUT = [("verfuegbar", "verfügbar"), ("Verfuegbar", "Verfügbar"), ("ueber ", "über "), ("groesster", "größter"), ("groesserem", "größerem"),
           (" -> ", " → "), ("„gross“", "„groß“"), ("Klassifikator: gross", "Klassifikator: groß"), ("Geraete", "Geräte"), ("Geraet", "Gerät"),
           ("Schluessel", "Schlüssel"), ("beschraenkt", "beschränkt"), ("koennte", "könnte")]


def umlaute(s):
    if not s or not isinstance(s, str):
        return s
    for a, b in _UMLAUT:
        s = s.replace(a, b)
    return s


def _clean_reason(r: str) -> str:
    return umlaute(re.sub(r"\s*\(\d+\.\d+\)", "", r or "")) or "ohne Angabe"


def merge_intervals(iv):
    out = []
    for a, b in sorted(iv):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def online_seconds(db, dev: dict, since: float, until: float) -> float:
    """From the online/offline history of the device; unknown start state = online if it has never gone offline in the window."""
    ev = db.q("SELECT ts, kind FROM history WHERE device_id=? AND kind IN ('online','offline') AND ts<=? ORDER BY ts", (dev["id"], until))
    before = [e for e in ev if e["ts"] < since]
    state = (before[-1]["kind"] == "online") if before else (dev.get("status") != "offline")
    cur, total = since, 0.0
    for e in [e for e in ev if e["ts"] >= since]:
        if state:
            total += e["ts"] - cur
        cur, state = e["ts"], e["kind"] == "online"
    if state:
        total += until - cur
    return max(0.0, total)


def stats(engine, range_key="24h", now=None, start=None) -> dict:
    """`start`: from this moment instead of a fixed range ("today" starts at midnight)."""
    db = engine.db
    now = now or time.time()
    span = RANGES.get(range_key, 86400) if start is None else max(60.0, now - start)
    asked_since = now - span
    obs = db.one("SELECT MIN(t) t FROM (SELECT MIN(ts) t FROM history UNION ALL SELECT MIN(ts) FROM calls)")
    observed_since = (obs or {}).get("t") or (now - 60)
    since = max(asked_since, observed_since)         # nothing was recorded before this: do not invent idle hours for it
    span = max(60.0, now - since)
    rows = db.q("SELECT * FROM calls WHERE ts>=? AND ts<=? ORDER BY ts", (since, now if start is not None else 1e12))     # with `start` the window may lie in the past
    s = lambda k, d=None: engine.s(k, d)
    ref = s("ref_price") or {"name": "Vergleichspreis (Beispielwert, bitte anpassen)", "in": 3.0, "out": 15.0}
    kwh_price = float(s("kwh_price", 0.35) or 0.35)
    ok_rows = [r for r in rows if r["ok"]]
    tin, tout = sum(r["prompt_tokens"] for r in ok_rows), sum(r["completion_tokens"] for r in ok_rows)
    local = [r for r in ok_rows if not r["external"]]
    saved_ref = (sum(r["prompt_tokens"] for r in local) * float(ref["in"]) + sum(r["completion_tokens"] for r in local) * float(ref["out"])) / 1e6

    # series (hourly for 1h/24h, daily otherwise)
    step = 300 if span <= 7200 else 3600 if span <= 2 * 86400 else 86400
    n = int(span // step)
    series = [{"t": since + i * step, "calls": 0, "tin": 0, "tout": 0} for i in range(n + 1)]
    for r in rows:
        i = min(n, int((r["ts"] - since) // step))
        series[i]["calls"] += 1; series[i]["tin"] += r["prompt_tokens"]; series[i]["tout"] += r["completion_tokens"]

    by_client, name_of = {}, {}
    for r in rows:
        nm = name_of.setdefault(r["client_ip"], resolve_name(db, r["client_ip"]))
        k = (nm, app_of(r))
        c = by_client.setdefault(k, {"ip": r["client_ip"], "ips": [], "app": k[1], "name": nm, "calls": 0, "ok": 0, "tin": 0, "tout": 0, "last": 0, "tps": []})
        if r["client_ip"] and r["client_ip"] not in c["ips"]:
            c["ips"].append(r["client_ip"])
        c["calls"] += 1; c["ok"] += r["ok"]; c["tin"] += r["prompt_tokens"]; c["tout"] += r["completion_tokens"]; c["last"] = max(c["last"], r["ts"]); c["tps"].append(r["tps"])
    tot_calls = sum(c["calls"] for c in by_client.values()) or 1
    tot_tok = sum(c["tin"] + c["tout"] for c in by_client.values()) or 1
    clients = sorted(({**c, "label": f"{c['app']} · {c['name']}" if c["app"] != "Unbekannt" else c["name"], "tps": _med(c["tps"]),
                       "pct_calls": round(100 * c["calls"] / tot_calls, 1), "pct_tokens": round(100 * (c["tin"] + c["tout"]) / tot_tok, 1)} for c in by_client.values()), key=lambda c: -(c["tin"] + c["tout"]))
    # who used how much over time: top 5 senders (by name, apps merged), the rest as "Andere"
    top = [n for n, _ in sorted(((nm, sum(c["tin"] + c["tout"] for (n2, _), c in by_client.items() if n2 == nm)) for nm in {k[0] for k in by_client}), key=lambda x: -x[1])[:5]]
    series_clients = {"names": top + (["Andere"] if len({k[0] for k in by_client}) > 5 else []), "buckets": [[0] * (len(top) + (1 if len({k[0] for k in by_client}) > 5 else 0)) for _ in series]}
    for r in rows:
        i = min(n, int((r["ts"] - since) // step)); nm = name_of.get(r["client_ip"], r["client_ip"])
        j = top.index(nm) if nm in top else len(top)
        if j < len(series_clients["buckets"][i]):
            series_clients["buckets"][i][j] += r["prompt_tokens"] + r["completion_tokens"]

    md = {}
    for r in rows:
        if not r["device"]:
            continue
        m = md.setdefault((r["model_served"], r["device"]), {"model": r["model_served"], "device": r["device"], "hardware": r["hardware"], "n": 0, "ok": 0, "tps": [], "dur": [], "ttft": [], "ctx": [], "loaded": 0})
        m["n"] += 1; m["ok"] += r["ok"]; m["tps"].append(r["tps"]); m["dur"].append(r["duration_ms"]); m["ttft"].append(r["ttft_ms"]); m["loaded"] += r["loaded"]
        m["ctx"].append(r["prompt_tokens"] + r["completion_tokens"])
    models = sorted(({"model": m["model"], "device": m["device"], "hardware": m["hardware"], "n": m["n"], "ok": m["ok"], "tps": _med(m["tps"]), "latency_ms": _med(m["dur"]),
                      "ttft_ms": _med(m["ttft"]), "ctx_avg": int(sum(m["ctx"]) / len(m["ctx"])) if m["ctx"] else 0, "ctx_max": max(m["ctx"]) if m["ctx"] else 0,
                      "loaded_pct": round(100 * m["loaded"] / m["n"])} for m in md.values()), key=lambda m: -m["n"])

    reasons = {}
    for r in rows:
        k = _clean_reason(r["reason"]); reasons[k] = reasons.get(k, 0) + 1
    ctx_hist = [{"label": lbl, "n": sum(1 for r in rows if lo <= r["prompt_tokens"] + r["completion_tokens"] < hi)} for lo, hi, lbl in CTX_BUCKETS]

    # energy per device: active time (merged overlaps) at load power + the rest of the online time at idle power
    devices = []
    for d in db.q("SELECT id, display_name, hardware, watts_idle, watts_load, state FROM devices WHERE state IN ('active','paused')"):
        has_ep = db.one("SELECT 1 x FROM endpoints WHERE device_id=?", (d["id"],))
        up = db.one("SELECT 1 x FROM endpoints WHERE device_id=? AND status='online'", (d["id"],))
        present = (db.one("SELECT present FROM devices WHERE id=?", (d["id"],)) or {}).get("present")
        d["status"] = "online" if (up or (not has_ep and present)) else "offline"
        iv = merge_intervals([(r["ts"], r["end_ts"] or r["ts"]) for r in rows if r["device"] == d["display_name"]])
        active = sum(b - a for a, b in iv)
        online = max(online_seconds(db, d, since, now), active)
        idle_w, load_w = watts_for(d)
        wh = None if idle_w is None else (active * load_w + (online - active) * idle_w) / 3600.0
        # a plug with a power meter (Home Assistant) beats the estimate wherever it has samples; the estimate only fills the rest
        from .hass import measured_wh
        smp = [(r["ts"], r["watts"]) for r in db.q("SELECT ts, watts FROM power_samples WHERE device_id=? AND ts>=? AND ts<=? ORDER BY ts",
                                                  (d["id"], since - 300, now))]
        m_wh, covered = measured_wh(smp, since, now) if smp else (0.0, 0.0)
        source = "geschätzt"
        if covered > 0:
            rest = max(0.0, 1.0 - covered / span)
            if rest < 0.05:
                wh, source = m_wh + (wh or 0.0) * rest, "gemessen"
            elif wh is not None:
                wh, source = m_wh + wh * rest, "teils gemessen"
            else:
                wh, source = None, "teils gemessen"      # no hardware to estimate the unmeasured part: honest unknown, not "the rest was 0 W"
        devices.append({"device": d["display_name"], "hardware": d["hardware"], "active_s": round(active), "idle_s": round(online - active), "online_s": round(online),
                        "idle_w": idle_w, "load_w": load_w, "kwh": None if wh is None else round(wh / 1000.0, 4),
                        "cost": None if wh is None else round(wh / 1000.0 * kwh_price, 4), "source": source,
                        "measured_pct": round(100 * covered / span) if covered else 0})
    known = [d for d in devices if d["kwh"] is not None]
    kwh = sum(d["kwh"] for d in known); ecost = sum(d["cost"] for d in known)
    return {"range": range_key, "since": since, "now": now, "asked_since": asked_since, "observed_since": observed_since, "clamped": asked_since < observed_since,
            "kpi": {"calls": len(rows), "ok": len(ok_rows), "tin": tin, "tout": tout, "tps": _med([r["tps"] for r in ok_rows]), "latency_ms": _med([r["duration_ms"] for r in ok_rows]),
                    "saved_ref": round(saved_ref, 2), "energy_kwh": round(kwh, 4), "energy_cost": round(ecost, 4), "net_saved": round(saved_ref - ecost, 2),
                    "energy_complete": len(known) == len(devices) and bool(devices)},
            "ref_price": ref, "kwh_price": kwh_price, "currency": s("currency", "€"),
            "series": series, "series_clients": series_clients, "clients": clients, "models": models, "reasons": sorted(({"reason": k, "n": v} for k, v in reasons.items()), key=lambda x: -x["n"]),
            "ctx": ctx_hist, "devices": devices}


def recent(engine, limit=100, client="", model="", device=""):
    db = engine.db
    q, a = "SELECT * FROM calls WHERE 1=1", []
    for col, v in (("client_ip", client), ("model_served", model), ("device", device)):
        if v:
            q += f" AND {col}=?"; a.append(v)
    out = []
    for r in db.q(q + " ORDER BY ts DESC LIMIT ?", (*a, int(limit))):
        r["client_app"] = app_of(r)
        r["client"] = client_label(db, r["client_ip"], r["client_app"])
        r["reason"], r["error"] = umlaute(r.get("reason")), umlaute(r.get("error"))
        out.append(r)
    return out


_PERF = {"t": 0.0, "v": {}}


def model_perf(engine, hours: float = 24, now=None, cache_s: float = 30):
    """How a model really behaves on a device, from the recorded requests: {(device, model): {n, fail_rate, p50_s, ttft_p50_s}}.
    Failed requests (timeouts included) count as failures; durations come from the successful ones."""
    now = now or time.time()
    if cache_s and now - _PERF["t"] < cache_s and _PERF["v"].get("_h") == hours:
        return _PERF["v"]["d"]
    rows = engine.db.q("SELECT device,model_served m,ok,duration_ms d,ttft_ms t FROM calls WHERE ts>? AND device!='' AND external=0", (now - hours * 3600,))
    acc: dict = {}
    for r in rows:
        a = acc.setdefault((r["device"], r["m"]), {"n": 0, "bad": 0, "d": [], "t": []})
        a["n"] += 1
        if not r["ok"]:
            a["bad"] += 1
        else:
            if r["d"]: a["d"].append(r["d"] / 1000.0)
            if r["t"]: a["t"].append(r["t"] / 1000.0)
    med = lambda v: sorted(v)[len(v) // 2] if v else None
    out = {k: {"n": a["n"], "fail_rate": a["bad"] / a["n"], "p50_s": med(a["d"]), "ttft_p50_s": med(a["t"])} for k, a in acc.items()}
    _PERF["t"] = now; _PERF["v"] = {"_h": hours, "d": out}
    return out
