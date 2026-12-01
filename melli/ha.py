"""F12 Home Assistant via MQTT discovery. Entities per device: status, loaded models, req/min sensors + wake switch.
Credentials come from settings (mqtt_host/mqtt_user) and secrets.json (mqtt password)."""
import asyncio, json, logging, re
from . import net
from .litellm_sync import load_secrets

log = logging.getLogger("melli")
BASE = "homeassistant"


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "device"


def discovery(d: dict) -> list[tuple[str, dict]]:
    """-> [(topic, payload)] for one device. Only state data, never request content."""
    s = slug(d["display_name"]) + f"_{d['id']}"
    dev = {"identifiers": [f"melli_{d['id']}"], "name": d["display_name"], "manufacturer": "Melli", "model": d.get("device_class", "")}
    avail = {"availability_topic": "melli/status", "device": dev}
    out = []
    for key, name, extra in (("status", "Status", {}), ("models_loaded", "Geladene Modelle", {"state_class": "measurement"}),
                             ("req_per_min", "Anfragen pro Minute", {"state_class": "measurement"}), ("mem_used_pct", "Speicherbelegung", {"unit_of_measurement": "%"})):
        out.append((f"{BASE}/sensor/melli_{s}/{key}/config", {"name": f"{d['display_name']} {name}", "unique_id": f"melli_{s}_{key}",
                    "state_topic": f"melli/{s}/{key}", **extra, **avail}))
    out.append((f"{BASE}/switch/melli_{s}/wake/config", {"name": f"{d['display_name']} Aufwecken", "unique_id": f"melli_{s}_wake",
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
    out = {f"melli/{s}/status": d["status"], f"melli/{s}/models_loaded": loaded, f"melli/{s}/req_per_min": d.get("req_per_min", 0)}
    if mem is not None:
        out[f"melli/{s}/mem_used_pct"] = mem
    return out


async def run(engine, view):
    import aiomqtt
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
                last = {}

                async def publish_loop():
                    while True:
                        for d in view():
                            if d["state"] not in ("active", "paused"):
                                continue
                            for t, p in discovery(d):
                                if last.get(t) != p:
                                    await c.publish(t, json.dumps(p), retain=True); last[t] = p
                            for t, v in states(d).items():
                                await c.publish(t, str(v), retain=True)
                        await asyncio.sleep(10)

                task = asyncio.create_task(publish_loop())
                async for m in c.messages:
                    mt = str(m.topic).split("/")
                    if len(mt) == 4 and mt[3] == "set" and m.payload.decode().upper() in ("ON", "WAKE"):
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
