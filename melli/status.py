"""Pool status for other programs (F22.8): GET /api/status.

Reachable with the admin session or with any valid LiteLLM API key (`Authorization: Bearer sk-...`). The key is checked by asking
LiteLLM's /key/info with the key itself (never in a URL, never logged); valid keys are remembered for a minute by their hash.
The answer holds only counts and names of aliases/models: no request contents, no addresses, no device names.
Issue #21: `pool` adds the pool numbers (machines online, tokens today, savings, energy cost, share local); the same snapshot,
with device names and the last requests, goes to Home Assistant over MQTT (ha.py)."""
import asyncio, hashlib, json, logging, time
from fastapi import HTTPException, Request

KEY_CACHE_S = 60
log = logging.getLogger("melli")


def _p50(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


def _expired(info: dict) -> bool:
    exp = info.get("expires")
    if not exp:
        return False
    try:
        from datetime import datetime, timezone
        t = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.timestamp() < time.time()
    except ValueError:
        return False


def devices_online(db) -> int:
    """Machines that currently offer at least one model on an online server (counted by device row, not by MAC: #16)."""
    r = db.one("""SELECT COUNT(DISTINCT d.id) n FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                  WHERE d.state='active' AND e.status='online'""")
    return int(r["n"]) if r else 0


def call_stats(db, since: float) -> dict:
    """model_req -> {n, error_rate, p50_ms} over the calls since `since`. Durations from successful calls only."""
    acc: dict = {}
    for r in db.q("SELECT model_req m, ok, duration_ms d FROM calls WHERE ts>?", (since,)):
        a = acc.setdefault(r["m"] or "", {"n": 0, "bad": 0, "d": []})
        a["n"] += 1
        if not r["ok"]:
            a["bad"] += 1
        elif r["d"]:
            a["d"].append(int(r["d"]))
    return {k: {"n": a["n"], "error_rate": round(a["bad"] / a["n"], 3), "p50_ms": _p50(a["d"])} for k, a in acc.items()}


def build(engine, now=None) -> dict:
    from .version import info
    db = engine.db
    now = now or time.time()
    stats = call_stats(db, now - 3600)
    aliases = []
    for row in db.q("SELECT * FROM aliases ORDER BY name"):   # SELECT *: always_local may not exist in older databases
        try:
            members = [m for m in json.loads(row.get("models") or "[]") if isinstance(m, str)]
        except ValueError:
            members = []
        machines = len(set(engine.route_check(row["name"])["online"]))
        served = [m for m in members if engine.route_check(m)["online"]]
        st = stats.get(row["name"]) or {}
        aliases.append({"name": row["name"], "available": machines > 0, "models": served, "machines": machines,
                        "p50_ms": st.get("p50_ms"), "error_rate": st.get("error_rate"), "requests_1h": st.get("n", 0),
                        "always_local": bool(row.get("always_local"))})
    return {"version": info()["version"], "devices_online": devices_online(db), "aliases": aliases}


RECENT_N = 15
_POOL_CACHE: dict = {}      # id(engine) -> {"t", "v"}


def _midnight(now: float, tz: str = "Europe/Berlin") -> float:
    """Start of today in the user's time zone (the container runs in UTC, so time.localtime would be wrong)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        z = ZoneInfo(tz or "Europe/Berlin")
    except Exception:
        z = ZoneInfo("Europe/Berlin")
    return datetime.fromtimestamp(now, z).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def pool(engine, sync=None, now=None, cache_s: float = 300) -> dict:
    """Issue #21: the whole pool in numbers, for Home Assistant (MQTT) and GET /api/status.
    Device names and the last requests are in `devices` / `recent`; callers that must not show names drop them (see public_pool).
    Never request contents. The 24 h / 30 day money figures come from calllog.stats (about 2 s on the live data) and are cached for `cache_s`;
    everything else is counted fresh on each call."""
    from . import calllog
    from .version import info
    now = now or time.time()
    c = _POOL_CACHE.setdefault(id(engine), {"t": 0.0, "v": None})
    if c["v"] is None or now - c["t"] > cache_s or now < c["t"]:
        try:
            s24, s30 = calllog.stats(engine, "24h", now=now), calllog.stats(engine, "30d", now=now)
            v = {"saved_24h": s24["kpi"]["net_saved"], "saved_30d": s30["kpi"]["net_saved"],
                 "energy_cost_24h": round(s24["kpi"]["energy_cost"], 2), "energy_complete": s24["kpi"]["energy_complete"], "currency": s24["currency"]}
        except Exception:                      # the status must not fail because the statistics did: the money figures are then unknown
            log.exception("pool stats")
            v = {"saved_24h": None, "saved_30d": None, "energy_cost_24h": None, "energy_complete": False, "currency": engine.s("currency", "€")}
        c.update(t=now, v=v)
    money = c["v"]
    db = engine.db
    devs = [{"name": d["display_name"], "status": d["status"]} for d in engine.devices_view() if d["state"] in ("active", "paused")]
    day = _midnight(now, engine.s("timezone", "Europe/Berlin"))
    rows = db.q("SELECT ok, external, prompt_tokens tin, completion_tokens tout FROM calls WHERE ts>=?", (day,))
    ok = [r for r in rows if r["ok"]]
    tin, tout = sum(r["tin"] or 0 for r in ok), sum(r["tout"] or 0 for r in ok)
    recent = []
    for r in calllog.recent(engine, RECENT_N):
        recent.append({"ts": int(r["ts"]), "app": r.get("client") or r.get("client_app") or "", "model": r.get("model_served") or r.get("model_req") or "",
                       "device": r.get("device") or "", "tin": r.get("prompt_tokens") or 0, "tout": r.get("completion_tokens") or 0,
                       "tps": round(r["tps"], 1) if r.get("tps") else None, "ok": bool(r.get("ok")), "external": bool(r.get("external"))})
    v = info()
    return {"devices_online": sum(1 for d in devs if d["status"] == "online"), "devices_total": len(devs), "devices": devs,
            "req_per_min": db.one("SELECT COUNT(*) n FROM requests WHERE ts>?", (now - 60,))["n"],
            "tokens_today": tin + tout, "tokens_today_in": tin, "tokens_today_out": tout, "calls_today": len(rows),
            "local_pct": round(100 * sum(1 for r in rows if not r["external"]) / len(rows), 1) if rows else None,
            **money,
            "litellm_ok": bool(sync and sync.last_ok and not sync.last_error) if sync else None,
            "litellm_error": (sync.last_error or "") if sync else "",
            "version": v["version"], "ahead": v["ahead"], "recent": recent}


def public_pool(p: dict) -> dict:
    """The pool block of GET /api/status: numbers only, no device names, no clients, no error texts (they can hold addresses)."""
    return {k: v for k, v in p.items() if k not in ("devices", "recent", "litellm_error", "version", "ahead")}


def mount(app, engine, sync, cfg, authed):
    valid: dict[str, float] = {}               # sha256(key) -> valid until

    async def key_ok(key: str) -> bool:
        h = hashlib.sha256(key.encode()).hexdigest()
        now = time.time()
        if valid.get(h, 0) > now:
            return True
        try:
            r = await sync.http.get(f"{cfg['litellm_url']}/key/info", headers={"Authorization": f"Bearer {key}"}, timeout=5.0)
        except Exception:
            raise HTTPException(503, "LiteLLM is not reachable, the key cannot be checked right now.")
        if r.status_code >= 300:
            return False
        try:
            body = r.json()
        except ValueError:
            return False
        info = body.get("info") if isinstance(body, dict) else None
        if not isinstance(info, dict) or info.get("blocked") or _expired(info):
            return False
        for k in [k for k, t in valid.items() if t <= now]:
            valid.pop(k, None)
        valid[h] = now + KEY_CACHE_S
        return True

    @app.get("/api/status")
    async def status(request: Request):
        try:
            authed(request)
        except HTTPException:
            auth = request.headers.get("authorization") or ""
            key = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
            if not key or not await key_ok(key):
                raise HTTPException(401, "valid API key or login required")
        p = await asyncio.to_thread(pool, engine, sync)
        return {**build(engine), "pool": public_pool(p)}
