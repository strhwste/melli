"""Pool status for other programs (F22.8): GET /api/status.

Reachable with the admin session or with any valid LiteLLM API key (`Authorization: Bearer sk-...`). The key is checked by asking
LiteLLM's /key/info with the key itself (never in a URL, never logged); valid keys are remembered for a minute by their hash.
The answer holds only counts and names of aliases/models: no request contents, no addresses, no device names.
Issue #21: `pool` adds the pool numbers (machines online, tokens today, savings, energy cost, share local) for the admin session and for
keys with the right "Status lesen" (metadata melli_status). The same snapshot, with device names and the last requests, goes to
Home Assistant over MQTT (ha.py)."""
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


def _money(engine, now: float, day: float, models) -> dict:
    """Savings against the user's comparison models on OpenRouter, the same calculation as the statistics page (openrouter.savings).
    Without a price list the savings are unknown (None), never the made-up example price. The same when none of the used models has a price."""
    from . import calllog, openrouter
    rate, mapping = float(engine.s("usd_rate", 1.0) or 1.0), engine.s("openrouter_map") or {}
    out = {"currency": engine.s("currency", "€") or "€"}
    for key, st in (("today", calllog.stats(engine, now=now, start=day)), ("30d", calllog.stats(engine, "30d", now=now))):
        energy = st["kpi"]["energy_cost"]
        out[f"energy_cost_{key}"] = round(energy, 2)
        out["energy_complete"] = st["kpi"]["energy_complete"]
        r = openrouter.savings(engine.db, models, mapping, energy, rate, st["since"]) if models else None
        known = r is not None and r["priced_pct"] != 0.0          # None = no tokens at all: then the saving is simply minus the electricity
        out[f"api_cost_{key}"] = round(r["openrouter_cost"], 2) if known else None
        out[f"saved_{key}"] = round(r["openrouter_cost"] - energy, 2) if known else None
        out[f"priced_pct_{key}"] = r["priced_pct"] if r else None
    # yesterday up to the same time of day, for the trend arrow
    y0, y1 = _midnight(day - 3600, engine.s("timezone", "Europe/Berlin")), now - 86400
    out["saved_yesterday"] = None
    first = (engine.db.one("SELECT MIN(ts) t FROM calls") or {}).get("t")
    if models and first and first <= y0 + 3600 and y1 - y0 > 60:          # nothing recorded yesterday: no comparison
        e1 = calllog.stats(engine, now=y1, start=y0)["kpi"]["energy_cost"]
        r = openrouter.savings(engine.db, models, mapping, e1, rate, y0, y1)
        out["saved_yesterday"] = round(r["openrouter_cost"] - e1, 2) if r["priced_pct"] != 0.0 else None
    return out


DAYS = 14


def history(db, now: float, tz: str = "Europe/Berlin") -> dict:
    """Tokens per hour (today, yesterday), per day (the last 14, today last) and per app today, in the user's time zone; plus speed today.
    Successful calls only, like the figure "Tokens heute"."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from . import calllog
    try:
        z = ZoneInfo(tz or "Europe/Berlin")
    except Exception:
        z = ZoneInfo("Europe/Berlin")
    t0 = datetime.fromtimestamp(now, z)
    today = t0.date()
    idx = {today - timedelta(days=DAYS - 1 - i): i for i in range(DAYS)}
    hours, before, days, same, apps, tps, ttft, names = [0] * 24, [0] * 24, [0] * DAYS, 0, {}, [], [], {}
    now_s = t0.hour * 3600 + t0.minute * 60 + t0.second
    rows = db.q("""SELECT ts, prompt_tokens tin, completion_tokens tout, client_app, client_tag, key_alias, client_ip, tps, ttft_ms FROM calls
                   WHERE ts>? AND ts<=? AND ok=1""", (now - (DAYS + 1) * 86400, now))
    for r in rows:
        d = datetime.fromtimestamp(r["ts"], z)
        i, tok = idx.get(d.date()), (r["tin"] or 0) + (r["tout"] or 0)
        if i is None:
            continue
        days[i] += tok
        if i == DAYS - 1:
            hours[d.hour] += tok
            app = calllog.app_of(r) or ""
            if app in ("", "Unbekannt"):
                ip = r["client_ip"] or ""
                app = names.setdefault(ip, calllog.resolve_name(db, ip)) if ip not in names else names[ip]
            apps[app] = apps.get(app, 0) + tok
            if r["tps"]: tps.append(r["tps"])
            if r["ttft_ms"]: ttft.append(r["ttft_ms"])
        elif i == DAYS - 2:
            before[d.hour] += tok
            if d.hour * 3600 + d.minute * 60 + d.second <= now_s:
                same += tok
    top = sorted(((a, n) for a, n in apps.items() if n), key=lambda x: -x[1])
    out_apps = [{"name": a, "tokens": n} for a, n in top[:4]]
    if len(top) > 4:
        out_apps.append({"name": "", "tokens": sum(n for _, n in top[4:])})      # "" = all others
    return {"hour": t0.hour, "hours": hours, "hours_yesterday": before, "days": days, "yesterday_same_time": same, "apps": out_apps,
            "tps": calllog._med(tps), "ttft_ms": round(_p50(ttft)) if ttft else None}


SERVICES = {"whisper": "stt", "tts": "tts", "comfyui": "image"}        # every other server type answers with a language model


def services(engine, devices: list, ips: set) -> dict:
    """What the pool can do right now: llm / stt / tts / image -> "ready" | "on_demand" (the first request starts it) | "off". Missing = not set up."""
    from .power import can_wake, power_state
    rank, out, od = {"off": 0, "on_demand": 1, "ready": 2}, {}, engine.ondemand.ids()
    for d in devices:
        if d["state"] != "active":
            continue
        for e in d["endpoints"]:
            kind = SERVICES.get(e["server_type"], "llm")
            if e["status"] == "online":
                st = "ready"
            elif (e["id"] in od and power_state(d, ips=ips) != "off") or (d.get("auto_wake") and can_wake(d)):
                st = "on_demand"
            else:
                st = "off"
            if rank[st] >= rank.get(out.get(kind), -1):
                out[kind] = st
    return {k: out[k] for k in ("llm", "stt", "tts", "image") if k in out}


def live(engine, limit: int = 5) -> list[dict]:
    """The requests running right now: app, model, machine, start. No contents."""
    reqs = sorted((r for r in engine.flow.reqs.values() if r["state"] == "running"), key=lambda r: r["t0"])
    return [{"app": str(r.get("client") or "").split(" · ")[0], "model": r.get("served") or r.get("model") or "", "device": r.get("device") or "",
             "since": int(r["t0"]), "external": bool(r.get("external"))} for r in reqs[:limit]]


NO_MONEY = {k: None for k in ("saved_yesterday", "energy_cost_today", "api_cost_today", "saved_today", "priced_pct_today", "energy_cost_30d", "api_cost_30d", "saved_30d", "priced_pct_30d")}


def pool(engine, sync=None, now=None, cache_s: float = 300, models=None, hermes=None) -> dict:
    """Issue #21: the whole pool in numbers, for Home Assistant (MQTT) and GET /api/status. Use snapshot() from async code, it adds the prices.
    Device names and the last requests are in `devices` / `recent`; callers that must not show names drop them (see public_pool).
    Never request contents. The money figures come from calllog.stats (about 2 s on the live data) and are cached for `cache_s`;
    everything else is counted fresh on each call."""
    from . import calllog
    from .power import can_wake, own_ips, power_state
    from .version import info
    now = now or time.time()
    day = _midnight(now, engine.s("timezone", "Europe/Berlin"))
    c = _POOL_CACHE.setdefault(id(engine), {"t": 0.0, "v": None, "day": 0.0, "prices": False})
    if c["v"] is None or now - c["t"] >= cache_s or now < c["t"] or c["day"] != day or (models and not c["prices"]):
        try:
            v = _money(engine, now, day, models)
        except Exception:                      # the status must not fail because the statistics did: the money figures are then unknown
            log.exception("pool stats")
            v = {**NO_MONEY, "energy_complete": False, "currency": engine.s("currency", "€") or "€"}
        c.update(t=now, v=v, day=day, prices=bool(models))
    money = c["v"]
    db, ips, busy = engine.db, own_ips(), engine.flow.inflight()
    devs, view = [], engine.devices_view()
    hist = history(db, now, engine.s("timezone", "Europe/Berlin"))
    for d in view:
        if d["state"] not in ("active", "paused"):
            continue
        on = [e for e in d["endpoints"] if e["status"] == "online"]
        devs.append({"name": d["display_name"], "status": d["status"], "state": power_state(d, now, ips), "paused": d["state"] == "paused",
                     "running": busy.get(d["display_name"], 0), "loaded": sorted({m["model_id"] for e in on for m in e["models"] if m["loaded"]})[:5],
                     "wake": d["state"] == "active" and d["device_class"] != "mobil" and can_wake(d)})
    rows = db.q("SELECT ok, external, prompt_tokens tin, completion_tokens tout FROM calls WHERE ts>=?", (day,))
    ok = [r for r in rows if r["ok"]]
    tin, tout = sum(r["tin"] or 0 for r in ok), sum(r["tout"] or 0 for r in ok)
    recent = []
    for r in calllog.recent(engine, RECENT_N):
        recent.append({"ts": int(r["ts"]), "app": r.get("client") or r.get("client_app") or "", "model": r.get("model_served") or r.get("model_req") or "",
                       "device": r.get("device") or "", "tin": r.get("prompt_tokens") or 0, "tout": r.get("completion_tokens") or 0,
                       "tps": round(r["tps"], 1) if r.get("tps") else None, "ok": bool(r.get("ok")), "external": bool(r.get("external"))})
    v = info()
    return {"devices_online": sum(1 for d in devs if d["status"] == "online"), "devices_on": sum(1 for d in devs if d["state"] != "off"),
            "devices_total": len(devs), "devices": devs, "running": sum(busy.values()), "live": live(engine), "services": services(engine, view, ips), "history": hist, "tps": hist["tps"], "ttft_ms": hist["ttft_ms"],
            "req_per_min": db.one("SELECT COUNT(*) n FROM requests WHERE ts>?", (now - 60,))["n"],
            "tokens_today": tin + tout, "tokens_today_in": tin, "tokens_today_out": tout, "calls_today": len(rows),
            "local_pct": round(100 * sum(1 for r in rows if not r["external"]) / len(rows), 1) if rows else None,
            **money, "hermes": hermes,
            "litellm_ok": bool(sync and sync.last_ok and not sync.last_error) if sync else None,
            "litellm_error": (sync.last_error or "") if sync else "",
            "version": v["version"], "ahead": v["ahead"], "recent": recent}


async def hermes_running(engine, sync) -> bool | None:
    """Does the Hermes container Melli set up answer? Its /health needs no key and no SSH. None = Melli runs no Hermes."""
    from . import hermes as hm
    did = (engine.db.get("hermes", {}) or {}).get("device_id")
    d = engine.db.one("SELECT last_ip FROM devices WHERE id=?", (did,)) if did else None
    if not d or not sync:
        return None
    try:
        return (await sync.http.get(f"http://{d['last_ip']}:{hm.API_PORT}/health", timeout=3.0)).status_code == 200
    except Exception:
        return False


async def snapshot(engine, sync) -> dict:
    from . import openrouter
    models = await openrouter.catalog_or_stale(client=sync.http if sync else None)
    return await asyncio.to_thread(pool, engine, sync, models=models, hermes=await hermes_running(engine, sync))


def public_pool(p: dict) -> dict:
    """The pool block of GET /api/status: numbers only, no device names, no clients, no error texts (they can hold addresses)."""
    return {k: v for k, v in p.items() if k not in ("devices", "recent", "live", "history", "litellm_error", "version", "ahead")}


def mount(app, engine, sync, cfg, authed):
    valid: dict[str, tuple[float, bool]] = {}  # sha256(key) -> (valid until, may read the pool numbers)

    async def key_ok(key: str) -> bool | None:
        """None = not a valid key, else: does it have the right "Status lesen" (pool numbers, costs)?"""
        h = hashlib.sha256(key.encode()).hexdigest()
        now = time.time()
        if valid.get(h, (0, False))[0] > now:
            return valid[h][1]
        try:
            r = await sync.http.get(f"{cfg['litellm_url']}/key/info", headers={"Authorization": f"Bearer {key}"}, timeout=5.0)
        except Exception:
            raise HTTPException(503, "LiteLLM is not reachable, the key cannot be checked right now.")
        if r.status_code >= 300:
            return None
        try:
            body = r.json()
        except ValueError:
            return None
        info = body.get("info") if isinstance(body, dict) else None
        if not isinstance(info, dict) or info.get("blocked") or _expired(info):
            return None
        for k in [k for k, (t, _) in valid.items() if t <= now]:
            valid.pop(k, None)
        valid[h] = (now + KEY_CACHE_S, bool((info.get("metadata") or {}).get("melli_status")))
        return valid[h][1]

    @app.get("/api/status")
    async def status(request: Request):
        numbers = True
        try:
            authed(request)
        except HTTPException:
            auth = request.headers.get("authorization") or ""
            key = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
            numbers = await key_ok(key) if key else None
            if numbers is None:
                raise HTTPException(401, "valid API key or login required")
        return {**build(engine), **({"pool": public_pool(await snapshot(engine, sync))} if numbers else {})}
