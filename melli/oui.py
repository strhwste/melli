"""Device class from MAC (F1.8). Curated OUI prefixes (full IEEE list can be dropped into data/oui.csv)."""
import os

# prefix(6 hex) -> (vendor, class)
BUILTIN = {
    "dc:a6:32": ("Raspberry Pi", "rechner"), "b8:27:eb": ("Raspberry Pi", "rechner"), "e4:5f:01": ("Raspberry Pi", "rechner"),
    "00:1b:21": ("Intel", "rechner"), "3c:97:0e": ("Intel", "rechner"), "a4:4c:c8": ("Intel", "rechner"), "00:e0:4c": ("Realtek", "rechner"),
    "ac:de:48": ("Apple", "rechner"), "f0:18:98": ("Apple", "rechner"), "3c:22:fb": ("Apple", "rechner"), "a4:83:e7": ("Apple", "rechner"),
    "04:d9:f5": ("ASUS", "rechner"), "2c:fd:a1": ("ASUS", "rechner"), "d8:bb:c1": ("MSI", "rechner"), "1c:1b:0d": ("Gigabyte", "rechner"),
    "24:a1:60": ("Espressif", "iot"), "30:ae:a4": ("Espressif", "iot"), "84:0d:8e": ("Espressif", "iot"), "ec:fa:bc": ("Espressif", "iot"),
    "d8:a0:1d": ("Espressif", "iot"), "7c:df:a1": ("Espressif", "iot"), "68:57:2d": ("Tuya", "iot"), "84:f3:eb": ("Espressif", "iot"),
    "e8:db:84": ("Espressif", "iot"), "34:94:54": ("Espressif", "iot"), "c4:5b:be": ("Espressif", "iot"),
    "00:17:88": ("Signify (Hue)", "iot"), "b8:e9:37": ("Sonos", "iot"), "5c:aa:fd": ("Sonos", "iot"),
    "3c:a6:2f": ("AVM", "iot"), "c8:0e:14": ("AVM", "iot"), "dc:15:c8": ("AVM", "iot"), "44:4e:6d": ("AVM", "iot"),
    "00:80:92": ("Brother", "iot"), "00:1e:8f": ("Canon", "iot"), "08:00:37": ("Epson", "iot"),
    "00:09:18": ("Samsung TV", "iot"), "78:bd:bc": ("Samsung", "iot"), "cc:2d:8c": ("LG TV", "iot"),
}


def _load():
    d = dict(BUILTIN)
    p = os.environ.get("MELLI_OUI", "data/oui.csv")
    if os.path.exists(p):
        for line in open(p, encoding="utf8", errors="ignore"):
            parts = line.strip().split(",", 2)
            if len(parts) == 3:
                d[parts[0].lower()] = (parts[1], parts[2])
    return d


OUI = _load()


def is_random_mac(mac: str) -> bool:
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except Exception:
        return False


def classify(mac: str | None) -> tuple[str, str]:
    """-> (vendor, device_class)"""
    if not mac:
        return "", "unbekannt"
    mac = mac.lower()
    if is_random_mac(mac):
        return "", "mobil"
    v = OUI.get(mac[:8])
    return v if v else ("", "unbekannt")
