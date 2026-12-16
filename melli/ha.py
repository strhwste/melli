"""F12 Home Assistant via MQTT discovery (issue #21).

Per device: status (text + connectivity binary_sensor), loaded models, req/min, memory, wake switch,
and a "Sicher ausschalten" button where power.can_switch_off allows it (SSH shutdown, then plug off).
One extra device "Melli" for the whole pool: online, machines online, req/min, tokens today, savings, energy cost,
share local, last requests (names and numbers only, never contents), LiteLLM, version.
Entities use has_entity_name with short names, so HA shows "pc-3090 Status" from device + entity name.
Credentials come from settings (mqtt_host/mqtt_user) and secrets.json (mqtt password)."""
import asyncio, json, logging, re
from . import net
from .litellm_sync import load_secrets

log = logging.getLogger("melli")
BASE = "homeassistant"
POOL_EVERY = 30          # seconds between pool snapshots (published only when something changed)
ATTR_MAX = 15000         # HA's recorder drops attributes above 16 KB


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "device"


def discovery(d: dict) -> list[tuple[str, dict]]:
    """-> [(topic, payload)] for one device. Only state data, never request content."""
    s = slug(d["display_name"]) + f"_{d['id']}"
    dev = {"identifiers": [f"melli_{d['id']}"], "name": d["display_name"], "manufacturer": "Melli", "model": d.get("device_class", ""),
           "via_device": "melli_pool"}
    avail = {"availability_topic": "melli/status", "device": dev, "has_entity_name": True}
    out = []
    for key, name, extra in (("status", "Status", {}), ("models_loaded", "Geladene Modelle", {"state_class": "measurement"}),
                             ("req_per_min", "Anfragen pro Minute", {"state_class": "measurement"}),
                             ("mem_used_pct", "Speicherbelegung", {"unit_of_measurement": "%", "state_class": "measurement"})):
        out.append((f"{BASE}/sensor/melli_{s}/{key}/config", {"name": name, "unique_id": f"melli_{s}_{key}",
                    "state_topic": f"melli/{s}/{key}", **extra, **avail}))
    out.append((f"{BASE}/binary_sensor/melli_{s}/online/config", {"name": "Erreichbar", "unique_id": f"melli_{s}_online", "device_class": "connectivity",
                "state_topic": f"melli/{s}/online", "payload_on": "ON", "payload_off": "OFF", **avail}))
    from .power import can_switch_off
    if can_switch_off(d)[0]:     # only where Melli can shut down over SSH and cut the plug safely (F12.3)
        out.append((f"{BASE}/button/melli_{s}/sleep/config", {"name": "Sicher ausschalten", "unique_id": f"melli_{s}_sleep", "icon": "mdi:power-sleep",
                    "command_topic": f"melli/{s}/sleep/set", "payload_press": "PRESS", **avail}))
    out.append((f"{BASE}/switch/melli_{s}/wake/config", {"name": "Aufwecken", "unique_id": f"melli_{s}_wake",
                "command_topic": f"melli/{s}/wake/set", "state_topic": f"melli/{s}/status", "state_on": "online", "state_off": "offline", **avail}))
    return out


def states(d: dict) -> dict:
    eps = d.get("endpoints", [])
    loaded = sum(1 for e in eps for m in e.get("models", []) if m["loaded"])
    s = slug(d["display_name"]) + f"_{d['id']}"
    mem = None
    g = d.get("gpu_stats")
    if isinstance(g, dict) and g.get("mem_total"):
        mem = round(100 * g["mem_used"] / g["mem_total"], 1)
    out = {f"melli/{s}/status": d["status"], f"melli/{s}/online": "ON" if d["status"] == "online" else "OFF",
           f"melli/{s}/models_loaded": loaded, f"melli/{s}/req_per_min": d.get("req_per_min", 0)}
    if mem is not None:
        out[f"melli/{s}/mem_used_pct"] = mem
    return out


POOL_DEV = {"identifiers": ["melli_pool"], "name": "Melli", "manufacturer": "Melli", "model": "Pool"}


def pool_discovery(currency: str = "€") -> list[tuple[str, dict]]:
    """The pool device. Its "online" entity is the LWT topic itself; all others become unavailable when Melli is gone."""
    base = {"device": POOL_DEV, "has_entity_name": True}
    avail = {**base, "availability_topic": "melli/status"}
    out = [(f"{BASE}/binary_sensor/melli_pool/online/config", {"name": "Online", "unique_id": "melli_pool_online", "device_class": "connectivity",
            "state_topic": "melli/status", "payload_on": "online", "payload_off": "offline", **base})]
    sensors = (
        ("devices_online", "Rechner online", {"state_class": "measurement", "icon": "mdi:server-network"}, True),
        ("req_per_min", "Anfragen pro Minute", {"state_class": "measurement"}, False),
        ("tokens_today", "Tokens heute", {"state_class": "total_increasing", "unit_of_measurement": "Tokens"}, True),
        ("saved_24h", "Ersparnis 24 Stunden", {"unit_of_measurement": currency, "icon": "mdi:piggy-bank"}, False),
        ("saved_30d", "Ersparnis 30 Tage", {"unit_of_measurement": currency, "icon": "mdi:piggy-bank"}, False),
        ("energy_cost_24h", "Energiekosten 24 Stunden", {"unit_of_measurement": currency, "icon": "mdi:flash"}, True),
        ("local_pct", "Anteil lokal heute", {"unit_of_measurement": "%", "state_class": "measurement"}, False),
        ("last_request", "Letzte Anfrage", {"unit_of_measurement": "Tokens", "icon": "mdi:message-text-clock"}, True),
        ("litellm", "LiteLLM", {"icon": "mdi:api"}, True),
        ("version", "Version", {"entity_category": "diagnostic"}, True),
    )
    for key, name, extra, attrs in sensors:
        p = {"name": name, "unique_id": f"melli_pool_{key}", "state_topic": f"melli/pool/{key}", **extra, **avail}
        if attrs:
            p["json_attributes_topic"] = f"melli/pool/{key}/attr"
        out.append((f"{BASE}/sensor/melli_pool/{key}/config", p))
    return out


def _fit(recent: list) -> list:
    """Drop the oldest requests until the attribute JSON stays under the recorder limit."""
    r = list(recent)
    while r and len(json.dumps({"recent": r})) > ATTR_MAX:
        r.pop()
    return r


def pool_states(p: dict) -> dict:
    """pool snapshot (status.pool) -> {topic: payload}. Numbers as text, attributes as JSON. A missing number is sent as "None", which HA shows as unknown."""
    num = lambda v: "None" if v is None else str(v)
    last = p["recent"][0] if p.get("recent") else None
    return {
        "melli/pool/devices_online": str(p["devices_online"]),
        "melli/pool/devices_online/attr": json.dumps({"total": p["devices_total"], "devices": p["devices"]}),
        "melli/pool/req_per_min": str(p["req_per_min"]),
        "melli/pool/tokens_today": str(p["tokens_today"]),
        "melli/pool/tokens_today/attr": json.dumps({"input": p["tokens_today_in"], "output": p["tokens_today_out"], "calls": p["calls_today"]}),
        "melli/pool/saved_24h": num(p["saved_24h"]),
        "melli/pool/saved_30d": num(p["saved_30d"]),
        "melli/pool/energy_cost_24h": num(p["energy_cost_24h"]),
        "melli/pool/energy_cost_24h/attr": json.dumps({"energy_complete": p["energy_complete"]}),
        "melli/pool/local_pct": num(p["local_pct"]),
        "melli/pool/last_request": str((last["tin"] + last["tout"]) if last else 0),
        "melli/pool/last_request/attr": json.dumps({"recent": _fit(p.get("recent") or [])}),
        "melli/pool/litellm": "ok" if p["litellm_ok"] else "Fehler",
        "melli/pool/litellm/attr": json.dumps({"error": (p.get("litellm_error") or "")[:300]}),
        "melli/pool/version": p["version"],
        "melli/pool/version/attr": json.dumps({"ahead": p["ahead"]}),
    }


def handle_sleep(engine, s: str) -> bool:
    """HA pressed "Sicher ausschalten": same path and checks as the button in the app (power.switch_off). -> started?"""
    from .power import can_switch_off
    pw = getattr(engine, "power", None)
    if not pw:
        return False
    for d in engine.db.q("SELECT * FROM devices WHERE state='active'"):
        if f"{slug(d['display_name'])}_{d['id']}" == s and can_switch_off(d)[0] and d["id"] not in pw.busy:
            asyncio.create_task(pw.switch_off(d, "Home Assistant", manual=True))
            return True
    return False


async def run(engine, view, sync=None):
    import aiomqtt
    from . import status as _status
    cfg = engine.cfg
    while True:
        host = engine.s("mqtt_host")
        if not host:
            await asyncio.sleep(30); continue
        try:
            async with aiomqtt.Client(host, int(engine.s("mqtt_port", 1883)), username=engine.s("mqtt_user") or None,
                                      password=load_secrets(cfg).get("mqtt") or None,
                                      will=aiomqtt.Will("melli/status", "offline", retain=True)) as c:
                await c.publish("melli/status", "online", retain=True)
                await c.subscribe("melli/+/wake/set")
                await c.subscribe("melli/+/sleep/set")
                last = {}

                async def put(t, p, as_json=False):
                    v = json.dumps(p) if as_json else str(p)
                    if last.get(t) != v:
                        await c.publish(t, v, retain=True); last[t] = v

                async def publish_loop():
                    tick = 0
                    while True:
                        if tick % (POOL_EVERY // 10) == 0:
                            try:
                                p = await asyncio.to_thread(_status.pool, engine, sync)
                                for t, d in pool_discovery(p.get("currency") or "€"):
                                    await put(t, d, True)
                                for t, v in pool_states(p).items():
                                    await put(t, v)
                            except Exception:
                                log.exception("mqtt pool")
                        tick += 1
                        for d in view():
                            if d["state"] not in ("active", "paused"):
                                continue
                            for t, p in discovery(d):
                                await put(t, p, True)
                            for t, v in states(d).items():
                                await put(t, v)
                        await asyncio.sleep(10)

                task = asyncio.create_task(publish_loop())
                async for m in c.messages:
                    mt = str(m.topic).split("/")
                    if len(mt) == 4 and mt[2] == "sleep" and mt[3] == "set":
                        handle_sleep(engine, mt[1])
                        continue
                    if len(mt) == 4 and mt[2] == "wake" and mt[3] == "set" and m.payload.decode().upper() in ("ON", "WAKE"):
                        for d in engine.db.q("SELECT * FROM devices WHERE state='active'"):
                            if f"{slug(d['display_name'])}_{d['id']}" == mt[1] and d["device_class"] != "mobil":
                                pw = getattr(engine, "power", None)
                                if pw:
                                    asyncio.create_task(pw.wake(d, "Home Assistant", force_wol=True))
                                elif d["mac"]:
                                    net.wake_on_lan(d["mac"]); engine.db.log(d["id"], "wake", "home assistant")
                task.cancel()
        except Exception as ex:
            log.warning("mqtt: %s", ex)
            await asyncio.sleep(15)
