"""Waiting room: a chat request is only sent to a machine when that machine has a free slot (`auto_opts.max_queue`).
Until then it waits HERE, in Melli, not in LM Studio's own queue, so it can still go elsewhere when another machine frees up.

The LiteLLM hook asks POST /internal/admit about every half second. Every answer is decided in one go over ALL waiters, oldest first,
so a newer request never takes a slot an older one could use, and a slot handed out is held ('admitted' in the flow) until the hook's
dispatch event arrives. Requests for `auto` may switch to another LOADED model, but never to a smaller size class than the task needs.
Melli never loads a model here; a request whose model is not loaded anywhere goes through untouched (wake/load stays with the normal path)."""
import json
import time

from . import tokens, auto

DEFAULTS = {"enabled": False, "max_wait_s": 120}
STALE_S = 6.0          # a waiter that has not asked again for this long is gone (client hung up, hook restarted)


def settings(engine) -> dict:
    return {**DEFAULTS, **(engine.s("waitroom") or {})}


class WaitRoom:
    def __init__(self, engine):
        self.e = engine
        self.w: dict[str, dict] = {}

    def leave(self, rid: str):
        """The hook gave up on a request that was never admitted (client disconnected): forget it, it must never be sent later."""
        if self.w.pop(rid, None) is not None:
            self.e.flow.gone(rid)

    def _targets(self, model: str) -> set[str]:
        """Pool model ids a requested name stands for: the model itself, or the models of an alias."""
        name = model[6:] if model.startswith("local/") else model
        a = self.e.db.one("SELECT models FROM aliases WHERE name=?", (name,))
        return set(json.loads(a["models"])) if a else {name}

    def admit(self, body: dict, now: float | None = None) -> dict:
        now = now or time.time()
        cfg = settings(self.e)
        if not cfg["enabled"]:
            return {"go": True}
        rid = str(body.get("id") or "")
        if not rid:
            return {"go": True}
        w = self.w.get(rid)
        if not w:
            w = self.w[rid] = {"id": rid, "t0": now, "model": body.get("model") or "", "auto": bool(body.get("auto")), "cat": body.get("cat"),
                               "cands": set(body.get("cands") or []) or (self._targets(body["alias"]) if body.get("alias") else set()), "need": int(body.get("need") or 0)}
        w["seen"] = now
        for k in [k for k, x in self.w.items() if now - x["seen"] > STALE_S]:
            self.w.pop(k, None); self.e.flow.gone(k)

        rows = auto.available_rows(self.e)
        loaded = [r for r in rows if r["loaded"]]
        tier = auto.tier_index(loaded)
        maxq = int(auto.opts(self.e)["max_queue"])
        busy = dict(self.e.flow.inflight(now))
        sizes = {r["m"]: r.get("size") for r in loaded}

        def options(x) -> list[dict]:
            """Where x may go, best first: its own model on any machine, then (auto only) other loaded models of at least the needed size."""
            tg = self._targets(x["model"])
            fits = lambda r: not x["need"] or tokens.effective_ctx(r.get("loaded"), r.get("lctx"), r.get("ctx")) >= x["need"]   # F21.4: unknown context is not "fits"
            own = sorted([r for r in loaded if r["m"] in tg and fits(r)], key=lambda r: (busy.get(r["dn"], 0), -r["priority"]))
            if not x["auto"]:
                return own
            ci = auto.CAT_IDX.get(x["cat"]) if x["cat"] else None
            base = sizes.get(x["model"])

            def big_enough(r):
                if ci is not None:
                    return tier.get(r["m"], 1) >= ci
                return bool(base) and bool(r.get("size")) and r["size"] >= base      # task size unknown: never smaller than the model chosen first
            alts = [r for r in loaded if r["m"] not in tg and fits(r) and (not x["cands"] or r["m"] in x["cands"]) and big_enough(r)]
            alts.sort(key=lambda r: (abs(tier.get(r["m"], 1) - (ci if ci is not None else tier.get(r["m"], 1))), busy.get(r["dn"], 0), -r["priority"]))
            return own + alts

        mine = options(w)
        if not any(r["m"] in self._targets(w["model"]) for r in loaded):
            self.w.pop(rid, None)
            return {"go": True}                                  # not loaded anywhere / external / partner: the normal path decides (wake, load, extern)
        if now - w["t0"] >= cfg["max_wait_s"]:
            self.w.pop(rid, None)
            return {"go": True, "note": f"Wartezimmer: nach {int(now - w['t0'])} s ohne freien Platz trotzdem gesendet"}

        for x in sorted(self.w.values(), key=lambda x: x["t0"]):      # oldest first; a blocked one takes nothing
            got = next((r for r in (mine if x is w else options(x)) if busy.get(r["dn"], 0) < maxq), None)
            if not got:
                continue
            busy[got["dn"]] = busy.get(got["dn"], 0) + 1
            if x is w:
                self.w.pop(rid, None)
                self.e.flow.admitted(rid, got["dn"], now)
                waited = now - w["t0"]
                switched = got["m"] not in self._targets(w["model"])
                note = ""
                if switched:
                    note = f"Wartezimmer: {w['model']} war belegt, weiche auf {got['m']} auf {got['dn']} aus (mindestens so groß wie nötig)"
                elif waited >= 1:
                    note = f"Wartezimmer: {waited:.0f} s gewartet, bis auf {got['dn']} Platz frei war"
                return {"go": True, "device": got["dn"], "model": got["m"] if switched else None, "note": note}

        target = mine[0]["dn"] if mine else ""
        ahead = sum(1 for x in self.w.values() if x["t0"] < w["t0"] and any(r["dn"] == target for r in options(x)))
        self.e.flow.queued(rid, target, ahead + 1, w["model"], now=now)
        return {"go": False, "pos": ahead + 1, "target": target, "waited_s": round(now - w["t0"], 1)}
