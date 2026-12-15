"""Pool status for other programs (F22.8): GET /api/status.

Reachable with the admin session or with any valid LiteLLM API key (`Authorization: Bearer sk-...`). The key is checked by asking
LiteLLM's /key/info with the key itself (never in a URL, never logged); valid keys are remembered for a minute by their hash.
The answer holds only counts and names of aliases/models: no request contents, no addresses, no device names."""
import hashlib, json, time
from fastapi import HTTPException, Request

KEY_CACHE_S = 60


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
        return build(engine)
