"""F16 Stinson: federation of Melli instances. Pairing with a 6-digit code on both UIs, per-partner grants, partner = one more deployment."""
import hashlib, hmac, json, secrets, time, uuid
import httpx

MAX_HOPS = 1   # F16.6: a request is forwarded to a partner at most once, never further


def instance(db) -> dict:
    iid = db.get("stinson_id")
    if not iid:
        iid = uuid.uuid4().hex[:12]; db.put("stinson_id", iid)
    return {"id": iid, "name": db.get("stinson_name") or f"melli-{iid[:4]}", "locked": bool(db.get("federation_locked", False))}


def pair_code(nonce_a: str, nonce_b: str) -> str:
    """same 6 digits on both sides, derived from both nonces"""
    h = hashlib.sha256((min(nonce_a, nonce_b) + max(nonce_a, nonce_b)).encode()).hexdigest()
    return f"{int(h[:8], 16) % 1000000:06d}"


def sign(secret: str, body: bytes, ts: str) -> str:
    return hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify(secret: str, body: bytes, ts: str, sig: str, now=None) -> bool:
    if abs((now or time.time()) - float(ts or 0)) > 120:
        return False
    return hmac.compare_digest(sign(secret, body, ts), sig or "")


def partners(db):
    return db.get("stinson_partners", {}) or {}


def save_partners(db, p):
    db.put("stinson_partners", p)


def in_window(window, hour) -> bool:
    """window = [from_hour, to_hour] or None (always)"""
    if not window:
        return True
    a, b = window
    return (a <= hour or hour < b) if a > b else (a <= hour < b)


def hook_decision(hops: int, key_meta: dict, hour: int) -> tuple[str, str]:
    """-> (action, detail). Used by the LiteLLM hook on the *sharing* side.
    action: 'ok' | 'local_only' (rewrite to local/<model>, never forward again) | 'deny'"""
    partner = (key_meta or {}).get("partner")
    if not partner and hops < 1:
        return "ok", ""
    if hops > MAX_HOPS:
        return "deny", "zu viele Spruenge"
    if partner and not in_window(key_meta.get("window"), hour):
        return "deny", "ausserhalb des freigegebenen Zeitfensters"
    return "local_only", "Anfrage eines Partners: nur lokale Geraete, nie weiterleiten"


def deployments_for_grants(db, my_id: str) -> dict:
    """partner models as LiteLLM deployments (order after own devices, before external). Loop headers set (F16.6)."""
    out = {}
    for pid, p in partners(db).items():
        g = p.get("grant_in")
        if p.get("state") != "active" or not g or not p.get("online"):
            continue
        for m in g["models"]:
            if not (p.get("capacity") or {}).get(m):
                continue                                     # partner reports only free capacity per model; false = nothing free
            did = "melli-s-" + hashlib.sha1(f"{pid}|{m}".encode()).hexdigest()[:10]
            order = 500 + (0 if p.get("trust") == "eigene" else 50)   # own partners before foreign ones
            out[did] = {"model_name": m, "litellm_params": {"model": "openai/" + m, "api_base": g["base_url"].rstrip("/") + "/v1", "api_key": g["key"], "order": order,
                                                            "extra_headers": {"X-Melli-Origin": my_id, "X-Melli-Hops": "1"}},
                        "model_info": {"id": did, "melli": False, "partner": p.get("name")},
                        "sig": json.dumps([m, g["base_url"], order], sort_keys=True)}
    return out
