"""F10 Tailscale discovery through the local LocalAPI socket (no scan)."""
import logging, os, re
import httpx

log = logging.getLogger("melli")
SOCK = os.environ.get("TAILSCALE_SOCKET", "/var/run/tailscale/tailscaled.sock")


def parse_status(j: dict) -> list[dict]:
    out = []
    for p in (j.get("Peer") or {}).values():
        ips = p.get("TailscaleIPs") or []
        v4 = next((i for i in ips if "." in i), "")
        os_ = (p.get("OS") or "").lower()
        out.append({"host": p.get("HostName", ""), "dns": (p.get("DNSName") or "").rstrip("."), "ip": v4, "os": os_,
                    "online": bool(p.get("Online")), "tags": p.get("Tags") or [], "mobile": os_ in ("ios", "android")})
    return out


async def _get(path, sock=SOCK):
    if not os.path.exists(sock):
        return None
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=sock), timeout=5) as c:
        r = await c.get("http://local-tailscaled.sock/localapi/v0/" + path)
        r.raise_for_status()
        return r.json()


def parse_self(j: dict) -> dict:
    s = (j or {}).get("Self") or {}
    ips = s.get("TailscaleIPs") or []
    return {"host": s.get("HostName", ""), "dns": (s.get("DNSName") or "").rstrip("."), "ip": next((i for i in ips if "." in i), ""), "online": bool(s.get("Online", True))}


def parse_serve(cfg: dict) -> list[dict]:
    """[{host, url, target}] for every https/http web handler `tailscale serve` publishes; target = what it proxies to."""
    out = []
    for hostport, w in ((cfg or {}).get("Web") or {}).items():
        for path, h in (w.get("Handlers") or {}).items():
            tgt = h.get("Proxy") or h.get("Path") or ""
            port = hostport.rsplit(":", 1)[-1]
            host = hostport.rsplit(":", 1)[0]
            tls = ((cfg.get("TCP") or {}).get(port) or {}).get("HTTPS", False)
            out.append({"host": host, "port": port, "url": f"{'https' if tls else 'http'}://{host}{'' if port in ('443', '80') else ':' + port}{path if path != '/' else ''}", "target": tgt})
    return out


async def self_info(sock=SOCK) -> dict | None:
    try:
        j = await _get("status", sock)
        return parse_self(j) if j else None
    except Exception:
        return None


async def serve_config(sock=SOCK) -> list[dict] | None:
    try:
        j = await _get("serve-config", sock)
        return parse_serve(j) if j is not None else None
    except Exception:
        return None


async def peers(sock=SOCK) -> list[dict]:
    if not os.path.exists(sock):
        return []
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=sock), timeout=5) as c:
        r = await c.get("http://local-tailscaled.sock/localapi/v0/status")
        r.raise_for_status()
        return parse_status(r.json())


def model_set(db, did) -> set:
    return {o["model_id"] for o in db.q("SELECT o.model_id FROM offers o JOIN endpoints e ON e.id=o.endpoint_id WHERE e.device_id=?", (did,))}


def dedupe(db) -> list[tuple[str, str]]:
    """F10.3: a Tailscale-only entry that serves exactly the same models as a LAN entry is the same machine -> merge.
    Matching on hostname is not always possible (the LAN entry may have no hostname), so the model fingerprint decides (>= 2 models)."""
    merged = []
    for t in db.q("SELECT * FROM devices WHERE tailscale_ip!='' AND (mac IS NULL OR mac='') AND last_ip LIKE '100.%'"):
        ms = model_set(db, t["id"])
        if len(ms) < 2:
            continue
        for lan in db.q("SELECT * FROM devices WHERE id!=? AND mac IS NOT NULL AND mac!='' AND last_ip NOT LIKE '100.%' AND state!='ignored'", (t["id"],)):
            if model_set(db, lan["id"]) == ms:
                upd = {"tailscale_name": t["tailscale_name"], "tailscale_ip": t["tailscale_ip"]}
                if not lan["hostname"]:
                    upd["hostname"] = t["hostname"]
                if lan["display_name"] in ("", lan["last_ip"]):
                    upd["display_name"] = t["display_name"]
                db.update("devices", "id", lan["id"], **upd)
                db.x("DELETE FROM offers WHERE endpoint_id IN (SELECT id FROM endpoints WHERE device_id=?)", (t["id"],))
                db.x("DELETE FROM endpoints WHERE device_id=?", (t["id"],))
                db.x("DELETE FROM devices WHERE id=?", (t["id"],))
                db.log(lan["id"], "merged", f"Tailscale-Eintrag {t['display_name']} zusammengefuehrt")
                merged.append((t["display_name"], lan["display_name"] or lan["last_ip"]))
                break
    return merged


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def match(db, p: dict) -> dict | None:
    """The device row of a Tailscale peer. Phones name themselves differently in the WLAN and in Tailscale ("Xiaomi-14T-Pro" vs
    "Xiaomi 14T Pro"), so a LAN row with the same name (ignoring case, spaces, dashes) wins. A Tailscale-only twin row of that LAN row
    (created before, never served anything) is folded into it, so the phone is one device that is reached either way."""
    d = db.one("SELECT * FROM devices WHERE (hostname=? AND hostname!='') OR tailscale_ip=? ORDER BY (last_ip LIKE '100.%'), id", (p["host"], p["ip"]))
    key = _norm(p["host"])
    if not key:
        return d
    lan = next((r for r in db.q("SELECT * FROM devices WHERE state!='ignored' AND last_ip NOT LIKE '100.%' AND last_ip!='' ORDER BY id")
                if _norm(r["hostname"] or r["display_name"]) == key), None)
    if not lan or (d and d["id"] == lan["id"]):
        return d or lan
    if d and (d["last_ip"] or "").startswith("100.") and not d["has_server"] and d["state"] in ("seen", "proposed"):
        db.x("DELETE FROM offers WHERE endpoint_id IN (SELECT id FROM endpoints WHERE device_id=?)", (d["id"],))
        db.x("DELETE FROM endpoints WHERE device_id=?", (d["id"],))
        db.x("DELETE FROM devices WHERE id=?", (d["id"],))
        db.log(lan["id"], "merged", f"Tailscale-Eintrag {d['display_name']} zusammengefuehrt")
        return lan
    return d or lan


async def tailscale_round(engine, sock=SOCK, only_tag=None):
    """F10.2-F10.4: probe online peers on their 100.x address; merge with LAN entry by hostname (LAN stays primary)."""
    try:
        ps = await peers(sock)
    except Exception as ex:
        log.warning("tailscale: %s", ex)
        return []
    db, res = engine.db, []
    for p in ps:
        if not p["online"] or not p["ip"] or (only_tag and only_tag not in p["tags"]):
            continue
        d = match(db, p)
        if not d:
            did = db.x("INSERT INTO devices(hostname,display_name,last_ip,state,device_class,tailscale_name,tailscale_ip,last_seen,present) VALUES(?,?,?,?,?,?,?,?,1)",
                       (p["host"], p["host"], p["ip"], "seen", "mobil" if p["mobile"] else "rechner", p["dns"], p["ip"], __import__("time").time()))
            d = db.one("SELECT * FROM devices WHERE id=?", (did,))
        else:
            db.update("devices", "id", d["id"], tailscale_name=p["dns"], tailscale_ip=p["ip"])
        lan_ip = d["last_ip"] if d["last_ip"] and not d["last_ip"].startswith("100.") else None
        found = await engine.probe_device(d, lan_ip or p["ip"])
        if not found and lan_ip:
            found = await engine.probe_device(d, p["ip"])   # second way
        res.append((p["host"], [f[0] for f in found]))
    for a, b in dedupe(db):
        log.info("tailscale: merged %s into %s", a, b)
        engine.changed()
    return res
