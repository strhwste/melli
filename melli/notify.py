"""F13 notifications via Apprise. Channels are modules (URL + event list). Never contains request content (F13.4)."""
import asyncio, logging, time

log = logging.getLogger("melli")
EVENTS = ["new_proposal", "device_offline_unexpected", "server_degraded", "budget_80", "budget_100", "gpu_hot", "auto_sleep"]
DEDUPE_S = 15 * 60


class Notifier:
    def __init__(self, db):
        self.db = db
        self.last: dict[str, float] = {}

    def channels(self):
        return self.db.get("channels", [])

    def quiet_now(self, now=None):
        q = self.db.get("quiet_hours")  # {"from":22,"to":7}
        if not q:
            return False
        h = time.localtime(now or time.time()).tm_hour
        a, b = q["from"], q["to"]
        return (a <= h or h < b) if a > b else (a <= h < b)

    def targets(self, event):
        return [c for c in self.channels() if event in c.get("events", EVENTS)]

    def should_send(self, key, now=None):
        now = now or time.time()
        if now - self.last.get(key, 0) < DEDUPE_S:
            return False
        self.last[key] = now
        return True

    def send_sync(self, url, title, body):
        import apprise
        a = apprise.Apprise()
        if not a.add(url):
            return False
        return bool(a.notify(title=title, body=body))

    async def notify(self, event, key, title, body):
        """key identifies the 'same message' for the 15 min limit."""
        if event not in EVENTS or self.quiet_now() or not self.targets(event) or not self.should_send(event + ":" + key):
            return 0
        sent = 0
        for c in self.targets(event):
            ok = await asyncio.get_running_loop().run_in_executor(None, self.send_sync, c["url"], title, body)
            sent += int(ok)
            log.info('{"event":"notify","channel":"%s","kind":"%s","ok":%s}', c.get("name"), event, str(ok).lower())
        return sent

    async def test(self, name):
        c = next((c for c in self.channels() if c["name"] == name), None)
        if not c:
            return False
        return await asyncio.get_running_loop().run_in_executor(None, self.send_sync, c["url"], "Melli Test", "Testnachricht von Melli")
