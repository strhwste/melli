"""Live request flow for the UI: every request has a lifecycle (routing -> running -> done/failed) with its client and device.
Fed by the LiteLLM hook through /internal/flow. 'waiting' is an estimate: more requests on a device than it can run at once."""
import time

from .calllog import umlaute

KEEP_DONE_S = 12
STALE_S = 900


class Flow:
    def __init__(self, slots_per_device=1):
        self.reqs: dict[str, dict] = {}
        self.slots = slots_per_device

    def event(self, e: dict, now=None):
        now = now or time.time()
        rid, kind = e["id"], e["kind"]
        r = self.reqs.get(rid)
        if kind == "start":
            self.reqs[rid] = {"id": rid, "client": e.get("client") or "unbekannt", "model": e.get("model", ""), "state": "routing", "t0": now,
                              "device": None, "reason": "", "stream": bool(e.get("stream")),
                              **{k: e.get(k) for k in ("ip", "ua", "tag", "key_alias", "tools", "max_tokens", "msgs", "chars")}}
        elif kind == "dispatch" and r:
            r.update(state="running", device=e.get("device"), served=e.get("served"), loaded=e.get("loaded"), deployment=e.get("deployment"), t1=now,
                     reason=umlaute(e.get("reason")) or r["reason"], external=bool(e.get("external")), decision=umlaute(e.get("decision") or ""), why=e.get("why") or "")
        elif kind == "end" and r:
            r.update(state="done" if e.get("ok") else "failed", t2=now, error=umlaute(e.get("error") or "")[:160])
        self.gc(now)

    def gc(self, now=None):
        now = now or time.time()
        for rid in [k for k, r in self.reqs.items() if (r["state"] in ("done", "failed") and now - r.get("t2", now) > KEEP_DONE_S) or now - r["t0"] > STALE_S]:
            del self.reqs[rid]

    def inflight(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.reqs.values():
            if r["state"] == "running" and r["device"]:
                out[r["device"]] = out.get(r["device"], 0) + 1
        return out

    def snapshot(self, now=None) -> dict:
        now = now or time.time()
        per_dev: dict[str, list] = {}
        for r in sorted(self.reqs.values(), key=lambda x: x["t0"]):
            if r["state"] == "running":
                per_dev.setdefault(r["device"], []).append(r)
        out = []
        for r in sorted(self.reqs.values(), key=lambda x: x["t0"]):
            s = r["state"]
            if s == "running":
                idx = per_dev[r["device"]].index(r)
                s = "running" if idx < self.slots else "waiting"      # estimate only
            out.append({**{k: r.get(k) for k in ("id", "client", "model", "device", "served", "loaded", "reason", "stream", "external", "error")},
                        "state": s, "age": round(now - r["t0"], 1)})
        return {"requests": out, "inflight": self.inflight(), "slots": self.slots}
