"""Issue #14: which found devices could compute, and what a phone can do. Names are invented."""
import time, unittest
from melli import hardware
from tests.test_api import make


def dev(name, cls="unbekannt", **kw):
    return {"hostname": name, "display_name": name, "device_class": cls, **kw}


class TKind(unittest.TestCase):
    def test_names(self):
        cases = {
            "Pixel-9": "android", "Galaxy-S25": "android", "Redmi-Note-13": "android", "Xiaomi 15 Pro": "android",
            "iPhone-von-Alex": "iphone", "iPad-Kueche": "ipad", "MacBook-Pro-Buero": "mac", "DESKTOP-AB12CD3": "pc",
            "raspberrypi": "pi", "pi": "pi",
            "LGwebOSTV": "tv", "MITV-Wohnzimmer": "tv", "PS5-123": "console", "Nintendo-Switch": "console",
            "fritz": "router", "GL-AX1800": "router", "esp32-garten": "iot", "wled-flur": "iot", "nest-mini-1": "iot",
            "robo-vac": "iot", "bambu-x1": "iot", "levoit-purifier": "iot", "miele-washer": "iot",
        }
        for name, want in cases.items():
            self.assertEqual(hardware.kind(dev(name))[0], want, name)
        self.assertNotEqual(hardware.kind(dev("ASUS-Vivobook-15"))[0], "android")

    def test_nameless_falls_back_to_class(self):
        self.assertEqual(hardware.kind(dev("", "mobil"))[0], "phone")
        self.assertEqual(hardware.kind(dev("wlan0", "mobil"))[0], "phone")
        self.assertEqual(hardware.kind(dev("", "unbekannt"))[0], "unklar")
        self.assertEqual(hardware.kind(dev("", "iot"))[0], "iot")
        self.assertEqual(hardware.group("iot"), "hide"); self.assertEqual(hardware.group("tv"), "nein"); self.assertEqual(hardware.group("phone"), "unklar"); self.assertEqual(hardware.group("android"), "show")


class TCandidates(unittest.TestCase):
    def test_list_merges_lan_and_tailscale_hides_iot_and_old(self):
        c, e, db = make()
        now = time.time()
        add = lambda name, cls="unbekannt", present=1, seen=now, ts="", state="seen", server=0: db.x(
            "INSERT INTO devices(hostname,display_name,device_class,present,last_seen,tailscale_ip,state,has_server) VALUES(?,?,?,?,?,?,?,?)",
            (name, name, cls, present, seen, ts, state, server))
        a = add("Pixel-9-Test", "mobil"); b = add("Pixel 9 Test", "mobil", present=0, ts="100.64.0.9")
        add("esp32-garten"); add("LGwebOSTV"); add("", "mobil", present=0, seen=now - 30 * 86400)
        add("DESKTOP-OLD", present=0, seen=now - 30 * 86400); add("Mac-Studio", "rechner", state="active", server=1)
        items = hardware.candidates(db, now)
        names = [i["name"] for i in items]
        self.assertIn("Pixel-9-Test", names); self.assertNotIn("Pixel 9 Test", names)
        px = next(i for i in items if i["name"] == "Pixel-9-Test")
        self.assertEqual(sorted(px["ids"]), sorted([a, b])); self.assertEqual(px["group"], "show")
        self.assertNotIn("esp32-garten", names); self.assertNotIn("DESKTOP-OLD", names); self.assertNotIn("Mac-Studio", names)
        self.assertEqual(next(i for i in items if i["name"] == "LGwebOSTV")["group"], "nein")
        r = c.post("/api/login", json={"password": "pw-test"}); self.assertEqual(r.status_code, 200)
        j = c.get("/api/hardware/candidates").json()
        self.assertEqual(j["worth"], 1)
        c.post("/api/hardware/ignore", json={"ids": px["ids"]})
        self.assertNotIn("Pixel-9-Test", [i["name"] for i in c.get("/api/hardware/candidates").json()["items"]])


class TPhone(unittest.TestCase):
    def test_assessment(self):
        self.assertEqual(hardware.assess_phone("android", 12)["verdict"], "gut")
        self.assertEqual(hardware.assess_phone("android", 12)["max_b"], 4)
        self.assertEqual(hardware.assess_phone("android", 8)["verdict"], "gut")
        self.assertEqual(hardware.assess_phone("android", 6)["verdict"], "geht")
        self.assertEqual(hardware.assess_phone("android", 4)["verdict"], "nein")
        self.assertEqual(hardware.assess_phone("iphone", 8)["verdict"], "geht")       # iOS: only in the foreground
        self.assertIn("Vordergrund", hardware.assess_phone("ipad", 16)["title"])
        self.assertEqual(hardware.assess_phone("android", None)["verdict"], "unklar")


if __name__ == "__main__":
    unittest.main()
