"""Waking and switching off machines: Wake-on-LAN, a Home Assistant plug, or both.

Waking: plug on (the BIOS option "power on after AC loss" then boots the machine by itself), and with "both" a
Wake-on-LAN packet a few seconds later, once the network card has standby power again.

Switching off is deliberately careful. The plug is only cut when ALL of this holds:
  - the machine has a power meter (otherwise "off" cannot be checked) and a plug Melli may switch it on with again,
  - it is not the pool host itself (Home Assistant and Melli run there) and not a phone,
  - no request is running on it, it is "frei"/"pool-modus", and it had no request for sleep_after_min minutes,
  - Melli shut it down over SSH and the meter then read below plug_off_watts twice in a row.
If the watts stay high (Windows waiting for an app, a sudo password missing), the plug stays on and the reason is logged.
A wake-up while a shutdown is in progress cancels the switch-off."""
import asyncio, ipaddress, logging, socket, time
from . import net, ssh

log = logging.getLogger("melli")
WAKE_VIA = ("wol", "plug", "both")
PLUG_TO_WOL_S = 8          # the network card needs a moment of standby power before it listens for the magic packet
OFF_W_DEFAULT = 15.0       # below this a PC is off (or at most in standby); monitors on the same strip may need more
SHUTDOWN_WAIT_S = 240      # how long a shutdown may take before Melli gives up and leaves the plug on
CHECK_EVERY_S = 10
RETRY_AFTER_FAIL_S = 3600
AGENT_FRESH_S = 300        # the idle timer needs a usage report this recent: without the agent nobody knows if someone sits at the machine
WIN_DELAY_S = 60           # Windows shows a message and can still be cancelled with "shutdown /a"
SUDO_HINT = "Herunterfahren braucht Rechte ohne Passwort (sudo). Anleitung auf der Seite des Rechners."


def own_ips() -> set[str]:
    """Addresses of the machine Melli runs on (control runs on the host network)."""
    out = {"127.0.0.1"}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("192.0.2.1", 9)); out.add(s.getsockname()[0]); s.close()
    except Exception:
        pass
    try:
        for fam, *_rest, addr in socket.getaddrinfo(socket.gethostname(), None):
            out.add(addr[0])
    except Exception:
        pass
    return out


_own = {"t": 0.0, "v": set()}


def _own_ips_cached() -> set[str]:
    """The MQTT loop asks for every machine every 10 s; the addresses of this host do not change that fast."""
    if time.time() - _own["t"] > 60:
        _own.update(t=time.time(), v=own_ips())
    return _own["v"]


def is_pool_host(d: dict, ips: set[str] | None = None) -> bool:
    ips = _own_ips_cached() if ips is None else ips
    for a in (d.get("last_ip"), d.get("tailscale_ip")):
        if not a:
            continue
        if a in ips:
            return True
        try:
            if ipaddress.ip_address(a).is_loopback:
                return True
        except ValueError:
            pass
    return False


def can_wake(d: dict) -> bool:
    """True if Melli has a way to switch this machine on."""
    via = d.get("wake_via") or "wol"
    wol = bool(d.get("mac")) and bool(d.get("wol_enabled")) and via in ("wol", "both")
    plug = bool(d.get("ha_switch_entity")) and via in ("plug", "both")
    return wol or plug


SEEN_RECENTLY_S = 300      # "present" alone can be stale: after a restart of Melli it stays set until the machine is seen and lost again


def power_state(d: dict, now: float | None = None, ips: set[str] | None = None) -> str:
    """"ready": a model server answers. "on": the machine is in the network, but no model server answers. "off": not seen."""
    if d.get("status") in ("online", "degraded"):
        return "ready"
    if is_pool_host(d, ips):
        return "on"
    recent = (now or time.time()) - float(d.get("last_seen") or 0) <= SEEN_RECENTLY_S
    return "on" if d.get("present") and recent else "off"


def can_suspend(d: dict) -> tuple[bool, str]:
    """(ok, reason why not) for "Schlafen legen" (standby over SSH). Only machines Wake-on-LAN can bring back."""
    if d.get("device_class") == "mobil":
        return False, "Handys werden nie geschaltet"
    if is_pool_host(d):
        return False, "Das ist der Rechner, auf dem Melli und Home Assistant laufen"
    if not d.get("ssh_user"):
        return False, "Kein SSH-Nutzer eingetragen, Melli kann den Rechner nicht schlafen legen"
    if not ssh.ssh_enabled():
        return False, "SSH ist abgeschaltet"
    if not (d.get("mac") and d.get("wol_enabled") and (d.get("wake_via") or "wol") in ("wol", "both")):
        return False, "Wake-on-LAN ist nicht eingerichtet, Melli könnte den Rechner nicht wieder aufwecken"
    return True, ""


SUSPEND_CMD = {"Linux": "sudo -n systemctl suspend", "Darwin": "pmset sleepnow"}
SUSPEND_WIN = "rundll32.exe powrprof.dll,SetSuspendState 0,1,0"


def can_switch_off(d: dict) -> tuple[bool, str]:
    """(ok, reason why not) for the automatic switch-off. The reason is shown on the machine page."""
    if (d.get("wake_via") or "wol") not in ("plug", "both") or not d.get("ha_switch_entity"):
        return False, "Aufwecken über die Steckdose ist nicht eingestellt"
    if not d.get("ha_power_entity"):
        return False, "Die Steckdose misst keinen Strom, Melli könnte nicht prüfen, ob der Rechner wirklich aus ist"
    if not d.get("ssh_user"):
        return False, "Kein SSH-Nutzer eingetragen, Melli kann den Rechner nicht herunterfahren"
    if not ssh.ssh_enabled():
        return False, "SSH ist abgeschaltet, Melli kann den Rechner nicht herunterfahren"
    if d.get("device_class") == "mobil":
        return False, "Handys werden nie geschaltet"
    if is_pool_host(d):
        return False, "Das ist der Rechner, auf dem Melli und Home Assistant laufen"
    return True, ""


def agent_fresh(db, did: int, now: float | None = None) -> bool:
    return (now or time.time()) - float(db.get(f"report_at:{did}", 0) or 0) <= AGENT_FRESH_S


class Power:
    def __init__(self, engine):
        self.engine = engine
        self.busy: dict[int, dict] = {}         # device_id -> {"step": ..., "t": started} while switching off
        self.cancel: set[int] = set()
        self.failed_at: dict[int, float] = {}

    @property
    def hass(self):
        return getattr(self.engine, "hass", None)

    def off_watts(self) -> float:
        try:
            return float(self.engine.s("plug_off_watts", OFF_W_DEFAULT) or OFF_W_DEFAULT)
        except (TypeError, ValueError):
            return OFF_W_DEFAULT

    # ---------------------------------------------------------------- waking
    async def wake(self, d: dict, why: str = "", force_wol: bool = False) -> list[str]:
        """Switch the machine on the configured way -> steps done ("plug", "wol"). force_wol: the manual button
        also sends Wake-on-LAN when the "allowed" box is not ticked, as it always did."""
        via = d.get("wake_via") or "wol"
        steps = []
        if d["id"] in self.busy:
            self.cancel.add(d["id"])            # a shutdown is running: do not cut the power after it
        if via in ("plug", "both") and d.get("ha_switch_entity") and self.hass and self.hass.token():
            try:
                await self.hass.switch(d["ha_switch_entity"], True); steps.append("plug")
            except Exception as ex:
                self.engine.db.log(d["id"], "wake-failed", f"Steckdose: {ex}")
        if via in ("wol", "both") and d.get("mac") and (d.get("wol_enabled") or force_wol):
            if "plug" in steps:
                await asyncio.sleep(PLUG_TO_WOL_S)
            net.wake_on_lan(d["mac"], self.engine.cfg.get("broadcast", "255.255.255.255")); steps.append("wol")
        if steps:
            self._pub()
            self.engine.db.log(d["id"], "wake", " + ".join({"plug": "Steckdose an", "wol": "Wake-on-LAN"}[s] for s in steps) + (f" ({why})" if why else ""))
        return steps

    async def diagnose_no_server(self, d: dict) -> str:
        """After a wake-up that timed out: does the machine have power? Then the server is the problem, not the machine."""
        if not (d.get("ha_power_entity") and self.hass and self.hass.token()):
            return ""
        try:
            w = await self.hass.read_watts(d["ha_power_entity"])
        except Exception:
            return ""
        if w is not None and w > self.off_watts():
            note = (f"{d['display_name']} hat Strom ({round(w)} W), aber kein Modell-Server antwortet. "
                    "Ist die automatische Anmeldung eingerichtet und startet LM Studio bzw. Ollama mit?")
        elif w is not None:
            note = f"{d['display_name']} zieht nur {round(w)} W, ist also nicht angegangen. Im BIOS „Nach Stromausfall einschalten“ prüfen oder Wake-on-LAN einrichten."
        else:
            return ""
        self.engine.db.log(d["id"], "wake-no-server", note)
        return note

    # ---------------------------------------------------------------- switching off
    def idle_since(self, d: dict) -> float | None:
        """Last sign of use: end of the last request on it, or the last wake-up/coming online."""
        db = self.engine.db
        c = db.one("SELECT MAX(COALESCE(end_ts, ts)) t FROM calls WHERE device=?", (d["display_name"],))
        h = db.one("SELECT MAX(ts) t FROM history WHERE device_id=? AND kind IN ('wake','auto-wake','online')", (d["id"],))
        vals = [v for v in ((c or {}).get("t"), (h or {}).get("t")) if v]
        return max(vals) if vals else None

    def due(self, d: dict, now: float) -> bool:
        if not d.get("sleep_after_min") or d["state"] not in ("active", "paused"):
            return False
        if not can_switch_off(d)[0] or d["id"] in self.busy or now - self.failed_at.get(d["id"], 0) < RETRY_AFTER_FAIL_S:
            return False
        if d.get("usage_state") not in ("frei", "pool-modus") or not agent_fresh(self.engine.db, d["id"], now):
            return False                          # someone is using the machine, or nothing tells Melli whether someone is
        if self.engine.flow.inflight().get(d["display_name"], 0):
            return False
        pn = (self.hass.now if self.hass else {}).get(d["id"]) or {}
        if pn.get("on") is False or pn.get("w") is None or pn["w"] < self.off_watts():
            return False                          # plug already off, no reading, or the machine is already off/asleep
        last = self.idle_since(d)
        return last is not None and now - last >= int(d["sleep_after_min"]) * 60

    async def _shutdown_cmd(self, d: dict) -> dict:
        cfg = self.engine.cfg
        try:
            u = await ssh.run(cfg, d, "uname -s", timeout=15)
        except Exception as ex:
            return {"ok": False, "why": f"SSH geht nicht: {ex}"}
        os_ = (u.get("stdout") or "").strip() if u.get("exit") == 0 else "Windows"
        cmd = {"Linux": "sudo -n systemctl poweroff || sudo -n /sbin/shutdown -h now", "Darwin": "sudo -n /sbin/shutdown -h now"}.get(os_, f'shutdown /s /t {WIN_DELAY_S} /c "Melli schaltet diesen Rechner in {WIN_DELAY_S} Sekunden aus. Abbrechen: shutdown /a"')
        try:
            r = await ssh.run(cfg, d, cmd, timeout=20)
        except Exception:
            return {"ok": True, "os": os_}     # the connection dropping is what a shutdown looks like
        err = (r.get("stderr") or "") + (r.get("stdout") or "")
        if r.get("exit") not in (0, None, -1) and ("password" in err.lower() or "sudo" in err.lower()):
            return {"ok": False, "why": SUDO_HINT, "os": os_}
        if r.get("exit") not in (0, None, -1):
            return {"ok": False, "why": f"Herunterfahren abgelehnt: {err.strip()[:160]}", "os": os_}
        return {"ok": True, "os": os_}

    async def suspend(self, d: dict, why: str = "") -> dict:
        """Standby over SSH; the plug stays on, Wake-on-LAN brings the machine back. -> {ok, note}"""
        ok, reason = can_suspend(d)
        if ok and self.engine.flow.inflight().get(d["display_name"], 0):
            ok, reason = False, "Gerade läuft eine Anfrage auf diesem Rechner"
        if not ok:
            self.engine.db.log(d["id"], "suspend-failed", reason)
            return {"ok": False, "note": reason}
        cfg, note = self.engine.cfg, ""
        try:
            u = await ssh.run(cfg, d, "uname -s", timeout=15)
        except Exception as ex:
            note = f"SSH geht nicht: {ex}"
        else:
            os_ = (u.get("stdout") or "").strip() if u.get("exit") == 0 else "Windows"
            try:
                r = await ssh.run(cfg, d, SUSPEND_CMD.get(os_, SUSPEND_WIN), timeout=20)
            except Exception:
                r = {"exit": None}             # the connection dropping is what falling asleep looks like
            if r.get("exit") not in (0, None, -1):
                err = ((r.get("stderr") or "") + (r.get("stdout") or "")).strip()
                note = ("Schlafen legen braucht ein Recht ohne Passwort. Einrichten: Rechnerseite → Einrichtung → „Auto-Schlaf“."
                        if "password" in err.lower() or "sudo" in err.lower() else f"Schlafen legen abgelehnt: {err[:160]}")
        if note:
            self.engine.db.log(d["id"], "suspend-failed", note)
            return {"ok": False, "note": note}
        self.engine.db.log(d["id"], "suspend", "Schlafen gelegt" + (f" ({why})" if why else "")); self._pub()
        return {"ok": True, "note": "Schlafen gelegt"}

    async def switch_off(self, d: dict, why: str = "", manual: bool = False) -> dict:
        """Shut down over SSH, wait until the meter says off, then cut the plug. -> {ok, note}"""
        ok, reason = can_switch_off(d)
        if not ok:
            return {"ok": False, "note": reason}
        db, did = self.engine.db, d["id"]
        if self.engine.flow.inflight().get(d["display_name"], 0):
            return {"ok": False, "note": "Gerade läuft eine Anfrage auf diesem Rechner"}
        self.busy[did] = {"step": "herunterfahren", "t": time.time()}; self.cancel.discard(did); self._pub()
        try:
            limit = self.off_watts()
            w = await self.hass.read_watts(d["ha_power_entity"])
            if w is None:
                return self._fail(did, "Die Steckdose liefert gerade keinen Messwert")
            if w < limit and not manual:
                return self._fail(did, "Der Rechner ist schon aus oder schläft. Melli schaltet die Steckdose nur nach eigenem Herunterfahren ab.")
            already_off = w < limit
            if w >= limit:
                db.log(did, "auto-off", f"Herunterfahren per SSH ({why or 'von Hand'})")
                r = await self._shutdown_cmd(d)
                if not r["ok"]:
                    return self._fail(did, r["why"])
                self.busy[did]["step"] = "wartet, bis er aus ist"; self._pub()
                low, end = 0, time.time() + SHUTDOWN_WAIT_S
                while time.time() < end:
                    await asyncio.sleep(CHECK_EVERY_S)
                    if did in self.cancel:
                        return self._fail(did, "Abgebrochen: eine Anfrage hat den Rechner wieder gebraucht", retry=False)
                    w = await self.hass.read_watts(d["ha_power_entity"])
                    low = low + 1 if (w is not None and w < limit) else 0
                    if low >= 2:
                        break
                else:
                    return self._fail(did, f"Der Rechner zieht nach {SHUTDOWN_WAIT_S // 60} Minuten noch {round(w or 0)} W. Die Steckdose bleibt an.")
            if did in self.cancel:
                return self._fail(did, "Abgebrochen: eine Anfrage hat den Rechner wieder gebraucht", retry=False)
            self.busy[did]["step"] = "Steckdose aus"; self._pub()
            await self.hass.switch(d["ha_switch_entity"], False)
            note = (f"Steckdose aus: der Rechner war schon aus oder im Standby ({round(w)} W)" if already_off
                    else f"Ausgeschaltet: heruntergefahren, Strom unter {round(limit)} W, Steckdose aus")
            db.log(did, "auto-off", note)
            n = getattr(self.engine, "notifier", None)
            if n:
                try:
                    await n.notify("auto_sleep", str(did), "Melli", f"{d['display_name']}: {note}")
                except Exception:
                    pass
            return {"ok": True, "note": note}
        except Exception as ex:
            return self._fail(did, f"Fehler: {ex}")
        finally:
            self.busy.pop(did, None); self.cancel.discard(did); self._pub()

    def _pub(self):
        bus = getattr(self.engine, "bus", None)
        if bus:
            bus.publish("devices")

    def _fail(self, did, note, retry=True):
        if retry:
            self.failed_at[did] = time.time()
        self.engine.db.log(did, "auto-off-failed", note)
        return {"ok": False, "note": note}

    async def run(self):
        while True:
            try:
                now = time.time()
                for d in self.engine.db.q("SELECT * FROM devices WHERE sleep_after_min>0 AND state IN ('active','paused')"):
                    if self.due(d, now):
                        asyncio.create_task(self.switch_off(d, f"{d['sleep_after_min']} Minuten ohne Anfrage"))
            except Exception as ex:
                log.warning("power: %s", ex)
            await asyncio.sleep(60)
