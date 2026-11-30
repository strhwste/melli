"""OpenRouter price comparison: what would the tokens we served locally have cost on OpenRouter?

Prices come from OpenRouter's public model catalog (no key needed), cached for an hour.
Local models are matched to catalog entries by name similarity; `openrouter_map` (setting, {local name: openrouter id}) overrides the guess.
"""
import re
import time

import httpx

URL = "https://openrouter.ai/api/v1/models"
_cache = {"t": 0.0, "models": []}


async def catalog(ttl=3600, client=None):
    if _cache["models"] and time.time() - _cache["t"] < ttl:
        return _cache["models"]
    own = client is None
    client = client or httpx.AsyncClient(timeout=15)
    try:
        r = await client.get(URL)
        r.raise_for_status()
        out = []
        for m in r.json().get("data", []):
            p = m.get("pricing") or {}
            try:
                pin, pout = float(p["prompt"]) * 1e6, float(p["completion"]) * 1e6
            except (KeyError, TypeError, ValueError):
                continue
            if pin < 0 or pout < 0 or m["id"].startswith("~"):      # negative = dynamic routers, ~ = aliases
                continue
            out.append({"id": m["id"], "params": params_b(m["id"]) or params_b(m.get("name", "")), "name": m.get("name", m["id"]), "in": pin, "out": pout, "ctx": m.get("context_length")})
        _cache.update(t=time.time(), models=out)
        return out
    finally:
        if own:
            await client.aclose()


def params_b(name: str):
    """Parameter count in billions from a model name ('qwen3-30b-a3b' -> 30, 'gemma-3-270m' -> 0.27); MoE active counts ('a3b') are ignored."""
    s = name.lower().split("/")[-1]
    vals = [float(v) for v in re.findall(r"(?<![a-z\d.])(\d+(?:\.\d+)?)b(?![a-z])", s)]
    vals += [float(v) / 1000 for v in re.findall(r"(?<![a-z\d.])(\d+(?:\.\d+)?)m(?![a-z])", s)]
    return max(vals) if vals else None


def local_params_b(name: str, size_bytes=None):
    """From the name, else estimated from the file size (Q4-ish quantisation is about 0.57 GB per billion parameters)."""
    return params_b(name) or (round(size_bytes / 1e9 / 0.57, 1) if size_bytes else None)


def suggest(params, ctx, models, n=5):
    """Closest catalog entries by size (log distance) and context length. Entries without a known size are skipped."""
    import math
    out = []
    for m in models:
        if ":" in m["id"]:                                # :free / :batch are variants of an entry that is listed anyway
            continue
        if params and m.get("params"):
            d = abs(math.log(m["params"] / params))
        elif not params:
            d = 1.0
        else:
            continue
        if ctx and m.get("ctx"):
            d += 0.25 * abs(math.log(m["ctx"] / ctx))
        out.append((d, m))
    return [m["id"] for _, m in sorted(out, key=lambda x: x[0])[:n]]


def _tokens(s: str) -> set[str]:
    s = s.lower().split("/")[-1].replace(":free", "")
    return {t for t in re.findall(r"[a-z]+|\d+(?:\.\d+)?", s) if t not in {"instruct", "chat", "it", "gguf", "latest", "q4", "q8", "k", "m", "gb"}}


def match(local: str, models: list[dict], mapping: dict | None = None):
    """Best OpenRouter entry for a local model name, or None. Needs every number/word of the local name to appear (so 30b != 8b)."""
    if mapping and local in mapping:
        return next((m for m in models if m["id"] == mapping[local]), None)
    want = _tokens(local)
    if not want:
        return None
    best, score = None, 0.0
    for m in models:
        have = _tokens(m["id"])
        if not want <= have:
            continue
        sc = len(want) / len(have)                        # prefer the entry with the fewest extra words (plain model over variants)
        if sc > score or (sc == score and best and m["id"].count(":") < best["id"].count(":")):
            best, score = m, sc
    return best


def compare(rows, models, mapping=None, energy_cost=0.0, rate=1.0, info=None):
    """rows: [{model, tin, tout}] of locally served ok calls; info: {model: {size, ctx}} from the pool. Returns per-model OpenRouter cost and totals."""
    info = info or {}
    per = {}
    for r in rows:
        p = per.setdefault(r["model"], {"model": r["model"], "tin": 0, "tout": 0})
        p["tin"] += r["tin"]; p["tout"] += r["tout"]
    out, total, unmatched = [], 0.0, 0
    for p in sorted(per.values(), key=lambda p: -(p["tin"] + p["tout"])):
        m = match(p["model"], models, mapping)
        i = info.get(p["model"], {})
        pb = local_params_b(p["model"], i.get("size"))
        how = "manual" if mapping and p["model"] in mapping and m else "auto" if m else "none"
        cost = None if not m else (p["tin"] * m["in"] + p["tout"] * m["out"]) / 1e6 * rate
        if cost is None:
            unmatched += 1
        else:
            total += cost
        out.append({**p, "match": how, "params_b": pb, "ctx": i.get("ctx"), "suggestions": suggest(pb, i.get("ctx"), models), "openrouter_id": m and m["id"], "in_per_m": m and round(m["in"] * rate, 4), "out_per_m": m and round(m["out"] * rate, 4), "cost": cost and round(cost, 4)})
    return {"models": out, "openrouter_cost": round(total, 4), "local_energy_cost": round(energy_cost, 4),
            "cheaper": "local" if energy_cost <= total else "openrouter", "unmatched": unmatched}
