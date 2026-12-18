"""T23: alias `auto`. Rules first, then an optional small decision model with enforced JSON choice, sticky per conversation."""
import hashlib, json, math, os, time
import httpx
from . import tokens

STICKY: dict[str, tuple[str, float]] = {}
_CENT: dict[tuple, dict] = {}          # (base_url, model) -> category centroids
DATA = json.load(open(os.path.join(os.path.dirname(__file__), "auto_data.json"), encoding="utf8"))


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


async def embed(http, cfg, texts):
    r = await http.post(cfg["base_url"].rstrip("/") + "/embeddings", json={"model": cfg["model"], "input": texts})
    r.raise_for_status()
    return [_norm(d["embedding"]) for d in r.json()["data"]]


async def centroids(http, cfg):
    k = (cfg["base_url"], cfg["model"])
    if k not in _CENT:
        cats = list(DATA["train"])
        flat = [t for c in cats for t in DATA["train"][c]]
        vs = await embed(http, cfg, flat)
        out, i = {}, 0
        for c in cats:
            n = len(DATA["train"][c]); seg = vs[i:i + n]; i += n
            out[c] = _norm([sum(x) / n for x in zip(*seg)])
        _CENT[k] = out
    return _CENT[k]


async def classify(http, cfg, text):
    """nearest-centroid on embeddings (the spec's fallback when a chat decision model is too slow/unreliable). -> (category, score)"""
    cent = await centroids(http, cfg)
    v = (await embed(http, cfg, [text]))[0]
    sc = {c: sum(a * b for a, b in zip(v, m)) for c, m in cent.items()}
    best = max(sc, key=sc.get)
    return best, sc[best]


import re
NOT_CHAT = re.compile(r"embed|rerank|whisper|tts|comfy", re.I)


def param_b(model_id: str) -> float | None:
    """Billions of parameters from the model name (27b, 26b-a4b -> 26, e4b -> 4, 8b). LM Studio reports no size, the name is the best signal."""
    m = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*b(?![a-z])", model_id.lower())
    return float(m.group(1)) if m else None


async def warmup(engine):
    """Compute the category centroids in the background (and again if the embedding model changes), so no request ever pays for it."""
    import asyncio
    while True:
        cfg = engine.s("decision_embedding")
        if cfg and (cfg["base_url"], cfg["model"]) not in _CENT:
            try:
                async with httpx.AsyncClient(timeout=30) as c:
                    await centroids(c, cfg)
            except Exception:
                pass                                           # the machine may be off; try again later
        await asyncio.sleep(30)


def tier_model(avail: list[dict], category: str, tiers: dict | None = None) -> str | None:
    """klein/mittel/gross -> a concrete pool model by size (unknown size counts as middle). Loaded models win ties inside a tier."""
    if not avail:
        return None
    if tiers and tiers.get(category):                      # explicit choice by the admin wins
        names = {a["m"]: a for a in avail}
        cand = [names[m] for m in tiers[category] if m in names]
        if cand:
            return max(cand, key=lambda a: (a["loaded"], a["priority"]))["m"]
    known = [a for a in avail if a.get("size")]
    unknown = [a for a in avail if not a.get("size")]
    order = sorted(known, key=lambda a: a["size"])
    mid = len(order) // 2
    order = order[:mid] + unknown + order[mid:]          # unknown sizes sit in the middle
    if category == "klein":
        pick = order[:max(1, len(order) // 3)]
    elif category == "gross":
        pick = order[-max(1, len(order) // 3):]
    else:
        lo, hi = len(order) // 3, len(order) - len(order) // 3
        pick = order[lo:hi] or order
    return max(pick, key=lambda a: (a["loaded"], a["priority"]))["m"]
STICKY_TTL = 3600
CAT_LABEL = {"gross": "groß"}          # internal keys stay ASCII, people read real German


def available_rows(engine) -> list[dict]:
    rows = engine.db.q("""SELECT o.model_id m, o.loaded, o.size_bytes size, o.size_bytes size_bytes, o.context_length ctx, o.loaded_context lctx, d.priority, d.display_name dn, d.gpu_stats,
                                 d.id did, d.hardware, d.mem_gb, o.vision
                          FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                          WHERE d.state='active' AND e.status='online' AND d.usage_state IN ('frei','pool-modus') AND COALESCE(o.kind,'')!='decision'""")
    from .litellm_sync import fits_memory
    served = getattr(engine, "litellm_models", None)
    out = []
    for r in rows:
        if NOT_CHAT.search(r["m"]):
            continue                                        # embeddings, speech, image servers are never an `auto` target
        if engine.is_bad(r["dn"], r["m"]):
            continue                                        # a model that just failed on that machine is not offered again
        if served is not None and fits_memory(r) and not (r["m"] in served and "local/" + r["m"] in served):
            continue                                        # the sync has not brought it to LiteLLM (yet): choosing it would only give a 400.
                                                            # Both names: a private request goes to the `local/` twin. A model that does not fit in
                                                            # memory as it stands is never in LiteLLM; make_room may still pick it (frees memory first).
        r["size"] = param_b(r["m"]) or ((r["size"] or 0) / 0.6e9 or None)
        out.append(r)
    return out


def vision_rows(rows: list[dict]) -> tuple[list[dict], str]:
    """A request with an image goes only to models that read images. Unknown (the server does not say) comes second: better a model that
    may read it than one that surely cannot. None at all: everything stays, and the reason says so (the image would be dropped)."""
    yes = [r for r in rows if r.get("vision") == 1]
    if yes:
        return yes, "Bild dabei: nur Modelle, die Bilder lesen"
    maybe = [r for r in rows if r.get("vision") is None]
    if maybe:
        return maybe, "Bild dabei: kein Modell meldet Bildfähigkeit, nur unbekannte zur Wahl"
    return rows, "Achtung: Bild dabei, aber kein Modell liest Bilder"


def best_per_model(rows: list[dict]) -> list[dict]:
    best = {}
    for r in rows:
        b = best.get(r["m"])
        if not b or (r["loaded"], r["priority"]) > (b["loaded"], b["priority"]):
            best[r["m"]] = r
    return list(best.values())


def second_choices(engine, rows_all: list[dict], choice: str, infl: dict, n: int = 2) -> list[str]:
    """What LiteLLM tries when the first model fails (also a failed load: LiteLLM falls back on that 400, seen live).
    Loaded models on a machine with nothing running first, among them the bigger ones (too big beats failed); a busy machine
    would queue the retry until it times out (live: fallback to a 27B on a busy PC timed out). If no machine has a loaded model
    free, one model that surely fits next to what is loaded (known size, no unloading needed) may be loaded instead."""
    def free(r):
        return infl.get(r["dn"], 0) == 0
    loaded = [r for r in rows_all if r["loaded"] and r["m"] != choice]
    loaded.sort(key=lambda r: (not free(r), -(r.get("size") or 0), -r["priority"]))
    out: list[str] = []
    for r in loaded:
        if r["m"] not in out:
            out.append(r["m"])
    if not any(free(r) for r in loaded):
        try:
            fit = [r for r in loadable_rows(engine, rows_all) if r["m"] != choice and r["m"] not in out and not r.get("evict") and free(r)]
        except Exception:
            fit = []
        fit.sort(key=lambda r: -(r.get("size") or 0))
        out = [x["m"] for x in fit[:1]] + out
    return out[:n]


def available(engine) -> list[dict]:
    return best_per_model(available_rows(engine))


OPTS = {"queue_weight": 0.5, "max_queue": 2, "overflow": True, "oversize_weight": 0.8, "undersize_weight": 3.0,
        "perf_aware": True, "slow_s": 120, "max_fail_rate": 0.5, "min_calls": 3, "perf_hours": 24,
        "load_missing": True, "load_weight": 1.5, "allow_external": False, "external_model": "",
        "make_room": True, "evict_weight": 1.0, "evict_idle_min": 15}
# make_room: to load a better-fitting model, `auto` may unload others on that machine. Never one that was used in the last evict_idle_min
# minutes (Hermes, agents, other clients), never the embedding model of „Schnell“, the decision model only last. Only with known sizes.
# evict_weight comes on top of load_weight: load + unload (2.5) still beats a loaded model one class too small (3.0), never one that fits.
# allow_external: when no local model is available at all, `auto` may send the request to an external provider (Einstellungen →
# Externe Anbieter), and adds one as the last fallback. Never for "nur lokal" keys (children's keys are always local), never for partners.
# load_missing: `auto` may pick a model that is installed but not loaded. Only for a request it has sized up (classifier or decision
# model), only on a machine that is "frei"/"pool-modus" with nothing running and enough free memory. load_weight is what the loading
# costs in the comparison: more than a model one size class too big (0.8), less than one a class too small (3.0). So a loaded model that
# fits or is a bit too big always wins, and a model is only loaded when everything ready is too small for the task.


def opts(engine) -> dict:
    return {**OPTS, **(engine.s("auto_opts") or {})}


CAT_IDX = {"klein": 0, "mittel": 1, "gross": 2}


def tier_index(rows: list[dict]) -> dict[str, int]:
    """model -> size class 0/1/2 (klein/mittel/groß) relative to the models in `rows`, by parameter count; unknown sizes sit in the middle.
    Shared by load_aware and the waiting room, so „groß“ means the same in both."""
    models: dict[str, dict] = {}
    for r in rows:
        models.setdefault(r["m"], r)
    uniq = list(models.values())
    known = sorted([a for a in uniq if a.get("size")], key=lambda a: a["size"]); unknown = [a for a in uniq if not a.get("size")]
    order = known[:len(known) // 2] + unknown + known[len(known) // 2:]
    n = len(order); third = max(1, n // 3)
    out, by_size = {}, {}
    for i, a in enumerate(order):
        c = 0 if i < third else 2 if i >= n - third else 1
        if a.get("size"):
            c = by_size.setdefault(a["size"], c)        # equal size, equal class: a 4B model is never „größer“ than another 4B model
        out[a["m"]] = c
    return out


def load_aware(engine, rows: list[dict], category: str, f: dict, tiers: dict | None = None, trace: list | None = None):
    """Pick a model for a size class WITH the current load in mind. cost = fit to the task + queue on the machine(s) holding it.
    Too small a model costs more than too big a one; beyond `max_queue` running requests a machine gets a big penalty, so `auto` moves on.
    -> (model, note)   note explains an evasion ('Wohnzimmer ausgelastet ...') or ''."""
    o = opts(engine)
    inflight = engine.flow.inflight()
    models: dict[str, dict] = {}
    for r in rows:
        models.setdefault(r["m"], r)
    tier_idx = tier_index(rows)
    cat_idx = CAT_IDX.get(category, 1)
    explicit = [m for m in ((tiers or {}).get(category) or []) if m in models]
    pool = [m for m in models if (m in explicit)] if explicit else list(models)
    perf_note = ""
    perf = {}
    if o["perf_aware"]:
        from . import calllog
        perf = calllog.model_perf(engine, o["perf_hours"])
        def worst(m):
            st = [perf[(r["dn"], m)] for r in rows if r["m"] == m and (r["dn"], m) in perf and perf[(r["dn"], m)]["n"] >= o["min_calls"]]
            return st
        bad = {}
        for m in pool:
            st = worst(m)
            if st and all(x["fail_rate"] >= o["max_fail_rate"] for x in st):
                bad[m] = f"{m} fällt oft aus ({round(max(x['fail_rate'] for x in st) * 100)} % Fehler)"
            elif st and all((x["p50_s"] or 0) >= o["slow_s"] for x in st):
                bad[m] = f"{m} ist sehr langsam (typisch {round(min(x['p50_s'] for x in st))} s)"
        if bad and len(bad) < len(pool):          # never leave nothing to choose from
            pool = [m for m in pool if m not in bad]
            perf_note = "übergangen: " + "; ".join(bad.values())
            if trace is not None:
                trace.extend(bad.values())
    table = []
    # F21: a machine counts only if it holds the prompt plus a minimum answer (unknown context = 8000, F21.4). A model with no such
    # machine is out of the race, unless no model has one (then the hook's context check explains the refusal).
    holds = {m: [r for r in rows if r["m"] == m and row_fits(r, f)] for m in pool}
    if any(holds.values()):
        pool = [m for m in pool if holds[m]]
    for m in pool:
        devs = [r for r in rows if r["m"] == m]
        fits = holds[m] or devs
        q = min(inflight.get(r["dn"], 0) for r in fits)
        gap = tier_idx[m] - cat_idx
        base = o["undersize_weight"] * (-gap) if gap < 0 else o["oversize_weight"] * gap
        if not any(r["loaded"] for r in fits):
            base += o["load_weight"]                                   # has to be loaded first (only happens with load_missing, or when nothing is loaded)
            if all(r.get("evict") for r in fits):
                base += o["evict_weight"]                              # and something else unloaded for it
        qcost = o["queue_weight"] * q + (10.0 if (o["overflow"] and q >= o["max_queue"]) else 0.0)
        cost = base + qcost if o["overflow"] else base * 1000 + q      # evasion off: fit decides first, load only breaks ties between equally suitable models
        table.append((cost, -max(r["priority"] for r in fits), q, m, base, fits[0]["dn"]))
    if not table:
        return None, ""
    table.sort()
    chosen = table[0]
    if trace is not None:
        size_name = {0: "klein", 1: "mittel", 2: "groß"}
        for cost, _p, q, m, base, dn in table:
            gap = tier_idx[m] - cat_idx
            bits = [f"Größenklasse {size_name[tier_idx[m]]}" + (" (passt)" if gap == 0 else " (zu klein für diese Aufgabe)" if gap < 0 else " (größer als nötig)")]
            if not any(r["loaded"] for r in rows if r["m"] == m):
                ev = next((r["evict"] for r in rows if r["m"] == m and r.get("evict")), None)
                bits.append("müsste erst geladen werden" + (f", dafür {', '.join(x['m'] for x in ev)} entladen" if ev and all(r.get("evict") for r in rows if r["m"] == m) else ""))
            if q:
                bits.append(f"{q} laufen auf {dn}" + (" (voll)" if o["overflow"] and q >= o["max_queue"] else ""))
            st = perf.get((dn, m)) if perf else None
            if st and st["n"] >= o["min_calls"] and st["p50_s"]:
                bits.append(f"typisch {st['p50_s']:.0f} s")
            trace.append(f"{'gewählt' if m == chosen[3] else 'nicht gewählt'}: {m} auf {dn}: " + ", ".join(bits))
    ideal = min(table, key=lambda t: (t[4], t[1]))          # what would win if nobody were busy
    note = ""
    if ideal[3] != chosen[3]:
        note = f"{ideal[5]} ausgelastet ({ideal[2]} laufen), weiche auf {chosen[5]} aus"
    note = " · ".join(x for x in (note, perf_note) if x)
    return chosen[3], note


def loadable_rows(engine, rows: list[dict]) -> list[dict]:
    """Installed-but-not-loaded models `auto` may load (load_missing): the machine runs nothing right now and has the memory, or (make_room)
    gets it by unloading models nobody used lately; such a row carries `evict`, the models to unload first.
    rows come from available_rows, so the machine is already active, online and "frei"/"pool-modus"."""
    from .litellm_sync import fits_memory
    o = opts(engine)
    if not o["load_missing"]:
        return []
    inflight = engine.flow.inflight()
    out = []
    for r in rows:
        if r["loaded"] or inflight.get(r["dn"], 0) or not r.get("size_bytes"):
            continue                                                    # unknown size: never loaded by `auto` (live: bonsai-27b, size unknown, crashed the Surface's LM Studio)
        plan = evict_plan(engine, r, o)
        if (plan == [] and fits_memory(r)) or (plan is None and fits_memory(r) and not memory_known(engine, r)):
            out.append(r)                                               # fits as it is (estimate), or nothing is known and the old check says yes
        elif plan:
            out.append({**r, "evict": plan})
    return out


def _loaded_on(engine, did: int) -> list[dict]:
    """Language models loaded on a machine (LM Studio, Ollama). An embedding model of unknown size counts as 0.5 GB (they are small);
    any other unknown size stays None. Speech servers are not in here: they list every installed model as loaded, see speech_reserve."""
    rows = engine.db.q("""SELECT o.model_id m, o.size_bytes, COALESCE(o.kind,'') kind, e.server_type, e.base_url FROM offers o JOIN endpoints e ON e.id=o.endpoint_id
                          WHERE e.device_id=? AND o.loaded=1 AND e.server_type IN ('lmstudio','ollama')""", (did,))
    for x in rows:
        if not x["size_bytes"] and re.search(r"embed", x["m"], re.I):
            x["size_bytes"] = 500_000_000
    return rows


SPEECH_GB = [(r"parakeet|canary|nemotron", 1.3), (r"large|turbo|v3", 1.6), (r"medium", 0.8), (r"small", 0.3), (r"base|tiny", 0.15), (r"kokoro|tts|piper", 0.4)]


def speech_gb(model: str) -> float:
    return next((gb for pat, gb in SPEECH_GB if re.search(pat, model, re.I)), 1.0)


def speech_reserve(engine, did: int) -> float:
    """GB kept free for speech servers on a machine (Whisper/Speaches, TTS): they load a model when asked and drop it after a while by themselves,
    so Melli neither unloads them nor counts them as loaded, but leaves room for the biggest model of each server."""
    out: dict[int, float] = {}
    for x in engine.db.q("""SELECT e.id eid, o.model_id m FROM offers o JOIN endpoints e ON e.id=o.endpoint_id
                             WHERE e.device_id=? AND e.server_type IN ('whisper','tts')""", (did,)):
        out[x["eid"]] = max(out.get(x["eid"], 0.0), speech_gb(x["m"]))
    return sum(out.values())


def memory_known(engine, r: dict) -> bool:
    from .recommend import budget
    return bool(r.get("did") and r.get("size_bytes") and budget(r)["gb"] and all(x["size_bytes"] for x in _loaded_on(engine, r["did"])))


def recently_used(engine, dn: str, model: str, minutes: float) -> bool:
    """Was this model on this machine asked in the last `minutes` (any client: Hermes, agents, OpenRouter-style clients)? Running now counts too."""
    since = time.time() - minutes * 60
    hit = engine.db.one("""SELECT 1 FROM calls WHERE device=? AND (model_served=? OR model_served LIKE ?) AND COALESCE(end_ts, ts) >= ? LIMIT 1""",
                        (dn, model, "%/" + model, since))
    return bool(hit)


def evict_plan(engine, r: dict, o: dict, need: float | None = None) -> list[dict] | None:
    """What must be unloaded on r's machine before r fits. [] = fits already. None = unknown, or not possible without touching a protected model.
    Memory: the machine's budget (set by the user, measured, or from the hardware) minus the models loaded there; every size must be known."""
    from .recommend import budget
    if not memory_known(engine, r):
        return None
    loaded = _loaded_on(engine, r["did"])
    free = budget(r)["gb"] - sum(x["size_bytes"] for x in loaded) / 1e9 - speech_reserve(engine, r["did"])
    need = need or r["size_bytes"] / 1e9 * 1.1 + 1.0                     # same margin as fits_memory
    if free >= need:
        return []
    if not o["make_room"]:
        return None
    emb = (engine.s("decision_embedding") or {}).get("model")
    cands = [x for x in loaded if x["m"] != emb and not recently_used(engine, r["dn"], x["m"], o["evict_idle_min"])]
    cands.sort(key=lambda x: (x["kind"] == "decision", -(x["size_bytes"] or 0)))   # big chat models first, the decision model last
    plan = []
    for x in cands:
        if free >= need:
            break
        plan.append({"m": x["m"], "server_type": x["server_type"], "base_url": x["base_url"], "gb": round(x["size_bytes"] / 1e9, 1)})
        free += x["size_bytes"] / 1e9
    return plan if free >= need else None


async def evict(engine, row: dict) -> list[str]:
    """Unload row["evict"] before the request goes out. -> names actually unloaded."""
    import asyncio
    from . import modelctl
    done = []
    async def one(c, x):
        await modelctl.unload(c, x["server_type"], x["base_url"], x["m"])
        engine.db.x("UPDATE offers SET loaded=0 WHERE model_id=? AND endpoint_id IN (SELECT id FROM endpoints WHERE device_id=?)", (x["m"], row["did"]))
        done.append(x["m"])
    try:
        async with httpx.AsyncClient() as c:
            await asyncio.wait_for(asyncio.gather(*(one(c, x) for x in row["evict"])), timeout=2.5)
    except Exception as ex:
        engine.db.log(row["did"], "evict_failed", f"{[x['m'] for x in row['evict']]}: {type(ex).__name__} {str(ex)[:150]}")
    if done:
        engine.db.log(row["did"], "evict", f"entladen für {row['m']}: {', '.join(done)}")
    return done


SMALL_CTX = 8192
RETRIED: dict = {}
_BG_TASKS: set = set()


async def retry_small_context(engine, device: str, model: str) -> str:
    """After LM Studio failed to load a model (on demand, with its own default context, which can be huge: 262k for bonsai-27b),
    try ONCE per hour to load it explicitly with a small context, unloading idle models if needed (same rules as make_room).
    Only when it then surely fits (known sizes, margin 5 % + 0.3 GB for 8k context). Success lifts the block. -> what happened."""
    from . import modelctl
    k = (device, model); now = time.time()
    if now - RETRIED.get(k, 0) < engine.LOAD_FAIL_S:
        return "schon versucht"
    RETRIED[k] = now
    r = engine.db.one("""SELECT o.model_id m, o.size_bytes, o.context_length ctx, e.server_type, e.base_url, d.id did, d.display_name dn,
                                d.hardware, d.mem_gb, d.gpu_stats FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                         WHERE d.display_name=? AND o.model_id=? AND e.server_type='lmstudio' AND o.loaded=0 AND COALESCE(o.kind,'')=''""", (device, model))
    if not r or not r["size_bytes"]:
        return "Größe unbekannt"
    if engine.flow.inflight().get(device, 0):
        return "Rechner beschäftigt"
    ctx = min(SMALL_CTX, r["ctx"] or SMALL_CTX)
    plan = evict_plan(engine, r, opts(engine), need=r["size_bytes"] / 1e9 * 1.05 + 0.3)
    if plan is None:
        engine.db.log(r["did"], "load_retry", f"{model}: passt auch mit {ctx} Token Kontext nicht in den Speicher, kein zweiter Versuch")
        return "passt nicht"
    if plan:
        gone = await evict(engine, {**r, "evict": plan})
        if len(gone) < len(plan):
            return "Entladen fehlgeschlagen"
    try:
        async with httpx.AsyncClient() as c:
            await modelctl.load(c, "lmstudio", r["base_url"].removesuffix("/v1"), model, context=ctx)
    except Exception as ex:
        engine.db.log(r["did"], "load_retry", f"{model} mit {ctx} Token Kontext: {str(ex)[:150]}")
        return "fehlgeschlagen"
    engine.db.x("UPDATE offers SET loaded=1, loaded_context=? WHERE model_id=? AND endpoint_id IN (SELECT id FROM endpoints WHERE device_id=? AND server_type='lmstudio')",
                (ctx, model, r["did"]))
    if engine.bad.pop(k, None):
        engine.changed()
    engine.db.log(r["did"], "load_retry", f"{model} mit {ctx} Token Kontext geladen" + (f" (dafür {', '.join(x['m'] for x in plan)} entladen)" if plan else ""))
    return "geladen"


def external_targets(engine, req: dict) -> list[str]:
    """External model names `auto` may use for this request, the preferred one first. Empty unless switched on and allowed for the key."""
    o = opts(engine)
    if not o["allow_external"] or req.get("local_only"):
        return []
    names = [x["name"] for x in engine.db.q("SELECT name FROM externals WHERE enabled=1 AND rule!='lokal' ORDER BY name")]
    pref = o.get("external_model")
    return ([pref] if pref in names else []) + [n for n in names if n != pref]


def convo_key(messages) -> str:
    first = next((m for m in (messages if isinstance(messages, list) else []) if isinstance(m, dict) and m.get("role") == "user"), {})
    return hashlib.sha1(str(first.get("content"))[:500].encode()).hexdigest()


def row_fits(r: dict, f: dict) -> bool:
    """F21: does this offer (available_rows shape) hold the request's prompt plus a minimum answer?"""
    return tokens.fits(int(f.get("prompt", f.get("tokens", 0)) or 0), tokens.effective_ctx(r.get("loaded"), r.get("lctx"), r.get("ctx")))


def features(req: dict) -> dict:
    msgs = req.get("messages") or []
    if not isinstance(msgs, list):
        msgs = []
    txt = ""
    img = False
    for m in msgs:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, list):
            for p in c:
                if isinstance(p, dict):
                    img = img or p.get("type") in ("image_url", "image")
                    txt += p.get("text", "")
        else:
            txt += str(c or "")
    last = next((m for m in reversed(msgs) if isinstance(m, dict) and m.get("role") == "user"), {})
    lc = last.get("content")
    head = (lc if isinstance(lc, str) else " ".join(p.get("text", "") for p in lc or [] if isinstance(p, dict)))[:2000]  # ~500 tokens
    # F21.1: the prompt alone (the hook sends its own estimate, same formula); the answer length does not count, the hook clamps it.
    try:
        prompt = int(req.get("prompt_tokens") or 0) or tokens.estimate_prompt(req)
    except (TypeError, ValueError):
        prompt = tokens.estimate_prompt(req)
    return {"tokens": prompt + tokens.MIN_OUT, "prompt": prompt, "image": img, "tools": bool(req.get("tools")),
            "code": "```" in txt or "def " in txt, "head": head}


def rule_choice(f: dict, avail: list[dict]) -> tuple[str | None, str]:
    """clear cases decided without a model"""
    if not avail:
        return None, "kein Modell verfügbar"
    if f["tokens"] > 30000:
        fits = [a for a in avail if row_fits(a, f)]
        if fits:
            return max(fits, key=lambda a: tokens.effective_ctx(a.get("loaded"), a.get("lctx"), a.get("ctx")))["m"], "Regel: über 30000 Token → größter Kontext"
    return None, ""


SMART_DEADLINE = 3.0          # the LiteLLM hook waits 5 s for /internal/decide; the whole decision must stay well below that
SMART_SYS = ("Du teilst Anfragen an einen Pool lokaler Sprachmodelle ein. Antworte nur mit JSON.\n"
             "klein = kurze Frage, Smalltalk, Umformulieren, einfache Fakten.\n"
             "mittel = normale Texte, Zusammenfassungen, kleine Code-Schnipsel, Erklärungen.\n"
             "gross = schwieriges Denken, Mathematik, größere Programmierung, lange Dokumente, Agenten mit Werkzeugen.\n"
             "grund: höchstens 12 Wörter auf Deutsch. /no_think")


def decision_target(engine, dm) -> tuple[str, str, str] | None:
    """Where the decision model runs -> (model, base_url incl. /v1, kind). kind "decision" = a real decision model (LM Studio /v1/systemone),
    preferred over any chat model. A configured base_url wins (old setting).
    Otherwise it is taken from the pool, LOADED only (never load a model on someone's PC just to decide), idle machines first
    (LM Studio works requests one by one, a machine busy with a long agent job would make every decision time out)."""
    if dm and dm.get("base_url"):
        return dm["model"], dm["base_url"].rstrip("/"), ""
    rows = engine.db.q("""SELECT o.model_id m, o.size_bytes size, o.kind, e.base_url, d.display_name dn FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                          WHERE o.loaded=1 AND d.state='active' AND e.status='online' AND d.usage_state IN ('frei','pool-modus')""")
    rows = [r for r in rows if not NOT_CHAT.search(r["m"]) and r["base_url"]]
    want = (dm or {}).get("model")
    if want:
        rows = [r for r in rows if r["m"] == want]
    if not rows:
        return None
    infl = engine.flow.inflight()
    def key(r):
        b = param_b(r["m"]) or ((r["size"] or 0) / 0.6e9) or 8.0
        dec = r.get("kind") == "decision"
        return (infl.get(r["dn"], 0) > 0, not dec, b < 2 and not dec, b)   # idle first, then real decision models; tiny (<2B) chat models judge badly
    r = min(rows, key=key)
    return r["m"], r["base_url"].rstrip("/") + "/v1", r.get("kind") or ""


DECISION_LOAD = {"eval_batch_size": 2048, "physical_batch_size": 2048}   # LM Studio's default 512 refuses longer inputs (live: „input (921 tokens) is too large“)
KEEP_COOLDOWN = 300                    # after a load attempt on a machine, wait this long before the next one
_KEEP_TRIED: dict[str, float] = {}
_KEEP_TASKS: set = set()


def decision_keep_plan(engine) -> dict | None:
    """Which installed decision model Melli should load ITSELF, and where. LM Studio throws out models it loaded on demand („JIT“) as soon as
    the next one is loaded on demand (seen live on the Surface: d1-2B gone after one chat request), but keeps a model loaded explicitly.
    Only on a machine that runs nothing right now and has room for it NEXT TO what is loaded (memory budget minus the loaded models,
    every size known). Never unloads anything. -> {m, base_url, dn, did, gb} or None (one is loaded, none installed, nothing fits, switched off)."""
    if not engine.s("decision_keep", True):
        return None
    q = """FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
           WHERE o.kind='decision' AND d.state='active' AND e.status='online'"""
    if engine.db.q("SELECT 1 " + q + " AND o.loaded=1"):
        return None
    from .recommend import budget
    want = (engine.s("decision_model") or {}).get("model")
    cands = engine.db.q("SELECT o.model_id m, o.size_bytes, e.base_url, d.id did, d.display_name dn, d.hardware, d.mem_gb, d.gpu_stats " + q +
                        " AND o.loaded=0 AND e.server_type='lmstudio' AND d.usage_state IN ('frei','pool-modus')")
    if want and any(c["m"] == want for c in cands):
        cands = [c for c in cands if c["m"] == want]
    infl = engine.flow.inflight()
    out = []
    for c in cands:
        if infl.get(c["dn"], 0) or not c["size_bytes"] or not c["base_url"] or time.time() - _KEEP_TRIED.get(c["dn"], 0) < KEEP_COOLDOWN:
            continue
        gb = budget(c)["gb"]
        loaded = _loaded_on(engine, c["did"])
        if not gb or any(not r["size_bytes"] for r in loaded):
            continue                                                    # unknown memory or an unknown loaded size: do not guess
        free = gb - sum(r["size_bytes"] for r in loaded) / 1e9 - speech_reserve(engine, c["did"])
        if free >= c["size_bytes"] / 1e9 * 1.1 + 1.0:
            out.append({"m": c["m"], "base_url": c["base_url"], "dn": c["dn"], "did": c["did"], "gb": round(c["size_bytes"] / 1e9, 1)})
    return min(out, key=lambda x: x["gb"]) if out else None


async def keep_decision_model(engine) -> dict | None:
    """Load the decision model explicitly (see decision_keep_plan). Runs in the background; the request that noticed waits for nothing."""
    from . import modelctl
    p = decision_keep_plan(engine)
    if not p:
        return None
    _KEEP_TRIED[p["dn"]] = time.time()
    try:
        async with httpx.AsyncClient() as c:
            await modelctl.load(c, "lmstudio", p["base_url"], p["m"], extra=DECISION_LOAD)
        engine.db.log(p["did"], "decision_keep", f"{p['m']} geladen, damit auto entscheiden kann")
    except Exception as ex:
        engine.db.log(p["did"], "decision_keep_failed", f"{p['m']}: {str(ex)[:200]}")
    return p


def _keep_in_background(engine):
    import asyncio
    t = asyncio.get_running_loop().create_task(keep_decision_model(engine))
    _KEEP_TASKS.add(t); t.add_done_callback(_KEEP_TASKS.discard)


def _content_json(r) -> dict:
    txt = (r.json()["choices"][0]["message"].get("content") or "")
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()        # thinking models put their thoughts first
    if not txt:
        raise ValueError("leere Antwort")
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0) if m else txt)


SYSTEMONE_Q = {"type": "choice", "instructions": "Wie schwer ist diese Anfrage für ein Sprachmodell?",
               "criteria": {"klein": "kurze Frage, Smalltalk, Umformulieren, einfache Fakten",
                            "mittel": "normale Texte, Zusammenfassungen, kleine Code-Schnipsel, Erklärungen",
                            "gross": "schwieriges Denken, Mathematik, größere Programmierung, lange Dokumente, Agenten mit Werkzeugen"}}


def systemone_choice(j: dict, key: str, options) -> str:
    """The answer of /v1/systemone for one question -> one of `options`. The answer may be a plain string or an object; we take what matches."""
    a = (j.get("answers") or {}).get(key)
    if isinstance(a, str) and a in options:
        return a
    if isinstance(a, dict):
        for k in ("choice", "value", "answer", "label", "result", "selected"):
            if isinstance(a.get(k), str) and a[k] in options:
                return a[k]
    hits = [o for o in options if f'"{o}"' in json.dumps(a)]
    if len(hits) == 1:
        return hits[0]
    raise ValueError(f"unklare Antwort {str(a)[:80]}")


async def systemone_ask(target, state: str, questions: dict, timeout: float = SMART_DEADLINE + 1) -> dict:
    """One /v1/systemone call, several questions at once -> {question id: answer}. The privacy check passes a long timeout: a 6000-character
    part takes several seconds on a small machine (live: Surface), and its background reading must not be cut off."""
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(target[1] + "/systemone", json={"model": target[0], "state": state, "questions": questions})
        r.raise_for_status()
    return r.json().get("answers") or {}


def _eckdaten(f: dict) -> str:
    return f"Eckdaten: ca. {f['tokens']} Token, Code={'ja' if f['code'] else 'nein'}, Werkzeuge={'ja' if f['tools'] else 'nein'}, Bilder={'ja' if f['image'] else 'nein'}"


async def systemone_category(target, f: dict, extra: dict | None = None, answers: dict | None = None) -> tuple[str, str]:
    """extra: more questions for the same call (the privacy check, which then needs the whole conversation, not only the last message)."""
    text = f.get("_privacy_state") if extra else None
    # at most ~1200 characters: a decision model loaded with LM Studio's default batch (512 tokens) refuses more
    a = await systemone_ask(target, f"{_eckdaten(f)}\nAnfrage:\n{text or f['head'][:1200]}", {"kategorie": SYSTEMONE_Q, **(extra or {})})
    if answers is not None:
        answers.update(a)
    return systemone_choice({"answers": a}, "kategorie", ("klein", "mittel", "gross")), "Decision-Modell"


async def smart_category(target: tuple, f: dict, extra: dict | None = None, answers: dict | None = None) -> tuple[str, str]:
    """Ask the decision model for a size class plus a short reason. It never names a concrete model:
    which machine actually gets the request stays with load_aware (queue, failures, context, fixed tiers).
    A real decision model (LM Studio) answers through /v1/systemone, a chat model through /chat/completions.
    extra/answers: further /v1/systemone questions (privacy), answered in the same call; chat models ignore them."""
    if len(target) > 2 and target[2] == "decision":
        return await systemone_category(target, f, extra, answers)
    body = {"model": target[0], "max_tokens": 150, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": SMART_SYS},
                         {"role": "user", "content": f"Eckdaten: ca. {f['tokens']} Token, Code={'ja' if f['code'] else 'nein'}, Werkzeuge={'ja' if f['tools'] else 'nein'}, Bilder={'ja' if f['image'] else 'nein'}\nAnfrage:\n{f['head']}"}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "einstufung", "strict": True, "schema": {
                "type": "object", "properties": {"kategorie": {"type": "string", "enum": ["klein", "mittel", "gross"]}, "grund": {"type": "string"}},
                "required": ["kategorie", "grund"]}}}}
    async with httpx.AsyncClient(timeout=SMART_DEADLINE + 1) as c:
        r = await c.post(target[1] + "/chat/completions", json=body)
        r.raise_for_status()
    out = _content_json(r)
    cat = out.get("kategorie")
    if cat not in ("klein", "mittel", "gross"):
        raise ValueError(f"unbekannte Kategorie {cat!r}")
    return cat, str(out.get("grund") or "").strip()[:120]


async def decide(engine, req: dict, http: httpx.AsyncClient | None = None, dry: bool = False, candidates: list[str] | None = None) -> dict:
    import asyncio
    t0 = time.time()
    req = dict(req)                                                     # the privacy gate marks it local_only; never change the caller's dict
    detail = ""
    rows_all = available_rows(engine)
    if candidates:
        rows_all = [a for a in rows_all if a["m"] in candidates]  # an alias with strategy "auto": only its own models are in the race
    img_note = ""
    if rows_all and features(req)["image"]:
        rows_all, img_note = vision_rows(rows_all)
    avail = best_per_model(rows_all)
    names = [a["m"] for a in avail]
    key = convo_key(req.get("messages")) + ("|" + ",".join(sorted(candidates)) if candidates else "")
    from . import privacy
    pcfg = privacy.settings(engine)
    gate = pcfg["enabled"] and not req.get("local_only")               # a key that must stay local is never checked, never opened up
    # None = not cleared yet, only an explicit „unbedenklich“ from a decision model clears it. Check switched off = nothing is cleared,
    # so nothing goes to the cloud: the cloud needs the decision model's yes (rules and the embedding classifier can only say „private“).
    private, pwhy = (None, "") if gate else (True, "" if req.get("local_only") else "Datenschutzprüfung aus, darum keine Cloud")
    hit = privacy.rule_hit(pcfg, privacy.text_of(req)) if gate else None
    if hit:
        private, pwhy = True, f"Datenschutz: {hit} erkannt, bleibt lokal"
    s = STICKY.get(key)
    o = opts(engine); infl = engine.flow.inflight()
    if not dry and (engine.s("auto_mode") == "klug" or (gate and o.get("allow_external"))):
        dt = decision_target(engine, engine.s("decision_model"))
        if not dt or len(dt) < 3 or dt[2] != "decision":
            _keep_in_background(engine)                                 # none loaded: load one for the NEXT request (this one does without)
    sticky_busy = bool(s) and o["overflow"] and all(infl.get(r["dn"], 0) >= o["max_queue"] for r in rows_all if r["m"] == s[0]) if s else False
    f = features(req)
    sticky_fits = bool(s) and any(row_fits(r, f) for r in rows_all if r["m"] == s[0])     # F21: a conversation that outgrew its model moves on
    if s and not dry and s[0] in names and time.time() - s[1] < STICKY_TTL and not sticky_busy and sticky_fits:          # same conversation, same model (unless its machine is jammed)
        if private is not False:
            req["local_only"] = True
        return {"model": s[0], "reason": "gleiche Unterhaltung" + (f" · {pwhy}" if pwhy else ""), "private": private is not False, "ms": 0,
                "fallbacks": second_choices(engine, [r for r in rows_all if row_fits(r, f)] or rows_all, s[0], infl)}      # live: a sticky request whose model failed to load had nothing to fall back on
    ready = [a for a in avail if a["loaded"]] or avail      # `auto` = the best of what is ready NOW, plus (load_missing) models it may load once the task is sized up
    ready_rows = [r for r in rows_all if r["loaded"]] or rows_all
    sized_rows = ready_rows + (loadable_rows(engine, rows_all) if ready_rows is not rows_all else [])      # once the task is sized up, loading is an option too
    choice, reason = rule_choice(f, ready)
    if not choice:
        choice, reason = rule_choice(f, avail)                # a request that no READY model can hold may still need a model that has to be loaded
    tiers = engine.s("auto_tiers")
    dm = engine.s("decision_model")                                     # {"model": "..."} (address from the pool) or old style {"model", "base_url"}
    smart = engine.s("auto_mode") == "klug"
    prefix = ""
    cat_used = None                                                     # size class the request needs, for the waiting room (None = unknown)
    if not choice and smart and len(names) > 1:                         # "klug": a small language model reads the request and says how hard it is
        target = decision_target(engine, dm)
        if target:
            t1 = time.time()
            parts = privacy.chunks(req) if private is None else []
            whole = "\n".join(parts)                                   # a short conversation is read at once, together with the size question
            if parts and privacy.recall(pcfg, whole) is not None:
                private = privacy.recall(pcfg, whole)
                pwhy = "Datenschutz: privat (schon geprüft), bleibt lokal" if private else "Datenschutz: unbedenklich (schon geprüft)"
            ask = {"datenschutz": privacy.question(pcfg)} if private is None and parts and len(whole) <= privacy.SMALL else None   # longer: part by part, below
            f["_privacy_state"] = whole if ask else None
            answers: dict = {}
            try:
                cat, why = await asyncio.wait_for(smart_category(target, f, ask, answers), timeout=min(float(engine.s("smart_timeout", SMART_DEADLINE)), SMART_DEADLINE))
                if "datenschutz" in answers:
                    private, pwhy = privacy.verdict(answers["datenschutz"], pcfg)
                    if private is False or (answers["datenschutz"] or {}).get("choice") == "privat":
                        privacy.remember(pcfg, whole, bool(private))
                    if private is False:
                        for p in parts:                                  # harmless as a whole: every part is, and next turn only the new message is read
                            privacy.remember(pcfg, p, False)
                trace: list[str] = []
                m, note = load_aware(engine, sized_rows, cat, f, tiers, trace)
                if m:
                    choice = m; cat_used = cat
                    reason = f"Kluge Wahl: „{CAT_LABEL.get(cat, cat)}“" + (f", {why}" if why else "") + f" ({target[0]}, {int((time.time() - t1) * 1000)} ms)" + (f" · {note}" if note else "")
                    detail = " | ".join(trace)
            except asyncio.TimeoutError:
                prefix = f"Entscheidungsmodell zu langsam (über {SMART_DEADLINE:g} s) · "
            except Exception as ex:
                prefix = f"Entscheidungsmodell nicht nutzbar ({type(ex).__name__}) · "
        else:
            prefix = "kein Entscheidungsmodell geladen · "
    emb = engine.s("decision_embedding")                                # {"model": "text-embedding-...", "base_url": "http://host:1234/v1"}
    if not choice and emb and len(names) > 1 and time.time() - t0 < SMART_DEADLINE + 0.4:     # no time left after a slow decision model: straight to the load rule
        try:
            async def _cls():
                if http:
                    return await classify(http, emb, f["head"])
                async with httpx.AsyncClient(timeout=float(engine.s("decision_timeout", 1.5))) as c:
                    return await classify(c, emb, f["head"])
            cat, score = await asyncio.wait_for(_cls(), timeout=1.2 if prefix else 5.0)
            trace = []
            m, note = load_aware(engine, sized_rows, cat, f, tiers, trace)
            if m:
                cat_used = cat
                choice, reason = m, prefix + f"Aufgabe eingestuft als „{CAT_LABEL.get(cat, cat)}“ ({round(score * 100)} % sicher, ~{f['tokens']} Token{', Code' if f['code'] else ''}{', Werkzeuge' if f['tools'] else ''}{', Bild' if f['image'] else ''})" + (f" · {note}" if note else "")
                detail = " | ".join(trace)
        except Exception as ex:
            reason = prefix + f"Klassifikator nicht erreichbar ({type(ex).__name__}), Strategie"
    if not choice and not smart and dm and len(names) > 1:              # old path: the decision model names a model directly (only when no classifier answered)
        try:
            target = decision_target(engine, dm)
            if not target or (len(target) > 2 and target[2] == "decision"):
                raise LookupError("nicht geladen")
            desc = engine.s("model_descriptions", {}) or {}
            listing = "\n".join(f"- {n}: {desc.get(n, '')}" for n in names)
            body = {"model": target[0], "max_tokens": 40, "temperature": 0,
                    "messages": [{"role": "system", "content": "Wähle das beste Modell für die Anfrage. Verfügbar:\n" + listing},
                                 {"role": "user", "content": f"Eckdaten: Tokens={f['tokens']}, Code={f['code']}, Tools={f['tools']}, Bilder={f['image']}\nAnfrage: {f['head']}"}],
                    "response_format": {"type": "json_schema", "json_schema": {"name": "pick", "strict": True, "schema": {
                        "type": "object", "properties": {"model": {"type": "string", "enum": names}}, "required": ["model"]}}}}
            async with httpx.AsyncClient(timeout=float(engine.s("decision_timeout", 2.0))) as c:
                r = await c.post(target[1] + "/chat/completions", json=body)
            pick = _content_json(r)["model"]
            if pick in names:
                choice, reason = pick, "Entscheidungsmodell"
        except Exception as ex:
            reason = f"Entscheidungsmodell nicht erreichbar ({type(ex).__name__}), Regeln/Strategie"
    if not choice and names:                                             # no classifier: still respect the load
        trace = []
        m, note = load_aware(engine, ready_rows, "mittel", f, tiers, trace)
        if m:
            choice, reason = m, (reason or prefix + "Strategie Schnell: geladen vor Priorität") + (f" · {note}" if note else "")
            detail = " | ".join(trace)
    if private is None and o.get("allow_external") and not choice:     # would go out (nothing local) and is not cleared yet: ask a decision model now
        target = decision_target(engine, dm)
        if target and len(target) > 2 and target[2] == "decision":
            async def ask(text):
                return (await systemone_ask(target, text, {"datenschutz": privacy.question(pcfg)}, timeout=60)).get("datenschutz")
            left = max(0.5, SMART_DEADLINE + 0.8 - (time.time() - t0))          # the hook waits 5 s for the whole decision
            private, pwhy = await privacy.model_check(ask, req, pcfg, left)
        else:
            pwhy = "Datenschutz: kein Decision-Modell geladen, bleibt lokal"
    if private is not False:
        req["local_only"] = True                                         # fail-closed: external_targets() below sees a local-only request
    if pwhy and (private or o.get("allow_external")):
        reason = (reason + " · " if reason else "") + pwhy
    if not choice and private is not False and o.get("allow_external"):
        reason = (reason + " · " if reason else "") + "gerade ist kein Rechner frei, die Anfrage wartet nicht auf die Cloud"
    ext = external_targets(engine, req)
    if not choice and ext:
        choice, reason = ext[0], f"kein lokales Modell verfügbar, weiche auf den externen Anbieter {ext[0]} aus" + (f" · {pwhy}" if pwhy else "")
    loading = bool(choice) and choice in names and not any(r["loaded"] for r in rows_all if r["m"] == choice)
    if loading:
        cand = [r for r in sized_rows if r["m"] == choice and not r["loaded"]]
        row = next((r for r in cand if not r.get("evict")), None) or (cand[0] if cand else None)
        where = row["dn"] if row else ""
        if row and row.get("evict"):
            if dry:
                reason += f" · würde dafür {', '.join(x['m'] for x in row['evict'])} auf {where} entladen"
            else:
                gone = await evict(engine, {**row, "m": choice})
                reason += f" · {', '.join(gone)} auf {where} entladen, um Platz zu machen" if gone else f" · Entladen auf {where} hat nicht geklappt"
        reason += f" · wird geladen{' auf ' + where if where else ''}, die erste Antwort dauert etwas länger"
    if choice and not dry:                                   # a dry run must not remember anything
        STICKY[key] = (choice, time.time())
    # second choices: other ready models, so a failure of the first does not end the request
    # loaded first, among them the bigger ones: a model too big for the task beats a failed request
    others = second_choices(engine, [r for r in rows_all if row_fits(r, f)] or rows_all, choice, infl)
    others += [x for x in ext[:1] if x != choice]                       # external as the very last resort, if allowed
    if img_note and choice:
        reason = f"{img_note} · {reason}"
    return {"model": choice, "reason": reason, "detail": detail, "fallbacks": others, "cat": cat_used, "loading": loading, "private": private is not False,
            "ms": int((time.time() - t0) * 1000)}
