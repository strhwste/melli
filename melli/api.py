"""REST API + SSE + terminal WebSocket for the web UI (spec: Datenmodell und interne REST-API)."""
import asyncio, json, logging, os, re, secrets, time
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles


class AppStatic(StaticFiles):
    """App code revalidates on every load (no stale UI after an update); fonts and icons may be cached for a day."""
    def file_response(self, full_path, stat_result, scope, status_code=200):
        r = super().file_response(full_path, stat_result, scope, status_code)
        p = str(full_path)
        r.headers["Cache-Control"] = "public, max-age=86400" if ("/fonts/" in p or "/icons/" in p) else "no-cache"
        return r

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from pydantic import BaseModel
from . import net, ssh
from .litellm_sync import Sync, save_secret
from . import usage, tailscale as ts
from . import profiles, skills

log = logging.getLogger("melli")
ph = PasswordHasher()
SESSION_TTL = 12 * 3600
PATCHABLE = {"display_name", "priority", "state", "wol_enabled", "auto_wake", "ssh_user", "ssh_port", "mac", "scan_policy",
             "device_class", "sleep_after_min", "usage_state", "ha_power_entity", "ha_switch_entity", "wake_via", "hardware", "watts_idle", "watts_load", "mem_gb"}


class Login(BaseModel):
    password: str


def create_app(engine, sync: Sync) -> FastAPI:
    cfg, db = engine.cfg, engine.db
    from .notify import Notifier, EVENTS as notifier_events
    notifier = engine.notifier or Notifier(db)
    engine.notifier = notifier
    from . import __version__
    app = FastAPI(title="Melli", version=__version__)
    import hashlib

    class Sessions:
        """token -> expiry, persisted as sha256 hashes so a restart does not log the admin out (N9)."""
        def _h(self, t): return hashlib.sha256((t or "").encode()).hexdigest()
        def _all(self):
            now = time.time()
            d = {k: v for k, v in (db.get("sessions", {}) or {}).items() if v > now}
            return d
        def get(self, tok, default=0): return self._all().get(self._h(tok), default)
        def __setitem__(self, tok, exp):
            d = self._all(); d[self._h(tok)] = exp; db.put("sessions", d)
        def pop(self, tok, default=None):
            d = self._all(); d.pop(self._h(tok), None); db.put("sessions", d)

    sessions = Sessions()
    fails: dict[str, list[float]] = {}

    if not db.get("admin_hash"):
        pw = cfg.get("admin_password")
        if pw:
            db.put("admin_hash", ph.hash(pw))

    def authed(request: Request):
        tok = request.cookies.get("melli_session")
        exp = sessions.get(tok or "")
        if not exp or exp < time.time():
            raise HTTPException(401, "login required")
        return True

    ssh.bind(engine.s)

    def ssh_on():
        """F22.7: routes that reach other machines over SSH or Ansible answer 403 when SSH is switched off."""
        if not ssh.ssh_enabled(cfg):
            raise HTTPException(403, ssh.OFF_NOTE)

    def internal(request: Request):
        t = cfg.get("internal_token")
        if not t or request.headers.get("x-melli-internal") != t:
            raise HTTPException(401, "internal token required")

    # ---- auth (N2) ----
    @app.post("/api/login")
    def login(body: Login, request: Request, response: Response):
        ip = request.client.host if request.client else "?"
        recent = [t for t in fails.get(ip, []) if t > time.time() - 300]
        if len(recent) >= 5:
            raise HTTPException(429, "too many attempts")
        h = db.get("admin_hash")
        try:
            if not h:
                raise VerifyMismatchError()
            ph.verify(h, body.password)
        except Exception:
            fails[ip] = recent + [time.time()]
            raise HTTPException(401, "wrong password")
        tok = secrets.token_urlsafe(32)
        sessions[tok] = time.time() + SESSION_TTL
        response.set_cookie("melli_session", tok, httponly=True, samesite="strict", max_age=SESSION_TTL)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        sessions.pop(request.cookies.get("melli_session", ""), None)
        response.delete_cookie("melli_session")
        return {"ok": True}

    @app.get("/api/health")
    def health():
        from .version import info
        return {"status": "ok", "version": info()["version"], "build": info(), "scan": engine.scan_stats,
                "litellm": {"last_ok": sync.last_ok, "error": sync.last_error}}

    # ---- devices / proposals ----
    def public(d):
        d = dict(d)
        d.pop("ssh_host_key", None)
        d["req_per_min"] = db.one("SELECT COUNT(*) n FROM requests WHERE device=? AND ts>?", (d["display_name"], time.time() - 60))["n"]
        if d.get("gpu_stats"):
            try:
                d["gpu_stats"] = json.loads(d["gpu_stats"])
            except Exception:
                pass
        d["ssh_trusted"] = bool(db.one("SELECT ssh_host_key k FROM devices WHERE id=?", (d["id"],))["k"])
        return d

    @app.get("/api/devices", dependencies=[Depends(authed)])
    def devices():
        pw = getattr(engine, "hass", None)
        po = getattr(engine, "power", None)
        def pwr(d):
            ok, why = can_switch_off(d)
            last = db.one("SELECT ts, kind, detail FROM history WHERE device_id=? AND kind IN ('wake','auto-wake','wake-failed','wake-no-server','auto-off','auto-off-failed','suspend','suspend-failed') ORDER BY ts DESC LIMIT 1", (d["id"],))
            from .power import agent_fresh
            return {"power_now": pw.now.get(d["id"]) if pw else None, "switch_off_ok": ok, "switch_off_why": why, "agent_fresh": agent_fresh(db, d["id"]),
                    "agent_seen": db.get(f"report_at:{d['id']}"), "agent_installed": db.get(f"agent_installed:{d['id']}"),
                    "switching_off": (po.busy.get(d["id"]) or {}).get("step") if po else None, "power_last": last}
        return [{**public(d), **pwr(d)} for d in engine.devices_view() if d["state"] != "proposed" or True]

    @app.patch("/api/devices/{did}", dependencies=[Depends(authed)])
    def patch_device(did: int, body: dict):
        bad = set(body) - PATCHABLE
        if bad:
            raise HTTPException(400, f"not patchable: {sorted(bad)}")
        if "state" in body and body["state"] not in ("active", "paused", "ignored", "proposed", "seen"):
            raise HTTPException(400, "bad state")
        if "scan_policy" in body and body["scan_policy"] not in ("auto", "immer", "nie"):
            raise HTTPException(400, "bad scan_policy")
        if "priority" in body:
            body["priority"] = max(1, min(10, int(body["priority"])))
        if "wake_via" in body and body["wake_via"] not in ("wol", "plug", "both"):
            raise HTTPException(400, "bad wake_via")
        if "mem_gb" in body and body["mem_gb"] is not None:
            body["mem_gb"] = max(0.0, min(2048.0, float(body["mem_gb"]))) or None
        if "sleep_after_min" in body and body["sleep_after_min"] is not None:
            body["sleep_after_min"] = max(0, int(body["sleep_after_min"])) or None
        for k in ("wol_enabled", "auto_wake"):
            if k in body:
                body[k] = int(bool(body[k]))
        db.update("devices", "id", did, **body)
        engine.changed(); engine.bus.publish("devices")
        return public(db.one("SELECT * FROM devices WHERE id=?", (did,)))

    @app.post("/api/devices", dependencies=[Depends(authed)])
    async def add_device(body: dict):
        """Manual add (e.g. an SSH-only machine or the pool host itself). Explicit admin action, so it is active right away."""
        import ipaddress
        ip = str(ipaddress.ip_address(body["ip"]))
        mac = (body.get("mac") or "").lower() or None
        did = db.x("INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,ssh_user,ssh_port,last_seen,present) VALUES(?,?,?,?,?,?,?,?,?,1)",
                   (mac, body.get("name", ""), body.get("name") or ip, ip, "active", body.get("device_class", "rechner"),
                    body.get("ssh_user", ""), int(body.get("ssh_port", 22)), time.time()))
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        await engine.probe_device(d)
        engine.changed(); engine.bus.publish("devices")
        return public(db.one("SELECT * FROM devices WHERE id=?", (did,)))

    @app.get("/api/proposals", dependencies=[Depends(authed)])
    def proposals():
        out = []
        for d in engine.devices_view():
            if d["state"] == "proposed" and d["endpoints"]:
                kinds = ", ".join(sorted({e["server_type"] for e in d["endpoints"]}))
                n = sum(len(e["models"]) for e in d["endpoints"])
                out.append({"device_id": d["id"], "name": d["display_name"], "ip": d["last_ip"], "server_type": kinds, "models": n,
                            "text": f"{kinds} auf {d['display_name']} ({d['last_ip']}) gefunden, {n} Modelle. In den Pool aufnehmen?"})
        return out

    @app.post("/api/proposals/{did}/accept", dependencies=[Depends(authed)])
    def p_accept(did: int):
        engine.accept(did); return {"ok": True}

    @app.post("/api/proposals/{did}/ignore", dependencies=[Depends(authed)])
    def p_ignore(did: int):
        engine.ignore(did, False); return {"ok": True}

    @app.post("/api/proposals/{did}/ignore-forever", dependencies=[Depends(authed)])
    def p_ignore_forever(did: int):
        engine.ignore(did, True); return {"ok": True}

    # ---- Issue #14: devices that could compute but have no server yet, and a setup assistant ----
    @app.get("/api/hardware/candidates", dependencies=[Depends(authed)])
    def hw_candidates():
        from . import hardware
        items = hardware.candidates(db)
        profiles = db.get("hw_profiles") or {}
        for it in items:
            it["profile"] = profiles.get(str(it["id"]))
        return {"items": items, "worth": sum(1 for i in items if i["group"] == "show")}

    @app.post("/api/hardware/assess", dependencies=[Depends(authed)])
    def hw_assess(body: dict):
        from . import hardware
        ram = body.get("ram_gb")
        return hardware.assess_phone(str(body.get("platform") or ""), float(ram) if ram else None)

    @app.post("/api/hardware/ignore", dependencies=[Depends(authed)])
    def hw_ignore(body: dict):
        for did in [int(x) for x in (body.get("ids") or [])][:20]:
            if db.one("SELECT id FROM devices WHERE id=? AND has_server=0", (did,)):
                engine.ignore(did, True)
        return {"ok": True}

    @app.post("/api/hardware/{did}/check", dependencies=[Depends(authed)])
    async def hw_check(did: int, body: dict | None = None):
        """Look for the server the guide just set up: the ports of that guide (plus the usual ones), on LAN and Tailscale."""
        from . import hardware
        body = body or {}
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "unknown device")
        k = str(body.get("kind") or hardware.kind(d)[0])
        if body.get("ram_gb") and k in ("android", "iphone", "ipad", "phone"):
            ram = max(1.0, min(64.0, float(body["ram_gb"])))
            profiles = db.get("hw_profiles") or {}
            profiles[str(did)] = {"kind": k, "ram_gb": ram}
            db.put("hw_profiles", profiles)
            db.update("devices", "id", did, mem_gb=hardware.phone_budget_gb(ram))
        if d["state"] == "ignored":
            db.update("devices", "id", did, state="seen", ignore_once=0)
            d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        ports = sorted(set(hardware.SETUP_PORTS.get(k, []) + [int(p) for p in (body.get("ports") or [])][:5]))
        found = []
        for ip in [x for x in (d["last_ip"], d.get("tailscale_ip")) if x]:
            found = await engine.probe_device(d, ip, only_ports=ports or None)
            if found:
                break
        engine.bus.publish("devices")
        d = db.one("SELECT state, has_server FROM devices WHERE id=?", (did,))
        return {"found": [{"port": p, "type": f.server_type, "models": [m.id for m in f.models][:20]} for p, f in found], "ports": ports, "state": d["state"]}

    @app.post("/api/hardware/{did}/accept", dependencies=[Depends(authed)])
    def hw_accept(did: int):
        """Into the pool. Phones get a low priority: they answer slowly and run on battery."""
        from . import hardware
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d or not d["has_server"]:
            raise HTTPException(400, "kein Server gefunden")
        profiles = db.get("hw_profiles") or {}
        k = (profiles.get(str(did)) or {}).get("kind") or hardware.kind(d)[0]
        if k in ("android", "iphone", "ipad", "phone"):
            db.update("devices", "id", did, priority=2)
        engine.accept(did)
        return {"ok": True}

    from .power import Power, can_switch_off
    power = engine.power = getattr(engine, "power", None) or Power(engine)

    @app.post("/api/devices/{did}/wake", dependencies=[Depends(authed)])
    async def wake(did: int):
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "unknown device")
        if d["device_class"] == "mobil":
            raise HTTPException(400, "phones are never woken (F1.13)")
        plug = (d.get("wake_via") or "wol") in ("plug", "both") and d.get("ha_switch_entity")
        if not d["mac"] and not plug:
            raise HTTPException(400, "no MAC")
        steps = await power.wake(d, "von Hand", force_wol=True)
        return {"ok": bool(steps), "steps": steps, "sent_to": d["mac"]}

    @app.post("/api/devices/{did}/switch-off", dependencies=[Depends(authed)])
    async def switch_off(did: int):
        """Manual 'shut down safely and cut the plug'. Same checks as the automatic one, minus the idle timer."""
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "unknown device")
        ok, why = can_switch_off(d)
        if not ok:
            raise HTTPException(400, why)
        if did in power.busy:
            raise HTTPException(409, "Läuft schon")
        asyncio.create_task(power.switch_off(d, "von Hand", manual=True))
        return {"ok": True, "note": "Melli fährt den Rechner herunter und schaltet die Steckdose aus, sobald er aus ist. Das dauert bis zu 4 Minuten."}

    @app.post("/api/devices/{did}/scan", dependencies=[Depends(authed)])
    async def scan_one(did: int):
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        found = await engine.probe_device(d)
        engine.bus.publish("devices")
        return {"found": [{"port": p, "type": f.server_type, "models": len(f.models)} for p, f in found]}

    @app.post("/api/scan", dependencies=[Depends(authed)])
    async def scan_all():
        await engine.presence_round(force_all=True)
        return {"ok": True}

    # ---- models / aliases ----
    @app.get("/api/models", dependencies=[Depends(authed)])
    def models():
        return engine.models_view()

    @app.get("/api/aliases", dependencies=[Depends(authed)])
    def get_aliases():
        return [{**a, "models": json.loads(a["models"]), "always_local": bool(a.get("always_local"))} for a in db.q("SELECT * FROM aliases ORDER BY name")]

    @app.put("/api/aliases", dependencies=[Depends(authed)])
    def put_aliases(body: list[dict]):
        names = set()
        locked = {a["name"] for a in db.q("SELECT name FROM aliases WHERE always_local=1")}
        for a in body:                                  # check everything first: a refusal must not leave half a list behind
            n = str(a.get("name", "")).strip()
            if not n or "/" in n and False:
                raise HTTPException(400, "alias needs a name")
            names.add(n)
            if a.get("strategy", "schnell") not in ("schnell", "sparsam", "qualitaet", "fest", "last", "auto"):
                raise HTTPException(400, "unknown strategy")
            if "always_local" in a and bool(a["always_local"]) != (n in locked):   # F22.2: only the preset sets or clears it
                raise HTTPException(403, f"„{n}“: „immer lokal“ legt nur die Vorlage fest, in der Oberfläche lässt es sich nicht ändern.")
        gone = sorted(locked - names)
        if gone:
            raise HTTPException(403, f"„{gone[0]}“ ist von der Vorlage als „immer lokal“ festgelegt und lässt sich nicht löschen oder umbenennen.")
        for a in body:
            n = str(a.get("name", "")).strip()
            db.x("INSERT INTO aliases(name,models,strategy,external_rule) VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET models=excluded.models, strategy=excluded.strategy, external_rule=excluded.external_rule",
                 (n, json.dumps(a.get("models", [])), a.get("strategy", "schnell"), a.get("external_rule", "lokal")))
        for a in db.q("SELECT name FROM aliases"):
            if a["name"] not in names:
                db.x("DELETE FROM aliases WHERE name=?", (a["name"],))
        engine.changed()
        return {"ok": True}

    # ---- settings ----
    from . import preset
    SETTABLE = {"auto_opts", "tool_filter", "request_limits", "kwh_price", "currency", "ref_price", "openrouter_map", "usd_rate", "app_patterns", "auto_tiers", "auto_mode", "waitroom", "decision_embedding", "strategy_default", "decision_model", "decision_keep", "privacy", "model_descriptions", "mqtt_host", "mqtt_port", "mqtt_user", "ha_url", "plug_off_watts", "agent_url", "subnet", "extra_ports", "scan_interval", "health_s", "auto_accept", "arp_poke", "health_mobile_s", "ssh", "timezone"}

    @app.get("/api/settings", dependencies=[Depends(authed)])
    def get_settings():
        from . import calllog
        out = {k: engine.s(k) for k in sorted(SETTABLE)} | {"endpoint_url": cfg.get("endpoint_url") or ""}
        out |= {"locked_settings": sorted(preset.locked(db)), "preset_warnings": db.get(preset.WARNINGS, []) or []}   # F22.1, F22.4
        if not out.get("app_patterns"):
            out["app_patterns"] = calllog.DEFAULT_APP_PATTERNS          # show the defaults so they can be read and edited
        return out

    @app.put("/api/settings", dependencies=[Depends(authed)])
    def put_settings(body: dict):
        locked = preset.locked(db)
        for k, v in body.items():                       # F22.1: the UI saves fields in bundles, so an unchanged locked value passes
            if k in locked and v != engine.s(k):
                raise HTTPException(403, f"Die Einstellung „{k}“ ist von der Vorlage festgelegt und lässt sich hier nicht ändern.")
        for k, v in body.items():
            if k in locked:
                continue
            if k not in SETTABLE:
                raise HTTPException(400, f"unknown setting {k}")
            db.put(k, v)
        return get_settings()

    @app.put("/api/secrets/mqtt", dependencies=[Depends(authed)])
    def put_mqtt_secret(body: dict):
        save_secret(cfg, "mqtt", body["password"]); return {"ok": True}

    # ---- Home Assistant: plugs and measured power (read-only) ----
    from .hass import HA, SECRET as HA_SECRET
    hass = engine.hass = getattr(engine, "hass", None) or HA(engine, sync)

    @app.get("/api/ha", dependencies=[Depends(authed)])
    async def ha_info():
        from .litellm_sync import load_secrets
        return {"url": engine.s("ha_url") or "", "url_auto": await hass.mcp_base(), "url_used": await hass.base(),
                "has_token": bool(load_secrets(cfg).get(HA_SECRET)),
                "now": {str(k): v for k, v in hass.now.items()}}

    @app.put("/api/secrets/ha", dependencies=[Depends(authed)])
    def put_ha_secret(body: dict):
        tok = str(body.get("token", "")).strip()
        if not tok:
            raise HTTPException(400, "Token fehlt")
        save_secret(cfg, HA_SECRET, tok); return {"ok": True}

    @app.post("/api/ha/test", dependencies=[Depends(authed)])
    async def ha_test():
        return await hass.test()

    @app.get("/api/ha/plugs", dependencies=[Depends(authed)])
    async def ha_plugs():
        try:
            out = await hass.plugs()
        except Exception as ex:
            raise HTTPException(502, str(ex) or type(ex).__name__)
        out["assigned"] = {r["ha_switch_entity"] or r["ha_power_entity"]: {"id": r["id"], "name": r["display_name"]}
                           for r in db.q("SELECT id, display_name, ha_switch_entity, ha_power_entity FROM devices WHERE (ha_switch_entity!='' OR ha_power_entity!='') AND state!='seen'")}
        return out

    @app.get("/api/client-info", dependencies=[Depends(authed)])
    def client_info(request: Request):
        host = request.headers.get("host", "").split(":")[0]
        url = cfg.get("endpoint_url") or f"http://{host}:4000"
        return {"openai_base_url": url + "/v1", "anthropic_base_url": url, "api_key": db.get("client_key", ""),
                "opencode_hint": f"Anbieter OpenAI-kompatibel: {url}/v1", "claude_code_hint": f"ANTHROPIC_BASE_URL={url}"}

    # ---- history / stats (F8) ----
    @app.get("/api/history", dependencies=[Depends(authed)])
    def history():
        return db.q("SELECT h.ts, h.kind, h.detail, d.display_name device FROM history h LEFT JOIN devices d ON d.id=h.device_id WHERE h.ts>? ORDER BY h.ts DESC LIMIT 500", (time.time() - 7 * 86400,))

    @app.get("/api/about", dependencies=[Depends(authed)])
    def about():
        from . import version
        return {**version.info(), "recent": list(reversed(version.recent()))[:15], "ssh": ssh.ssh_enabled(cfg)}

    @app.post("/api/restart", dependencies=[Depends(authed)])
    async def restart():
        """Settings → Neustart: end the process; Docker (restart: unless-stopped) starts Melli again within seconds.
        The answer goes out first, the exit follows a moment later."""
        logging.getLogger("melli").warning("restart requested in the app")
        asyncio.get_running_loop().call_later(0.5, app.state.exit_process)
        return {"ok": True}
    app.state.exit_process = lambda: os._exit(0)

    @app.get("/api/review", dependencies=[Depends(authed)])
    def review_report(days: int = 7):
        from . import review
        return review.findings(engine, max(1, min(int(days), 60)))

    @app.post("/api/review/ignore", dependencies=[Depends(authed)])
    def review_ignore(body: dict):
        keys = set(engine.s("review_ignored", []) or [])
        k = str(body.get("key") or "")[:200]
        (keys.add if body.get("ignore", True) else keys.discard)(k)
        engine.db.put("review_ignored", sorted(keys)[-500:])
        return {"ok": True}

    @app.get("/api/requests", dependencies=[Depends(authed)])
    def requests_log():
        from . import calllog
        return [{"id": r["id"], "ts": r["ts"], "model": r["model_served"], "device": r["device"], "reason": r["reason"], "external": r["external"], "client": r["client"],
                 "tokens_in": r["prompt_tokens"], "tokens_out": r["completion_tokens"], "tps": r["tps"], "ok": r["ok"]} for r in calllog.recent(engine, 40)]

    # ---- stats (who asked, how much, how fast, why, what it saved) ----
    @app.get("/api/stats", dependencies=[Depends(authed)])
    def get_stats(range: str = "24h"):
        from . import calllog
        return calllog.stats(engine, range if range in calllog.RANGES else "24h")

    @app.get("/api/openrouter", dependencies=[Depends(authed)])
    async def openrouter_compare(range: str = "30d"):
        """What the locally served tokens would have cost on OpenRouter vs. our electricity cost (prices: OpenRouter public catalog)."""
        from . import calllog, openrouter
        rng = range if range in calllog.RANGES else "24h"
        try:
            models = await openrouter.catalog()
        except Exception as e:
            raise HTTPException(502, f"OpenRouter catalog unavailable: {e}")
        st = calllog.stats(engine, rng)
        rate = float(engine.s("usd_rate", 1.0) or 1.0)
        mapping = engine.s("openrouter_map") or {}
        res = openrouter.savings(db, models, mapping, st["kpi"]["energy_cost"], rate, st["since"])
        price = {m["model"]: openrouter.match(m["model"], models, mapping) for m in res["models"]}
        who: dict = {}
        for r in db.q("SELECT client_ip ip, model_served model, COUNT(*) n, SUM(prompt_tokens) tin, SUM(completion_tokens) tout FROM calls WHERE ts>=? AND ok=1 AND external=0 GROUP BY client_ip, model_served", (st["since"],)):
            w = who.setdefault(calllog.resolve_name(db, r["ip"]), {"name": None, "calls": 0, "tin": 0, "tout": 0, "cost": 0.0})
            m = price.get(r["model"])
            w["calls"] += r["n"]; w["tin"] += r["tin"] or 0; w["tout"] += r["tout"] or 0
            if m:
                w["cost"] += ((r["tin"] or 0) * m["in"] + (r["tout"] or 0) * m["out"]) / 1e6 * rate
        by_client = sorted(({**v, "name": k, "cost": round(v["cost"], 4)} for k, v in who.items()), key=lambda v: -v["cost"])
        res = {**res, "by_client": by_client}
        return {**res, "catalog": sorted(({"id": m["id"], "in": round(m["in"] * rate, 4), "out": round(m["out"] * rate, 4), "params": m["params"], "ctx": m["ctx"]} for m in models), key=lambda m: m["id"]), "range": rng, "since": st["since"], "currency": st["currency"], "energy_complete": st["kpi"]["energy_complete"],
                "note": "OpenRouter prices are USD; set usd_rate to convert."}

    @app.get("/api/calls", dependencies=[Depends(authed)])
    def get_calls(limit: int = 100, client: str = "", model: str = "", device: str = ""):
        from . import calllog
        return calllog.recent(engine, min(limit, 500), client, model, device)

    @app.get("/api/hardware/presets", dependencies=[Depends(authed)])
    def hw_presets():
        from . import calllog
        return {k: {"idle_w": v[0], "load_w": v[1]} for k, v in calllog.PRESETS.items()}

    @app.get("/api/strategies/preview", dependencies=[Depends(authed)])
    def strategy_preview(strategy: str = "schnell", models: str = ""):
        """What would this strategy pick RIGHT NOW with the machines that are online? Same ordering rules the router uses."""
        from . import auto, strategies
        ms = [m.strip() for m in models.split(",") if m.strip()]
        return strategies.preview(engine, strategy, ms)

    # ---- clients: name an IP once, every request from it carries that name ----
    @app.get("/api/clients", dependencies=[Depends(authed)])
    def get_clients():
        from . import calllog
        seen = {}
        for r in db.q("SELECT client_ip ip, client_app app, client_tag tag, ua, COUNT(*) n, MAX(ts) last FROM calls GROUP BY client_ip, client_app"):
            c = seen.setdefault(r["ip"], {"ip": r["ip"], "apps": [], "calls": 0, "last": 0, "ua": r["ua"]})
            c["apps"].append(r["app"]); c["calls"] += r["n"]; c["last"] = max(c["last"], r["last"])
        names = {c["ip"]: c for c in db.q("SELECT ip, name, note FROM clients")}
        for ip, c in names.items():
            seen.setdefault(ip, {"ip": ip, "apps": [], "calls": 0, "last": 0, "ua": ""})
        return sorted(({**c, "name": names.get(ip, {}).get("name", ""), "note": names.get(ip, {}).get("note", ""), "auto_name": calllog.resolve_name(db, ip) if not names.get(ip, {}).get("name") else ""} for ip, c in seen.items()), key=lambda c: -c["last"])

    @app.put("/api/clients/{ip}", dependencies=[Depends(authed)])
    def put_client(ip: str, body: dict):
        db.x("INSERT INTO clients(ip,name,note) VALUES(?,?,?) ON CONFLICT(ip) DO UPDATE SET name=excluded.name, note=excluded.note", (ip, str(body.get("name", ""))[:60], str(body.get("note", ""))[:200]))
        return {"ok": True}

    @app.delete("/api/clients/{ip}", dependencies=[Depends(authed)])
    def del_client(ip: str):
        db.x("DELETE FROM clients WHERE ip=?", (ip,)); return {"ok": True}

    # ---- SSE (F6.3) ----
    @app.get("/api/events", dependencies=[Depends(authed)])
    async def events(request: Request):
        q = engine.bus.subscribe()

        async def gen():
            try:
                yield "retry: 2000\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), 15)
                        yield f"event: {ev['kind']}\ndata: {json.dumps(ev['data'])}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                engine.bus.unsubscribe(q)
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ---- SSH: trust, quick actions, terminal (F7) ----
    @app.post("/api/devices/{did}/ssh/trust", dependencies=[Depends(authed), Depends(ssh_on)])
    async def ssh_trust(did: int, body: dict):
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        _, fp = await ssh.host_fingerprint(d["last_ip"], int(d["ssh_port"] or 22))
        if body.get("fingerprint") != fp:
            raise HTTPException(409, f"fingerprint mismatch, host presents {fp}")
        db.update("devices", "id", did, ssh_host_key=fp)
        return {"ok": True, "fingerprint": fp}

    @app.get("/api/devices/{did}/ssh/fingerprint", dependencies=[Depends(authed), Depends(ssh_on)])
    async def ssh_fp(did: int):
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        try:
            _, fp = await ssh.host_fingerprint(d["last_ip"], int(d["ssh_port"] or 22))
        except Exception as ex:
            raise HTTPException(502, f"ssh not reachable: {ex}")
        return {"fingerprint": fp, "trusted": d["ssh_host_key"] == fp, "stored": d["ssh_host_key"]}

    def actions():
        rows = db.q("SELECT * FROM quick_actions")
        if not rows:
            for n, c in ssh.DEFAULT_ACTIONS.items():
                db.x("INSERT INTO quick_actions(name,command,device_ids) VALUES(?,?,?)", (n, c, "[]"))
            rows = db.q("SELECT * FROM quick_actions")
        return rows

    @app.get("/api/actions", dependencies=[Depends(authed)])
    def list_actions():
        return actions()

    @app.post("/api/devices/{did}/actions/{action}", dependencies=[Depends(authed), Depends(ssh_on)])
    async def run_action(did: int, action: str, body: dict | None = None):
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        a = next((x for x in actions() if x["name"] == action), None)
        if not d or not a:
            raise HTTPException(404, "unknown device or action")
        if not d["ssh_user"]:
            raise HTTPException(400, "no SSH user configured")
        try:
            host = (cfg.get("endpoint_url") or f"http://{net.local_subnet() and ''}").rstrip("/")
            cmd = ssh.render(a["command"], endpoint=(cfg.get("endpoint_url") or "http://pool:4000") + "/v1", **{k: v for k, v in (body or {}).items() if k == "model"})
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        try:
            res = await ssh.run(cfg, d, cmd)
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except Exception as ex:
            raise HTTPException(502, f"ssh failed: {type(ex).__name__}: {ex}")
        db.log(did, "action", action)
        asyncio.create_task(rescan_later(d))   # F1.11: quick actions trigger a probe
        return res

    async def rescan_later(d):
        await asyncio.sleep(5)
        await engine.probe_device(d)
        engine.bus.publish("devices")

    @app.websocket("/ws/terminal/{did}")
    async def terminal(ws: WebSocket, did: int):
        tok = ws.cookies.get("melli_session")
        if not tok or sessions.get(tok, 0) < time.time():
            await ws.close(code=4401); return
        await ws.accept()
        if not ssh.ssh_enabled(cfg):                         # F22.7
            await ws.send_text(f"\r\n[melli] {ssh.OFF_NOTE}\r\n"); await ws.close(code=4403); return
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        try:
            conn = await ssh.connect(cfg, d)
        except PermissionError as ex:
            await ws.send_text(f"\r\n[melli] {ex}. Host-Schlüssel in der UI bestätigen.\r\n"); await ws.close(); return
        except Exception as ex:
            await ws.send_text(f"\r\n[melli] SSH fehlgeschlagen: {type(ex).__name__}: {ex}\r\n"); await ws.close(); return
        proc = await conn.create_process(term_type="xterm-256color", term_size=(120, 32), encoding=None)
        db.log(did, "terminal")

        async def pump_out():
            try:
                while True:
                    data = await proc.stdout.read(4096)
                    if not data:
                        break
                    await ws.send_bytes(data)
            except Exception:
                pass
            finally:
                try: await ws.close()
                except Exception: pass

        t = asyncio.create_task(pump_out())
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    proc.stdin.write(msg["bytes"])
                elif msg.get("text") is not None:
                    try:
                        j = json.loads(msg["text"])
                        if j.get("type") == "resize":
                            proc.change_terminal_size(int(j["cols"]), int(j["rows"]))
                            continue
                    except Exception:
                        pass
                    proc.stdin.write(msg["text"].encode())
        except WebSocketDisconnect:
            pass
        finally:
            t.cancel(); proc.close(); conn.close()

    # ---- internal endpoints for the LiteLLM hook (F4.4, F5.2) ----
    @app.get("/internal/route-check", dependencies=[Depends(internal)])
    def route_check(model: str, need: int | None = None, v: int | None = None):
        r = engine.route_check(model, need, legacy=not v)          # v=2: hook from F21 on (need = prompt only)
        r["wake"] = [{"id": w["did"], "name": w["name"]} for w in r["wake"]]
        return r

    @app.post("/internal/wake", dependencies=[Depends(internal)])
    async def internal_wake(body: dict):
        model, wait = body["model"], min(int(body.get("wait", 120)), 120)
        r = engine.route_check(model)
        for w in r["wake"]:
            d = db.one("SELECT * FROM devices WHERE id=?", (w["did"],))
            db.log(w["did"], "auto-wake", model)
            asyncio.create_task(power.wake(d, f"Anfrage für {model}"))
        if not r["wake"]:
            return {"woke": False}
        end = time.time() + wait
        while time.time() < end:
            await asyncio.sleep(3)
            for w in r["wake"]:
                d = db.one("SELECT * FROM devices WHERE id=?", (w["did"],))
                await engine.probe_device(d)
            await engine.health_round()
            if engine.route_check(model)["online"]:
                sync.dirty.set(); await asyncio.sleep(2)
                return {"woke": True}
        notes = [n for n in [await power.diagnose_no_server(db.one("SELECT * FROM devices WHERE id=?", (w["did"],))) for w in r["wake"]] if n]
        return {"woke": False, "note": " ".join(notes)}

    @app.get("/api/setup/bausteine", dependencies=[Depends(authed)])
    def bausteine():
        from . import setup as st
        return st.BAUSTEINE if ssh.ssh_enabled(cfg) else {}      # F22.7: nothing to choose when SSH is off

    @app.post("/api/devices/{did}/setup", dependencies=[Depends(authed), Depends(ssh_on)])
    async def device_setup(did: int, body: dict):
        """Dry run (check=true) first; applying needs the device name typed as confirmation (N15). Streams live output (F14.4)."""
        from . import setup as st
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d or d["state"] not in ("active", "paused") or not d["ssh_user"]:
            raise HTTPException(400, "device must be in the pool with an SSH user (N15)")
        check = bool(body.get("check", True))
        playbook = "remove.yml" if body.get("remove") else "setup.yml"
        if not check and body.get("confirm") != d["display_name"]:
            raise HTTPException(400, "type the device name to confirm")
        tags = body.get("bausteine") or []
        if not tags:
            raise HTTPException(400, "choose at least one baustein")
        endpoint = cfg.get("endpoint_url") or "http://127.0.0.1:4000"
        db.log(did, "setup-check" if check else "setup-apply", f"{playbook} {','.join(tags)}")
        gen = st.run(cfg, d, playbook, tags, check, endpoint, body.get("sudo_password"))
        try:
            first = await gen.__anext__()
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except ValueError as ex:
            raise HTTPException(400, str(ex))

        async def stream():
            yield first
            async for line in gen:
                yield line
            asyncio.create_task(rescan_later(d))      # F14.4: check afterwards like F1.7
        return StreamingResponse(stream(), media_type="text/plain")

    def _model_endpoint(did: int, eid: int | None):
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "device not found")
        es = db.q("SELECT * FROM endpoints WHERE device_id=? AND status='online'", (did,))
        e = next((x for x in es if x["id"] == eid), None) if eid else (es[0] if len(es) == 1 else None)
        if not e:
            raise HTTPException(400, "Server der Maschine wählen (oder die Maschine ist aus)")
        return d, e

    @app.get("/api/devices/{did}/models", dependencies=[Depends(authed)])
    async def device_models(did: int):
        """What is installed on this machine, what is loaded, how big it is. Read only."""
        from . import modelctl
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "device not found")
        out = []
        for e in db.q("SELECT * FROM endpoints WHERE device_id=? AND status='online'", (did,)):
            try:
                ms = await modelctl.list_models(engine.http, e["server_type"], e["base_url"])
            except Exception as ex:
                out.append({"endpoint_id": e["id"], "server_type": e["server_type"], "error": f"{type(ex).__name__}: {ex}", "models": []}); continue
            out.append({"endpoint_id": e["id"], "server_type": e["server_type"], "models": ms})
        return {"device": d["display_name"], "running": engine.flow.inflight().get(d["display_name"], 0), "servers": out}

    @app.post("/api/devices/{did}/models/{action}", dependencies=[Depends(authed)])
    async def device_model_action(did: int, action: str, body: dict):
        """Load or unload one model by hand. A machine that is busy gets a warning first: loading stalls what runs there (409 until confirm=true)."""
        from . import modelctl
        if action not in ("load", "unload", "delete"):
            raise HTTPException(404, "unknown action")
        d, e = _model_endpoint(did, body.get("endpoint_id"))
        model = body.get("model") or ""
        if not model:
            raise HTTPException(400, "model fehlt")
        if action == "delete":                                   # Issue #6: removes the files; the page asks before, and a loaded model is refused
            if not body.get("confirm"):
                raise HTTPException(409, f"{model} von {d['display_name']} löschen? Das Modell ist danach weg und müsste neu heruntergeladen werden. Trotzdem fortfahren?")
            try:
                ms = {m["id"]: m for m in await modelctl.list_models(engine.http, e["server_type"], e["base_url"])}
            except Exception:
                ms = {}
            if (ms.get(model) or {}).get("loaded"):
                raise HTTPException(400, f"{model} ist gerade geladen. Erst entladen.")
            try:
                await modelctl.delete(engine.http, e["server_type"], e["base_url"], model)
            except ValueError as ex:
                raise HTTPException(400, str(ex))
            except Exception as ex:
                raise HTTPException(502, f"{d['display_name']}: {ex}")
            db.log(did, "model_delete", model)
            return {"ok": True, "model": model, "action": action}
        busy = engine.flow.inflight().get(d["display_name"], 0)
        if busy and not body.get("confirm"):
            verb = "Laden bremst" if action == "load" else "Entladen bricht"
            raise HTTPException(409, f"Auf {d['display_name']} laufen gerade {busy} Anfragen. {verb} sie aus oder ab. Trotzdem fortfahren?")
        try:
            if action == "load":
                await modelctl.load(engine.http, e["server_type"], e["base_url"], model, body.get("context_length"))
                n = 1
            else:
                n = await modelctl.unload(engine.http, e["server_type"], e["base_url"], model)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        except Exception as ex:
            raise HTTPException(502, f"{d['display_name']}: {ex}")
        db.log(did, f"model_{action}", model)
        try:                                                     # pick up the new loaded state right away
            if await engine.check_endpoint({**e, "dname": d["display_name"]}):
                engine.changed()
        except Exception:
            pass
        return {"ok": True, "model": model, "action": action, "count": n}

    # ---- Issue #6: stored models, memory per machine, recommendations, downloads ----
    def _pool_machines():
        from . import recommend
        out = []
        for d in db.q("SELECT * FROM devices WHERE state IN ('active','paused') ORDER BY display_name"):
            eps = db.q("SELECT * FROM endpoints WHERE device_id=?", (d["id"],))
            servers = sorted({e["server_type"] for e in eps if e["server_type"] in ("lmstudio", "ollama")})
            if not servers:
                continue                                            # a machine without LM Studio/Ollama cannot hold chat models
            all_servers = sorted({e["server_type"] for e in eps})
            inv = db.get(f"inventory:{d['id']}") or None
            out.append({"id": d["id"], "name": d["display_name"], "hardware": d["hardware"] or "", "mem_gb": d["mem_gb"], "servers": servers, "all_servers": all_servers,
                        "endpoints": {e["server_type"]: e["id"] for e in eps},
                        "online": any(e["status"] == "online" for e in eps if e["server_type"] in servers),
                        "budget": recommend.budget(d, inv), "disk_free_gb": (inv or {}).get("disk_free_gb"), "inventory_ts": (inv or {}).get("ts")})
        return out

    @app.get("/api/models/storage", dependencies=[Depends(authed)])
    async def models_storage():
        """What lies on each machine's disk. Machines that are off show what was there the last time they were on."""
        from . import modelctl, recommend
        res = []
        for m in _pool_machines():
            servers = []
            for e in db.q("SELECT * FROM endpoints WHERE device_id=? AND server_type IN ('lmstudio','ollama')", (m["id"],)):
                key = f"storage:{e['id']}"
                if e["status"] == "online":
                    try:
                        ms = await modelctl.list_models(engine.http, e["server_type"], e["base_url"])
                        ms = [{k: x[k] for k in ("id", "name", "size_gb", "loaded", "kind")} for x in ms]
                        db.put(key, {"ts": time.time(), "models": ms})
                        servers.append({"server": e["server_type"], "live": True, "ts": time.time(), "models": ms}); continue
                    except Exception as ex:
                        err = f"{type(ex).__name__}"
                else:
                    err = ""
                old = db.get(key) or {}
                servers.append({"server": e["server_type"], "live": False, "ts": old.get("ts"), "models": old.get("models") or [], "error": err})
            res.append({**m, "servers": servers, "total_gb": round(sum(recommend.total_gb(s["models"]) for s in servers), 1)})
        return {"machines": res, "total_gb": round(sum(r["total_gb"] for r in res), 1)}

    @app.get("/api/models/recommend", dependencies=[Depends(authed)])
    def models_recommend_get():
        return {"machines": _pool_machines(), "last": db.get("recommend_last") or None}

    @app.post("/api/models/recommend", dependencies=[Depends(authed)])
    async def models_recommend(body: dict | None = None):
        """Look on Hugging Face and let a local model of the pool pick per use case (rules if none answers). Takes up to a few minutes."""
        from . import recommend
        body = body or {}
        machines = _pool_machines()
        if not any(m["budget"]["gb"] for m in machines):
            raise HTTPException(400, "Für keine Maschine ist der Speicher bekannt. Trag beim Gerät die Hardware oder „Speicher für Modelle“ ein.")
        await models_storage()                                       # fresh disk state of the machines that are on
        stored: dict = {}
        for m in machines:
            for e in db.q("SELECT * FROM endpoints WHERE device_id=?", (m["id"],)):
                if e["server_type"] in ("lmstudio", "ollama"):
                    stored.setdefault(m["id"], []).extend({**x, "server": e["server_type"]} for x in ((db.get(f"storage:{e['id']}") or {}).get("models") or []))
                elif e["server_type"] == "whisper":
                    stored.setdefault(m["id"], []).extend({"id": r["model_id"], "server": "whisper", "size_gb": 0} for r in db.q("SELECT model_id FROM offers WHERE endpoint_id=?", (e["id"],)))
        used = {(r["device"], r["model_served"]): r["n"] for r in db.q("SELECT device, model_served, COUNT(*) n FROM calls WHERE ts>? GROUP BY device, model_served", (time.time() - 30 * 86400,))}
        try:
            speech_bases = {m["id"]: e["base_url"] for m in machines for e in db.q("SELECT * FROM endpoints WHERE device_id=? AND server_type='whisper' AND status='online'", (m["id"],))}
            out = await recommend.recommend(engine, machines, stored, used, use_llm=body.get("llm", True), force=bool(body.get("refresh")), speech_bases=speech_bases)
        except RuntimeError as ex:
            raise HTTPException(502, str(ex))
        db.put("recommend_last", out)
        return {"machines": machines, "last": out}

    @app.get("/api/models/downloads", dependencies=[Depends(authed)])
    async def model_downloads():
        from . import downloads
        return await downloads.refresh(engine)

    @app.post("/api/devices/{did}/download", dependencies=[Depends(authed)])
    async def model_download(did: int, body: dict):
        """Fetch one recommended model onto a machine. Only on a click; a busy machine or too little free disk asks first (409 until confirm=true)."""
        from . import downloads, recommend
        repo, quant = str(body.get("repo") or ""), str(body.get("quant") or recommend.QUANT)
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(r"[\w.-]+", quant):
            raise HTTPException(400, "repo fehlt oder ist ungültig")
        last = db.get("recommend_last") or {}
        offered = {(m.get("speech") or {}).get("recommended", {}).get("id") for m in (last.get("machines") or []) if m.get("id") == did}
        speech = repo in recommend.WHISPER_IDS or repo in offered
        if repo not in (last.get("models") or {}) and not speech:
            raise HTTPException(400, "nur Modelle aus der Empfehlungsliste")
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "device not found")
        types = ("whisper",) if speech else ("lmstudio", "ollama")
        es = [e for e in db.q("SELECT * FROM endpoints WHERE device_id=? AND status='online'", (did,)) if e["server_type"] in types]
        want = body.get("endpoint_id") or body.get("server")
        e = next((x for x in es if x["id"] == body.get("endpoint_id") or x["server_type"] == body.get("server")), None) if want else (es[0] if es else None)
        if not e:
            name = {"lmstudio": "LM Studio", "ollama": "Ollama", "whisper": "Whisper"}.get(str(body.get("server")), "")
            if speech and not name:
                raise HTTPException(400, f"Auf {d['display_name']} läuft kein Whisper-Server (oder der Rechner ist aus).")
            raise HTTPException(400, f"{name} auf {d['display_name']} läuft gerade nicht." if name else f"{d['display_name']} ist aus oder hat kein LM Studio/Ollama. Erst einschalten.")
        if not speech and (last["models"][repo] or {}).get("decision") and e["server_type"] != "lmstudio":
            raise HTTPException(400, "Decision-Modelle laufen nur in LM Studio (/v1/systemone).")
        if downloads.running_on(did, repo):
            raise HTTPException(409, "Läuft schon.")
        size = next((w["size_gb"] for w in recommend.WHISPER if w["id"] == repo), None) if speech else (last["models"][repo] or {}).get("size_gb")
        if not body.get("confirm"):
            inv = db.get(f"inventory:{did}") or {}
            warn = []
            if size and inv.get("disk_free_gb") is not None and inv["disk_free_gb"] < size * 1.1:
                warn.append(f"Laut letzter Bestandsaufnahme sind nur {inv['disk_free_gb']} GB frei, das Modell braucht ca. {size:g} GB.")
            busy = engine.flow.inflight().get(d["display_name"], 0)
            if busy:
                warn.append(f"Auf {d['display_name']} laufen gerade {busy} Anfragen; der Download kann sie bremsen.")
            if warn:
                raise HTTPException(409, " ".join(warn) + " Trotzdem herunterladen?")
        try:
            return await downloads.start(engine, d, e, repo, quant, size)
        except (ValueError, RuntimeError) as ex:
            raise HTTPException(502, f"{d['display_name']}: {ex}")
        except Exception as ex:
            raise HTTPException(502, f"{d['display_name']}: {type(ex).__name__}: {ex}")

    @app.post("/api/devices/{did}/inventory", dependencies=[Depends(authed), Depends(ssh_on)])
    async def inventory(did: int):
        from . import inventory as inv
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d or not d["ssh_user"] or d["state"] not in ("active", "paused"):
            raise HTTPException(400, "device must be in the pool with an SSH user (N15)")
        try:
            res = await ssh.run(cfg, d, inv.COMMAND, timeout=30)
            if "OS=" not in res["stdout"]:                           # not a Unix shell: try Windows PowerShell
                res = await ssh.run(cfg, d, inv.windows_command(), timeout=40)
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except Exception as ex:
            raise HTTPException(502, f"ssh failed: {type(ex).__name__}: {ex}")
        db.log(did, "inventory")
        out = inv.parse(res["stdout"])
        db.put(f"inventory:{did}", {k: out.get(k) for k in ("mem_total_mb", "disk_total_gb", "disk_free_gb", "gpu", "gpus", "cpu")} | {"ts": time.time()})   # Issue #6: memory and free disk for the Models page
        return out

    # ---- F17 batch jobs ----
    @app.post("/api/jobs", dependencies=[Depends(authed)])
    def create_job(body: dict):
        from . import jobs
        prompts = body.get("prompts") or []
        if not body.get("model") or not prompts or len(prompts) > 10000:
            raise HTTPException(400, "model and 1-10000 prompts required")
        return {"id": jobs.create(db, body.get("name", "job"), body["model"], [str(p) for p in prompts], int(body.get("max_tokens", 512)))}

    @app.get("/api/jobs", dependencies=[Depends(authed)])
    def list_jobs():
        return db.q("SELECT * FROM jobs ORDER BY id DESC LIMIT 50")

    @app.get("/api/jobs/{jid}/results", dependencies=[Depends(authed)])
    def job_results(jid: int):
        return db.q("SELECT idx,status,result FROM job_items WHERE job_id=? ORDER BY idx", (jid,))

    @app.post("/api/jobs/{jid}/cancel", dependencies=[Depends(authed)])
    def cancel_job(jid: int):
        db.update("jobs", "id", jid, status="cancelled")
        db.x("UPDATE job_items SET status='cancelled' WHERE job_id=? AND status='pending'", (jid,))
        return {"ok": True}

    @app.post("/api/auto/evaluate", dependencies=[Depends(authed)])
    async def auto_evaluate():
        """Hit rate of the `auto` classifier on the repo's test set (spec T23: >= 80 %)."""
        from . import auto
        cfgm = engine.s("decision_embedding")
        if not cfgm:
            raise HTTPException(400, "decision_embedding is not configured")
        import httpx as _hx
        rows, ok = [], 0
        async with _hx.AsyncClient(timeout=20) as c:
            for text, truth in auto.DATA["test"]:
                t = time.time(); cat, score = await auto.classify(c, cfgm, text); ms = int((time.time() - t) * 1000)
                ok += cat == truth; rows.append({"text": text[:70], "expected": truth, "got": cat, "ms": ms})
        ms_sorted = sorted(r["ms"] for r in rows)
        return {"accuracy": round(ok / len(rows), 3), "n": len(rows), "median_ms": ms_sorted[len(ms_sorted) // 2], "rows": rows}

    @app.get("/api/auto/decider", dependencies=[Depends(authed)])
    def auto_decider():
        """Which model would judge requests in mode "klug" right now (only loaded models count)."""
        from . import auto
        t = auto.decision_target(engine, engine.s("decision_model"))
        return {"model": t[0] if t else None}

    @app.post("/api/auto/try", dependencies=[Depends(authed)])
    async def auto_try(body: dict):
        """Dry run: what `auto` would pick for this text, with the reason. Remembers nothing, sends nothing to the chosen model."""
        from . import auto
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "Bitte einen Text eingeben")
        return await auto.decide(engine, {"messages": [{"role": "user", "content": text[:8000]}]}, dry=True)

    @app.post("/api/privacy/try", dependencies=[Depends(authed)])
    async def privacy_try(body: dict):
        """Would this text stay in the house? Rules first, then a loaded decision model. Sends the text nowhere else."""
        from . import privacy
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "Bitte einen Text eingeben")
        return await privacy.check(engine, {"messages": [{"role": "user", "content": text[:20000]}]})

    @app.get("/api/privacy/categories", dependencies=[Depends(authed)])
    async def privacy_categories():
        from . import privacy
        return {"categories": [{"key": k, "label": v[0], "hint": v[1]} for k, v in privacy.CATEGORIES.items()], "settings": privacy.settings(engine)}

    @app.post("/internal/decide", dependencies=[Depends(internal)])
    async def internal_decide(body: dict):
        from . import auto
        cands = None
        if body.get("alias"):
            a = db.one("SELECT models FROM aliases WHERE name=?", (body["alias"],))
            cands = json.loads(a["models"]) if a else None
        return await auto.decide(engine, body, dry=bool(body.get("dry")), candidates=cands)

    @app.post("/internal/toolfilter", dependencies=[Depends(internal)])
    async def internal_toolfilter(body: dict):
        """#5: which of the request's tools fit the question (keys with the tool filter on). No embedding model -> keep all."""
        from . import toolfilter
        tools = body.get("tools") or []
        emb = engine.s("decision_embedding")
        if not emb or not emb.get("model") or not emb.get("base_url"):
            return {"keep": list(range(len(tools))), "of": len(tools), "note": "kein Embedding-Modell eingestellt"}
        try:
            return await toolfilter.select(engine.http, emb, str(body.get("query") or ""), tools, int(toolfilter.opts(engine)["top_k"]), body.get("used") or [])
        except Exception as ex:
            return {"keep": list(range(len(tools))), "of": len(tools), "note": f"Embedding nicht erreichbar ({type(ex).__name__})"}

    @app.post("/internal/admit", dependencies=[Depends(internal)])
    async def internal_admit(body: dict):          # async on purpose: runs on the event loop, one at a time, so no two admits hand out the same slot
        """Waiting room: may this chat request be sent now? -> {go, device?, model?, note?} or {go: false, pos, target}"""
        return engine.waitroom.admit(body)

    @app.post("/internal/leave", dependencies=[Depends(internal)])
    async def internal_leave(body: dict):
        engine.waitroom.leave(str(body.get("id") or ""))
        return {"ok": True}

    @app.post("/internal/flow", dependencies=[Depends(internal)])
    async def internal_flow(body: dict):             # async: flow events and admits must not change the flow from two threads at once
        from . import calllog
        if body.get("kind") == "start":
            app_ = calllog.detect_app(body.get("ua", ""), body.get("tag", ""), engine.s("app_patterns", None) or calllog.DEFAULT_APP_PATTERNS, body.get("key_alias", ""))
            body["client"] = calllog.client_label(db, body.get("ip", ""), app_) if body.get("ip") else (body.get("key_alias") or "client")
        engine.flow.event(body)
        if body.get("kind") == "end":
            engine.ondemand.end(str(body.get("id") or ""))
            req = engine.flow.reqs.get(str(body.get("id") or "")) or {}
            big = "" if body.get("ok") else engine.too_big(body.get("device", ""), body.get("model", ""), req.get("chars"))
            if not body.get("ok") and int(req.get("chars") or 0) > 1_000_000:
                log.info(json.dumps({"event": "big_request_failed", "device": body.get("device", ""), "model": body.get("model", ""), "chars": req.get("chars"), "too_big": bool(big)}))
            if big:
                body["error"] = f"{(body.get('error') or '').strip()} · {big}"          # shown in the statistics, the model is not locked
            else:
                engine.report_result(body.get("device", ""), body.get("model", ""), bool(body.get("ok")), body.get("error", ""))
            if not body.get("ok") and "failed to load" in str(body.get("error") or "").lower() and body.get("device") and engine.s("load_retry", True) is not False:
                import asyncio
                from . import auto
                t = asyncio.create_task(auto.retry_small_context(engine, body["device"], body.get("model", "")))   # in the background: the request has already failed over
                auto._BG_TASKS.add(t); t.add_done_callback(auto._BG_TASKS.discard)
            r = engine.flow.reqs.get(body["id"])
            if r:
                try:
                    calllog.record(engine, r, body)
                except Exception:
                    log.exception("could not record call")
        engine.bus.publish("flow", engine.flow.snapshot())
        return {"ok": True}

    @app.get("/api/flow", dependencies=[Depends(authed)])
    def get_flow():
        return engine.flow.snapshot()

    # ---- speech servers that start only on demand (melli/ondemand.py) ----
    @app.post("/internal/ondemand", dependencies=[Depends(internal)])
    async def internal_ondemand(body: dict):
        """The hook asks before a speech request goes out: start the stopped container and wait until it answers."""
        return await engine.ondemand.ensure(str(body.get("model") or ""), str(body.get("id") or ""))

    @app.get("/api/ondemand", dependencies=[Depends(authed)])
    def ondemand_list():
        od = engine.ondemand
        rows = db.q("""SELECT e.id, e.server_type, e.port, e.status, d.display_name, d.ssh_user FROM endpoints e JOIN devices d ON d.id=e.device_id
                       WHERE d.state='active' AND e.server_type IN ('whisper','tts') ORDER BY d.display_name, e.port""")
        now = time.time()
        out = []
        for r in rows:
            c = od.conf(r["id"])
            auto = bool((c or {}).get("autostop", True))       # per service; on unless switched off for this one
            lu = od.last_used.get(r["id"])
            out.append({"endpoint_id": r["id"], "device": r["display_name"], "type": r["server_type"], "port": r["port"], "status": r["status"],
                        "ssh": bool(r["ssh_user"]), "enabled": bool(c), "container": (c or {}).get("container", ""),
                        "idle_min": (c or {}).get("idle_min", 10), "state": od.state.get(r["id"], ""), "autostop": auto,
                        "last_container": od.last_container(r["id"]),
                        "idle_left_s": max(0, int(c["idle_min"] * 60 - (now - lu))) if c and lu and r["status"] == "online" and auto else None})
        return out

    @app.put("/api/ondemand/{eid}/autostop", dependencies=[Depends(authed)])
    async def ondemand_autostop(eid: int, body: dict):
        """The per-service switch: Melli stops this speech container when idle only while it is on."""
        on = bool(body.get("enabled", True))
        try:
            engine.ondemand.set_autostop(eid, on)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        log.info(json.dumps({"event": "ondemand_autostop", "endpoint": eid, "enabled": on}))
        return {"ok": True, "autostop": on}

    @app.put("/api/ondemand/{eid}", dependencies=[Depends(authed)])
    async def ondemand_put(eid: int, body: dict):
        e = db.one("SELECT e.*, d.ssh_user FROM endpoints e JOIN devices d ON d.id=e.device_id WHERE e.id=?", (eid,))
        if not e or e["server_type"] not in ("whisper", "tts"):
            raise HTTPException(404, "Sprachdienst nicht gefunden")
        if not body.get("enabled"):
            engine.ondemand.configure(eid, None)
            db.log(e["device_id"], "ondemand-off", "")
            return {"ok": True, "note": "Läuft wieder dauerhaft, wenn du ihn startest. Melli stoppt ihn nicht mehr."}
        ssh_on()                                        # F22.7: switching on means Melli starts/stops it over SSH
        if not e["ssh_user"]:
            raise HTTPException(400, "Dafür braucht Melli SSH-Zugang zu diesem Rechner (Einstellungen → SSH einrichten).")
        name = str(body.get("container") or "").strip()
        if not name:                                     # find the container that publishes this port
            d = db.one("SELECT * FROM devices WHERE id=?", (e["device_id"],))
            try:
                # two plain commands, no shell pipes: that also works on Windows targets.
                # the configured port bindings, not `--filter publish`: that one only sees running containers
                ids = (await ssh.run(cfg, d, "docker ps -aq", timeout=20))["stdout"].split()
                res = await ssh.run(cfg, d, 'docker inspect --format "{{.Name}} {{json .HostConfig.PortBindings}}" ' + " ".join(ids), timeout=30) if ids else {"stdout": ""}
            except Exception as ex:
                raise HTTPException(502, f"{d['display_name']}: SSH nicht erreichbar ({type(ex).__name__}).")
            names = engine.ondemand.containers_on_port(res["stdout"], int(e["port"]))
            if len(names) != 1:
                raise HTTPException(400, f"Kein eindeutiger Docker-Container auf Port {e['port']} gefunden" + (f" ({', '.join(names)})" if names else "") + ". Bitte den Namen eintragen.")
            name = names[0]
        try:
            engine.ondemand.configure(eid, name, body.get("idle_min", 10))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        db.log(e["device_id"], "ondemand-on", f"{name}, {body.get('idle_min', 10)} min")
        sync.dirty.set()
        return {"ok": True, "container": name}

    @app.post("/internal/log", dependencies=[Depends(internal)])
    def internal_log(body: dict):
        db.x("INSERT INTO requests(ts,model,device,reason,external) VALUES(?,?,?,?,?)",
             (time.time(), body.get("model", ""), body.get("device", ""), body.get("reason", ""), int(bool(body.get("external")))))
        engine.bus.publish("request", {"model": body.get("model"), "device": body.get("device")})
        return {"ok": True}

    # ---- F9 external providers (keys are write-only: never returned) ----
    @app.get("/api/externals", dependencies=[Depends(authed)])
    def list_externals():
        return [{**x, "has_key": True} for x in db.q("SELECT * FROM externals")]

    @app.put("/api/externals/{name:path}", dependencies=[Depends(authed)])
    def put_external(name: str, body: dict):
        rule = body.get("rule", "lokal-sonst-extern")
        if rule not in ("lokal", "lokal-sonst-extern", "extern"):
            raise HTTPException(400, "bad rule")
        if body.get("api_key"):
            save_secret(cfg, name, body["api_key"])
        db.x("INSERT INTO externals(name,litellm_model,api_base,rule,enabled) VALUES(?,?,?,?,1) ON CONFLICT(name) DO UPDATE SET litellm_model=excluded.litellm_model, api_base=excluded.api_base, rule=excluded.rule, enabled=1",
             (name, body["litellm_model"], body.get("api_base", ""), rule))
        engine.changed()
        return {"ok": True}

    @app.delete("/api/externals/{name:path}", dependencies=[Depends(authed)])
    def del_external(name: str):
        db.x("DELETE FROM externals WHERE name=?", (name,)); engine.changed(); return {"ok": True}

    @app.post("/api/keys", dependencies=[Depends(authed)])
    async def make_key(body: dict):
        """Per-client key (N5); local_only keys never leave the home network (F9.6). profile "kind": a child's key (#5, profiles.py)."""
        kb = profiles.key_body(body)
        r = await sync.http.post(f"{cfg['litellm_url']}/key/generate", headers=sync.headers(), json=kb)
        if r.status_code >= 300:
            raise HTTPException(502, r.text[:200])
        if kb["metadata"].get("profile"):
            db.log(None, "key-made", f"{kb['key_alias']} ({kb['metadata']['profile']})")
        return {"key": r.json()["key"], "local_only": bool(kb["metadata"].get("local_only")), **profiles.describe(kb["metadata"])}

    # ---- MCP gateway (LiteLLM's built-in one; Melli only manages the list) ----
    import re as _re

    async def _mcp(method: str, path: str, **kw):
        r = await sync.http.request(method, f"{cfg['litellm_url']}{path}", headers=sync.headers(), timeout=30.0, **kw)
        if r.status_code >= 300:
            raise HTTPException(502, f"LiteLLM: {r.text[:200]}")
        return r.json() if r.content else {}

    MCP_PRESETS = [
        {"key": "homeassistant", "name": "Home Assistant", "transport": "http", "url": "http://127.0.0.1:8123/api/mcp", "needs_token": True, "detect": "http://127.0.0.1:8123/mcp_server/sse",
         "hint": "In Home Assistant die Integration „Model Context Protocol Server“ aktivieren. Als Schlüssel einen langlebigen Zugriffstoken (Profil → Sicherheit) eintragen. Ältere Versionen: Adresse …/mcp_server/sse mit Art „sse“."},
        {"key": "eigener", "name": "Eigener MCP-Server", "transport": "http", "url": "", "needs_token": False, "detect": "",
         "hint": "Adresse eines MCP-Servers mit HTTP oder SSE. Ein Server, der nur lokal als Programm läuft (stdio), braucht erst einen kleinen HTTP-Wrapper, zum Beispiel in einem Container."}]

    @app.get("/api/mcp", dependencies=[Depends(authed)])
    async def mcp_list(request: Request):
        try:
            await app.state.ensure_access()        # #5: servers move from allow_all_keys to the group "melli-alle" (once)
        except Exception:
            pass
        servers = await _mcp("GET", "/v1/mcp/server")
        try:
            health = {h["server_id"]: h.get("status") for h in await _mcp("GET", "/v1/mcp/server/health")}
        except HTTPException:
            health = {}
        try:
            tools = (await _mcp("GET", "/v1/mcp/tools")).get("tools", [])
        except HTTPException:
            tools = []
        out = []
        for sv in servers:
            name = sv.get("alias") or sv.get("server_name") or ""
            mine = [t for t in tools if (t.get("name") or "").startswith(name + "-")]
            out.append({"id": sv["server_id"], "name": name, "url": sv.get("url") or "", "transport": sv.get("transport"), "auth": sv.get("auth_type") or "none",
                        "status": health.get(sv["server_id"]) or "unknown", "tools": [{"name": t["name"], "description": (t.get("description") or "")[:140]} for t in mine],
                        "allowed_tools": sv.get("allowed_tools") or []})
        host = (request.headers.get("host") or "").rsplit(":", 1)[0] or "localhost"
        return {"servers": sorted(out, key=lambda x: x["name"]), "gateway": {"url": f"http://{host}:4000/mcp"}}

    # Ready-made servers Melli can start itself (a Python MCP server wrapped by mcp-proxy in a small container on a machine with Docker + SSH).
    MCP_CATALOG = [
        {"key": "time", "name": "Uhrzeit und Zeitzonen", "port": 9201, "pip": "mcp-server-time", "cmd": "mcp-server-time --local-timezone=Europe/Berlin",
         "text": "Aktuelle Uhrzeit und Umrechnung zwischen Zeitzonen. Modelle wissen sonst nicht, wie spät es ist."},
        {"key": "fetch", "name": "Webseiten lesen", "port": 9202, "pip": "mcp-server-fetch", "cmd": "mcp-server-fetch",
         "text": "Holt eine Webseite und gibt den Text an das Modell. Die Anfrage geht von diesem Rechner ins Internet."},
        {"key": "searxng", "name": "Websuche (eigene Suchmaschine)", "port": 9211, "special": "searxng",
         "text": "Startet SearXNG, eine eigene Suchmaschine, dazu das Werkzeug „Websuche“ für alle Tools und die Suche von LiteLLM (/v1/search). Die Suchbegriffe gehen von diesem Rechner an Suchmaschinen wie DuckDuckGo, ohne Konto und ohne Werbeprofil."}]

    def _launched() -> dict:
        return db.get("mcp_launched", {}) or {}

    @app.get("/api/mcp/catalog", dependencies=[Depends(authed)])
    async def mcp_catalog():
        run = _launched()
        try:
            from .main import _local_ipv4
            mine = set(_local_ipv4())
        except Exception:
            mine = set()
        hosts = [{"id": d["id"], "name": d["display_name"], "pool_host": d["last_ip"] in mine} for d in db.q("SELECT id,display_name,last_ip FROM devices WHERE state='active' AND ssh_user IS NOT NULL AND ssh_user!=''")]
        hosts.sort(key=lambda h: (not h["pool_host"], h["name"]))      # the machine Melli itself runs on has Docker and SSH, it is the safe default
        return {"entries": [{**{k: v for k, v in c.items() if k not in ("pip", "cmd")}, "running": next((r for r in run.values() if r.get("key") == c["key"]), None) is not None} for c in MCP_CATALOG],
                "hosts": hosts, "ideas": [
                    {"name": "Home Assistant", "text": "Geräte und Szenen steuern: oben unter „Server hinzufügen“ (braucht einen Zugriffstoken)."},
                    {"name": "Context7 (Fremddienst)", "text": "Aktuelle Programmierdokumentation. Läuft bei einem Anbieter im Internet, deine Suchbegriffe verlassen also dein Netz."}]}

    @app.post("/api/mcp/launch", dependencies=[Depends(authed), Depends(ssh_on)])
    async def mcp_launch(body: dict):
        c = next((x for x in MCP_CATALOG if x["key"] == body.get("key")), None)
        d = db.one("SELECT * FROM devices WHERE id=?", (body.get("device_id"),))
        if not c:
            raise HTTPException(404, "unknown catalog entry")
        if not d or not d["ssh_user"] or d["state"] != "active":
            raise HTTPException(400, "Maschine mit SSH-Zugang wählen")
        if any(r.get("key") == c["key"] for r in _launched().values()):
            raise HTTPException(409, "läuft schon")
        if c.get("special") == "searxng":
            return await _launch_searxng(d)
        name = "melli-mcp-" + c["key"]
        host = d["last_ip"]
        cmd = (f"docker rm -f {name} >/dev/null 2>&1; docker run -d --name {name} --restart unless-stopped -p {c['port']}:8080 --memory 300m python:3.12-slim "
               f"sh -c \"pip install -q mcp-proxy {c['pip']} && exec mcp-proxy --host 0.0.0.0 --port 8080 --allowed-host {host}:{c['port']} --allowed-host {host} -- {c['cmd']}\"")
        try:
            res = await ssh.run(cfg, d, cmd, timeout=240)
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except OSError as ex:
            raise HTTPException(502, f"{d['display_name']}: SSH nicht erreichbar ({type(ex).__name__}). Dort ist SSH nicht eingerichtet oder der Rechner ist aus. Wähle den Pool-Rechner oder richte SSH ein.")
        except Exception as ex:
            raise HTTPException(502, f"ssh failed: {type(ex).__name__}: {ex}")
        if res["exit"] != 0:
            raise HTTPException(502, "docker: " + (res["stderr"] or res["stdout"])[-200:])
        sv = await _mcp("POST", "/v1/mcp/server", json={"server_name": c["key"], "alias": c["key"], "transport": "http", "url": f"http://{host}:{c['port']}/mcp", "auth_type": "none", **profiles.SERVER_OPEN, "description": c["text"]})
        run = _launched(); run[sv["server_id"]] = {"key": c["key"], "device_id": d["id"], "container": name}; db.put("mcp_launched", run)
        db.log(d["id"], "mcp-started", c["key"])
        return {"id": sv["server_id"], "note": "Der Server braucht etwa eine halbe Minute zum Starten, dann steht er als erreichbar da."}

    async def _docker(d, cmd: str, timeout: int):
        try:
            res = await ssh.run(cfg, d, cmd, timeout=timeout)
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except OSError as ex:
            raise HTTPException(502, f"{d['display_name']}: SSH nicht erreichbar ({type(ex).__name__}). Dort ist SSH nicht eingerichtet oder der Rechner ist aus. Wähle den Pool-Rechner oder richte SSH ein.")
        except Exception as ex:
            raise HTTPException(502, f"ssh failed: {type(ex).__name__}: {ex}")
        if res["exit"] != 0:
            raise HTTPException(502, "docker: " + (res["stderr"] or res["stdout"])[-200:])
        return res

    async def _launch_searxng(d):
        """#5: SearXNG + MCP wrapper + LiteLLM search tool, see searxng.py. Checked with a real JSON search before anything is registered."""
        from . import searxng as sx
        host = d["last_ip"]
        await _docker(d, sx.start_cmd(), 300)
        ok, why = await sx.ready(engine.http, host)
        if not ok:
            raise HTTPException(502, f"SearXNG wurde gestartet, beantwortet aber keine Suche: {why}. Container „{sx.CONTAINER}“ auf {d['display_name']} ansehen.")
        await _docker(d, _container_cmd(sx.MCP_CONTAINER, sx.MCP_PORT, host, "npm", ["npx", "-y", sx.MCP_PACKAGE], {"SEARXNG_URL": sx.base_url(host)}), 300)
        sv = await _mcp("POST", "/v1/mcp/server", json={"server_name": "searxng", "alias": "searxng", "transport": "http", "url": f"http://{host}:{sx.MCP_PORT}/mcp", "auth_type": "none",
                                                         **profiles.SERVER_OPEN, "description": "Websuche über die eigene Suchmaschine (SearXNG)"})
        tool_id, extra = None, ""
        try:
            tool_id = (await _mcp("POST", "/search_tools", json=sx.search_tool_spec(host))).get("search_tool_id")
        except HTTPException:
            extra = " Die Suche über /v1/search kennt diese LiteLLM-Version noch nicht, das Werkzeug „Websuche“ geht trotzdem."
        run = _launched(); run[sv["server_id"]] = {"key": "searxng", "device_id": d["id"], "container": f"{sx.MCP_CONTAINER} {sx.CONTAINER}", "port": sx.MCP_PORT, "search_tool_id": tool_id}
        db.put("mcp_launched", run)
        db.log(d["id"], "mcp-started", "searxng")
        return {"id": sv["server_id"], "note": "Suchmaschine läuft. Das Werkzeug „Websuche“ startet noch (beim ersten Mal 1–2 Minuten)." + extra}

    # ---- search the official MCP registry and install from it ----
    REGISTRY = "https://registry.modelcontextprotocol.io/v0/servers"

    def _slug(name: str) -> str:
        return _re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")[:40] or "server"

    @app.get("/api/mcp/registry", dependencies=[Depends(authed)])
    async def mcp_registry(q: str = "", cursor: str = "", online: bool = False):
        """Search the official registry. By default only servers that run locally (npm / Python packages); online services only on request."""
        out, nxt, seen = [], cursor, set()
        for _ in range(6 if not online else 1):                  # local packages are a minority: read a few pages until there are enough
            params = {"limit": 30, **({"search": q} if q else {}), **({"cursor": nxt} if nxt else {})}
            try:
                r = await sync.http.get(REGISTRY, params=params, timeout=20.0)
                r.raise_for_status(); data = r.json()
            except Exception as ex:
                raise HTTPException(502, f"Registry nicht erreichbar: {type(ex).__name__}")
            for item in data.get("servers", []):
                sv = item.get("server") or {}
                if sv.get("name") in seen:
                    continue
                seen.add(sv.get("name"))
                remotes = [] if not online else [{"url": x["url"], "type": x.get("type"), "headers": [{"name": h["name"], "description": h.get("description", ""), "secret": bool(h.get("isSecret")), "required": bool(h.get("isRequired"))} for h in x.get("headers", [])]}
                                                  for x in sv.get("remotes", []) if x.get("type") in ("streamable-http", "sse") and not _re.search(r"\{[a-zA-Z_]+\}", x.get("url", ""))]
                pkgs = []
                for pk in sv.get("packages", []):
                    if pk.get("registryType") in ("npm", "pypi") and (pk.get("transport") or {}).get("type") == "stdio":
                        vals = lambda arr: [a["value"] for a in (arr or []) if a.get("type") == "positional" and a.get("value")]
                        pkgs.append({"kind": pk["registryType"], "identifier": pk["identifier"], "version": pk.get("version") or "",
                                     "runtime_args": vals(pk.get("runtimeArguments")), "package_args": vals(pk.get("packageArguments")),
                                     "env": [{"name": e["name"], "description": e.get("description", ""), "secret": bool(e.get("isSecret")), "required": bool(e.get("isRequired")), "default": e.get("default", "")} for e in pk.get("environmentVariables", [])]})
                if not online and not pkgs:
                    continue                                    # local-only: skip anything that cannot run here
                out.append({"id": sv.get("name", ""), "title": sv.get("title") or sv.get("name", ""), "description": sv.get("description", ""), "website": sv.get("websiteUrl") or (sv.get("repository") or {}).get("url", ""),
                            "remotes": remotes, "packages": pkgs})
            nxt = (data.get("metadata") or {}).get("nextCursor", "")
            if len(out) >= 10 or not nxt:
                break
        return {"servers": out, "next": nxt}

    def _container_cmd(name: str, port: int, host: str, kind: str, tokens: list[str], env: dict) -> str:
        import shlex
        envf = " ".join(f"-e {shlex.quote(k + '=' + v)}" for k, v in env.items())
        if kind == "pypi":
            image = "python:3.12-slim"
            inner = (f"pip install -q mcp-proxy uv && exec mcp-proxy --host 0.0.0.0 --port 8080 --allowed-host {host}:{port} --allowed-host {host} -- "
                     + " ".join(shlex.quote(t) for t in tokens))
        else:
            image = "node:22-slim"
            inner = ("exec npx -y supergateway --stdio " + shlex.quote(" ".join(shlex.quote(t) for t in tokens)) + " --outputTransport streamableHttp --port 8080 --host 0.0.0.0 --stateful")
        return (f"docker rm -f {name} >/dev/null 2>&1; docker run -d --name {name} --restart unless-stopped -p {port}:8080 --memory 400m {envf} {image} sh -c {shlex.quote(inner)}")

    @app.post("/api/mcp/install", dependencies=[Depends(authed), Depends(ssh_on)])
    async def mcp_install(body: dict):
        """Install something found in the registry. remote: register the URL. package: run it in a container on the chosen machine and register that."""
        name = _slug(str(body.get("name", "")))
        env = {str(k): str(v) for k, v in (body.get("env") or {}).items() if str(v) != ""}
        if body.get("kind") == "remote":
            hdrs = {str(k): str(v) for k, v in (body.get("headers") or {}).items() if str(v) != ""}
            sv = await _mcp("POST", "/v1/mcp/server", json={**_mcp_body({"name": name, "url": body.get("url", ""), "transport": "sse" if body.get("remote_type") == "sse" else "http"}, True), **({"static_headers": hdrs} if hdrs else {})})
            db.log(None, "mcp-added", name)
            return {"id": sv["server_id"]}
        if body.get("kind") not in ("npm", "pypi"):
            raise HTTPException(400, "unknown kind")
        d = db.one("SELECT * FROM devices WHERE id=?", (body.get("device_id"),))
        if not d or not d["ssh_user"] or d["state"] != "active":
            raise HTTPException(400, "Maschine mit SSH-Zugang wählen")
        run = _launched()
        if any(r.get("key") == name for r in run.values()):
            raise HTTPException(409, "läuft schon")
        pk = body.get("package") or {}
        ident = str(pk.get("identifier", ""))
        if not _re.match(r"^[A-Za-z0-9@/._~=-]+$", ident):
            raise HTTPException(400, "ungültiger Paketname")
        spec = ident + (("@" if body["kind"] == "npm" else "==") + str(pk["version"]) if pk.get("version") else "")
        rt = [str(x) for x in pk.get("runtime_args") or []]; pa = [str(x) for x in pk.get("package_args") or []]
        tokens = (["npx"] + (rt or ["-y"]) + [spec] + pa) if body["kind"] == "npm" else (["uvx"] + rt + [spec] + pa)
        port = next(p for p in range(9300, 9400) if p not in {r.get("port") for r in run.values()})
        cname = "melli-mcp-" + name
        cmd = _container_cmd(cname, port, d["last_ip"], body["kind"], tokens, env)
        try:
            res = await ssh.run(cfg, d, cmd, timeout=300)
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except OSError as ex:
            raise HTTPException(502, f"{d['display_name']}: SSH nicht erreichbar ({type(ex).__name__}). Dort ist SSH nicht eingerichtet oder der Rechner ist aus. Wähle den Pool-Rechner oder richte SSH ein.")
        except Exception as ex:
            raise HTTPException(502, f"ssh failed: {type(ex).__name__}: {ex}")
        if res["exit"] != 0:
            raise HTTPException(502, "docker: " + (res["stderr"] or res["stdout"])[-200:])
        sv = await _mcp("POST", "/v1/mcp/server", json={"server_name": name, "alias": name, "transport": "http", "url": f"http://{d['last_ip']}:{port}/mcp", "auth_type": "none", **profiles.SERVER_OPEN, "description": str(body.get("description", ""))[:300]})
        run[sv["server_id"]] = {"key": name, "device_id": d["id"], "container": cname, "port": port}; db.put("mcp_launched", run)
        db.log(d["id"], "mcp-started", name)
        return {"id": sv["server_id"], "note": "Der Server startet gerade (bis zu 1–2 Minuten beim ersten Mal) und steht dann als erreichbar da."}

    @app.get("/api/mcp/presets", dependencies=[Depends(authed)])
    async def mcp_presets():
        out = []
        for p in MCP_PRESETS:
            found = None
            if p["detect"]:
                try:
                    r = await engine.http.get(p["detect"], timeout=2.0)
                    found = r.status_code in (200, 401, 403, 405)
                except Exception:
                    found = False
            out.append({**{k: v for k, v in p.items() if k != "detect"}, "found": found})
        return out

    def _mcp_body(body: dict, create: bool):
        name = _re.sub(r"[^a-z0-9_]+", "_", str(body.get("name", "")).strip().lower()).strip("_")
        if create and not name:
            raise HTTPException(400, "Name fehlt")
        url = str(body.get("url", "")).strip()
        if create and not _re.match(r"^https?://", url):
            raise HTTPException(400, "Adresse muss mit http:// oder https:// beginnen")
        if body.get("transport", "http") not in ("http", "sse"):
            raise HTTPException(400, "Art: http oder sse")
        out = {"transport": body.get("transport", "http"), **profiles.SERVER_OPEN}
        if name: out.update(server_name=name, alias=name)
        if url: out["url"] = url
        tok = body.get("token")
        if tok:
            out.update(auth_type="bearer_token", credentials={"auth_value": tok})
        elif create:
            out["auth_type"] = "none"
        if body.get("allowed_tools") is not None:
            out["allowed_tools"] = list(body["allowed_tools"])
        return out

    def _keep_ha_token(body: dict):
        """The Home Assistant MCP token also opens HA's REST API: keep a copy for the plug readings (LiteLLM does not give it back)."""
        from .hass import looks_like_ha
        if body.get("token") and looks_like_ha(str(body.get("name", "")), str(body.get("url", ""))):
            save_secret(cfg, HA_SECRET, str(body["token"]).strip())
            hass._mcp_base["t"] = 0.0

    @app.post("/api/mcp", dependencies=[Depends(authed)])
    async def mcp_create(body: dict):
        sv = await _mcp("POST", "/v1/mcp/server", json=_mcp_body(body, True))
        _keep_ha_token(body)
        db.log(None, "mcp-added", sv.get("alias") or sv.get("server_name") or "")
        return {"id": sv["server_id"]}

    @app.put("/api/mcp/{sid}", dependencies=[Depends(authed)])
    async def mcp_update(sid: str, body: dict):
        await _mcp("PUT", "/v1/mcp/server", json={**_mcp_body(body, False), "server_id": sid})
        _keep_ha_token(body)
        return {"ok": True}

    @app.delete("/api/mcp/{sid}", dependencies=[Depends(authed)])
    async def mcp_delete(sid: str):
        if sid in _launched():
            ssh_on()                                          # F22.7: its container could not be removed, Melli would forget it
        await _mcp("DELETE", f"/v1/mcp/server/{sid}")
        run = _launched(); info = run.pop(sid, None)
        if info and info.get("search_tool_id"):
            try:
                await _mcp("DELETE", f"/search_tools/{info['search_tool_id']}")
            except HTTPException:
                pass
        if info:                                              # started by Melli: stop its container too
            d = db.one("SELECT * FROM devices WHERE id=?", (info["device_id"],))
            try:
                if d: await ssh.run(cfg, d, f"docker rm -f {info['container']}", timeout=60)
            except Exception:
                pass
            db.put("mcp_launched", run)
        db.log(None, "mcp-removed", sid[:8])
        return {"ok": True}

    # ---- Hermes Agent as a pool service (one container on the pool machine) ----
    from . import hermes as hm
    from .litellm_sync import load_secrets

    def _hermes_dev(did=None):
        st = db.get("hermes", {}) or {}
        d = db.one("SELECT * FROM devices WHERE id=?", (did if did is not None else st.get("device_id"),))
        if not d or not d["ssh_user"] or d["state"] != "active":
            raise HTTPException(400, "Maschine mit SSH-Zugang wählen")
        return d

    async def _hermes_ssh(d, command, timeout=60, input=None):
        try:
            res = await ssh.run(cfg, d, command, timeout=timeout, input=input)
        except PermissionError as ex:
            raise HTTPException(409, str(ex))
        except OSError as ex:
            raise HTTPException(502, f"{d['display_name']}: SSH nicht erreichbar ({type(ex).__name__}).")
        except asyncio.TimeoutError:
            raise HTTPException(504, f"{d['display_name']}: hat zu lange gebraucht. Beim ersten Mal lädt Docker gut 3 GB, dann einfach noch einmal versuchen.")
        if res["exit"] != 0:
            raise HTTPException(502, "docker: " + (res["stderr"] or res["stdout"])[-300:])
        return res

    @app.get("/api/hermes", dependencies=[Depends(authed)])
    async def hermes_get():
        st = db.get("hermes", {}) or {}
        out = {"set_up": bool(st.get("device_id")), "ports": {"dashboard": hm.DASH_PORT, "api": hm.API_PORT}, "memory_limit": hm.MEMORY, "image": hm.IMAGE}
        if not out["set_up"]:
            return out
        d = db.one("SELECT * FROM devices WHERE id=?", (st["device_id"],))
        out.update(device={"id": st["device_id"], "name": d["display_name"] if d else "?", "ip": d["last_ip"] if d else ""}, username=st.get("username", ""))
        try:
            res = await ssh.run(cfg, d, hm.status_cmd(), timeout=20)
            out.update(hm.parse_status(res["stdout"]))
        except Exception as ex:
            out.update(state="unknown", memory="", error=f"SSH: {type(ex).__name__}")
        if d and out.get("state") == "running":
            try:
                r = await sync.http.get(f"http://{d['last_ip']}:{hm.API_PORT}/health", timeout=3.0)
                out["api_ok"] = r.status_code == 200
            except Exception:
                out["api_ok"] = False
        return out

    @app.post("/api/hermes/start", dependencies=[Depends(authed), Depends(ssh_on)])
    async def hermes_start(body: dict):
        """First start: own LiteLLM key, config pointing at the pool, dashboard sign-in the user typed."""
        if (db.get("hermes", {}) or {}).get("device_id"):
            raise HTTPException(409, "Hermes ist schon eingerichtet")
        d = _hermes_dev(body.get("device_id"))
        user, pw = str(body.get("username", "")).strip(), str(body.get("password", ""))
        if not hm.USER_RE.match(user):
            raise HTTPException(400, "Benutzername: nur Buchstaben, Ziffern, Punkt, Strich")
        if len(pw) < 10 or any(c in pw for c in "\n\r\0"):
            raise HTTPException(400, "Passwort: mindestens 10 Zeichen")
        r = await sync.http.post(f"{cfg['litellm_url']}/key/generate", headers=sync.headers(), json={"key_alias": "hermes", "metadata": {"created_by": "melli", "hermes": True}, "object_permission": dict(profiles.FULL)})
        if r.status_code >= 300:
            raise HTTPException(502, "LiteLLM: " + r.text[:150])
        key, api_key = r.json()["key"], secrets.token_hex(24)
        env = {"MELLI_API_KEY": key, "API_SERVER_ENABLED": "true", "API_SERVER_HOST": "0.0.0.0", "API_SERVER_PORT": str(hm.API_PORT), "API_SERVER_KEY": api_key,
               "API_SERVER_MODEL_NAME": "hermes", "HERMES_DASHBOARD": "1", "HERMES_DASHBOARD_HOST": "0.0.0.0", "HERMES_DASHBOARD_PORT": str(hm.DASH_PORT),
               "HERMES_DASHBOARD_BASIC_AUTH_USERNAME": user, "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD": pw, "HERMES_DASHBOARD_BASIC_AUTH_SECRET": secrets.token_hex(32)}
        try:
            await _hermes_ssh(d, "sh -s", timeout=600, input=hm.start_script(f"http://{d['last_ip']}:4000", env))
        except HTTPException:
            await sync.http.post(f"{cfg['litellm_url']}/key/delete", headers=sync.headers(), json={"keys": [key]})   # no orphan key when the start failed
            raise
        save_secret(cfg, "hermes-litellm-key", key); save_secret(cfg, "hermes-api-key", api_key)
        db.put("hermes", {"device_id": d["id"], "username": user, "started": time.time()})
        db.log(d["id"], "hermes-started", "")
        return {"ok": True, "note": "Hermes startet (beim ersten Mal 1–2 Minuten). Danach unter „Hermes öffnen“ mit deinem Benutzernamen anmelden."}

    @app.post("/api/hermes/{action}", dependencies=[Depends(authed), Depends(ssh_on)])
    async def hermes_action(action: str):
        cmds = {"stop": (hm.stop_cmd(), None, 60), "resume": (hm.resume_cmd(), None, 60), "update": ("sh -s", hm.update_script(), 600)}
        if action not in cmds:
            raise HTTPException(404, "unknown action")
        d = _hermes_dev()
        cmd, inp, to = cmds[action]
        await _hermes_ssh(d, cmd, timeout=to, input=inp)
        db.log(d["id"], "hermes-" + action, "")
        return {"ok": True}

    @app.get("/api/hermes/api-key", dependencies=[Depends(authed)])
    def hermes_api_key():
        """Only on an explicit click: the key Open WebUI or another chat app needs to talk to Hermes."""
        k = load_secrets(cfg).get("hermes-api-key")
        if not k:
            raise HTTPException(404, "Hermes ist nicht eingerichtet")
        return {"key": k}

    @app.delete("/api/hermes", dependencies=[Depends(authed), Depends(ssh_on)])
    async def hermes_remove():
        d = _hermes_dev()
        await _hermes_ssh(d, hm.remove_cmd(), timeout=60)
        key = load_secrets(cfg).get("hermes-litellm-key")
        if key:
            await sync.http.post(f"{cfg['litellm_url']}/key/delete", headers=sync.headers(), json={"keys": [key]})
        save_secret(cfg, "hermes-litellm-key", ""); save_secret(cfg, "hermes-api-key", "")
        db.put("hermes", {})
        db.log(d["id"], "hermes-removed", "")
        return {"ok": True, "note": "Hermes ist entfernt. Sein Gedächtnis liegt weiter im Ordner melli-hermes auf der Maschine, ein neuer Start macht dort weiter."}

    # ---- F16 Stinson ----
    from . import stinson as sti

    def signed_post(p, path, payload):
        body = json.dumps(payload).encode(); ts = str(time.time())
        return sync.http.post(p["url"].rstrip("/") + path, content=body, headers={"content-type": "application/json", "x-melli-ts": ts, "x-melli-sig": sti.sign(p["secret"], body, ts)})

    async def peer_auth(request: Request):
        body = await request.body()
        for pid, p in sti.partners(db).items():
            if p.get("state") == "active" and p.get("secret") and sti.verify(p["secret"], body, request.headers.get("x-melli-ts", ""), request.headers.get("x-melli-sig", "")):
                return pid, p
        raise HTTPException(401, "unknown or invalid partner signature")

    @app.get("/api/stinson/hello")
    def stinson_hello():
        me = sti.instance(db)
        return {"melli": True, "id": me["id"], "name": me["name"], "federation": not me["locked"]}

    @app.put("/api/stinson/settings", dependencies=[Depends(authed)])
    def stinson_settings(body: dict):
        if "name" in body: db.put("stinson_name", str(body["name"])[:40])
        if "locked" in body: db.put("federation_locked", bool(body["locked"]))      # F16.8 "Verbund gesperrt"
        return sti.instance(db)

    @app.get("/api/stinson/partners", dependencies=[Depends(authed)])
    def stinson_list():
        return {"me": sti.instance(db), "partners": [{k: v for k, v in {**p, "id": pid}.items() if k not in ("secret", "nonce", "grant_in")} | {"grant_in_models": (p.get("grant_in") or {}).get("models", [])} for pid, p in sti.partners(db).items()]}

    @app.post("/api/stinson/pair", dependencies=[Depends(authed)])
    async def stinson_pair(body: dict):
        me = sti.instance(db)
        if me["locked"]:
            raise HTTPException(403, "Verbund gesperrt")
        url = body["url"].rstrip("/"); nonce = secrets.token_hex(8)
        r = await sync.http.post(url + "/api/stinson/pair/request", json={"id": me["id"], "name": me["name"], "url": cfg.get("endpoint_url", "").replace(":4000", ":8770") or "", "nonce": nonce})
        if r.status_code >= 300:
            raise HTTPException(502, f"partner: {r.text[:120]}")
        j = r.json(); p = sti.partners(db)
        p[j["id"]] = {"name": j["name"], "url": url, "state": "pending", "code": sti.pair_code(nonce, j["nonce"]), "local_ok": False, "remote_ok": False, "trust": "fremd", "created": time.time()}
        sti.save_partners(db, p)
        return {"id": j["id"], "code": p[j["id"]]["code"]}

    @app.post("/api/stinson/pair/request")
    async def stinson_pair_request(body: dict, request: Request):
        me = sti.instance(db)
        if me["locked"]:
            raise HTTPException(403, "Verbund gesperrt")
        if len([1 for x in sti.partners(db).values() if x.get("state") == "pending"]) >= 5:
            raise HTTPException(429, "zu viele offene Kopplungen")
        nonce = secrets.token_hex(8); p = sti.partners(db)
        host = request.client.host if request.client else ""
        url = body.get("url") or (f"http://{host}:8770" if host else "")
        p[body["id"]] = {"name": str(body.get("name", ""))[:40], "url": url, "state": "pending", "code": sti.pair_code(body["nonce"], nonce), "local_ok": False, "remote_ok": False, "trust": "fremd", "created": time.time(), "incoming": True}
        sti.save_partners(db, p)
        return {"id": me["id"], "name": me["name"], "nonce": nonce}

    @app.post("/api/stinson/partners/{pid}/confirm", dependencies=[Depends(authed)])
    async def stinson_confirm(pid: str, body: dict):
        """The admin compared the code on both screens. Whoever confirms second creates the shared secret."""
        pid = str(pid); p = sti.partners(db); x = p.get(pid)
        if not x or x["state"] != "pending":
            raise HTTPException(404, "no pending pairing")
        if str(body.get("code")) != x["code"]:
            raise HTTPException(400, "code does not match")
        x["local_ok"] = True; me = sti.instance(db)
        if x.get("remote_ok"):
            x["secret"] = secrets.token_urlsafe(32); x["state"] = "active"
            sti.save_partners(db, p)
            r = await sync.http.post(x["url"].rstrip("/") + "/api/stinson/pair/finish", json={"id": me["id"], "secret": x["secret"]})
            if r.status_code >= 300:
                x["state"] = "pending"; sti.save_partners(db, p); raise HTTPException(502, "partner did not accept")
        else:
            sti.save_partners(db, p)
            await sync.http.post(x["url"].rstrip("/") + "/api/stinson/pair/confirmed", json={"id": me["id"]})
        return {"state": x["state"]}

    @app.post("/api/stinson/pair/confirmed")
    def stinson_remote_confirmed(body: dict):
        p = sti.partners(db); x = p.get(body["id"])
        if not x or x["state"] != "pending":
            raise HTTPException(404, "no pending pairing")
        x["remote_ok"] = True; sti.save_partners(db, p); return {"ok": True}

    @app.post("/api/stinson/pair/finish")
    def stinson_finish(body: dict):
        p = sti.partners(db); x = p.get(body["id"])
        if not x or x["state"] != "pending" or not x.get("local_ok"):
            raise HTTPException(409, "confirm the code locally first")   # the call itself proves the partner confirmed
        x["secret"] = body["secret"]; x["state"] = "active"; sti.save_partners(db, p); return {"ok": True}

    @app.delete("/api/stinson/partners/{pid}", dependencies=[Depends(authed)])
    def stinson_unpair(pid: str):
        p = sti.partners(db); p.pop(pid, None); sti.save_partners(db, p); engine.changed(); return {"ok": True}

    @app.put("/api/stinson/partners/{pid}/grant", dependencies=[Depends(authed)])
    async def stinson_grant(pid: str, body: dict):
        """What this instance shares with the partner: models, quotas, time window, trust. Creates a limited LiteLLM key and sends it to the partner."""
        p = sti.partners(db); x = p.get(pid)
        if not x or x["state"] != "active":
            raise HTTPException(400, "partner not active")
        models = [str(m) for m in body.get("models", [])]
        locked = {a["name"] for a in db.q("SELECT name FROM aliases WHERE always_local=1")}
        if set(models) & locked:                       # F22.2/F22.5: an always-local alias never leaves this network
            raise HTTPException(403, "Aliase „immer lokal“ können nicht an Partner freigegeben werden: " + ", ".join(sorted(set(models) & locked)))
        x["trust"] = body.get("trust", x.get("trust", "fremd"))
        kb = {"key_alias": f"stinson-{pid}", "models": ["local/" + m for m in models] + models, "rpm_limit": int(body.get("rpm", 10)),
              "metadata": {"partner": pid, "window": body.get("window")}}
        r = await sync.http.post(f"{cfg['litellm_url']}/key/generate", headers=sync.headers(), json=kb)
        if r.status_code >= 300:
            raise HTTPException(502, r.text[:150])
        base = (cfg.get("endpoint_url") or "").rstrip("/")
        x["grant_out"] = {"models": models, "rpm": kb["rpm_limit"], "window": body.get("window")}
        sti.save_partners(db, p)
        rr = await signed_post(x, "/api/stinson/grant/receive", {"id": sti.instance(db)["id"], "models": models, "key": r.json()["key"], "base_url": base})
        if rr.status_code >= 300:
            raise HTTPException(502, f"partner rejected grant: {rr.text[:100]}")
        engine.changed(); return {"ok": True}

    @app.post("/api/stinson/grant/receive")
    async def stinson_grant_receive(request: Request):
        pid, x = await peer_auth(request); body = json.loads(await request.body())
        p = sti.partners(db); p[pid]["grant_in"] = {"models": body["models"], "key": body["key"], "base_url": body["base_url"]}
        sti.save_partners(db, p); return {"ok": True}

    @app.post("/api/stinson/capacity")
    async def stinson_capacity(request: Request):
        """Partner asks what is free. Only per-model free flags, no device details (F16.4)."""
        pid, x = await peer_auth(request)
        shared = (x.get("grant_out") or {}).get("models", [])
        return {"capacity": {m: bool(engine.route_check(m)["online"]) for m in shared}}

    async def poll_partners():
        ps = sti.partners(db); n = 0
        for pid, x in ps.items():
            if x.get("state") != "active" or not x.get("grant_in"):
                continue
            try:
                r = await signed_post(x, "/api/stinson/capacity", {})
                x["online"] = r.status_code == 200
                x["capacity"] = r.json().get("capacity", {}) if r.status_code == 200 else {}
            except Exception:
                x["online"], x["capacity"] = False, {}
            n += 1
        if n:
            before = json.dumps(sti.partners(db), sort_keys=True); sti.save_partners(db, ps)
            if before != json.dumps(ps, sort_keys=True):
                engine.changed()
        return n

    app.state.stinson_poll = poll_partners

    @app.post("/internal/stinson-poll", dependencies=[Depends(internal)])
    async def stinson_poll_now():
        return {"polled": await poll_partners()}

    # ---- API keys: list, delete, rotate the default key ----
    DEFAULT_ALIAS = "melli-default-client"

    async def litellm_keys():
        try:
            r = await sync.http.get(f"{cfg['litellm_url']}/key/list", params={"return_full_object": "true", "size": 100}, headers=sync.headers())
        except Exception as ex:
            raise HTTPException(502, "LiteLLM ist nicht erreichbar, Schlüssel können gerade nicht verwaltet werden.")
        if r.status_code >= 300:
            raise HTTPException(502, r.text[:150])
        return r.json().get("keys", [])

    @app.get("/api/keys", dependencies=[Depends(authed)])
    async def list_keys():
        out = []
        for k in await litellm_keys():
            md = k.get("metadata") or {}
            out.append({"id": k["token"], "alias": k.get("key_alias") or "", "token": k.get("key_name") or "", "local_only": bool(md.get("local_only")), "status": bool(md.get("melli_status")), "partner": bool(md.get("partner")),
                        "default": k.get("key_alias") == DEFAULT_ALIAS, "created": k.get("created_at"), "spend": k.get("spend") or 0, **profiles.describe(md)})
        return sorted(out, key=lambda k: (not k["default"], k["alias"]))

    @app.delete("/api/keys/{token}", dependencies=[Depends(authed)])
    async def delete_key(token: str):
        keys = {k["token"]: k for k in await litellm_keys()}
        k = keys.get(token)
        if not k:
            raise HTTPException(404, "unknown key")
        if k.get("key_alias") == DEFAULT_ALIAS:
            raise HTTPException(400, "Der Standard-Schlüssel kann nicht gelöscht, aber neu erzeugt werden.")
        r = await sync.http.post(f"{cfg['litellm_url']}/key/delete", headers=sync.headers(), json={"keys": [token]})
        if r.status_code >= 300:
            raise HTTPException(502, r.text[:150])
        db.log(None, "key-deleted", k.get("key_alias") or token[:8])
        return {"ok": True}

    @app.post("/api/keys/default/rotate", dependencies=[Depends(authed)])
    async def rotate_default_key():
        """New key first, then the old one is removed: there is never a moment without a valid default key."""
        old = next((k for k in await litellm_keys() if k.get("key_alias") == DEFAULT_ALIAS), None)
        r = await sync.http.post(f"{cfg['litellm_url']}/key/generate", headers=sync.headers(), json={"key_alias": DEFAULT_ALIAS + "-new", "metadata": {"created_by": "melli"}, "object_permission": dict(profiles.FULL)})
        if r.status_code >= 300:
            raise HTTPException(502, r.text[:150])
        new = r.json()["key"]
        if old:
            await sync.http.post(f"{cfg['litellm_url']}/key/delete", headers=sync.headers(), json={"keys": [old["token"]]})
        u = await sync.http.post(f"{cfg['litellm_url']}/key/update", headers=sync.headers(), json={"key": new, "key_alias": DEFAULT_ALIAS})
        if u.status_code >= 300:
            log.warning("could not rename the new default key: %s", u.text[:120])
        db.put("client_key", new)
        db.log(None, "key-rotated", "Standard-Schlüssel")
        return {"ok": True, "key": new}

    @app.post("/api/telegram/discover", dependencies=[Depends(authed)])
    async def telegram_discover(body: dict):
        """Telegram setup helper: validate the bot token and find the chats that wrote to the bot. Talks to api.telegram.org ONLY when the admin presses the button."""
        tok = str(body.get("token", "")).strip()
        if not re.match(r"^\d{5,}:[A-Za-z0-9_-]{20,}$", tok):
            raise HTTPException(400, "Das sieht nicht wie ein Bot-Token aus. Er hat die Form 123456789:ABC… und kommt vom @BotFather.")
        base = f"https://api.telegram.org/bot{tok}"
        try:
            me = await sync.http.get(base + "/getMe")
            if me.status_code != 200 or not me.json().get("ok"):
                raise HTTPException(400, "Telegram kennt diesen Token nicht. Bitte noch einmal vom @BotFather kopieren.")
            up = await sync.http.get(base + "/getUpdates", params={"limit": 50})
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502, "Telegram ist von diesem Rechner aus nicht erreichbar (api.telegram.org).")
        bot = me.json()["result"]
        chats = {}
        for u in (up.json().get("result") or []):
            m = u.get("message") or u.get("channel_post") or u.get("my_chat_member", {})
            ch = m.get("chat") if isinstance(m, dict) else None
            if ch and ch.get("id") is not None:
                chats[ch["id"]] = {"id": ch["id"], "name": ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) or ch.get("username") or str(ch["id"]), "type": ch.get("type", "")}
        return {"bot": {"username": bot.get("username"), "name": bot.get("first_name")}, "chats": list(chats.values())}

    @app.put("/api/telegram/connect", dependencies=[Depends(authed)])
    def telegram_connect(body: dict):
        tok, chat = str(body.get("token", "")).strip(), str(body.get("chat_id", "")).strip()
        if not re.match(r"^\d{5,}:[A-Za-z0-9_-]{20,}$", tok) or not re.match(r"^-?\d+$", chat):
            raise HTTPException(400, "Token oder Chat-ID ungültig.")
        chans = [c for c in notifier.channels() if c["name"] != "Telegram"]
        chans.append({"name": "Telegram", "url": f"tgram://{tok}/{chat}", "events": body.get("events") or notifier_events})
        db.put("channels", chans)
        return {"ok": True}

    # ---- F13 notification channels ----
    @app.get("/api/channels", dependencies=[Depends(authed)])
    def get_channels():
        return [{"name": c["name"], "events": c.get("events"), "url_scheme": c["url"].split(":")[0]} for c in notifier.channels()]

    @app.put("/api/channels", dependencies=[Depends(authed)])
    def put_channels(body: list[dict]):
        old = {c["name"]: c for c in notifier.channels()}
        out = [{"name": c["name"], "url": c.get("url") or old.get(c["name"], {}).get("url", ""), "events": c.get("events", notifier_events)} for c in body]
        db.put("channels", out); return {"ok": True}

    @app.post("/api/channels/{name}/test", dependencies=[Depends(authed)])
    async def test_channel(name: str):
        return {"sent": await notifier.test(name)}

    # ---- F15 agent ----
    def agent_token():
        t = db.get("agent_token")
        if not t:
            t = secrets.token_urlsafe(24); db.put("agent_token", t)
        return t

    @app.get("/api/agent/token", dependencies=[Depends(authed)])
    def get_agent_token():
        return {"token": agent_token()}

    @app.post("/api/agent/report")
    def agent_report(body: dict, request: Request):
        if request.headers.get("x-melli-agent") != agent_token():
            raise HTTPException(401, "agent token required")
        res = usage.apply_report(engine, body)
        if res is None:
            raise HTTPException(404, "unknown device")
        return res

    @app.post("/api/devices/{did}/agent", dependencies=[Depends(authed), Depends(ssh_on)])
    async def agent_install(did: int):
        """Install or update the agent over SSH and check that its first report arrives."""
        from . import agentinstall
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d:
            raise HTTPException(404, "unknown device")
        if not d["ssh_user"]:
            raise HTTPException(400, "Erst oben einen SSH-Nutzer eintragen")
        try:
            r = await agentinstall.install(engine, d, agent_token())
        except PermissionError as ex:
            raise HTTPException(409, "Den SSH-Fingerabdruck dieses Rechners erst bestätigen (Terminal öffnen)" if "unconfirmed" in str(ex) else str(ex))
        except Exception as ex:
            raise HTTPException(502, str(ex) or type(ex).__name__)
        engine.bus.publish("devices")
        return r

    @app.delete("/api/devices/{did}/agent", dependencies=[Depends(authed), Depends(ssh_on)])
    async def agent_remove(did: int):
        from . import agentinstall
        d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        if not d or not d["ssh_user"]:
            raise HTTPException(400, "Kein SSH-Nutzer")
        try:
            r = await agentinstall.remove(engine, d)
        except Exception as ex:
            raise HTTPException(502, str(ex) or type(ex).__name__)
        engine.bus.publish("devices")
        return r

    @app.get("/api/tailscale", dependencies=[Depends(authed)])
    async def tailscale_peers():
        return await ts.peers()

    # ---- phone access: change the password, sign in by QR link, all addresses at a glance ----
    link_tokens: dict[str, float] = {}

    @app.post("/api/password", dependencies=[Depends(authed)])
    def change_password(body: dict):
        cur, new = str(body.get("current", "")), str(body.get("new", ""))
        try:
            ph.verify(db.get("admin_hash") or "", cur)
        except Exception:
            raise HTTPException(400, "Das aktuelle Passwort stimmt nicht.")
        if len(new) < 6:
            raise HTTPException(400, "Das neue Passwort braucht mindestens 6 Zeichen.")
        db.put("admin_hash", ph.hash(new))
        db.log(None, "password-changed", "")
        return {"ok": True}

    @app.post("/api/login-link", dependencies=[Depends(authed)])
    def make_login_link():
        """One-time sign-in link (5 minutes, works once): scan the QR code on the phone instead of typing the password."""
        now = time.time()
        for k in [k for k, v in link_tokens.items() if v < now]:
            link_tokens.pop(k, None)
        tok = secrets.token_urlsafe(24); link_tokens[tok] = now + 300
        return {"token": tok, "path": f"/api/login/link/{tok}", "expires_in": 300}

    @app.get("/api/login/link/{tok}")
    def use_login_link(tok: str, response: Response):
        exp = link_tokens.pop(tok, 0)                       # pop: a link works exactly once
        if exp < time.time():
            return Response("Dieser Anmelde-Link ist abgelaufen oder wurde schon benutzt. Erzeuge am Rechner einen neuen.", status_code=410, media_type="text/plain; charset=utf-8")
        t = secrets.token_urlsafe(32); sessions[t] = time.time() + SESSION_TTL
        r = Response(status_code=303, headers={"Location": "/"})
        r.set_cookie("melli_session", t, httponly=True, samesite="lax", max_age=SESSION_TTL)   # lax: the link is opened from a QR scanner / another app
        return r

    @app.get("/api/network", dependencies=[Depends(authed)])
    async def network_info(request: Request):
        """Every address the UI and the API can be reached under, ready to copy."""
        host = request.headers.get("host", "").split(":")[0]
        lan = host if (re.match(r"^\d+\.\d+\.\d+\.\d+$", host) and not host.startswith("127.")) else (cfg.get("endpoint_url") or "").split("//")[-1].split(":")[0] or host
        me = await ts.self_info()
        serve = await ts.serve_config()
        out = {"lan": {"ui": f"http://{lan}:8770", "api": f"http://{lan}:4000", "host": lan}, "tailscale": None, "https": [], "hints": []}
        if me and (me["dns"] or me["ip"]):
            name = me["dns"] or me["ip"]
            out["tailscale"] = {"dns": me["dns"], "ip": me["ip"], "ui": f"http://{name}:8770", "api": f"http://{name}:4000"}
        for s_ in serve or []:
            kind = "ui" if "8770" in s_["target"] else "api" if "4000" in s_["target"] else "other"
            out["https"].append({**s_, "kind": kind})
        if out["tailscale"] and any(h["kind"] == "ui" for h in out["https"]) and not any(h["kind"] == "api" for h in out["https"]):
            out["hints"].append("Die Schnittstelle für Tools (Port 4000) ist noch nicht über https erreichbar. Falls gewünscht, auf dem Pool-Rechner: tailscale serve --bg --https=8443 4000")
        if out["tailscale"] and not any(h["kind"] == "ui" for h in out["https"]):
            out["hints"].append("Für eine https-Adresse (nötig, um Melli auf dem Handy als App zu installieren) auf dem Pool-Rechner: tailscale serve --bg 8770")
        return out

    @app.get("/api/ssh/public-key", dependencies=[Depends(authed), Depends(ssh_on)])
    def ssh_public_key():
        """Melli's SSH public key: add it to ~/.ssh/authorized_keys on a machine so Melli can open terminals and run setup there."""
        import asyncssh
        try:
            k = asyncssh.read_private_key(ssh.key_path(cfg), cfg.get("ssh_passphrase") or None)
            pub = k.export_public_key("openssh").decode().strip()
        except Exception as ex:
            raise HTTPException(500, f"SSH-Schlüssel nicht lesbar: {type(ex).__name__}")
        return {"public_key": pub + " melli", "fingerprint": k.get_fingerprint()}

    # ---- Melli as an MCP server (/mcp, registered in LiteLLM's gateway by the switch in the settings) ----
    import httpx as _httpx
    from . import mcp_server
    profiles.mount(app, db, sync, cfg, authed)
    skills.mount(app, db, sync, cfg, authed)
    from . import status as _status
    _status.mount(app, engine, sync, cfg, authed)

    async def _self_call(method: str, path: str, body=None):
        """Run one web UI route in-process with a short-lived session: the MCP tools get exactly the UI's checks."""
        tok = secrets.token_urlsafe(24); sessions[tok] = time.time() + 300
        try:
            async with _httpx.AsyncClient(transport=_httpx.ASGITransport(app=app), base_url="http://melli", cookies={"melli_session": tok}, timeout=120) as c:
                return await c.request(method, path, json=body)
        finally:
            sessions.pop(tok)

    mcp_server.mount(app, engine, authed, _self_call, _mcp)

    # ---- static UI ----
    static = os.path.join(os.path.dirname(__file__), "static")
    if os.path.isdir(static):
        app.mount("/static", AppStatic(directory=static), name="static")

        @app.get("/manifest.webmanifest")
        def manifest():
            return FileResponse(os.path.join(static, "manifest.webmanifest"), media_type="application/manifest+json")

        @app.get("/sw.js")
        def service_worker():
            return FileResponse(os.path.join(static, "sw.js"), media_type="application/javascript", headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})

        @app.get("/classic")
        def classic():
            return FileResponse(os.path.join(static, "classic.html"))

        @app.get("/")
        def index():
            return FileResponse(os.path.join(static, "index.html"))
    return app
