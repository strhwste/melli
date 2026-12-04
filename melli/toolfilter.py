"""Tool filter (#5): a client that sends many tools (Home Assistant sends about 70 with every request) overwhelms a small local model.
For keys where it is switched on, the hook asks here which tools fit the question, and only those go to the model.

Why not LiteLLM's own "MCP semantic tool filter": it is one global switch, and it filters ALL tools of a request. In v1.83 it drops
every tool it does not know from its MCP registry (OpenCode's own bash/edit tools included); newer versions cut any request down to
top_k tools. Both break coding agents. This filter is opt-in per key, keeps every tool the conversation already used, and fails open.

Uses the embedding model set for `auto` (decision_embedding). Tool vectors are cached, so a request only embeds its question.
"""
import math

DEFAULTS = {"top_k": 12}
_VEC: dict[tuple, list[float]] = {}           # (base_url, model, text) -> normalised vector
MAX_CACHE = 5000


def opts(engine) -> dict:
    return {**DEFAULTS, **(engine.s("tool_filter") or {})}


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def tool_text(t: dict) -> str:
    return (str(t.get("name") or "") + ": " + str(t.get("description") or ""))[:400]


async def _embed(http, cfg, texts: list[str]) -> list[list[float]]:
    r = await http.post(cfg["base_url"].rstrip("/") + "/embeddings", json={"model": cfg["model"], "input": texts})
    r.raise_for_status()
    return [_norm(d["embedding"]) for d in sorted(r.json()["data"], key=lambda d: d.get("index", 0))]


async def select(http, cfg: dict, query: str, tools: list[dict], top_k: int, used: list[str] | None = None) -> dict:
    """-> {"keep": [indexes in the original order], "of": n}. Tools named in `used` always stay (multi-step tool use)."""
    n = len(tools)
    if n <= top_k or not query.strip():
        return {"keep": list(range(n)), "of": n}
    key = (cfg["base_url"], cfg["model"])
    texts = [tool_text(t) for t in tools]
    missing = list(dict.fromkeys(t for t in texts if key + (t,) not in _VEC))
    if missing:
        for t, v in zip(missing, await _embed(http, cfg, missing)):
            _VEC[key + (t,)] = v
        if len(_VEC) > MAX_CACHE:
            for k in list(_VEC)[:len(_VEC) - MAX_CACHE]:
                _VEC.pop(k, None)
    q = (await _embed(http, cfg, [query[:2000]]))[0]
    scores = [sum(a * b for a, b in zip(q, _VEC[key + (t,)])) for t in texts]
    best = sorted(range(n), key=lambda i: -scores[i])[:top_k]
    used = set(used or [])
    keep = sorted(set(best) | {i for i, t in enumerate(tools) if t.get("name") in used})
    return {"keep": keep, "of": n}
