"""F12 Home Assistant via MQTT discovery (issue #21).

Per device: status (text + connectivity binary_sensor), loaded models, req/min, memory, wake switch,
and a "Sicher ausschalten" button where power.can_switch_off allows it (SSH shutdown, then plug off).
A "Schlafen legen" button (standby over SSH) where Wake-on-LAN can bring the machine back.
One extra device "Melli" for the whole pool: online, machines online, running requests, req/min, tokens today, savings against the user's
comparison models, energy cost, share local, last requests (names and numbers only, never contents), LiteLLM, Hermes, version.
Every pool entity carries the attribute `melli_key`, so the dashboard card (strhwste/ha-melli-card) finds them whatever they are called.
Entities of machines that were removed or renamed are taken back: Melli reads its own retained discovery topics and empties the outdated ones.
Entities use has_entity_name with short names, so HA shows "pc-3090 Status" from device + entity name.
Credentials come from settings (mqtt_host/mqtt_user) and secrets.json (mqtt password)."""
import asyncio, json, logging, re
from . import net
from .litellm_sync import load_secrets

log = logging.getLogger("melli")
BASE = "homeassistant"
POOL_EVERY = 30          # seconds between pool snapshots (published only when something changed)
LIVE_EVERY = 2           # seconds between looks at the running requests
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
    from .power import can_suspend, can_switch_off
    if can_suspend(d)[0]:
        out.append((f"{BASE}/button/melli_{s}/suspend/config", {"name": "Schlafen legen", "unique_id": f"melli_{s}_suspend", "icon": "mdi:sleep",
                    "command_topic": f"melli/{s}/suspend/set", "payload_press": "PRESS", **avail}))
    if can_switch_off(d)[0]:     # only where Melli can shut down over SSH and cut the plug safely (F12.3)
        out.append((f"{BASE}/button/melli_{s}/sleep/config", {"name": "Sicher ausschalten", "unique_id": f"melli_{s}_sleep", "icon": "mdi:power-sleep",
                    "command_topic": f"melli/{s}/sleep/set", "payload_press": "PRESS", **avail}))
    out.append((f"{BASE}/switch/melli_{s}/wake/config", {"name": "Aufwecken", "unique_id": f"melli_{s}_wake",
                "command_topic": f"melli/{s}/wake/set", "state_topic": f"melli/{s}/status", "state_on": "online", "state_off": "offline",
                "json_attributes_topic": f"melli/{s}/wake/attr", **avail}))
    return out


def states(d: dict) -> dict:
    """"Erreichbar" = the machine is on (also without a model server), "Status" = a model server answers."""
    from .power import power_state
    eps = d.get("endpoints", [])
    loaded = sum(1 for e in eps for m in e.get("models", []) if m["loaded"])
    s = slug(d["display_name"]) + f"_{d['id']}"
    mem = None
    g = d.get("gpu_stats")
    if isinstance(g, dict) and g.get("mem_total"):
        mem = round(100 * g["mem_used"] / g["mem_total"], 1)
    out = {f"melli/{s}/status": d["status"], f"melli/{s}/online": "ON" if power_state(d) != "off" else "OFF",
           f"melli/{s}/wake/attr": json.dumps({"melli_key": "wake", "machine": d["display_name"]}),      # the card's wake button finds its switch by this
           f"melli/{s}/models_loaded": loaded, f"melli/{s}/req_per_min": d.get("req_per_min", 0)}
    if mem is not None:
        out[f"melli/{s}/mem_used_pct"] = mem
    return out


POOL_DEV = {"identifiers": ["melli_pool"], "name": "Melli", "manufacturer": "Melli", "model": "Pool"}


def pool_discovery(currency: str = "€", hermes: bool = False) -> list[tuple[str, dict]]:
    """The pool device. Its "online" entity is the LWT topic itself; all others become unavailable when Melli is gone."""
    base = {"device": POOL_DEV, "has_entity_name": True}
    avail = {**base, "availability_topic": "melli/status"}
    out = [(f"{BASE}/binary_sensor/melli_pool/online/config", {"name": "Online", "unique_id": "melli_pool_online", "device_class": "connectivity",
            "state_topic": "melli/status", "payload_on": "online", "payload_off": "offline", "json_attributes_topic": "melli/pool/online/attr", **base})]
    if hermes:
        out.append((f"{BASE}/binary_sensor/melli_pool/hermes/config", {"name": "Hermes läuft", "unique_id": "melli_pool_hermes", "device_class": "running",
                    "state_topic": "melli/pool/hermes", "payload_on": "ON", "payload_off": "OFF", "json_attributes_topic": "melli/pool/hermes/attr", **avail}))
    sensors = (
        ("devices_online", "Rechner online", {"state_class": "measurement", "icon": "mdi:server-network"}),
        ("running", "Laufende Anfragen", {"state_class": "measurement", "icon": "mdi:progress-clock"}),
        ("req_per_min", "Anfragen pro Minute", {"state_class": "measurement"}),
        ("tokens_today", "Tokens heute", {"state_class": "total_increasing", "unit_of_measurement": "Tokens"}),
        ("saved_today", "Ersparnis heute", {"unit_of_measurement": currency, "icon": "mdi:piggy-bank"}),
        ("saved_30d", "Ersparnis 30 Tage", {"unit_of_measurement": currency, "icon": "mdi:piggy-bank"}),
        ("energy_cost_today", "Energiekosten heute", {"unit_of_measurement": currency, "icon": "mdi:flash"}),
        ("speed", "Tempo heute", {"unit_of_measurement": "Tokens/s", "state_class": "measurement", "icon": "mdi:speedometer"}),
        ("services", "Dienste bereit", {"icon": "mdi:creation"}),
        ("local_pct", "Anteil lokal heute", {"unit_of_measurement": "%", "state_class": "measurement"}),
        ("last_request", "Letzte Anfrage", {"unit_of_measurement": "Tokens", "icon": "mdi:message-text-clock"}),
        ("litellm", "LiteLLM", {"icon": "mdi:api"}),
        ("version", "Version", {"entity_category": "diagnostic"}),
    )
    for key, name, extra in sensors:
        p = {"name": name, "unique_id": f"melli_pool_{key}", "state_topic": f"melli/pool/{key}", "json_attributes_topic": f"melli/pool/{key}/attr", **extra, **avail}
        out.append((f"{BASE}/sensor/melli_pool/{key}/config", p))
    return out


def _fit(recent: list) -> list:
    """Drop the oldest requests until the attribute JSON stays under the recorder limit."""
    r = list(recent)
    while r and len(json.dumps({"recent": r})) > ATTR_MAX:
        r.pop()
    return r


def running_state(n: int, live: list) -> tuple[str, dict]:
    return str(n), {"live": live}


def pool_states(p: dict) -> dict:
    """pool snapshot (status.pool) -> {topic: payload}. Numbers as text, attributes as JSON. A missing number is sent as "None", which HA shows as unknown."""
    num = lambda v: "None" if v is None else str(v)
    last = p["recent"][0] if p.get("recent") else None
    saved = lambda k: {"api_cost": p[f"api_cost_{k}"], "energy_cost": p[f"energy_cost_{k}"], "priced_pct": p[f"priced_pct_{k}"], "basis": "OpenRouter"}
    vals = {       # key -> (state, attributes)
        "devices_online": (str(p["devices_online"]), {"total": p["devices_total"], "on": p["devices_on"], "devices": p["devices"]}),
        "running": running_state(p["running"], p["live"]),
        "req_per_min": (str(p["req_per_min"]), {}),
        "tokens_today": (str(p["tokens_today"]), {"input": p["tokens_today_in"], "output": p["tokens_today_out"], "calls": p["calls_today"],
                                                   **{k: p["history"][k] for k in ("hour", "hours", "hours_yesterday", "days", "yesterday_same_time", "apps")}}),
        "saved_today": (num(p["saved_today"]), {**saved("today"), "yesterday_same_time": p["saved_yesterday"]}),
        "saved_30d": (num(p["saved_30d"]), saved("30d")),
        "energy_cost_today": (num(p["energy_cost_today"]), {"energy_complete": p["energy_complete"]}),
        "speed": (num(p["tps"]), {"ttft_ms": p["ttft_ms"]}),
        "services": (str(sum(1 for v in p["services"].values() if v == "ready")), {"services": p["services"]}),
        "local_pct": (num(p["local_pct"]), {}),
        "last_request": (str((last["tin"] + last["tout"]) if last else 0), {"recent": _fit(p.get("recent") or [])}),
        "litellm": ("ok" if p["litellm_ok"] else "Fehler", {"error": (p.get("litellm_error") or "")[:300]}),
        "version": (p["version"], {"ahead": p["ahead"]}),
    }
    if p.get("hermes") is not None:
        vals["hermes"] = ("ON" if p["hermes"] else "OFF", {})
    out = {"melli/pool/online/attr": json.dumps({"melli_key": "online"})}        # its state is the LWT topic melli/status
    for k, (v, attr) in vals.items():
        out[f"melli/pool/{k}"] = v
        out[f"melli/pool/{k}/attr"] = json.dumps({"melli_key": k, **attr})
    return out


def is_ours(topic: str) -> bool:
    t = topic.split("/")
    return len(t) == 5 and t[0] == BASE and t[2].startswith("melli_") and t[4] == "config"


def outdated(known: dict, wanted: set, live: set) -> list[str]:
    """known: {our retained discovery topic: payload on the broker}; wanted: discovery topics of now; live: every topic published now.
    -> topics to empty: discovery of machines/entities that no longer exist, and their values."""
    out = []
    for t, p in known.items():
        if t in wanted:
            continue
        out.append(t)
        for k in ("state_topic", "json_attributes_topic"):
            v = p.get(k) or ""
            if v.startswith("melli/") and v != "melli/status" and v not in live and v not in out:
                out.append(v)
    return out


def _device(engine, s: str) -> dict | None:
    """The active machine behind a topic name."""
    return next((d for d in engine.db.q("SELECT * FROM devices WHERE state='active'") if f"{slug(d['display_name'])}_{d['id']}" == s), None)


def handle_sleep(engine, s: str, kind: str = "sleep") -> bool:
    """HA pressed "Sicher ausschalten" (sleep) or "Schlafen legen" (suspend): same checks as in the app. -> started?"""
    from .power import can_suspend, can_switch_off
    pw, d = getattr(engine, "power", None), _device(engine, s)
    if not pw or not d or d["id"] in pw.busy or not (can_suspend if kind == "suspend" else can_switch_off)(d)[0]:
        return False
    asyncio.create_task(pw.suspend(d, "Home Assistant") if kind == "suspend" else pw.switch_off(d, "Home Assistant", manual=True))
    return True


async def run(engine, view, sync=None):
    import aiomqtt
    from . import status as _status
    cfg, tasks = engine.cfg, []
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
                await c.subscribe("melli/+/suspend/set")
                await c.subscribe(f"{BASE}/+/+/+/config")     # our own retained discovery from earlier, to take back what is gone
                last, known = {}, {}

                async def put(t, p, as_json=False):
                    v = json.dumps(p) if as_json else str(p)
                    if last.get(t) != v:
                        await c.publish(t, v, retain=True); last[t] = v

                async def publish_loop():
                    tick, pool_topics = 0, None
                    while True:
                        if tick % (POOL_EVERY // 10) == 0:
                            try:
                                p = await _status.snapshot(engine, sync)
                                disc, vals = pool_discovery(p.get("currency") or "€", p.get("hermes") is not None), pool_states(p)
                                pool_topics = ({t for t, _ in disc}, set(vals))
                                for t, d in disc:
                                    await put(t, d, True)
                                for t, v in vals.items():
                                    await put(t, v)
                            except Exception:
                                log.exception("mqtt pool")
                        tick += 1
                        wanted, live = set(), set()
                        for d in view():
                            if d["state"] not in ("active", "paused"):
                                continue
                            for t, p in discovery(d):
                                wanted.add(t); await put(t, p, True)
                            for t, v in states(d).items():
                                live.add(t); await put(t, v)
                        if pool_topics and tick > 1:          # the first round is too early: the broker may still be sending what it has
                            for t in outdated(known, wanted | pool_topics[0], live | pool_topics[1]):
                                await c.publish(t, "", retain=True)
                                known.pop(t, None); last.pop(t, None)
                        await asyncio.sleep(10)

                async def live_loop():
                    """What runs right now would be stale in the 30 s round: look every LIVE_EVERY seconds, publish only changes."""
                    while True:
                        n, attr = running_state(sum(engine.flow.inflight().values()), _status.live(engine))
                        await put("melli/pool/running", n)
                        await put("melli/pool/running/attr", {"melli_key": "running", **attr}, True)
                        await asyncio.sleep(LIVE_EVERY)

                tasks = [asyncio.create_task(publish_loop()), asyncio.create_task(live_loop())]
                async for m in c.messages:
                    mt = str(m.topic).split("/")
                    if mt[0] == BASE:
                        if is_ours(str(m.topic)) and m.payload:
                            try:
                                known[str(m.topic)] = json.loads(m.payload)
                            except ValueError:
                                known[str(m.topic)] = {}
                        continue
                    if len(mt) == 4 and mt[2] in ("sleep", "suspend") and mt[3] == "set":
                        if not m.retain:                     # a retained press would switch the machine off again after every restart
                            handle_sleep(engine, mt[1], mt[2])
                        continue
                    if len(mt) == 4 and mt[2] == "wake" and mt[3] == "set" and m.payload.decode().upper() in ("ON", "WAKE"):
                        for d in engine.db.q("SELECT * FROM devices WHERE state='active'"):
                            if f"{slug(d['display_name'])}_{d['id']}" == mt[1] and d["device_class"] != "mobil":
                                pw = getattr(engine, "power", None)
                                if pw:
                                    asyncio.create_task(pw.wake(d, "Home Assistant", force_wol=True))
                                elif d["mac"]:
                                    net.wake_on_lan(d["mac"]); engine.db.log(d["id"], "wake", "home assistant")
        except Exception as ex:
            log.warning("mqtt: %s", ex)
            await asyncio.sleep(15)
        finally:
            for t in tasks:                  # also after a lost connection: otherwise the old loops go on with a dead client
                t.cancel()
            tasks = []
