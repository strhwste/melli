"""Live request flow for the UI: every request has a lifecycle (routing -> [queued -> admitted] -> running -> done/failed) with its client and device.
Fed by the LiteLLM hook through /internal/flow and by the waiting room (melli/waitroom.py).
'queued' is real: the request sits in Melli's waiting room and has NOT been sent yet. 'admitted' holds a slot on a machine until the
hook's dispatch event arrives (so two waiters can never take the same slot). 'waiting' is an estimate: sent, but LM Studio queues it."""
import time

from .calllog import umlaute

KEEP_DONE_S = 12
KEEP_RETRIED_S = 300      # ended, then retried by LiteLLM: kept (not counted as running) so a late success still finds its entry
ADMIT_HOLD_S = 30         # an admitted slot without dispatch is given back after this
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
            keep = {k: r[k] for k in ("state", "device", "target", "pos", "t_adm", "note") if r and k in r and r.get("state") in ("queued", "admitted")}   # the waiting room may have been first
            self.reqs[rid] = {"id": rid, "client": e.get("client") or "unbekannt", "model": e.get("model", ""), "state": "routing", "t0": now,
                              "device": None, "reason": "", "stream": bool(e.get("stream")),
                              **{k: e.get(k) for k in ("ip", "ua", "tag", "key_alias", "tools", "max_tokens", "msgs", "chars")}, **keep}
        elif kind == "dispatch" and r and r["state"] in ("done", "failed"):
            # LiteLLM's own retry after a failure: it reports "sent" again but its failure only ONCE per request (has_logged_async_failure),
            # so a revived entry never ended and held the machine for 15 min (live 18.12.: three dead requests, every new one waited 120 s).
            # It stays ended; it is kept a while so a retry that does succeed can still be recorded.
            r.update(retried=True, t2=now)
        elif kind == "dispatch" and r:
            r.update(state="running", device=e.get("device"), served=e.get("served"), loaded=e.get("loaded"), deployment=e.get("deployment"), t1=now,
                     reason=umlaute(e.get("reason")) or r["reason"], external=bool(e.get("external")), decision=umlaute(e.get("decision") or ""), why=e.get("why") or "")
        elif kind == "end" and r:
            r.update(state="done" if e.get("ok") else "failed", t2=now, error=umlaute(e.get("error") or "")[:160])
        self.gc(now)

    def _rec(self, rid, now, model=""):
        r = self.reqs.get(rid)
        if not r:
            r = self.reqs[rid] = {"id": rid, "client": "unbekannt", "model": model, "state": "routing", "t0": now, "device": None, "reason": "", "stream": False}
        return r

    def queued(self, rid, target, pos, model="", note="", now=None):
        """In Melli's waiting room: would go to `target`, place `pos`, not sent yet."""
        now = now or time.time()
        r = self._rec(rid, now, model)
        if r["state"] in ("routing", "queued"):
            r.update(state="queued", target=target, pos=pos, note=note)

    def admitted(self, rid, device, now=None):
        now = now or time.time()
        r = self._rec(rid, now)
        if r["state"] in ("routing", "queued"):
            r.update(state="admitted", device=device, t_adm=now, pos=None)

    def gone(self, rid, why="abgebrochen, bevor gesendet", now=None):
        r = self.reqs.get(rid)
        if r and r["state"] in ("queued", "admitted", "routing"):
            r.update(state="failed", t2=now or time.time(), error=why)

    def gc(self, now=None):
        now = now or time.time()
        for rid in [k for k, r in self.reqs.items() if (r["state"] in ("done", "failed") and now - r.get("t2", now) > (KEEP_RETRIED_S if r.get("retried") else KEEP_DONE_S))
                    or now - r["t0"] > STALE_S]:
            del self.reqs[rid]

    def inflight(self, now=None) -> dict[str, int]:
        """Running requests per machine, counting slots the waiting room has just handed out."""
        now = now or time.time()
        out: dict[str, int] = {}
        for r in self.reqs.values():
            if r["device"] and (r["state"] == "running" or (r["state"] == "admitted" and now - r.get("t_adm", now) < ADMIT_HOLD_S)):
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
            if s == "admitted":
                s = "routing"                                                 # slot taken, the hook is about to send it
            out.append({**{k: r.get(k) for k in ("id", "client", "model", "device", "served", "loaded", "reason", "stream", "external", "error", "target", "pos", "note")},
                        "state": s, "age": round(now - r["t0"], 1)})
        return {"requests": out, "inflight": self.inflight(now), "slots": self.slots, "queued": sum(1 for r in out if r["state"] == "queued")}
