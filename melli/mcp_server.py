"""Melli as an MCP server: the AI can ask Melli about the pool (Stufe 1, read only) and, if allowed, act on it (Stufe 2).

The protocol endpoint is POST /mcp (MCP "Streamable HTTP", stateless, plain JSON answers, no SSE stream).
It is not meant to be used directly: switching it on in the settings registers it as server "melli" in LiteLLM's
MCP gateway (:4000/mcp), so every client of the pool sees the tools under the one address it already knows.

Every tool runs the same route the web UI uses (an in-process call with a short-lived session), so all checks
stay in one place: phones are never woken, a busy machine is not loaded/unloaded without force, and so on.
Answers carry only chosen fields: small local models get lost in raw rows."""
import json, secrets, time
from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from .profiles import SERVER_OPEN
from . import __version__

NAME = "melli"                       # server alias in LiteLLM: tools show up as melli-<tool>
TOKEN_SECRET = "melli_mcp_token"     # bearer token LiteLLM sends to /mcp (own token, never the internal one)
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 8000

INSTRUCTIONS = ("Melli verwaltet einen Pool aus Rechnern im Heimnetz, auf denen KI-Modelle laufen (LM Studio, Ollama, Whisper …). "
                "Mit diesen Werkzeugen siehst du, welche Rechner an sind, welche Modelle geladen sind, wie viel gerade los ist und was es gekostet hat. "
                "Rechner und Modelle nennst du einfach beim Namen.")


def _obj(props: dict | None = None, required: list | None = None) -> dict:
    return {"type": "object", "properties": props or {}, **({"required": required} if required else {})}


MACHINE = {"type": "string", "description": "Name des Rechners, wie in Melli angezeigt (z. B. „Gaming-PC“)"}
FORCE = {"type": "boolean", "description": "Nur auf ausdrücklichen Wunsch: auch ausführen, wenn auf dem Rechner gerade Anfragen laufen"}

# name -> (level, description, input schema). level "lesen" = Stufe 1, "handeln" = Stufe 2
TOOLS = {
    "pool_status": ("lesen", "Alle Rechner im Pool: an oder aus, pausiert, geladene Modelle, laufende Anfragen, Stromverbrauch jetzt, ob er sich aufwecken lässt.", _obj()),
    "models": ("lesen", "Alle Modelle im Pool: auf welchem Rechner sie geladen oder nur installiert sind, dazu die Sammelnamen (Aliase).", _obj()),
    "machine_models": ("lesen", "Was auf einem Rechner installiert und geladen ist, mit Größe in GB. Der Rechner muss an sein.", _obj({"machine": MACHINE}, ["machine"])),
    "current_load": ("lesen", "Was gerade los ist: laufende und wartende Anfragen, je Rechner, und wie viele Plätze es gibt.", _obj()),
    "statistics": ("lesen", "Statistik für einen Zeitraum: Anfragen, Tokens, Tempo, häufigste Modelle und Absender, Strom und Kosten, Ersparnis gegenüber einem Online-Anbieter.",
                   _obj({"range": {"type": "string", "enum": ["1h", "24h", "7d", "30d"], "description": "Zeitraum, Standard 24h"}})),
    "recent_events": ("lesen", "Letzte Ereignisse im Pool (Rechner an/aus, aufgeweckt, Modell geladen, Fehler …), neueste zuerst. Gut für „warum war X weg?“.",
                      _obj({"limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Anzahl, Standard 30"},
                            "machine": {"type": "string", "description": "Optional: nur dieser Rechner"}})),
    "recent_requests": ("lesen", "Die letzten Anfragen an den Pool: Modell, Rechner, Absender, Tokens, Tempo, ob es geklappt hat.",
                        _obj({"limit": {"type": "integer", "minimum": 1, "maximum": 40, "description": "Anzahl, Standard 15"}})),
    "recommend_model": ("lesen", "Welches Modell Melli für einen Text oder eine Aufgabe wählen würde, mit Begründung. Schickt nichts an das Modell.",
                        _obj({"text": {"type": "string", "description": "Die Aufgabe oder Frage"}}, ["text"])),
    "jobs": ("lesen", "Die letzten Stapel-Aufträge und ihr Stand.", _obj()),
    "wake_machine": ("handeln", "Weckt einen schlafenden Rechner per Wake-on-LAN. Handys werden nie geweckt. Er braucht danach oft ein bis zwei Minuten.",
                     _obj({"machine": MACHINE}, ["machine"])),
    "load_model": ("handeln", "Lädt ein Modell auf einem Rechner vor. Laufen dort gerade Anfragen, kommt eine Warnung zurück; dann nur mit force=true, wenn der Nutzer es so will.",
                   _obj({"machine": MACHINE, "model": {"type": "string", "description": "Modell-ID, wie machine_models sie zeigt"},
                         "context_length": {"type": "integer", "description": "Optional: Kontextlänge in Tokens"}, "force": FORCE}, ["machine", "model"])),
    "unload_model": ("handeln", "Entlädt ein Modell von einem Rechner und macht Speicher frei. Laufende Anfragen brechen ab; deshalb bei Warnung nur mit force=true, wenn der Nutzer es so will.",
                     _obj({"machine": MACHINE, "model": {"type": "string"}, "force": FORCE}, ["machine", "model"])),
    "rescan_pool": ("handeln", "Sucht alle Rechner sofort neu ab (sonst passiert das regelmäßig von selbst).", _obj()),
    "start_job": ("handeln", "Startet einen Stapel-Auftrag: viele Eingaben nacheinander an ein Modell, im Hintergrund. Stand mit „jobs“ ansehen.",
                  _obj({"model": {"type": "string"}, "prompts": {"type": "array", "items": {"type": "string"}, "maxItems": 1000},
                        "name": {"type": "string"}, "max_tokens": {"type": "integer"}}, ["model", "prompts"])),
    "cancel_job": ("handeln", "Bricht einen Stapel-Auftrag ab.", _obj({"job_id": {"type": "integer"}}, ["job_id"])),
}


class ToolError(Exception):
    pass


def settings(db) -> dict:
    return {"actions": bool((db.get("self_mcp", {}) or {}).get("actions"))}


def tool_list(actions: bool) -> list[dict]:
    return [{"name": n, "description": d, "inputSchema": s} for n, (lvl, d, s) in TOOLS.items() if lvl == "lesen" or actions]


def _ago(ts, now=None) -> str:
    s = int((now or time.time()) - (ts or 0))
    return f"vor {s} s" if s < 120 else f"vor {s // 60} min" if s < 7200 else f"vor {s // 3600} h" if s < 172800 else f"vor {s // 86400} Tagen"


class Tools:
    """Runs one tool by calling the web UI's routes in-process. `call(method, path, body)` -> httpx.Response."""

    def __init__(self, call):
        self.call = call

    async def _get(self, path, body=None, method="GET"):
        r = await self.call(method, path, body)
        if r.status_code == 409:
            raise ToolError(_detail(r) + " (Mit force=true trotzdem ausführen, aber nur wenn der Nutzer das ausdrücklich will.)")
        if r.status_code >= 300:
            raise ToolError(_detail(r))
        return r.json() if r.content else {}

    async def _machine(self, name: str) -> dict:
        devs = [d for d in await self._get("/api/devices") if d.get("state") in ("active", "paused")]
        n = str(name or "").strip().lower()
        hit = [d for d in devs if d["display_name"].lower() == n or str(d["id"]) == n]
        if not hit:
            hit = [d for d in devs if n and n in d["display_name"].lower()]
        if len(hit) != 1:
            names = ", ".join(d["display_name"] for d in devs) or "keine"
            raise ToolError(f"Rechner „{name}“ {'ist nicht eindeutig' if hit else 'gibt es nicht'}. Rechner im Pool: {names}")
        return hit[0]

    async def run(self, name: str, a: dict):
        return await getattr(self, "t_" + name)(a or {})

    # ---- Stufe 1: lesen ----
    async def t_pool_status(self, a):
        out = []
        running = (await self._get("/api/flow")).get("inflight", {})
        for d in await self._get("/api/devices"):
            if d.get("state") not in ("active", "paused"):
                continue
            loaded = sorted({m["model_id"] for e in d.get("endpoints", []) for m in e.get("models", []) if m.get("loaded")})
            out.append({"name": d["display_name"], "status": {"online": "an", "degraded": "eingeschränkt"}.get(d.get("status"), "aus"),
                        "paused": d["state"] == "paused", "usage": d.get("usage_state"), "loaded_models": loaded,
                        "running_requests": running.get(d["display_name"], 0), "requests_last_min": d.get("req_per_min"), "power_w": d.get("power_now"),
                        "can_wake": bool(d.get("mac")) and bool(d.get("wol_enabled")) and d.get("device_class") != "mobil",
                        "servers": sorted({e.get("server_type") for e in d.get("endpoints", []) if e.get("status") == "online"} - {None})})
        return {"machines": out}

    async def t_models(self, a):
        ms = await self._get("/api/models")
        aliases = await self._get("/api/aliases")
        return {"models": [{"model": m["model"], "loaded_on": [d["device"] for d in m["devices"] if d["loaded"] and d["status"] == "online"],
                            "installed_on": [d["device"] for d in m["devices"]]} for m in ms],
                "aliases": [{"name": x["name"], "strategy": x.get("strategy"), "models": x.get("models")} for x in aliases]}

    async def t_machine_models(self, a):
        d = await self._machine(a.get("machine"))
        r = await self._get(f"/api/devices/{d['id']}/models")
        if not r.get("servers"):
            raise ToolError(f"{d['display_name']} ist aus oder hat keinen Modell-Server, der antwortet.")
        return {"machine": r["device"], "running_requests": r.get("running", 0),
                "servers": [{"server": s["server_type"], **({"error": s["error"]} if s.get("error") else {}),
                             "models": [{k: m.get(k) for k in ("id", "size_gb", "loaded")} for m in s["models"]]} for s in r["servers"]]}

    async def t_current_load(self, a):
        f = await self._get("/api/flow")
        return {"queued": f.get("queued", 0), "slots_per_machine": f.get("slots"), "running_per_machine": f.get("inflight", {}),
                "requests": [{k: r.get(k) for k in ("client", "model", "device", "state", "age")} for r in f.get("requests", [])][:30]}

    async def t_statistics(self, a):
        rng = a.get("range") if a.get("range") in ("1h", "24h", "7d", "30d") else "24h"
        s = await self._get(f"/api/stats?range={rng}")
        k = s.get("kpi", {})
        return {"range": rng, "currency": s.get("currency"), "data_complete": not s.get("clamped"),
                "requests": k.get("calls"), "ok": k.get("ok"), "tokens_in": k.get("tin"), "tokens_out": k.get("tout"),
                "median_tokens_per_s": k.get("tps"), "median_latency_ms": k.get("latency_ms"),
                "energy_kwh": k.get("energy_kwh"), "energy_cost": k.get("energy_cost"), "energy_complete": k.get("energy_complete"),
                "saved_vs_online": k.get("saved_ref"), "net_saved": k.get("net_saved"),
                "top_models": (s.get("models") or [])[:8], "top_clients": (s.get("clients") or [])[:8],
                "reasons": (s.get("reasons") or [])[:8],
                "machines": [{k2: d.get(k2) for k2 in ("device", "active_s", "online_s", "kwh", "cost", "source")} for d in s.get("devices", [])]}

    async def t_recent_events(self, a):
        lim = max(1, min(int(a.get("limit") or 30), 100))
        m = str(a.get("machine") or "").strip().lower()
        rows = await self._get("/api/history")
        if m:
            rows = [r for r in rows if m in (r.get("device") or "").lower()]
        now = time.time()
        return {"events": [{"when": _ago(r["ts"], now), "machine": r.get("device"), "what": r["kind"], "detail": r.get("detail") or ""} for r in rows[:lim]]}

    async def t_recent_requests(self, a):
        lim = max(1, min(int(a.get("limit") or 15), 40))
        now = time.time()
        return {"requests": [{"when": _ago(r["ts"], now), **{k: r.get(k) for k in ("model", "device", "client", "reason", "tokens_in", "tokens_out", "tps", "ok", "external")}}
                             for r in (await self._get("/api/requests"))[:lim]]}

    async def t_recommend_model(self, a):
        text = str(a.get("text") or "").strip()
        if not text:
            raise ToolError("text fehlt")
        return await self._get("/api/auto/try", {"text": text}, "POST")

    async def t_jobs(self, a):
        return {"jobs": [{k: j.get(k) for k in ("id", "name", "model", "status", "total", "done", "failed", "note")} for j in (await self._get("/api/jobs"))[:10]]}

    # ---- Stufe 2: handeln ----
    async def t_wake_machine(self, a):
        d = await self._machine(a.get("machine"))
        if d.get("status") == "online":
            return {"ok": True, "note": f"{d['display_name']} ist schon an."}
        await self._get(f"/api/devices/{d['id']}/wake", None, "POST")
        return {"ok": True, "note": f"Weckruf an {d['display_name']} geschickt. Es dauert meist ein bis zwei Minuten, bis er im Pool ist."}

    async def _model(self, a, action):
        d = await self._machine(a.get("machine"))
        model = str(a.get("model") or "").strip()
        if not model:
            raise ToolError("model fehlt")
        body = {"model": model, "confirm": bool(a.get("force"))}
        if action == "load" and a.get("context_length"):
            body["context_length"] = int(a["context_length"])
        r = await self._get(f"/api/devices/{d['id']}/models/{action}", body, "POST")
        return {"ok": True, "machine": d["display_name"], "model": model, "action": "geladen" if action == "load" else "entladen", "count": r.get("count")}

    async def t_load_model(self, a):
        return await self._model(a, "load")

    async def t_unload_model(self, a):
        return await self._model(a, "unload")

    async def t_rescan_pool(self, a):
        await self._get("/api/scan", None, "POST")
        return {"ok": True}

    async def t_start_job(self, a):
        prompts = [str(p) for p in (a.get("prompts") or [])][:1000]
        body = {"model": a.get("model"), "prompts": prompts, "name": str(a.get("name") or "KI-Auftrag")[:60]}
        if a.get("max_tokens"):
            body["max_tokens"] = int(a["max_tokens"])
        r = await self._get("/api/jobs", body, "POST")
        return {"ok": True, "job_id": r.get("id"), "prompts": len(prompts)}

    async def t_cancel_job(self, a):
        await self._get(f"/api/jobs/{int(a.get('job_id'))}/cancel", None, "POST")
        return {"ok": True}


def _detail(r) -> str:
    try:
        d = r.json().get("detail")
        return d if isinstance(d, str) else json.dumps(d, ensure_ascii=False)
    except Exception:
        return f"Fehler {r.status_code}"


def _text(obj) -> str:
    t = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    return t if len(t) <= MAX_TEXT else t[:MAX_TEXT] + " …(gekürzt)"


async def handle(msg: dict, db, tools: Tools, log=None):
    """One JSON-RPC message -> answer dict, or None for a notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid, method, p = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None
    ok = lambda result: {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        want = p.get("protocolVersion")
        return ok({"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": NAME, "title": "Melli", "version": __version__}, "instructions": INSTRUCTIONS})
    if method == "ping":
        return ok({})
    actions = settings(db)["actions"]
    if method == "tools/list":
        return ok({"tools": tool_list(actions)})
    if method == "tools/call":
        name, args = p.get("name"), p.get("arguments") or {}
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
        if TOOLS[name][0] == "handeln" and not actions:
            return ok({"content": [{"type": "text", "text": "Dieses Werkzeug ist in Melli ausgeschaltet (Einstellungen → Werkzeuge (MCP) → Melli darf handeln)."}], "isError": True})
        try:
            res = await tools.run(name, args if isinstance(args, dict) else {})
            if TOOLS[name][0] == "handeln" and log:
                log(name, args)
            return ok({"content": [{"type": "text", "text": _text(res)}], "isError": False})
        except ToolError as ex:
            return ok({"content": [{"type": "text", "text": str(ex)}], "isError": True})
        except Exception as ex:
            return ok({"content": [{"type": "text", "text": f"Fehler in Melli: {type(ex).__name__}: {ex}"}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def mount(app, engine, authed, call, litellm):
    """Routes: POST/GET /mcp (protocol), GET/PUT /api/mcp-self (the switch in the settings).
    call(method, path, body) runs a web UI route in-process; litellm(method, path, **kw) talks to LiteLLM's admin API."""
    from fastapi import Depends
    from .litellm_sync import load_secrets, save_secret
    cfg, db = engine.cfg, engine.db
    tools = Tools(call)

    def token(create=False) -> str:
        t = load_secrets(cfg).get(TOKEN_SECRET) or ""
        if not t and create:
            t = secrets.token_urlsafe(32); save_secret(cfg, TOKEN_SECRET, t)
        return t

    def log_action(name, args):
        db.log(None, "mcp-ki", f"{name} {json.dumps(args, ensure_ascii=False)[:160]}")

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        t = token()
        got = (request.headers.get("authorization") or "")
        if not t or not got.lower().startswith("bearer ") or not secrets.compare_digest(got[7:].strip(), t):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
        if isinstance(body, list):
            out = [r for r in [await handle(m, db, tools, log_action) for m in body] if r is not None]
            return JSONResponse(out) if out else Response(status_code=202)
        r = await handle(body, db, tools, log_action)
        return JSONResponse(r) if r is not None else Response(status_code=202)

    @app.get("/mcp")
    @app.delete("/mcp")
    def mcp_no_stream():
        return Response(status_code=405, headers={"Allow": "POST"})

    async def registered():
        for sv in await litellm("GET", "/v1/mcp/server"):
            if (sv.get("alias") or sv.get("server_name")) == NAME:
                return sv
        return None

    def own_url():
        return f"http://127.0.0.1:{cfg.get('port') or 8770}/mcp"

    @app.get("/api/mcp-self", dependencies=[Depends(authed)])
    async def self_get():
        try:
            sv = await registered(); err = ""
        except HTTPException as ex:
            sv, err = None, str(ex.detail)
        s = settings(db)
        return {"enabled": sv is not None, "actions": s["actions"], "error": err,
                "tools": [{"name": n, "level": lvl, "description": d} for n, (lvl, d, _) in TOOLS.items()]}

    @app.put("/api/mcp-self", dependencies=[Depends(authed)])
    async def self_put(body: dict):
        if "actions" in body:
            db.put("self_mcp", {**(db.get("self_mcp", {}) or {}), "actions": bool(body["actions"])})
            db.log(None, "mcp-self", "handeln an" if body["actions"] else "handeln aus")
        if "enabled" in body:
            sv = await registered()
            if body["enabled"]:
                spec = {"server_name": NAME, "alias": NAME, "transport": "http", "url": own_url(), "auth_type": "bearer_token",
                        "credentials": {"auth_value": token(create=True)}, **SERVER_OPEN,
                        "description": "Melli selbst: Zustand des Pools, Modelle, Statistik; auf Wunsch Rechner wecken und Modelle laden."}
                if sv:
                    await litellm("PUT", "/v1/mcp/server", json={**spec, "server_id": sv["server_id"]})
                else:
                    await litellm("POST", "/v1/mcp/server", json=spec)
                    db.log(None, "mcp-self", "an")
            elif sv:
                await litellm("DELETE", f"/v1/mcp/server/{sv['server_id']}")
                db.log(None, "mcp-self", "aus")
        return await self_get()
