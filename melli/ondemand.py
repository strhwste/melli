"""Start on demand: a speech server in Docker (Whisper, TTS) that is normally stopped to save memory.

A request for it arrives at the LiteLLM hook -> POST /internal/ondemand -> Melli starts the container over SSH, waits until
/health (or /healthz) answers, and the request goes on. After `idle_min` minutes without a request (and none running) Melli
stops it again — unless the per-service switch "automatisch ausschalten" (Settings) is off; it then starts on demand but never
stops by itself. The LiteLLM deployment stays registered while the container is stopped (see litellm_sync.desired), otherwise
LiteLLM would reject the request as "unknown model" before anything could start it.

Setting in the db under "ondemand": {"<endpoint id>": {"container": "melli-whisper", "idle_min": 10, "autostop": true}}.
"""
import asyncio, json, logging, re, time
import httpx
from . import ssh

log = logging.getLogger("melli")
KEY = "ondemand"
LEGACY_AUTOSTOP_KEY = "ondemand_autostop"   # the old global switch: migrated to the per-service setting once, then removed
_MISSING = object()
TYPES = ("whisper", "tts")
DEFAULT_NAMES = {"whisper": "whisper-1", "tts": "tts-1"}    # the OpenAI default names litellm_sync points at these servers
DEFAULT_IDLE_MIN = 10
START_TIMEOUT_S = 90
ACTIVE_MAX_S = 900                       # a request whose end never arrived stops blocking the switch-off after this
CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


class OnDemand:
    def __init__(self, engine):
        self.e = engine
        self.locks: dict[int, asyncio.Lock] = {}
        self.last_used: dict[int, float] = {}
        self.state: dict[int, str] = {}       # endpoint id -> "startet" / "läuft" / "aus" / "Fehler: …"
        self.active: dict[str, tuple] = {}    # request id -> (endpoint ids, t0)
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(3.0, connect=1.5))
        self._migrate_autostop()

    # ---------- settings ----------
    def all(self) -> dict[int, dict]:
        return {int(k): v for k, v in (self.e.db.get(KEY, {}) or {}).items() if (v or {}).get("container")}

    def conf(self, eid):
        return self.all().get(int(eid))

    def _migrate_autostop(self):
        """The autostop switch used to be global; it is a per-service setting now.
        Carry the old value over once, then remove the old key."""
        old = self.e.db.get(LEGACY_AUTOSTOP_KEY, _MISSING)
        if old is _MISSING:
            return
        raw = dict(self.e.db.get(KEY, {}) or {})
        for eid, c in raw.items():
            if isinstance(c, dict) and "autostop" not in c:
                c["autostop"] = bool(old)
        self.e.db.put(KEY, raw)
        self.e.db.delete(LEGACY_AUTOSTOP_KEY)
        log.info(json.dumps({"event": "ondemand_autostop_migrated", "value": bool(old)}))

    # ---------- per-service switch: stop automatically when idle? ----------
    def set_autostop(self, eid: int, on: bool):
        raw = dict(self.e.db.get(KEY, {}) or {})
        c = raw.get(str(eid)) or {}
        if not c.get("container"):
            raise ValueError("Dieser Dienst ist nicht eingeschaltet.")
        raw[str(eid)] = {**c, "autostop": bool(on)}
        self.e.db.put(KEY, raw)

    def ids(self) -> set[int]:
        return set(self.all())

    def configure(self, eid: int, container: str | None, idle_min=DEFAULT_IDLE_MIN):
        """container None/empty switches it off (the container is then left as it is).
        The name is kept in "last" so the settings can offer it again when it is switched back on."""
        raw = dict(self.e.db.get(KEY, {}) or {})
        old = raw.get(str(eid)) or {}
        if not container:
            raw[str(eid)] = {"container": "", "idle_min": int(old.get("idle_min", DEFAULT_IDLE_MIN)),
                             "last": old.get("container") or old.get("last") or "",
                             "autostop": bool(old.get("autostop", True))}
        else:
            if not CONTAINER_RE.match(container):
                raise ValueError("Containername: nur Buchstaben, Ziffern, Punkt, Strich, Unterstrich")
            idle = int(idle_min)
            if not 1 <= idle <= 24 * 60:
                raise ValueError("Ruhezeit: 1 bis 1440 Minuten")
            raw[str(eid)] = {"container": container, "idle_min": idle, "last": container,
                             "autostop": bool(old.get("autostop", True))}
            self.last_used.setdefault(int(eid), time.time())
        self.e.db.put(KEY, raw)

    def last_container(self, eid):
        """Container name this endpoint had the last time it was configured (also when it is switched off)."""
        return (self.e.db.get(KEY, {}).get(str(eid)) or {}).get("last") or ""

    @staticmethod
    def containers_on_port(inspect_out: str, port: int) -> list[str]:
        """Lines of `docker inspect -f '{{.Name}} {{json .HostConfig.PortBindings}}'` -> containers publishing that host port."""
        out = []
        for line in (inspect_out or "").splitlines():
            name, _, js = line.strip().partition(" ")
            try:
                binds = json.loads(js) or {}
            except Exception:
                continue
            if any(str(b.get("HostPort")) == str(port) for bl in binds.values() for b in (bl or [])):
                out.append(name.lstrip("/"))
        return out

    # ---------- which servers does a request need ----------
    def endpoints_for(self, model: str) -> list[dict]:
        on = self.ids()
        if not on or not model:
            return []
        rows = self.e.db.q("""SELECT e.*, o.model_id, d.display_name dname FROM endpoints e JOIN offers o ON o.endpoint_id=e.id
                              JOIN devices d ON d.id=e.device_id WHERE d.state='active'""")
        out = {}
        for r in rows:
            if r["id"] in on and r["server_type"] in TYPES and model in (r["model_id"], DEFAULT_NAMES[r["server_type"]]):
                out[r["id"]] = r
        return list(out.values())

    # ---------- start ----------
    async def healthy(self, base: str) -> bool:
        for path in ("/health", "/healthz"):       # Talkies serves its liveness under /healthz
            try:
                if (await self.http.get(base.rstrip("/") + path)).status_code == 200:
                    return True
            except Exception:
                pass
        return False

    async def ensure(self, model: str, rid: str = "") -> dict:
        """Called before a speech request goes out. -> {ok, started: [...], waited_s} or {ok: False, error}"""
        eps = self.endpoints_for(model)
        if not eps:
            return {"ok": True, "started": [], "waited_s": 0}
        if rid:
            self.active[rid] = ([e["id"] for e in eps], time.time())
        res = await asyncio.gather(*(self._ensure_one(e) for e in eps))
        good = [r for r in res if r["ok"]]
        if not good:
            self.active.pop(rid, None)
            return {"ok": False, "error": res[0]["error"]}
        return {"ok": True, "started": [r["started"] for r in good if r.get("started")], "waited_s": max(r.get("waited_s", 0) for r in good)}

    async def _ensure_one(self, e) -> dict:
        eid, c = e["id"], self.conf(e["id"])
        self.last_used[eid] = time.time()
        if await self.healthy(e["base_url"]):
            self.state[eid] = "läuft"
            return {"ok": True}
        lock = self.locks.setdefault(eid, asyncio.Lock())
        async with lock:                                     # two requests at once -> one docker start
            if await self.healthy(e["base_url"]):
                return {"ok": True}
            if not ssh.ssh_enabled(self.e.cfg):                        # F22.7: Melli cannot start it, say so instead of an SSH error
                return self._fail(eid, f"{e['dname']}: {c['container']} ist aus, und SSH ist abgeschaltet. Melli kann ihn nicht starten.")
            d = self.e.db.one("SELECT * FROM devices WHERE id=?", (e["device_id"],))
            name = c["container"]
            t0 = time.time()
            self.state[eid] = "startet"
            self.e.bus.publish("devices")
            try:
                r = await ssh.run(self.e.cfg, d, f"docker start {name}", timeout=30)
            except PermissionError as ex:
                return self._fail(eid, f"{e['dname']}: SSH-Schlüssel des Rechners nicht bestätigt ({ex}).")
            except (OSError, asyncio.TimeoutError) as ex:
                return self._fail(eid, f"{e['dname']}: per SSH nicht erreichbar ({type(ex).__name__}), {name} konnte nicht gestartet werden.")
            except Exception as ex:
                return self._fail(eid, f"{e['dname']}: Start von {name} fehlgeschlagen ({type(ex).__name__}: {ex}).")
            if r["exit"] != 0:
                return self._fail(eid, f"{e['dname']}: Docker konnte {name} nicht starten: {(r['stderr'] or r['stdout']).strip()[-200:]}")
            while time.time() - t0 < START_TIMEOUT_S:
                if await self.healthy(e["base_url"]):
                    waited = round(time.time() - t0, 1)
                    self.state[eid] = "läuft"
                    self.last_used[eid] = time.time()
                    self.e.bad = {k: v for k, v in self.e.bad.items() if k[0] != e["dname"]}   # errors from while it was off do not count
                    self.e.db.update("endpoints", "id", eid, status="online", last_check=time.time(), error="")
                    self.e.db.log(e["device_id"], "ondemand-start", f"{name} in {waited} s")
                    log.info(json.dumps({"event": "ondemand_start", "container": name, "device": e["dname"], "waited_s": waited}))
                    self.e.bus.publish("devices")
                    return {"ok": True, "started": name, "waited_s": waited}
                await asyncio.sleep(1)
            return self._fail(eid, f"{name} auf {e['dname']} wurde gestartet, antwortet aber nach {START_TIMEOUT_S} s noch nicht.")

    def _fail(self, eid, msg):
        self.state[eid] = "Fehler: " + msg
        log.warning(json.dumps({"event": "ondemand_failed", "endpoint": eid, "error": msg}))
        self.e.bus.publish("devices")
        return {"ok": False, "error": msg}

    def end(self, rid: str, now=None):
        """A request finished: the idle time starts now."""
        a = self.active.pop(rid, None)
        if a:
            for eid in a[0]:
                self.last_used[eid] = now or time.time()

    # ---------- stop when idle ----------
    def due_for_stop(self, eid: int, now: float) -> bool:
        c = self.conf(eid)
        if not c or not c.get("autostop", True):     # switch off for this service: it stays on
            return False
        if any(eid in ids and now - t0 < ACTIVE_MAX_S for ids, t0 in self.active.values()):
            return False
        lu = self.last_used.get(eid)
        if lu is None:                       # after a restart of Melli: give it the full idle time
            self.last_used[eid] = now
            return False
        return now - lu >= float(c["idle_min"]) * 60

    async def tick(self, now=None):
        now = now or time.time()
        for rid in [k for k, (_, t0) in self.active.items() if now - t0 > ACTIVE_MAX_S]:
            self.active.pop(rid, None)
        if not ssh.ssh_enabled(self.e.cfg):                            # F22.7: no stopping over SSH; the services just keep running
            return
        for eid, c in self.all().items():
            if not self.due_for_stop(eid, now) or self.locks.get(eid, asyncio.Lock()).locked():
                continue
            e = self.e.db.one("SELECT e.*, d.display_name dname FROM endpoints e JOIN devices d ON d.id=e.device_id WHERE e.id=?", (eid,))
            if not e or not await self.healthy(e["base_url"]):
                self.state[eid] = "aus"
                continue
            d = self.e.db.one("SELECT * FROM devices WHERE id=?", (e["device_id"],))
            try:
                r = await ssh.run(self.e.cfg, d, f"docker stop {c['container']}", timeout=60)
                ok = r["exit"] == 0
                err = (r["stderr"] or r["stdout"]).strip()[-200:]
            except Exception as ex:
                ok, err = False, f"{type(ex).__name__}: {ex}"
            if ok:
                self.state[eid] = "aus"
                self.e.db.update("endpoints", "id", eid, status="offline", last_check=time.time(), error="gestoppt (startet bei Bedarf)")
                self.e.db.log(e["device_id"], "ondemand-stop", f"{c['container']} nach {c['idle_min']} min Ruhe")
                log.info(json.dumps({"event": "ondemand_stop", "container": c["container"], "device": e["dname"]}))
                self.e.bus.publish("devices")
            else:
                self.state[eid] = "Fehler beim Stoppen: " + err
                self.last_used[eid] = now          # try again after another idle period, not every 30 s

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("ondemand tick failed")
            await asyncio.sleep(30)
