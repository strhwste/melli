"""Issue #14: devices on the network that could compute but have no inference server yet, and what to expect from them.

The network tells us little: phones use random MACs (no vendor), so the device name is the best signal. Everything here is a
guess from that name and is said so in the interface. Kinds:
  show:    android, iphone, ipad, mac, pc, pi                 -> "could compute", with a setup guide
  nein:    tv, console, router                                 -> listed collapsed as "lohnt sich nicht"
  hide:    iot (lamps, speakers, vacuum, printers, ESP boards) -> not listed at all
  unklar:  no usable name                                      -> listed collapsed, can be ignored
"""
import re, time

# (kind, label, pattern on the device name); first hit wins, so specific names before general ones
RULES = [
    ("ipad", "iPad", r"\bipad"),
    ("iphone", "iPhone", r"\biphone"),
    ("iot", "Smart-Home-Gerät", r"^esp|esp32|esp8266|wled|shelly|tasmota|tuya|sonoff|\bnest|google-?home|chromecast|echo|alexa|sonos|hue|tradfri|"
                                r"dreame|roborock|roomba|vacuum|\bvac\b|bambu|prusa|levoit|purifier|laundry|washer|dryer|dishwasher|miele|"
                                r"printer|brother|epson|canon|hp-?print|doorbell|ring-|camera|cam\b|tado|netatmo|thermostat|epaper|plug"),
    ("tv", "Fernseher", r"\btv\b|tv$|^mitv|webos|bravia|android-?tv|firetv|fire-tv|appletv|apple-tv|roku|smarttv|\btv-"),
    ("console", "Spielkonsole", r"playstation|\bps[345]\b|^ps[345]|xbox|nintendo|\bswitch\b|steamdeck|steam-deck|^console$"),
    ("router", "Router oder Repeater", r"fritz|^gl-|router|repeater|mesh|^ap-|unifi|ubiquiti|speedport|tp-?link|deco|orbi|easybox|vodafone"),
    ("android", "Android-Handy oder -Tablet", r"xiaomi|redmi|poco|galaxy|\bsm-[a-z]\d|pixel|oneplus|huawei|honor|oppo|vivo\b|realme|motorola|\bmoto|nokia|"
                                r"nothing-?phone|fairphone|sony-?xperia|xperia|android"),
    ("mac", "Mac", r"macbook|\bimac|mac-?mini|mac-?studio|^mac$|\bmac\b"),
    ("pc", "Windows-PC", r"^desktop-|^laptop-|surface|thinkpad|\bpc\b|^pc-|-pc$|win-|windows|gaming"),
    ("pi", "Kleiner Rechner (z. B. Raspberry Pi)", r"raspberry|^pi$|^pi\d|-pi$|^rpi|odroid|orange-?pi|jetson"),
]
GROUP = {"android": "show", "iphone": "show", "ipad": "show", "mac": "show", "pc": "show", "pi": "show",
         "tv": "nein", "console": "nein", "router": "nein", "iot": "hide"}
NAMELESS = {"", "wlan0", "eth0", "localhost", "android", "espressif"}
RECENT_S = 14 * 86400   # a device not seen for two weeks is gone (phones rotate their random addresses)


def kind(d: dict) -> tuple[str, str]:
    """-> (kind, label). Name first; the device class from the MAC and the Tailscale flag only break ties."""
    name = (d.get("hostname") or d.get("display_name") or "").strip()
    low = name.lower()
    if low and low not in NAMELESS and not re.fullmatch(r"[\d.:]+", low):
        for k, label, pat in RULES:
            if re.search(pat, low):
                return k, label
    cls = d.get("device_class") or ""
    if cls == "iot":
        return "iot", "Smart-Home-Gerät"
    if cls == "mobil":
        return "phone", "Handy oder Tablet"
    if cls == "rechner" and low and low not in NAMELESS:
        return "computer", "Rechner"
    return "unklar", "Unbekanntes Gerät"


def group(k: str) -> str:
    if k == "computer":
        return "show"
    if k == "phone":
        return "unklar"      # a phone without a name: often a guest or an old random address of a known phone
    return GROUP.get(k, "unklar")


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def candidates(db, now: float | None = None) -> list[dict]:
    """Devices without an inference server, newest first, one entry per name (LAN and Tailscale entries of one phone merge)."""
    now = now or time.time()
    rows = db.q("SELECT * FROM devices WHERE state='seen' AND has_server=0 ORDER BY present DESC, last_seen DESC")
    out, seen = [], {}
    for d in rows:
        if not d.get("present") and not d.get("tailscale_ip") and now - (d.get("last_seen") or 0) > RECENT_S:
            continue
        k, label = kind(d)
        g = group(k)
        if g == "hide":
            continue
        name = d.get("display_name") or d.get("hostname") or d.get("last_ip") or "ohne Namen"
        key = norm(d.get("hostname") or d.get("display_name") or "")
        if key and key in seen:
            seen[key]["ids"].append(d["id"])
            continue
        e = {"id": d["id"], "ids": [d["id"]], "name": name, "kind": k, "label": label, "group": g, "present": bool(d.get("present")),
             "ip": d.get("last_ip") or "", "tailscale": bool(d.get("tailscale_ip")), "last_seen": d.get("last_seen") or 0}
        if key:
            seen[key] = e
        out.append(e)
    return out


# ---- phones: what to expect --------------------------------------------------------------------------------------------
# A phone keeps roughly 40 % of its RAM for one app; a 4-bit model needs about 0.6 GB per billion parameters plus context.
def phone_budget_gb(ram_gb: float) -> float:
    return round(max(0.0, ram_gb * 0.4), 1)


def assess_phone(platform: str, ram_gb: float | None) -> dict:
    """-> {verdict: gut|geht|nein, title, text, max_b, budget_gb}. iPhone/iPad are capped: iOS stops a server in the background."""
    ios = platform in ("iphone", "ipad", "ios")
    if not ram_gb:
        return {"verdict": "unklar", "title": "Erst den Arbeitsspeicher angeben", "text": "Steht in den Einstellungen des Handys unter „Über das Telefon“ bzw. bei Apple in den technischen Daten.", "max_b": None, "budget_gb": None}
    b = phone_budget_gb(ram_gb)
    max_b = 4 if ram_gb >= 12 else 3 if ram_gb >= 8 else 1 if ram_gb >= 6 else 0
    if max_b == 0:
        return {"verdict": "nein", "title": "Lohnt sich nicht", "text": f"Mit {ram_gb:g} GB passen nur winzige Modelle, die kaum brauchbare Antworten geben. Das Handy wird dabei warm und der Akku leer.", "max_b": 0, "budget_gb": b}
    speed = "etwa 10 bis 20 Wörter pro Sekunde" if max_b <= 3 else "etwa 8 bis 15 Wörter pro Sekunde"
    use = "kurze Fragen, Zusammenfassen, Umformulieren" if max_b >= 3 else "sehr kurze Fragen"
    if ios:
        return {"verdict": "geht", "title": "Geht, aber nur im Vordergrund", "text": f"Modelle bis etwa {max_b} Milliarden Parameter, {speed}. iOS beendet den Server, sobald die App in den Hintergrund geht oder der Bildschirm ausgeht. Als Dauerlösung nur ein iPad am Ladekabel mit offener App.", "max_b": max_b, "budget_gb": b}
    verdict = "gut" if max_b >= 3 else "geht"
    return {"verdict": verdict, "title": "Lohnt sich für kleine Aufgaben" if verdict == "gut" else "Geht für sehr kleine Aufgaben",
            "text": f"Modelle bis etwa {max_b} Milliarden Parameter, {speed}. Gut für {use}, nicht für Programmieren oder lange Texte. Am besten am Ladekabel.", "max_b": max_b, "budget_gb": b}


# Ports the setup guide's servers listen on (checked once when the user presses "Prüfen", not in every scan)
SETUP_PORTS = {"android": [8000, 11434, 8080], "iphone": [8080, 11434, 8000], "ipad": [8080, 11434, 8000], "phone": [8000, 11434, 8080],
               "mac": [1234, 11434], "pc": [1234, 11434], "pi": [11434, 8080], "computer": [1234, 11434, 8080]}
