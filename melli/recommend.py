"""Issue #6: which models fit the machines in the pool, what is stored where, what is worth downloading.

- memory budget per machine: what a model may use (GPU memory, or most of the RAM on Macs and machines without a GPU)
- storage: installed models per machine with their size (cached, so switched-off machines still show their last state)
- candidates from Hugging Face (GGUF, the format LM Studio and Ollama both load), cached for a day.
  Only generic search parameters leave the house, never a device name or anything about the user.
- ranking per use case: a LOCAL model of the pool picks from a numbered list (it can only choose, never invent a repo);
  if none answers, plain rules rank the list, and the result says so.
All context figures are ESTIMATES: model size + KV cache from a rule of thumb, not measured on the machine."""
import asyncio, json, math, re, struct, time
import httpx

HF = "https://huggingface.co"
AUTHORS = ["lmstudio-community", "unsloth", "bartowski", "ggml-org"]
QUANT = "Q4_K_M"                  # the usual sweet spot; LM Studio and Ollama both understand it
BPW = 4.85                        # bits per weight of Q4_K_M, for a size estimate before the exact file size is known
CACHE_S = 24 * 3600
MAX_AGE_DAYS = 550                # older models are mostly overtaken
SKIP = re.compile(r"embed|rerank|whisper|tts|bge|e5-|minilm|clip|ocr|vae|lora|draft|-mtp|abliterat|uncensor", re.I)

# GPU memory of common cards in GB (the power presets name the same cards). Unified-memory machines are not in here: RAM decides.
VRAM = {"rtx 5090": 32, "rtx 4090": 24, "rtx 3090": 24, "rtx 5080": 16, "rtx 4080 laptop": 12, "rtx 4080": 16, "rtx 4070 ti": 12, "rtx 4070": 12,
        "rtx 3080": 10, "rtx 3070": 8, "rtx 3060": 12, "rtx 4060 laptop": 8, "rtx 4060": 8, "rtx 2080 ti": 11, "gtx 1080 ti": 11, "gtx 1060": 6,
        "rx 7900 xtx": 24, "rx 7900 xt": 20, "dgx spark": 110}
UNIFIED = re.compile(r"apple|mac|m[1-5]\b|m-serie|strix|ryzen ai|igpu|uhd|iris|notebook|mini-pc|nur cpu|raspberry", re.I)
USES = {"entwicklung": {"label": "Entwicklung", "ctx": 32768, "hint": "Code, Werkzeuge, lange Dateien: braucht viel Kontext"},
        "chat": {"label": "Chat", "ctx": 8192, "hint": "Alltagsfragen, Texte: Qualität vor Kontext"},
        "entscheidung": {"label": "Entscheidung", "ctx": 4096, "hint": "kurze Einstufungen (z. B. für „auto“): klein und schnell"}}


# ------------------------------------------------------------------ hardware
def budget(dev: dict, inv: dict | None = None) -> dict:
    """-> {gb, source, unified}: how many GB a model (+ its context) may use on this machine. gb None = unknown."""
    if dev.get("mem_gb"):
        return {"gb": float(dev["mem_gb"]), "source": "von dir eingetragen", "unified": None}
    hw = (dev.get("hardware") or "").strip()
    g = dev.get("gpu_stats")
    if isinstance(g, str) and g:
        try:
            g = json.loads(g)
        except Exception:
            g = None
    if isinstance(g, dict) and g.get("mem_total"):
        return {"gb": round(g["mem_total"] / 1024, 1), "source": "vom Melli-Agent gemessen (GPU)", "unified": False}
    unified = bool(UNIFIED.search(hw)) if hw else None
    m = re.search(r"(\d{1,3})\s*gb", hw, re.I)
    if m:
        gb = float(m.group(1))
        return {"gb": round(gb * 0.75, 1) if unified else gb, "source": f"aus „{hw}“" + (" (¾ des Arbeitsspeichers)" if unified else ""), "unified": unified}
    low = hw.lower()
    hit = max((k for k in VRAM if k in low), key=len, default=None)
    if hit:
        return {"gb": float(VRAM[hit]), "source": f"typischer Grafikspeicher einer {hw}", "unified": hit == "dgx spark"}
    if inv and inv.get("mem_total_mb") and (unified or not (inv.get("gpu") or inv.get("gpus"))):
        return {"gb": round(inv["mem_total_mb"] / 1024 * 0.7, 1), "source": "aus der Bestandsaufnahme (70 % des Arbeitsspeichers)", "unified": True}
    return {"gb": None, "source": "unbekannt: trag beim Gerät „Speicher für Modelle“ ein", "unified": unified}


def kv_gb_per_1k(params_b: float) -> float:
    """KV cache per 1000 tokens of context, rule of thumb for current GQA models at fp16 (8B ≈ 0.13 GB, 32B ≈ 0.4 GB)."""
    return 0.012 * params_b + 0.03


def max_ctx(size_gb: float, params_b: float | None, budget_gb: float | None) -> int | None:
    """Estimated context that still fits next to the weights. None = does not fit / unknown."""
    if not budget_gb or not size_gb:
        return None
    free = budget_gb - size_gb * 1.05 - 0.8            # weights + runtime overhead
    if free <= 0:
        return None
    pb = params_b or size_gb / (BPW / 8)
    k = int(free / kv_gb_per_1k(pb) * 1000)
    return k if k >= 2048 else None


def round_ctx(n: int | None) -> int | None:
    if not n:
        return None
    for v in (262144, 131072, 65536, 32768, 16384, 8192, 4096, 2048):
        if n >= v:
            return v
    return None


# ------------------------------------------------------------------ storage
def total_gb(models: list[dict]) -> float:
    return round(sum(m.get("size_gb") or 0 for m in models), 1)


# ------------------------------------------------------------------ Hugging Face candidates
_CACHE: dict = {}


def base_name(repo: str) -> str:
    """One name per model across uploaders: 'bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF' and 'unsloth/Qwen3-4B-Instruct-2507-GGUF' -> 'qwen3-4b-2507'."""
    n = repo.split("/", 1)[-1].lower()
    n = re.sub(r"[-_.]gguf$", "", n)
    n = re.sub(r"^[a-z]+_(?=[a-z])", "", n)                  # bartowski: "<org>_<model>"
    return re.sub(r"-(instruct|it|chat)(?=-|$)", "", n)


def params_from(m: dict) -> float | None:
    from .auto import param_b
    t = (m.get("gguf") or {}).get("total")
    if t:
        return round(t / 1e9, 1)
    return param_b(m["id"])


def candidate(m: dict) -> dict | None:
    """One Hugging Face list entry -> a candidate, or None when it is not a chat model we can use."""
    rid = m.get("id") or ""
    if SKIP.search(rid) or m.get("pipeline_tag") not in (None, "text-generation", "image-text-to-text"):
        return None
    pb = params_from(m)
    if not pb or pb < 0.5:
        return None
    g = m.get("gguf") or {}
    lm = (m.get("lastModified") or m.get("createdAt") or "")[:10]
    return {"repo": rid, "name": base_name(rid), "params_b": pb, "size_gb": round(pb * BPW / 8, 1), "size_exact": False, "quant": QUANT,
            "ctx_model": g.get("context_length"), "arch": g.get("architecture"), "updated": lm, "downloads": m.get("downloads") or 0,
            "likes": m.get("likes") or 0, "vision": m.get("pipeline_tag") == "image-text-to-text",
            "coder": bool(re.search(r"cod(e|er|ing)|dev|swe|agent", rid, re.I))}


def _age_days(day: str) -> float:
    try:
        return (time.time() - time.mktime(time.strptime(day, "%Y-%m-%d"))) / 86400
    except Exception:
        return 9999


async def catalog(c: httpx.AsyncClient, force: bool = False) -> list[dict]:
    """Popular and trending GGUF chat models of well-known quantizers, one entry per base model (most downloaded upload wins)."""
    hit = _CACHE.get("catalog")
    if hit and not force and time.time() - hit[0] < CACHE_S:
        return hit[1]
    raw = []
    for a in AUTHORS:
        for sort, n in (("downloads", 40), ("trendingScore", 20)):
            params = [("author", a), ("filter", "gguf"), ("sort", sort), ("limit", str(n)),
                      ("expand[]", "gguf"), ("expand[]", "downloads"), ("expand[]", "likes"), ("expand[]", "lastModified"), ("expand[]", "pipeline_tag"), ("expand[]", "createdAt")]
            try:
                r = await c.get(HF + "/api/models", params=params, timeout=20.0)
                r.raise_for_status()
                raw += r.json()
            except Exception:
                continue
    if not raw:
        raise RuntimeError("Hugging Face nicht erreichbar")
    best: dict = {}
    for m in raw:
        cd = candidate(m)
        if not cd or _age_days(cd["updated"]) > MAX_AGE_DAYS:
            continue
        b = best.get(cd["name"])
        if not b or (cd["downloads"], cd["likes"]) > (b["downloads"], b["likes"]):
            best[cd["name"]] = cd
    out = sorted(best.values(), key=lambda x: -(x["downloads"] + 50 * x["likes"]))
    _CACHE["catalog"] = (time.time(), out)
    return out


async def decision_catalog(c: httpx.AsyncClient, force: bool = False) -> list[dict]:
    """Decision models (LM Studio /v1/systemone, „System One“/Jev-compatible) from Hugging Face: tag „systemone“ or „decision-model“.
    The tagged repo often holds only the original weights; the GGUF build is a sibling repo (same name + „-GGUF“)."""
    hit = _CACHE.get("decision")
    if hit and not force and time.time() - hit[0] < CACHE_S:
        return hit[1]
    raw = {}
    for tag in ("systemone", "decision-model"):
        try:
            r = await c.get(HF + "/api/models", params=[("filter", tag), ("sort", "downloads"), ("limit", "30"), ("expand[]", "downloads"), ("expand[]", "likes"),
                                                       ("expand[]", "lastModified"), ("expand[]", "tags"), ("expand[]", "gguf")], timeout=20.0)
            r.raise_for_status()
            for m in r.json():
                raw.setdefault(m["id"], m)
        except Exception:
            continue
    cands, seen = [], set()
    for m in sorted(raw.values(), key=lambda m: -(m.get("downloads") or 0)):
        if len(cands) >= DECISION_CHECKS:
            break
        if _age_days((m.get("lastModified") or "")[:10]) > MAX_AGE_DAYS:
            continue
        base = re.sub(r"[-_.]gguf$", "", m["id"].split("/")[-1], flags=re.I).lower()
        if base_name(m["id"]) in seen or re.search(r"for-testing|^tiny-|ocr", m["id"], re.I):
            continue
        gguf = m["id"] if "gguf" in (m.get("tags") or []) and m["id"].lower().endswith("gguf") else None
        if not gguf:
            try:
                r = await c.get(HF + "/api/models", params=[("search", base + "-gguf"), ("sort", "downloads"), ("limit", "5")], timeout=15.0)
                same = [x["id"] for x in r.json() if x["id"].lower().endswith(base + "-gguf")]
                own = [x for x in same if x.split("/")[0] == m["id"].split("/")[0]]
                gguf = (own or same or [None])[0]
            except Exception:
                gguf = None
        pb = gguf and (params_from(m) or params_from({"id": gguf}))
        if not pb:
            continue
        seen.add(base_name(m["id"]))
        cands.append((m, gguf, base, pb))
    # the Hub tag alone is not enough (seen live: Wald-4B is tagged, LM Studio refuses it), so every candidate's GGUF header is read, a few at a time
    gate = asyncio.Semaphore(6)

    async def check(repo):
        async with gate:
            return await decision_type(c, repo)
    types = await asyncio.gather(*(check(g) for _, g, _, _ in cands))
    out, kept = [], set()
    for (m, gguf, base, pb), dtype in zip(cands, types):
        if not dtype or base_name(gguf) in kept:
            continue
        kept.add(base_name(gguf))
        out.append({"repo": gguf, "source_repo": m["id"], "name": base, "params_b": pb, "size_gb": round(pb * BPW / 8, 1), "size_exact": False, "quant": QUANT,
                    "ctx_model": (m.get("gguf") or {}).get("context_length"), "updated": (m.get("lastModified") or "")[:10], "downloads": m.get("downloads") or 0,
                    "likes": m.get("likes") or 0, "vision": False, "coder": False, "decision": True, "decision_type": dtype})
        if len(out) >= 12:
            break
    _CACHE["decision"] = (time.time(), out)
    return out


DECISION_CHECKS = 30                # at most this many GGUF headers are read per catalog refresh (a few MB each)
HEAD_BYTES = 512_000                # the model keys sit right after the header, long before the vocabulary


def gguf_meta(data: bytes) -> dict:
    """Metadata of a GGUF file from its first bytes. Stops at the tokenizer (vocab arrays are big and come after the model keys)
    or where the bytes end; arrays are skipped, only scalars and strings are kept."""
    if data[:4] != b"GGUF":
        return {}
    fmt = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
    pos, out = 24, {}

    def num(f):
        nonlocal pos
        v = struct.unpack_from(f, data, pos)[0]; pos += struct.calcsize(f); return v

    def text():
        nonlocal pos
        n = num("<Q"); v = data[pos:pos + n]; pos += n
        if pos > len(data):
            raise struct.error("truncated")
        return v.decode("utf8", "replace")

    def value(t):
        nonlocal pos
        if t == 8:
            return text()
        if t == 9:
            et, n = num("<I"), num("<Q")
            for _ in range(n) if et in (8, 9) else ():
                value(et)
            if et not in (8, 9):
                pos += struct.calcsize(fmt[et]) * n
            return None
        return num(fmt[t])
    try:
        for _ in range(struct.unpack_from("<Q", data, 16)[0]):
            k = text()
            if k.startswith("tokenizer."):
                break
            v = value(num("<I"))
            if v is not None:
                out[k] = v
    except (struct.error, KeyError):
        pass
    return out


async def decision_type(c: httpx.AsyncClient, repo: str) -> str | None:
    """LM Studio and llama.cpp serve a GGUF through /v1/systemone only when its metadata carries „<arch>.decision.type“.
    -> that type, or None. Repos holding several versions are left out: LM Studio picks one of them by itself (live: Wald-4B v1.2 instead of v2.1)."""
    key = ("dtype", repo)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    dtype = None
    try:
        r = await c.get(f"{HF}/api/models/{repo}/tree/main", params={"recursive": "true"}, timeout=15.0)
        r.raise_for_status()
        _CACHE[("tree", repo)] = (time.time(), r.json())   # exact_size needs the same list later
        files = sorted((f for f in r.json() if quant_file(f.get("path", "")) is not None), key=lambda f: f["path"])   # split: part 1 holds the header
        if len({quant_file(f["path"]) for f in files}) == 1:
            r = await c.get(f"{HF}/{repo}/resolve/main/{files[0]['path']}", headers={"Range": f"bytes=0-{HEAD_BYTES - 1}"}, timeout=60.0, follow_redirects=True)
            meta = gguf_meta(r.content) if r.status_code in (200, 206) else {}
            dtype = next((str(v) for k, v in meta.items() if k.endswith(".decision.type")), None)
    except Exception:
        return None                                   # not cached: next refresh tries again
    _CACHE[key] = (time.time(), dtype)
    return dtype


def quant_file(path: str, want: str = QUANT) -> str | None:
    """-> the version prefix of a Q4_K_M GGUF ('wald-4b-v2.1-'), None for other files. Split parts share one prefix."""
    name = path.rpartition("/")[2].lower()
    if not name.endswith(".gguf") or "mmproj" in name:
        return None
    m = re.search(rf"(?:^|[-_.])((?:ud-)?{re.escape(want.lower())})(?:[-_.]|$)", name)
    return name[:m.start(1)] if m else None


def pick_quant(files: list[dict], want: str = QUANT) -> tuple[str, float] | None:
    """-> (quant tag, GB) of the Q4_K_M file(s) of a repo. Plain Q4_K_M first, else Unsloth's „UD-Q4_K_M“.
    Split files count together; copies in other sub folders (old formats, MTP drafts) are ignored."""
    sizes: dict[str, int] = {}
    for f in files:
        path = f.get("path", "")
        if not path.lower().endswith(".gguf") or "mmproj" in path.lower():
            continue
        folder, _, name = path.rpartition("/")
        m = re.search(rf"(?:^|[-_.])((?:ud-)?{re.escape(want.lower())})(?:[-_.]|$)", name.lower())
        if not m or (folder and folder.lower() not in (m.group(1), want.lower())):
            continue
        tag = "UD-" + want if m.group(1).startswith("ud-") else want
        prefix = name.lower()[:m.start(1)]                   # "wald-4b-v2.1-" : several versions can share one repo
        sizes.setdefault(tag, {})
        sizes[tag][prefix] = sizes[tag].get(prefix, 0) + (f.get("size") or (f.get("lfs") or {}).get("size") or 0)
    for tag in (want, "UD-" + want):
        if sizes.get(tag):
            newest = max(sizes[tag], key=_natural)            # the newest version only, never the sum of all versions
            return tag, round(sizes[tag][newest] / 1e9, 1)
    return None


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


async def exact_size(c: httpx.AsyncClient, cand: dict) -> dict:
    key = ("tree", cand["repo"])
    hit = _CACHE.get(key)
    if not hit or time.time() - hit[0] > CACHE_S:
        try:
            r = await c.get(f"{HF}/api/models/{cand['repo']}/tree/main", params={"recursive": "true"}, timeout=15.0)
            r.raise_for_status()
            hit = (time.time(), r.json())
        except Exception:
            hit = (time.time(), [])
        _CACHE[key] = hit
    q = pick_quant(hit[1], cand["quant"])
    return {**cand, "quant": q[0], "size_gb": q[1], "size_exact": True} if q else cand


# ------------------------------------------------------------------ fit and rules (always for ONE machine)
def ctx_on(cand: dict, gb: float | None) -> int | None:
    """Estimated context of this candidate on a machine with `gb` for models; None = does not fit."""
    cx = round_ctx(max_ctx(cand["size_gb"], cand["params_b"], gb))
    if cx and cand.get("ctx_model"):
        cx = min(cx, cand["ctx_model"])
    return cx


def rule_score(cand: dict, use: str, ctx: int) -> float:
    """Higher is better. On one machine: size (quality) within what fits, popularity, freshness; per use case its own taste."""
    pop = math.log10(1 + cand["downloads"]) + 0.5 * math.log10(1 + cand["likes"])
    fresh = max(0.0, 1 - _age_days(cand["updated"]) / 365)
    pb = cand["params_b"]
    if use == "entscheidung":
        size = -abs(math.log2(max(pb, 0.5) / 4))                   # around 4B: smart enough, fast
        return size * 3 + pop + 2 * fresh
    ctx_ok = 1.0 if ctx >= USES[use]["ctx"] else -3.0
    size = math.log2(pb) * 1.5
    return size + pop + 2 * fresh + ctx_ok * 2 + (2.5 if use == "entwicklung" and cand["coder"] else 0)


def rank_rules(cands: list[dict], n: int = 3) -> dict:
    """cands carry `ctx` for the machine at hand -> {use: [{repo, why}]}"""
    out = {}
    for use in USES:
        ok = [c for c in cands if use != "entscheidung" or c["params_b"] <= 9]
        top = sorted(ok, key=lambda c: -rule_score(c, use, c["ctx"]))[:n]
        out[use] = [{"repo": c["repo"], "why": rule_why(c, use)} for c in top]
    return out


def rule_why(c: dict, use: str) -> str:
    parts = [f"ca. {c['ctx'] // 1024}k Kontext auf diesem Rechner"]
    if use != "entscheidung" and c["ctx"] < USES[use]["ctx"]:
        parts = [f"nur ca. {c['ctx'] // 1024}k Kontext hier (knapp)"]
    if use == "entwicklung" and c["coder"]:
        parts.append("auf Code trainiert")
    if c["vision"]:
        parts.append("versteht Bilder")
    return ", ".join(parts)


# ------------------------------------------------------------------ what is already on a machine
FAMILY = re.compile(r"([a-z]+)[-_ ]?(\d+(?:\.\d+)?)(?![\d.]*\s*b\b)")


def family(model_id: str) -> tuple[str, float] | None:
    """'qwen3.5-9b' -> ('qwen', 3.5), 'gemma3:12b' -> ('gemma', 3.0), 'unsloth/gemma-4-12b-it-GGUF' -> ('gemma', 4.0). None if no generation in the name."""
    n = model_id.lower().split("/")[-1].replace("hf.co/", "")
    m = FAMILY.search(n)
    if not m or m.group(1) in ("q", "iq", "ud", "f", "bf", "v", "e", "a"):
        return None
    return m.group(1), float(m.group(2))


def model_key(mid: str) -> str:
    """Same model, different spelling: 'qwen3.5:9b' (Ollama), 'qwen3.5-9b' (LM Studio), 'hf.co/unsloth/Qwen3.5-9B-GGUF:Q4_K_M' -> 'qwen3.59b'."""
    n = mid.lower().split("/")[-1]
    base, _, tag = n.partition(":")
    if tag and not re.match(r"(ud-)?(i?q\d|f16|bf16|latest)", tag):
        base = f"{base}-{tag}"
    return re.sub(r"[^a-z0-9.]", "", base.replace("gguf", ""))


def check_installed(models: list[dict], gb: float | None, recs: list[dict], used: dict[str, int]) -> list[dict]:
    """Each model on the machine -> verdict ok | zu_gross | ueberholt | doppelt | hilfsmodell, with a short note and, where it makes sense, a delete hint.
    recs: the candidates recommended for this machine (with ctx); used: model id -> calls in the last 30 days."""
    from .auto import NOT_CHAT, param_b
    out, seen = [], {}
    for m in sorted(models, key=lambda x: -(x.get("size_gb") or 0)):
        mid, size = m["id"], m.get("size_gb") or 0
        r = {"id": mid, "server": m["server"], "size_gb": size, "loaded": m.get("loaded"), "uses_30d": used.get(mid, 0), "verdict": "ok", "note": "", "delete": False}
        key = model_key(mid)
        fam = family(mid)
        if NOT_CHAT.search(mid) or (m.get("kind") and m["kind"] != "llm"):
            r.update(verdict="hilfsmodell", note="Hilfsmodell (z. B. für die Einstufung), klein")
        elif gb and size and size * 1.05 + 0.8 > gb:
            r.update(verdict="zu_gross", delete=True, note=f"{size:g} GB passen nicht in die {gb:g} GB: läuft nur teilweise auf der Grafikkarte, also sehr langsam")
        elif key in seen:
            r.update(verdict="doppelt", delete=True, note=f"schon vorhanden ({SERVER_NAME.get(seen[key], seen[key])})")
        else:
            pb = param_b(mid) or (size / (BPW / 8) if size else None)
            ctx = round_ctx(max_ctx(size, pb, gb)) if gb and size else None
            newer = [c for c in recs if fam and family(c["repo"]) and family(c["repo"])[0] == fam[0] and family(c["repo"])[1] > fam[1]
                     and (not pb or pb * 0.6 <= c["params_b"] <= pb * 1.7) and (not ctx or c["ctx"] >= min(ctx, 16384))]
            if newer:
                n = newer[0]
                r.update(verdict="ueberholt", delete=True, note=f"Nachfolger empfohlen: {n['repo'].split('/')[-1].replace('-GGUF', '')} ({n['ctx'] // 1024}k Kontext hier)")
            elif ctx:
                r["note"] = f"passt, ca. {ctx // 1024}k Kontext"
        if r["verdict"] in ("ok", "ueberholt") and not r["uses_30d"] and not r["loaded"]:
            r["note"] = (r["note"] + " · " if r["note"] else "") + "seit 30 Tagen nicht benutzt"
            if size >= 10 and r["verdict"] == "ok":
                r["delete"] = True
        seen.setdefault(key, m["server"])
        out.append(r)
    return out


SERVER_NAME = {"lmstudio": "LM Studio", "ollama": "Ollama", "whisper": "Whisper"}


# ------------------------------------------------------------------ speech (Whisper server = Speaches)
WHISPER = [  # fallback when the server's own registry is not reachable; Speaches model ids, rough size
    {"id": "deepdml/faster-whisper-large-v3-turbo-ct2", "size_gb": 1.6, "min_gpu_gb": 4, "why": "beste Qualität bei guter Geschwindigkeit, auch für Echtzeit (braucht Grafikkarte)"},
    {"id": "Systran/faster-whisper-small", "size_gb": 0.5, "min_gpu_gb": 0, "why": "läuft auch ohne Grafikkarte flüssig"},
    {"id": "Systran/faster-whisper-base", "size_gb": 0.15, "min_gpu_gb": 0, "why": "sehr klein, für schwache Rechner"},
]
WHISPER_IDS = {w["id"] for w in WHISPER}
# preference when the server offers them (newest first); a pattern on the registry id -> why, needs GPU
PREFER = [(r"parakeet-tdt-0\.6b-v3", "Parakeet v3: sehr schnell, 25 europäische Sprachen inkl. Deutsch, läuft auch auf der CPU", 0, 0.7),
          (r"large-v3-turbo", "Whisper large-v3-turbo: beste Whisper-Qualität bei guter Geschwindigkeit (braucht Grafikkarte)", 4, 1.6),
          (r"faster-whisper-small$", "Whisper small: läuft auch ohne Grafikkarte flüssig", 0, 0.5)]
# newer speech models that the usual Whisper server does not run yet: shown as a hint, set up with the machine (device page)
NEWER = [{"id": "nvidia/parakeet-tdt-0.6b-v3", "why": "schnell, 25 europäische Sprachen inkl. Deutsch"},
         {"id": "nvidia/nemotron-3.5-asr-streaming-0.6b", "why": "Echtzeit (Streaming), während gesprochen wird"},
         {"id": "Qwen/Qwen3-ASR-1.7B", "why": "viele Sprachen, sehr verbreitet"}]


def speech_for(mc: dict, installed: list[str], registry: list[str] | None = None) -> dict:
    """registry: model ids the machine's Whisper server can load (GET /v1/registry), None if unknown."""
    gpu = mc["budget"]["gb"] if mc["budget"].get("unified") is False else 0
    pick = None
    for pat, why, need_gpu, size in PREFER if registry else []:
        hit = next((r for r in registry if re.search(pat, r, re.I)), None)
        if hit and gpu >= need_gpu:
            pick = {"id": hit, "size_gb": size, "why": why}
            break
    if not pick:
        w = next(w for w in WHISPER if gpu >= w["min_gpu_gb"])
        pick = {k: w[k] for k in ("id", "size_gb", "why")}
    newer = [n for n in NEWER if not any(n["id"].split("/")[-1].lower() in r.lower() for r in (registry or []))]
    return {"has_server": "whisper" in mc.get("all_servers", []), "recommended": pick, "installed": installed,
            "has_it": pick["id"] in installed, "newer": newer, "from_server": bool(registry)}


async def speech_registry(c: httpx.AsyncClient, base: str) -> list[str] | None:
    try:
        r = await c.get(base.rstrip("/") + "/v1/registry", params={"task": "automatic-speech-recognition"}, timeout=10.0)
        r.raise_for_status()
        j = r.json()
        return [m["id"] for m in (j.get("data") if isinstance(j, dict) else j) or [] if isinstance(m, dict) and m.get("id")]
    except Exception:
        return None


# ------------------------------------------------------------------ ranking by a local model
RANK_SYS = ("Du berätst bei der Auswahl lokaler Sprachmodelle für EINEN Rechner. Du bekommst den Rechner und eine nummerierte Liste von Modellen, die darauf passen. "
            "Wähle je Einsatzzweck bis zu 3 Modelle NUR aus dieser Liste (über ihre Nummer) und begründe kurz auf Deutsch (höchstens 15 Wörter, je Modell eigene Begründung). "
            "Bevorzuge aktuelle, verbreitete Modelle; für Entwicklung Code-Stärke und viel Kontext; für Entscheidung kleine, schnelle Modelle.")


def rank_prompt(mc: dict, cands: list[dict]) -> str:
    lst = "\n".join(f"{i}. {c['repo']} ({c['params_b']:g}B, {c['size_gb']:g} GB, ca. {c['ctx'] // 1024}k Kontext hier, Stand {c['updated']}, {c['downloads']} Downloads"
                    + (", Bilder" if c["vision"] else "") + ")" for i, c in enumerate(cands, 1))
    uses = "\n".join(f"- {k}: {v['hint']}" for k, v in USES.items())
    return f"Rechner: {mc['name']}, {mc['hardware'] or 'Hardware unbekannt'}, ca. {mc['budget']['gb']:g} GB für Modelle\n\nEinsatzzwecke:\n{uses}\n\nModelle:\n{lst}"


def parse_rank(txt: str, n_cands: int) -> dict:
    """The model's answer -> {use: [(index, why)]}. Anything not on the list is dropped; an empty result raises."""
    txt = re.sub(r"<think>.*?</think>", "", txt or "", flags=re.S)
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("keine JSON-Antwort")
    data = json.loads(m.group(0))
    out = {}
    for use in USES:
        picks = []
        for p in data.get(use) or []:
            try:
                i = int(p.get("nr")) if isinstance(p, dict) else int(p)
            except (TypeError, ValueError):
                continue
            if 1 <= i <= n_cands and i - 1 not in [x[0] for x in picks]:
                picks.append((i - 1, str((p.get("grund") if isinstance(p, dict) else "") or "").strip()[:160]))
        out[use] = picks[:3]
    if not any(out.values()):
        raise ValueError("keine gültige Auswahl")
    return out


def ranker(engine) -> str | None:
    """The biggest LOADED chat model of the pool that only runs locally (no external or partner route for that name)."""
    from .auto import available, param_b
    rows = [a for a in available(engine) if a["loaded"]]
    def local(m):
        r = engine.route_check(m)
        return r.get("rule", "lokal") == "lokal" and not r.get("has_remote") and not r.get("has_external")
    rows = [a for a in rows if local(a["m"])]
    if not rows:
        return None
    return max(rows, key=lambda a: param_b(a["m"]) or (a.get("size") or 0))["m"]


async def rank_llm(engine, mc, cands, model) -> dict:
    schema = {"type": "object", "properties": {u: {"type": "array", "items": {"type": "object", "properties": {"nr": {"type": "integer"}, "grund": {"type": "string"}},
                                                                                "required": ["nr", "grund"]}} for u in USES}, "required": list(USES)}
    body = {"model": model, "temperature": 0.2, "max_tokens": 900, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": RANK_SYS}, {"role": "user", "content": rank_prompt(mc, cands)}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "empfehlung", "strict": True, "schema": schema}}}
    url = engine.cfg["litellm_url"].rstrip("/") + "/v1/chat/completions"
    async with httpx.AsyncClient(timeout=180.0) as c:
        r = await c.post(url, json=body, headers={"Authorization": f"Bearer {engine.db.get('client_key', '')}", "user-agent": "melli-empfehlung"})
        r.raise_for_status()
    txt = r.json()["choices"][0]["message"].get("content") or ""
    picks = parse_rank(txt, len(cands))
    seen: dict[str, int] = {}
    for ps in picks.values():
        for _, why in ps:
            seen[why.lower()] = seen.get(why.lower(), 0) + 1
    # small models repeat one stock sentence for everything: then the plain facts say more
    return {u: [{"repo": cands[i]["repo"], "why": why if why and seen[why.lower()] == 1 else rule_why(cands[i], u)} for i, why in ps] for u, ps in picks.items()}


async def recommend(engine, machines: list[dict], stored: dict, used: dict, use_llm: bool = True, force: bool = False, speech_bases: dict | None = None) -> dict:
    """Per machine: what to put on it per use case, what is already on it and whether it still makes sense, which Whisper model.
    machines: [{id, name, hardware, budget, servers, all_servers}]; stored: device id -> [{id, server, size_gb, loaded, kind}];
    used: (device name, model id) -> calls in 30 days."""
    async with httpx.AsyncClient(headers={"user-agent": "melli"}) as c:
        cat = await catalog(c, force)
        per: dict[int, list[dict]] = {}
        for mc in machines:
            gb = mc["budget"]["gb"]
            if not gb:
                continue
            cs = [{**x, "ctx": ctx_on(x, gb)} for x in cat[:80]]
            cs = [x for x in cs if x["ctx"]]
            pre = rank_rules(cs, n=5)                                     # shortlist: what the rules like, plus the most popular that fit
            short = {r["repo"] for rs in pre.values() for r in rs} | {x["repo"] for x in cs[:5]}
            exact = []
            for x in [x for x in cs if x["repo"] in short]:               # exact file size for the shortlist only (cached across machines)
                e = await exact_size(c, x)
                e["ctx"] = ctx_on(e, gb)
                if e["ctx"]:
                    exact.append(e)
            per[mc["id"]] = exact
        regs = {did: await speech_registry(c, base) for did, base in (speech_bases or {}).items()}
        try:
            dcat = await decision_catalog(c, force)
        except Exception:
            dcat = []
        dper: dict[int, list[dict]] = {}
        for mc in machines:                                              # decision models need LM Studio (/v1/systemone)
            gb = mc["budget"]["gb"]
            if not gb or "lmstudio" not in mc["servers"]:
                continue
            got = []
            for x in dcat:
                if x["size_gb"] * 1.05 + 0.8 >= gb:
                    continue
                e = await exact_size(c, x)
                e["ctx"] = ctx_on(e, gb)
                if e["ctx"]:
                    got.append(e)
            dper[mc["id"]] = sorted(got, key=lambda d: -(math.log10(1 + d["downloads"]) - abs(math.log2(max(d["params_b"], 0.5) / 4))))[:2]
    model = ranker(engine) if use_llm and engine else None
    llm_note = "" if model or not use_llm else "im Pool ist gerade kein Modell geladen, das auswählen könnte"
    models, out = {}, []
    for mc in machines:
        cands = per.get(mc["id"]) or []
        by_use, source, note = None, "regeln", ""
        if model and cands:
            try:
                by_use = await rank_llm(engine, mc, cands, model)
                source, note = "lokal", f"ausgewählt von {model}"
            except Exception as ex:
                note = f"nach Regeln: lokales Modell nicht nutzbar ({type(ex).__name__}{': ' + str(ex)[:100] if str(ex) else ''})"
        if by_use is None:
            by_use = rank_rules(cands)
            note = note or ("nach Regeln" + (f": {llm_note}" if llm_note else ""))
        ctx = {x["repo"]: x["ctx"] for x in cands}
        for x in cands:
            models[x["repo"]] = {k: v for k, v in x.items() if k != "ctx"}
        recs = [{**models[r["repo"]], "ctx": ctx[r["repo"]]} for rs in by_use.values() for r in rs]
        inst = stored.get(mc["id"]) or []
        names = {i["id"].lower() for i in inst}
        for rs in by_use.values():
            for r in rs:
                r["ctx"] = ctx[r["repo"]]
                r["installed"] = any(models[r["repo"]]["name"] in n for n in names)
        decs = dper.get(mc["id"]) or []
        for d in decs:
            models[d["repo"]] = {k: v for k, v in d.items() if k != "ctx"}
        dec_recs = [{"repo": d["repo"], "ctx": d["ctx"], "decision": True, "installed": any(d["name"] in n for n in names),
                     "why": "Decision-Modell: beantwortet Einstufungsfragen direkt (LM Studio, /v1/systemone), klein und schnell"} for d in decs]
        by_use["entscheidung"] = dec_recs + [r for r in by_use.get("entscheidung", []) if r["repo"] not in {d["repo"] for d in dec_recs}][:max(1, 3 - len(dec_recs))]
        chat = [i for i in inst if i["server"] in ("lmstudio", "ollama")]
        speech = [i["id"] for i in inst if i["server"] == "whisper"]
        out.append({**mc, "by_use": by_use, "source": source, "note": note,
                    "installed": check_installed(chat, mc["budget"]["gb"], recs, {k[1]: v for k, v in used.items() if k[0] == mc["name"]}),
                    "speech": speech_for(mc, speech, regs.get(mc["id"]))})
    return {"machines": out, "uses": USES, "models": models, "whisper": [w["id"] for w in WHISPER], "ts": time.time()}
