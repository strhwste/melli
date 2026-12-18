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

    def _gone(self, model: str) -> bool:
        """A pool model (or alias) the sync has taken out of LiteLLM, or not brought back yet: sent now, it gets 400 "Invalid model name".
        Names LiteLLM knows from elsewhere (its own config, partners) are never held: only names the pool registers."""
        served = getattr(self.e, "litellm_models", None)
        if served is None or not model or model in served:
            return False
        name = model[6:] if model.startswith("local/") else model
        a = self.e.db.one("SELECT models FROM aliases WHERE name=?", (name,))
        ids = set(json.loads(a["models"] or "[]")) if a else {name}
        # only what the sync WOULD register now: a model on a machine that is off, paused or busy, a broken one or one that does not fit
        # is out of LiteLLM on purpose, waiting for it is pointless (the normal path wakes, loads or refuses at once)
        from .litellm_sync import fits_memory
        rows = self.e.db.q("""SELECT o.model_id, o.loaded, o.size_bytes, d.gpu_stats, d.display_name FROM offers o JOIN endpoints e ON e.id=o.endpoint_id
                              JOIN devices d ON d.id=e.device_id WHERE d.state='active' AND e.status='online' AND d.usage_state IN ('frei','pool-modus')""")
        return any(r["model_id"] in ids and fits_memory(r) and not self.e.is_bad(r["display_name"], r["model_id"]) for r in rows)

    def admit(self, body: dict, now: float | None = None) -> dict:
        now = now or time.time()
        cfg = settings(self.e)
        rid = str(body.get("id") or "")
        if not rid:
            return {"go": True}
        gone = self._gone(body.get("model") or "")
        if not cfg["enabled"] and not gone:                    # switched off, the waiting room still holds what would surely fail
            return {"go": True}
        w = self.w.get(rid)
        if not w:
            w = self.w[rid] = {"id": rid, "t0": now, "model": body.get("model") or "", "auto": bool(body.get("auto")), "cat": body.get("cat"),
                               "cands": set(body.get("cands") or []) or (self._targets(body["alias"]) if body.get("alias") else set()), "need": int(body.get("need") or 0)}
        w["seen"], w["gone"] = now, gone
        for k in [k for k, x in self.w.items() if now - x["seen"] > STALE_S]:
            self.w.pop(k, None); self.e.flow.gone(k)
        local = w["model"].startswith("local/")
        named = lambda m: "local/" + m if local and not m.startswith("local/") else m     # a request pinned to local devices stays pinned

        rows = auto.available_rows(self.e)                       # only what LiteLLM really serves (see auto.available_rows)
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
            base = sizes.get(x["model"][6:] if x["model"].startswith("local/") else x["model"])

            def big_enough(r):
                if ci is not None:
                    return tier.get(r["m"], 1) >= ci
                if x.get("gone"):
                    return True                                  # its model is not in LiteLLM: any model that holds it beats a sure 400
                return bool(base) and bool(r.get("size")) and r["size"] >= base      # task size unknown: never smaller than the model chosen first
            alts = [r for r in loaded if r["m"] not in tg and fits(r) and (not x["cands"] or r["m"] in x["cands"]) and big_enough(r)]
            alts.sort(key=lambda r: (abs(tier.get(r["m"], 1) - (ci if ci is not None else tier.get(r["m"], 1))), -(r.get("size") or 0) if x.get("gone") else 0,
                                     busy.get(r["dn"], 0), -r["priority"]))
            return own + alts

        mine = options(w)
        waited = now - w["t0"]
        if gone:
            # live 18.12.: a request waited 70 s here, its model was taken out of LiteLLM meanwhile (a flapping health check), it went anyway -> 400
            if waited >= cfg["max_wait_s"]:
                self.w.pop(rid, None)
                return {"go": True, "note": f"Wartezimmer: {w['model']} ist seit {int(waited)} s nicht in LiteLLM eingetragen, trotzdem gesendet"}
            if not mine:
                self.e.flow.queued(rid, "", 1, w["model"], note=f"wartet, bis {w['model']} wieder eingetragen ist", now=now)
                return {"go": False, "pos": 1, "target": "", "waited_s": round(waited, 1)}
            if not cfg["enabled"]:                               # no slots to keep: just do not send it into the 400
                got = mine[0]
                self.w.pop(rid, None)
                return {"go": True, "device": got["dn"], "model": named(got["m"]),
                        "note": f"{w['model']} ist gerade nicht in LiteLLM eingetragen, weiche auf {got['m']} auf {got['dn']} aus"}
        elif not any(r["m"] in self._targets(w["model"]) for r in loaded):
            self.w.pop(rid, None)
            return {"go": True}                                  # not loaded anywhere / external / partner: the normal path decides (wake, load, extern)
        if waited >= cfg["max_wait_s"]:
            self.w.pop(rid, None)
            return {"go": True, "note": f"Wartezimmer: nach {int(waited)} s ohne freien Platz trotzdem gesendet"}

        for x in sorted(self.w.values(), key=lambda x: x["t0"]):      # oldest first; a blocked one takes nothing
            got = next((r for r in (mine if x is w else options(x)) if busy.get(r["dn"], 0) < maxq), None)
            if not got:
                continue
            busy[got["dn"]] = busy.get(got["dn"], 0) + 1
            if x is w:
                self.w.pop(rid, None)
                self.e.flow.admitted(rid, got["dn"], now)
                switched = got["m"] not in self._targets(w["model"])
                note = ""
                if switched and gone:
                    note = f"Wartezimmer: {w['model']} ist gerade nicht in LiteLLM eingetragen, weiche auf {got['m']} auf {got['dn']} aus"
                elif switched:
                    note = f"Wartezimmer: {w['model']} war belegt, weiche auf {got['m']} auf {got['dn']} aus (mindestens so groß wie nötig)"
                elif waited >= 1:
                    note = f"Wartezimmer: {waited:.0f} s gewartet, bis auf {got['dn']} Platz frei war"
                return {"go": True, "device": got["dn"], "model": named(got["m"]) if switched else None, "note": note}

        target = mine[0]["dn"] if mine else ""
        ahead = sum(1 for x in self.w.values() if x["t0"] < w["t0"] and any(r["dn"] == target for r in options(x)))
        self.e.flow.queued(rid, target, ahead + 1, w["model"], now=now)
        return {"go": False, "pos": ahead + 1, "target": target, "waited_s": round(now - w["t0"], 1)}
