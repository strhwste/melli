"""Discovery scheduler (F1/F1a), health checks, pool state (F2/F3)."""
import asyncio, json, logging, time
import httpx
from . import net, oui, plugins
from .power import can_wake
from .db import DB

log = logging.getLogger("melli")

# F1.9: class -> backoff schedule in seconds (last value = max interval); None = only on reappear
BACKOFF = {
    "rechner": [60, 120, 300],
    "unbekannt": [300, 900, 3600],
    "iot": [86400],
    "mobil": None,
}
MAX_PROBES_PER_ROUND = 20  # F1.12


class Bus:
    def __init__(self):
        self.subs: set[asyncio.Queue] = set()

    def publish(self, kind, data=None):
        for q in list(self.subs):
            try:
                q.put_nowait({"kind": kind, "data": data})
            except asyncio.QueueFull:
                pass

    def subscribe(self):
        q = asyncio.Queue(maxsize=200)
        self.subs.add(q)
        return q

    def unsubscribe(self, q):
        self.subs.discard(q)


class Engine:
    def __init__(self, db: DB, cfg: dict):
        self.db, self.cfg, self.bus = db, cfg, Bus()
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=1.0))
        self.last_present: set[str] = set()   # device keys present last round
        self.on_pool_change = None             # callback -> LiteLLM sync
        # model names LiteLLM really serves right now (kept by the sync; None = not read yet). The pool view in our DB can run ahead of it:
        # live 18.12., a model came back from "broken" while LiteLLM, slow on a busy HOAS, did not have it yet, and `auto` sent requests into a 400.
        self.litellm_models: set[str] | None = None
        self.retyped: dict[int, float] = {}          # endpoint id -> when an "openai" server was last asked for its real type
        self.probing: set[int] = set()
        self.misses: dict[int, int] = {}       # endpoint id -> failed health checks in a row while still counted online
        self.scan_stats = {"rounds": 0, "probes": 0, "last_round": 0.0}
        self.notifier = None
        self.bad: dict[tuple, dict] = {}      # (device name, model) -> {"fails": [ts], "until": ts, "err": str}
        from .flow import Flow
        self.flow = Flow(int(cfg.get("slots_per_device", 1)))
        from .waitroom import WaitRoom
        self.waitroom = WaitRoom(self)
        from .ondemand import OnDemand
        self.ondemand = OnDemand(self)        # speech servers that Melli starts only when a request needs them

    # ---------- settings ----------
    def s(self, key, default=None):
        return self.db.get(key, self.cfg.get(key, default))

    def ports(self, mobile=False):
        p = dict(plugins.DEFAULT_PORTS)
        for extra in self.s("extra_ports", []) or []:
            p[int(extra)] = "openai"
        if mobile:
            keep = {11434, *[int(x) for x in self.s("extra_ports", []) or []]}
            p = {k: v for k, v in p.items() if k in keep}
        return p

    # ---------- device identity (F1.4) ----------
    def device_for(self, ip, mac):
        vendor, klass = oui.classify(mac)
        if klass == "mobil":
            host = net.reverse_dns(ip)
            d = self.db.one("SELECT * FROM devices WHERE hostname=? AND hostname!='' AND device_class='mobil'", (host,)) if host else None
            if not d:
                d = self.db.one("SELECT * FROM devices WHERE mac=?", (mac,))
        else:
            d = self.db.one("SELECT * FROM devices WHERE mac=?", (mac,))
        created = False
        if not d:
            host = net.reverse_dns(ip)
            did = self.db.x(
                "INSERT INTO devices(mac,hostname,display_name,last_ip,state,device_class,vendor,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                (mac, host, host or ip, ip, "seen", klass, vendor, time.time()))
            d = self.db.one("SELECT * FROM devices WHERE id=?", (did,))
            created = True
        return d, created

    # ---------- presence round (F1.6/F1.7) ----------
    async def presence_round(self, force_all=False):
        subnet = self.s("subnet") or net.local_subnet()
        if not subnet:
            return
        if self.s("arp_poke", True):
            await net.arp_poke(subnet)
        table = net.arp_table()
        now = time.time()
        present_keys, to_probe = set(), []
        for ip, mac in table.items():
            if not self._in_subnet(ip, subnet):
                continue
            d, created = self.device_for(ip, mac)
            present_keys.add(d["id"])
            returned = created or d["id"] not in self.last_present
            upd = {"last_seen": now, "last_ip": ip, "present": 1}
            if d["mac"] != mac and d["device_class"] == "mobil":
                upd["mac"] = mac
            if not d["hostname"]:
                h = net.reverse_dns(ip)
                if h:
                    upd["hostname"] = h
                    if d["display_name"] in ("", d["last_ip"], ip):
                        upd["display_name"] = h
            self.db.update("devices", "id", d["id"], **upd)
            d.update(upd)
            if d["state"] == "ignored" and d["ignore_once"] and returned and not created:
                self.db.update("devices", "id", d["id"], ignore_once=0, state="seen")
                d["state"] = "seen"
            if self.should_probe(d, returned, now) or force_all:
                to_probe.append(d)
        gone = self.last_present - present_keys
        for did in gone:
            self.db.update("devices", "id", did, present=0)
            self.db.log(did, "gone")
            d = self.db.one("SELECT * FROM devices WHERE id=?", (did,))
            if d and d["state"] == "ignored" and d["ignore_once"]:
                self.db.update("devices", "id", did, ignore_once=0, state="seen")
        self.last_present = present_keys
        # F1.12: rechner first, max 20 port probes (one probe = one port connect)
        order = {"rechner": 0, "unbekannt": 1, "mobil": 2, "iot": 3}
        to_probe.sort(key=lambda d: order.get(d["device_class"], 9))
        budget = MAX_PROBES_PER_ROUND
        for d in to_probe:
            n = len(self.ports(d["device_class"] == "mobil"))
            if budget < n and budget < MAX_PROBES_PER_ROUND:
                break  # rest next round
            budget -= n
            await self.probe_device(d)
        self.scan_stats.update(rounds=self.scan_stats["rounds"] + 1, last_round=now)
        self.bus.publish("devices")

    @staticmethod
    def _in_subnet(ip, cidr):
        import ipaddress
        return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr, strict=False)

    def should_probe(self, d, returned, now):
        """F1.9/F1.10/F1.11 decision logic."""
        if d["state"] in ("ignored",) and not d["ignore_once"]:
            # "always ignore": never probe
            return False
        pol = d["scan_policy"]
        if pol == "nie":
            return False
        if pol == "immer":
            return now >= d["next_probe_at"]
        if d["has_server"]:
            # known inference host: online -> health loop; offline -> only on return
            return returned
        if returned:
            return True
        sched = BACKOFF.get(d["device_class"])
        if sched is None:
            return False
        return now >= d["next_probe_at"]

    def schedule_next(self, d, found):
        if found:
            self.db.update("devices", "id", d["id"], probe_misses=0, next_probe_at=0)
            return
        sched = BACKOFF.get(d["device_class"])
        misses = d["probe_misses"] + 1
        if sched is None:
            nxt = 0
        else:
            nxt = time.time() + sched[min(misses - 1, len(sched) - 1)] if d["device_class"] != "iot" else time.time() + sched[0]
        self.db.update("devices", "id", d["id"], probe_misses=misses, next_probe_at=nxt)

    # ---------- probing (F1.3) ----------
    async def probe_device(self, d, ip=None, only_ports=None):
        """only_ports: check exactly these (setup assistant: the port of the server the guide just installed)."""
        ip = ip or d["last_ip"]
        if not ip or d["id"] in self.probing:
            return []
        self.probing.add(d["id"])
        try:
            mobile = d["device_class"] == "mobil"
            ports = {int(p): "openai" for p in only_ports} if only_ports else self.ports(mobile)
            known = {int(e["port"]): e["server_type"] for e in self.db.q("SELECT port, server_type FROM endpoints WHERE device_id=?", (d["id"],))}
            for p in known:
                ports.setdefault(p, "openai")        # where a server was found before (a phone's app on 8000), on any address
            self.scan_stats["probes"] += len(ports)
            sem = asyncio.Semaphore(int(self.s("parallel", 64)))
            found = []

            async def one(port):
                async with sem:
                    try:
                        _, w = await asyncio.wait_for(asyncio.open_connection(ip, port), float(self.s("connect_timeout", 0.3)))
                        w.close()
                    except Exception:
                        return
                    fp = await plugins.fingerprint(self.http, ip, port)
                    if fp and fp.server_type == "openai" and known.get(port, "openai") != "openai":
                        fp = await plugins.fingerprint(self.http, ip, port) or fp      # one slow answer is enough to miss the real type: ask again
                    if fp:
                        found.append((port, fp))

            await asyncio.gather(*(one(p) for p in ports))
            for port, fp in found:
                self.upsert_endpoint(d, ip, port, fp)
            self.schedule_next(d, bool(found))
            return found
        finally:
            self.probing.discard(d["id"])

    def upsert_endpoint(self, d, ip, port, fp: plugins.ProbeResult):
        base = f"http://{ip}:{port}"
        ex = self.db.one("SELECT * FROM endpoints WHERE device_id=? AND port=?", (d["id"], port))
        if ex:
            eid = ex["id"]
            self.db.update("endpoints", "id", eid, server_type=fp.server_type, base_url=base, status="online", last_check=time.time(), error="")
        else:
            eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status,last_check) VALUES(?,?,?,?,?,?)",
                            (d["id"], fp.server_type, port, base, "online", time.time()))
        self.store_models(eid, fp.models)
        if not d["has_server"]:
            self.db.update("devices", "id", d["id"], has_server=1)
        if d["state"] == "seen":
            new = "active" if self.s("auto_accept", False) else "proposed"
            self.db.update("devices", "id", d["id"], state=new)
            self.db.log(d["id"], "proposal" if new == "proposed" else "auto-accepted", f"{fp.server_type} {len(fp.models)} Modelle")
            self.bus.publish("proposal", {"device_id": d["id"]})
            if new == "proposed":
                self.fire("new_proposal", str(d["id"]), f"Neuer Server auf {d['display_name']}", f"{fp.server_type}, {len(fp.models)} Modelle")
            if new == "active":
                self.changed()

    def store_models(self, eid, models):
        def _vis(m):
            v = getattr(m, "vision", None)
            return None if v is None else int(v)
        old = {o["model_id"]: o for o in self.db.q("SELECT * FROM offers WHERE endpoint_id=?", (eid,))}
        seen = set()
        for m in models:
            seen.add(m.id)
            if m.id in old:
                self.db.x("UPDATE offers SET loaded=?, context_length=?, loaded_context=?, size_bytes=?, kind=?, vision=? WHERE endpoint_id=? AND model_id=?",
                          (int(m.loaded), m.context_length, m.loaded_context, m.size_bytes, getattr(m, "kind", ""), _vis(m), eid, m.id))
            else:
                self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context,size_bytes,kind,vision) VALUES(?,?,?,?,?,?,?,?)",
                          (eid, m.id, int(m.loaded), m.context_length, m.loaded_context, m.size_bytes, getattr(m, "kind", ""), _vis(m)))
        for mid in set(old) - seen:
            self.db.x("DELETE FROM offers WHERE endpoint_id=? AND model_id=?", (eid, mid))

    # ---------- health (F1.5/F3.1) ----------
    async def health_round(self):
        eps = self.db.q("""SELECT e.*, d.state AS dstate, d.device_class AS dclass, d.display_name AS dname
                           FROM endpoints e JOIN devices d ON d.id=e.device_id WHERE d.state IN ('active','proposed','paused')""")
        now = time.time()
        due = []
        for e in eps:
            interval = float(self.s("health_mobile_s", 60)) if e["dclass"] == "mobil" else float(self.s("health_s", 10))
            if now - e["last_check"] >= interval - 0.5:
                due.append(e)
        results = await asyncio.gather(*(self.check_endpoint(e) for e in due), return_exceptions=True)
        if any(r is True for r in results):
            self.changed()
            self.bus.publish("devices")

    RETYPE_S = 300                # how often an unidentified server is asked again what it is

    async def retype(self, e, models):
        """A server stored as plain "openai" may only have been unrecognised: live 26.12., Strata was found while it had no model yet (it is
        told apart by its model list), stayed "openai" and thus at 8000 tokens of context, and every larger request got 400. So ask again when
        its models change, and now and then. -> ProbeResult of the real type, or None."""
        ids = {m.id for m in models}
        changed = ids != {o["model_id"] for o in self.db.q("SELECT model_id FROM offers WHERE endpoint_id=?", (e["id"],))}
        if not ids or (not changed and time.time() - self.retyped.get(e["id"], 0) < self.RETYPE_S):
            return None
        self.retyped[e["id"]] = time.time()
        u = httpx.URL(e["base_url"])
        try:
            fp = await asyncio.wait_for(plugins.fingerprint(self.http, u.host, u.port or e["port"]), 10)
        except Exception:
            return None
        return fp if fp and fp.server_type != "openai" else None

    async def check_endpoint(self, e) -> bool:
        """returns True if routing-relevant state changed"""
        plugin = plugins.by_type(e["server_type"])
        base = e["base_url"]
        status, err, models = "online", "", None
        try:
            ok = await plugin.health(self.http, base)
            if not ok:
                status, err = "degraded", "health check failed"
            else:
                models = await plugin.list_models(self.http, base)
                fp = await self.retype(e, models) if e["server_type"] == "openai" else None
                if fp:
                    models = fp.models
                    self.db.update("endpoints", "id", e["id"], server_type=fp.server_type)
                    self.db.log(e["device_id"], "retyped", f"Port {e['port']}: {fp.server_type} statt openai")
                    log.info(json.dumps({"event": "retyped", "device": e["dname"], "port": e["port"], "to": fp.server_type}))
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, OSError) as ex:
            status, err = "offline", type(ex).__name__
        except Exception as ex:
            status, err = "degraded", f"{type(ex).__name__}: {ex}"[:200]
        if status == "offline" and e["status"] == "online":
            # One missed check is not "offline" yet: live 18.12., a HOAS short of memory stalled Melli itself, servers that answered in 2 ms
            # counted as offline, and every flip took their models out of LiteLLM and back (requests in between got 400).
            n = self.misses[e["id"]] = self.misses.get(e["id"], 0) + 1
            if n < int(self.s("offline_after", 2)):
                self.db.update("endpoints", "id", e["id"], last_check=time.time())
                return False
        self.misses.pop(e["id"], None)
        changed = status != e["status"]
        sig_before = self.models_sig(e["id"])
        if models is not None:
            self.store_models(e["id"], models)
        self.db.update("endpoints", "id", e["id"], status=status, last_check=time.time(), error=err)
        if status == "online":
            self.db.update("devices", "id", e["device_id"], last_seen=time.time(), present=1)
        if changed:
            self.db.log(e["device_id"], status, err)
            self.bus.publish("status", {"device_id": e["device_id"], "status": status})
            log.info(json.dumps({"event": "status", "device": e["dname"], "from": e["status"], "to": status}))
            self.notify_status(e, status)
            if status == "online" and e["status"] == "offline":
                # F1.7 returning host: re-check all ports right away
                d = self.db.one("SELECT * FROM devices WHERE id=?", (e["device_id"],))
                asyncio.create_task(self.probe_device(d))
        return changed or sig_before != self.models_sig(e["id"])

    def notify_status(self, e, status):
        if not self.notifier or e["id"] in self.ondemand.ids():      # started and stopped by Melli on purpose: not news
            return
        recent = self.db.one("SELECT COUNT(*) n FROM requests WHERE device=? AND ts>?", (e["dname"], time.time() - 60))["n"]
        if status == "offline" and e["status"] == "online" and e["dstate"] == "active":
            self.fire("device_offline_unexpected", e["dname"], f"{e['dname']} ist offline" + (" (während laufender Anfragen)" if recent else ""), "Melli")
        elif status == "degraded":
            self.fire("server_degraded", e["dname"], f"Server auf {e['dname']} gestört", e.get("error", ""))

    def fire(self, event, key, title, body):
        if self.notifier:
            try:
                asyncio.get_running_loop().create_task(self.notifier.notify(event, key, title, body))
            except RuntimeError:
                pass

    BAD_AFTER, BAD_WINDOW_S, BAD_FOR_S = 2, 120, 300
    LOAD_FAIL_S = 3600            # a model that cannot even be loaded fails the same way next time (live: bonsai-27b on the Surface, twice)

    @staticmethod
    def is_backend_error(err: str) -> bool:
        """5xx / connection problems count against a device; 4xx (our own bad request) never do."""
        e = (err or "").lower()
        return any(x in e for x in ("internalservererror", "error code: 5", "connection", "timeout", "timed out", "bad gateway", "unavailable", "failed to resolve", "failed to load"))

    def report_result(self, device: str, model: str, ok: bool, err: str = "", now=None):
        """Real requests are the ground truth: the health check only sees the model list, not whether inference works."""
        if not device or not model:
            return
        now = now or time.time()
        k = (device, model)
        if ok:
            if self.bad.pop(k, None) and self.bad is not None:
                self.changed()
            return
        if not self.is_backend_error(err):
            return
        e = self.bad.setdefault(k, {"fails": [], "until": 0, "err": ""})
        e["fails"] = [t for t in e["fails"] if now - t < self.BAD_WINDOW_S] + [now]
        e["err"] = err[:200]
        load_fail = "failed to load" in (err or "").lower()
        if (load_fail or len(e["fails"]) >= self.BAD_AFTER) and e["until"] < now:
            e["until"] = now + (self.LOAD_FAIL_S if load_fail else self.BAD_FOR_S)
            log.info(json.dumps({"event": "model_broken", "device": device, "model": model, "error": e["err"]}))
            d = self.db.one("SELECT id FROM devices WHERE display_name=?", (device,))
            self.db.log(d["id"] if d else None, "model-broken", f"{model}: {e['err']}")
            self.fire("server_degraded", f"{device}:{model}", f"{model} antwortet auf {device} nicht", e["err"])
            self.changed(); self.bus.publish("devices")

    TOO_BIG_SHARE = 2 / 3         # `chars` counts the messages only (pictures as base64 included), not tools and JSON: two thirds of the limit already counts

    def too_big(self, device: str, model: str, chars) -> str:
        """A failed request that was probably too big for its server: a note for the person, '' otherwise. Such a failure says nothing
        about the model (live 18.12.: one 12-MiB-plus OpenCode conversation locked Strata's model for everyone, Hermes got 503)."""
        if not device or not model or not chars:
            return ""
        mid = model.split("/", 1)[1] if model.startswith(("local/", "openai/")) else model
        row = self.db.one("""SELECT e.server_type FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                             WHERE d.display_name=? AND o.model_id=? LIMIT 1""", (device, mid))
        limit = plugins.by_type(row["server_type"]).max_request_bytes if row else None
        if not limit or int(chars) < limit * self.TOO_BIG_SHARE:
            return ""
        mb = lambda n, d: f"{n / 1024 ** 2:.{d}f}".replace(".", ",")
        return (f"Anfrage vermutlich zu groß für {row['server_type'].capitalize()} auf {device} (etwa {mb(int(chars), 1)} MB, "
                f"angenommen werden höchstens {mb(limit, 0)} MB): Unterhaltung neu beginnen oder Bilder weglassen")

    def is_bad(self, device: str, model: str, now=None) -> bool:
        e = self.bad.get((device, model))
        return bool(e and e["until"] > (now or time.time()))

    def models_sig(self, eid):
        return json.dumps([(o["model_id"], o["loaded"]) for o in self.db.q("SELECT model_id,loaded FROM offers WHERE endpoint_id=? ORDER BY model_id", (eid,))])

    def changed(self):
        if self.on_pool_change:
            self.on_pool_change()

    # ---------- pool actions (F2) ----------
    def accept(self, did):
        self.db.update("devices", "id", did, state="active")
        self.db.log(did, "accepted")
        self.changed(); self.bus.publish("devices")

    def ignore(self, did, forever=False):
        if forever:
            self.db.update("devices", "id", did, state="ignored", ignore_once=0)
        else:
            self.db.update("devices", "id", did, state="ignored", ignore_once=1)
        self.db.log(did, "ignored-forever" if forever else "ignored-once")
        self.changed(); self.bus.publish("devices")

    # ---------- views (F3) ----------
    def devices_view(self):
        out = []
        for d in self.db.q("SELECT * FROM devices WHERE state!='seen' OR present=1 ORDER BY priority DESC, display_name"):
            eps = self.db.q("SELECT * FROM endpoints WHERE device_id=?", (d["id"],))
            for e in eps:
                od = self.ondemand.conf(e["id"])
                e["ondemand"] = {**od, "state": self.ondemand.state.get(e["id"], "")} if od else None
                e["models"] = self.db.q("SELECT model_id, loaded, context_length, loaded_context FROM offers WHERE endpoint_id=? ORDER BY model_id", (e["id"],))
                for m in e["models"]:
                    bad = self.bad.get((d["display_name"], m["model_id"]))
                    m["broken"] = bad["err"] if bad and bad["until"] > time.time() else None
            d["endpoints"] = eps
            if not eps:
                d["status"] = "online" if d["present"] else "offline"
            else:
                sts = {e["status"] for e in eps}
                d["status"] = "online" if "online" in sts else ("degraded" if "degraded" in sts else "offline")
            out.append(d)
        return out

    def models_view(self):
        m = {}
        for r in self.db.q("""SELECT o.model_id, o.loaded, e.status, e.server_type, d.id did, d.display_name, d.state
                              FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                              WHERE d.state IN ('active','paused')"""):
            m.setdefault(r["model_id"], []).append({"device": r["display_name"], "device_id": r["did"], "status": r["status"],
                                                    "loaded": bool(r["loaded"]), "paused": r["state"] == "paused", "server": r["server_type"]})
        return [{"model": k, "devices": v} for k, v in sorted(m.items())]

    def route_check(self, model, need=None, legacy=False):
        """Used by the LiteLLM pre-call hook (F4.4/F5.2/F21/F22). `need` = estimated PROMPT tokens (without the answer length).
        -> dict(online, offline, wake, have, context_short, always_local, ...)
        have: the largest effective context among the online deployments (F21.4: unknown = 8000). The hook clamps the answer length
        to it and then only sends to deployments that hold prompt + clamped answer, so the request lands where it fits best.
        legacy: an older hook (before F21, still running until LiteLLM restarts) sends need = prompt + max_tokens; judge that sum as before."""
        from . import tokens
        base = model[6:] if isinstance(model, str) and model.startswith("local/") else model     # twins: same devices as the plain name
        sel = """SELECT d.id did, d.display_name name, d.mac, d.auto_wake, d.wol_enabled, d.ha_switch_entity, d.wake_via, d.state, d.usage_state, e.status,
                        o.model_id, o.loaded, o.loaded_context, o.context_length
                 FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                 WHERE o.model_id=? AND d.state IN ('active','paused')"""
        rows = self.db.q(sel, (base,))
        alias = self.db.one("SELECT * FROM aliases WHERE name=?", (base,))
        if alias:
            try:
                mids = json.loads(alias["models"] or "[]")
            except Exception:
                mids = []
            for mid in mids if isinstance(mids, list) else []:
                rows += self.db.q(sel, (mid,))
        ok = lambda r: r["status"] == "online" and r["state"] == "active" and r["usage_state"] in ("frei", "pool-modus") and not self.is_bad(r["name"], r["model_id"])
        always_local = bool(alias and alias.get("always_local"))
        ext = None if always_local else self.db.one("SELECT * FROM externals WHERE name=? AND enabled=1", (base,))     # F22.2: never external
        rule = ext["rule"] if ext else "lokal"
        online_rows = [r for r in rows if ok(r)]
        ctx = None
        have = None
        if online_rows:
            effs = [tokens.effective_ctx(r["loaded"], r["loaded_context"], r["context_length"]) for r in online_rows]
            have = max(effs)
            if need:
                mx = max((r["context_length"] or 0) for r in online_rows) or None
                if (int(need) > have) if legacy else not tokens.fits(int(need), have):
                    ctx = {"need": int(need), "have": int(have), "min_out": tokens.MIN_OUT, "model_max": mx,
                           "reload_possible": bool(mx and tokens.fits(int(need), mx))}
        remote = any(base in ((p.get("grant_in") or {}).get("models", [])) for p in (self.db.get("stinson_partners", {}) or {}).values() if p.get("state") == "active")
        return {"limits": self.s("request_limits") or {}, "alias_strategy": alias["strategy"] if alias else None, "has_remote": remote and not always_local,
                "context_short": ctx, "have": have, "min_out": tokens.MIN_OUT, "always_local": always_local,
                "online": [r["name"] for r in rows if ok(r)], "rule": rule, "has_external": bool(ext),
                "known_external": bool(ext),
                "offline": sorted({r["name"] for r in rows if not ok(r)}),
                "wake": [r for r in rows if not ok(r) and r["auto_wake"] and can_wake(r) and r["state"] == "active"],
                "known": bool(rows) or bool(ext)}

    # ---------- loops ----------
    async def run(self):
        async def presence_loop():
            while True:
                try:
                    await self.presence_round()
                except Exception:
                    log.exception("presence_round failed")
                await asyncio.sleep(float(self.s("scan_interval", 60)))

        async def health_loop():
            while True:
                try:
                    await self.health_round()
                except Exception:
                    log.exception("health_round failed")
                await asyncio.sleep(2)

        await asyncio.gather(presence_loop(), health_loop())
