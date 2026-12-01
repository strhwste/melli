"""Home Assistant over its REST API (read-only for now): which switches/plugs exist, which power sensor belongs to them,
and the measured watts of the plug a machine hangs on.

The token is the same long-lived token the Home Assistant MCP server uses. Melli keeps its own copy in secrets.json
("ha-token") because LiteLLM stores MCP credentials encrypted and does not hand them back.
The address comes from the setting "ha_url", else from the Home Assistant MCP entry, else http://127.0.0.1:8123."""
import asyncio, json, logging, time
from urllib.parse import urlsplit
from .litellm_sync import load_secrets

log = logging.getLogger("melli")
SECRET = "ha-token"
SAMPLE_S = 30            # how often the power sensors are read
KEEP_DAYS = 35           # power samples older than this are dropped (the longest stats range is 30 days)
GAP_S = 300              # a hole longer than this between two samples is "not measured", not "same watts all along"

# One template call returns every switch with the power sensors of the same HA device, plus all power sensors.
# Template API = plain REST with the token, no websocket needed; device_id()/device_entities() exist since HA 2021.
TEMPLATE = """{%- set ns = namespace(sw=[], pw=[]) -%}
{%- for s in states.switch -%}
  {%- set did = device_id(s.entity_id) -%}
  {%- set p = namespace(l=[]) -%}
  {%- if did -%}{%- for e in device_entities(did) -%}
    {%- if e.startswith('sensor.') and state_attr(e, 'device_class') == 'power' -%}{%- set p.l = p.l + [e] -%}{%- endif -%}
  {%- endfor -%}{%- endif -%}
  {%- set ns.sw = ns.sw + [{'entity_id': s.entity_id, 'name': s.name, 'state': s.state,
      'device': (device_attr(did, 'name_by_user') or device_attr(did, 'name') or '') if did else '', 'area': area_name(s.entity_id) or '', 'power': p.l}] -%}
{%- endfor -%}
{%- for s in states.sensor if s.attributes.device_class == 'power' -%}
  {%- set did = device_id(s.entity_id) -%}
  {%- set ns.pw = ns.pw + [{'entity_id': s.entity_id, 'name': s.name, 'state': s.state, 'unit': s.attributes.unit_of_measurement or '',
      'device': (device_attr(did, 'name_by_user') or device_attr(did, 'name') or '') if did else '', 'area': area_name(s.entity_id) or ''}] -%}
{%- endfor -%}
{{ {'switches': ns.sw, 'power': ns.pw} | tojson }}"""


def watts(state: str, unit: str = "W"):
    """HA state string -> watts, None if unknown/unavailable."""
    try:
        v = float(state)
    except (TypeError, ValueError):
        return None
    return v * 1000.0 if (unit or "").strip().lower() == "kw" else v


def base_from_mcp_url(url: str) -> str:
    """http://127.0.0.1:8123/api/mcp -> http://127.0.0.1:8123"""
    p = urlsplit(url or "")
    return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else ""


def looks_like_ha(name: str, url: str) -> bool:
    """Only a server named Home Assistant, or one with HA's own MCP path/port, ever gets the HA token."""
    n = (name or "").lower().replace(" ", "").replace("_", "")
    if n.startswith("homeassistant"):
        return True
    p = urlsplit(url or "")
    return "/mcp_server/" in p.path or (p.port == 8123 and p.path.startswith("/api/mcp"))


def pick_ha_server(servers: list) -> str:
    """Base address of the Home Assistant MCP entry: by name first, by HA-specific address only if no name matches."""
    for sv in servers:
        if (sv.get("alias") or sv.get("server_name") or "").lower().replace("_", "").startswith("homeassistant"):
            return base_from_mcp_url(sv.get("url") or "")
    for sv in servers:
        if looks_like_ha("", sv.get("url") or ""):
            return base_from_mcp_url(sv.get("url") or "")
    return ""


class HA:
    def __init__(self, engine, sync=None):
        self.engine, self.sync = engine, sync
        self.now: dict[int, dict] = {}            # device_id -> {"w": watts, "ts": when read, "on": switch on?}
        self._mcp_base = {"t": 0.0, "v": ""}

    # ---------------------------------------------------------------- connection
    def token(self) -> str:
        return load_secrets(self.engine.cfg).get(SECRET) or ""

    async def mcp_base(self) -> str:
        """Address of the Home Assistant MCP server registered in LiteLLM, cached for 5 minutes."""
        if time.time() - self._mcp_base["t"] < 300 or not self.sync:
            return self._mcp_base["v"]
        v = ""
        try:
            r = await self.sync.http.get(f"{self.engine.cfg['litellm_url']}/v1/mcp/server", headers=self.sync.headers(), timeout=10.0)
            v = pick_ha_server(r.json() if r.status_code < 300 else [])
        except Exception as ex:
            log.debug("ha: mcp lookup: %s", ex)
        self._mcp_base = {"t": time.time(), "v": v}
        return v

    async def base(self) -> str:
        return (self.engine.s("ha_url") or "").rstrip("/") or await self.mcp_base() or "http://127.0.0.1:8123"

    async def _req(self, method, path, **kw):
        tok = self.token()
        if not tok:
            raise RuntimeError("Kein Zugriffstoken für Home Assistant gespeichert")
        r = await self.engine.http.request(method, f"{await self.base()}{path}", headers={"Authorization": f"Bearer {tok}"}, timeout=10.0, **kw)
        if r.status_code == 401:
            raise RuntimeError("Home Assistant lehnt den Token ab (401)")
        if r.status_code >= 300:
            raise RuntimeError(f"Home Assistant antwortet {r.status_code}: {r.text[:120]}")
        return r

    async def test(self) -> dict:
        try:
            c = (await self._req("GET", "/api/config")).json()
            return {"ok": True, "name": c.get("location_name", ""), "version": c.get("version", ""), "url": await self.base()}
        except Exception as ex:
            return {"ok": False, "error": str(ex) or type(ex).__name__, "url": await self.base()}

    async def plugs(self) -> dict:
        """{switches: [...], power: [...]} with Melli's own switches left out and plugs with a power sensor first."""
        raw = (await self._req("POST", "/api/template", json={"template": TEMPLATE})).text
        d = json.loads(raw)
        units = {p["entity_id"]: p.get("unit", "W") for p in d.get("power", [])}
        state = {p["entity_id"]: p.get("state") for p in d.get("power", [])}
        sw = [s for s in d.get("switches", []) if not s["entity_id"].startswith("switch.melli_")]
        for s in sw:
            s["power"] = [{"entity_id": e, "w": watts(state.get(e), units.get(e, "W"))} for e in s.get("power", [])]
        sw.sort(key=lambda s: (not s["power"], (s.get("device") or s.get("name") or "").lower()))
        pw = [{**p, "w": watts(p.get("state"), p.get("unit"))} for p in d.get("power", [])]
        return {"switches": sw, "power": pw}

    async def read_watts(self, entity: str):
        st = (await self._req("GET", f"/api/states/{entity}")).json()
        return watts(st.get("state"), (st.get("attributes") or {}).get("unit_of_measurement", "W"))

    async def switch(self, entity: str, on: bool):
        """Turn a plug on/off. Only switch.* entities, the kind the plug list offers."""
        if not entity.startswith("switch."):
            raise RuntimeError(f"{entity} ist kein Schalter")
        await self._req("POST", f"/api/services/switch/turn_{'on' if on else 'off'}", json={"entity_id": entity})
        for did, v in self.now.items():
            row = self.engine.db.one("SELECT ha_switch_entity FROM devices WHERE id=?", (did,))
            if row and row["ha_switch_entity"] == entity:
                v["on"] = on

    # ---------------------------------------------------------------- reading the plugs
    async def read_once(self):
        db = self.engine.db
        devs = db.q("""SELECT id, ha_power_entity, ha_switch_entity FROM devices WHERE state IN ('active','paused')
                       AND (COALESCE(ha_power_entity,'')!='' OR COALESCE(ha_switch_entity,'')!='')""")
        now = time.time()
        for d in devs:
            try:
                w, on = None, None
                if d.get("ha_power_entity"):
                    st = (await self._req("GET", f"/api/states/{d['ha_power_entity']}")).json()
                    w = watts(st.get("state"), (st.get("attributes") or {}).get("unit_of_measurement", "W"))
                if d.get("ha_switch_entity"):
                    on = (await self._req("GET", f"/api/states/{d['ha_switch_entity']}")).json().get("state") == "on"
                prev = self.now.get(d["id"]) or {}
                self.now[d["id"]] = {"w": w, "ts": now, "on": on}
                if prev.get("on") != on or (w is not None and abs((prev.get("w") or 0) - w) >= 2):
                    bus = getattr(self.engine, "bus", None)
                    bus and bus.publish("devices")
                if w is not None:
                    db.x("INSERT INTO power_samples(device_id, ts, watts) VALUES(?,?,?)", (d["id"], now, w))
            except Exception as ex:
                self.now[d["id"]] = {"w": None, "ts": now, "on": None, "error": str(ex)[:160]}
        for did in [k for k in self.now if k not in {d["id"] for d in devs}]:
            self.now.pop(did, None)

    async def run(self):
        last_prune = 0.0
        while True:
            try:
                if self.token():
                    await self.read_once()
                if time.time() - last_prune > 3600:
                    self.engine.db.x("DELETE FROM power_samples WHERE ts<?", (time.time() - KEEP_DAYS * 86400,)); last_prune = time.time()
            except Exception as ex:
                log.warning("ha: %s", ex)
            await asyncio.sleep(SAMPLE_S)


def measured_wh(samples: list[tuple[float, float]], since: float, until: float) -> tuple[float, float]:
    """Energy from power samples [(ts, watts)] sorted by time -> (Wh, seconds covered).
    Each sample holds until the next one, but never longer than GAP_S (a hole is not measured)."""
    wh, covered = 0.0, 0.0
    for i, (ts, w) in enumerate(samples):
        nxt = samples[i + 1][0] if i + 1 < len(samples) else until
        a, b = max(ts, since), min(nxt, ts + GAP_S, until)
        if b > a:
            wh += w * (b - a) / 3600.0; covered += b - a
    return wh, covered
