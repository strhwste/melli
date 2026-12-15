"""Manual model management on a machine: list what is installed, load a model into memory, unload it again.
LM Studio (REST /api/v1/models[/load|/unload]) and Ollama (keep_alive) are supported. Melli never loads anything by itself (F9 stays the user's call)."""
import json
import httpx

SLOW = httpx.Timeout(300.0, connect=3.0)          # loading a 27B model from disk takes a while


async def list_models(c: httpx.AsyncClient, server_type: str, base: str) -> list[dict]:
    """-> [{id, name, size_gb, loaded, ctx_loaded, ctx_max, kind, vision, instance_ids}]"""
    base = base.rstrip("/")
    if server_type == "lmstudio":
        r = await c.get(base + "/api/v1/models", timeout=8.0)
        out = []
        for m in r.json().get("models", []):
            inst = m.get("loaded_instances") or []
            out.append({"id": m["key"], "name": m.get("display_name") or m["key"], "size_gb": round((m.get("size_bytes") or 0) / 1e9, 1), "loaded": bool(inst),
                        "ctx_loaded": max([(i.get("config") or {}).get("context_length") or 0 for i in inst] or [0]) or None, "ctx_max": m.get("max_context_length"),
                        "kind": m.get("type") or "llm", "vision": bool(((m.get("capabilities") or {}).get("vision"))), "instance_ids": [i["id"] for i in inst]})
        return out
    if server_type == "ollama":
        tags = (await c.get(base + "/api/tags", timeout=8.0)).json().get("models", [])
        ps = {m.get("name"): m for m in (await c.get(base + "/api/ps", timeout=8.0)).json().get("models", [])}
        return [{"id": m["name"], "name": m["name"], "size_gb": round((m.get("size") or 0) / 1e9, 1), "loaded": m["name"] in ps,
                 "ctx_loaded": (ps.get(m["name"]) or {}).get("context_length"), "ctx_max": None, "kind": "llm", "vision": False, "instance_ids": [m["name"]] if m["name"] in ps else []}
                for m in tags]
    raise ValueError(f"{server_type}: Laden und Entladen wird für diesen Servertyp nicht unterstützt")


async def load(c: httpx.AsyncClient, server_type: str, base: str, model: str, context: int | None = None, extra: dict | None = None) -> None:
    """extra: further LM Studio load settings, e.g. the batch sizes a decision model needs (it reads its whole input in one batch)."""
    base = base.rstrip("/")
    if server_type == "lmstudio":
        body = {"model": model, **({"context_length": int(context)} if context else {}), **(extra or {})}
        r = await c.post(base + "/api/v1/models/load", json=body, timeout=SLOW)
    elif server_type == "ollama":
        r = await c.post(base + "/api/generate", json={"model": model, "prompt": "", "keep_alive": -1, **({"options": {"num_ctx": int(context)}} if context else {})}, timeout=SLOW)
    elif server_type == "strata":                  # one model per server; POST /load loads ahead of a request (needs Content-Type: application/json)
        r = await c.post(base + "/load", json={}, timeout=SLOW)
    else:
        raise ValueError(f"{server_type}: Laden wird für diesen Servertyp nicht unterstützt")
    if r.status_code >= 300:
        raise RuntimeError(_msg(r))


async def unload(c: httpx.AsyncClient, server_type: str, base: str, model: str) -> int:
    """-> number of instances unloaded"""
    base = base.rstrip("/")
    if server_type == "lmstudio":
        ms = {m["id"]: m for m in await list_models(c, server_type, base)}
        ids = (ms.get(model) or {}).get("instance_ids") or []
        for i in ids:
            r = await c.post(base + "/api/v1/models/unload", json={"instance_id": i}, timeout=60.0)
            if r.status_code >= 300:
                raise RuntimeError(_msg(r))
        return len(ids)
    if server_type == "ollama":
        r = await c.post(base + "/api/generate", json={"model": model, "keep_alive": 0}, timeout=60.0)
        if r.status_code >= 300:
            raise RuntimeError(_msg(r))
        return 1
    if server_type in ("strata", "xyntetik"):      # POST /unload hands the VRAM back (409 while a request runs)
        r = await c.post(base + "/unload", json={}, timeout=60.0)
        if r.status_code >= 300:
            raise RuntimeError(_msg(r))
        return 1
    raise ValueError(f"{server_type}: Entladen wird für diesen Servertyp nicht unterstützt")


def _msg(r: httpx.Response) -> str:
    try:
        j = r.json()
        e = j.get("error")
        return (e.get("message") if isinstance(e, dict) else e) or r.text[:200]
    except Exception:
        return r.text[:200] or f"HTTP {r.status_code}"


# ---------------------------------------------------------------- download (Issue #6): always started by the user, never by Melli itself
def download_ref(server_type: str, repo: str, quant: str) -> dict:
    """What the server needs to fetch a Hugging Face GGUF repo in one quantization."""
    if server_type == "lmstudio":                 # LM Studio 0.4+: POST /api/v1/models/download takes a Hugging Face link + quantization
        return {"model": f"https://huggingface.co/{repo}", "quantization": quant}
    if server_type == "ollama":                   # Ollama pulls GGUF straight from Hugging Face as hf.co/<repo>:<quant>
        return {"model": f"hf.co/{repo}:{quant}"}
    raise ValueError(f"{server_type}: Herunterladen wird für diesen Servertyp nicht unterstützt")


async def lms_download(c: httpx.AsyncClient, base: str, ref: dict) -> dict:
    """-> {job_id, status, total, done}. status 'already_downloaded' needs no job."""
    r = await c.post(base.rstrip("/") + "/api/v1/models/download", json=ref, timeout=60.0)
    if r.status_code == 404:
        raise RuntimeError("Dieses LM Studio kann noch nicht per Schnittstelle herunterladen (ab Version 0.4). Bitte LM Studio aktualisieren.")
    if r.status_code >= 300:
        raise RuntimeError(_msg(r))
    j = r.json()
    return {"job_id": j.get("job_id"), "status": j.get("status") or "downloading", "total": j.get("total_size_bytes"), "done": 0}


async def lms_status(c: httpx.AsyncClient, base: str, job_id: str) -> dict:
    r = await c.get(base.rstrip("/") + f"/api/v1/models/download/status/{job_id}", timeout=10.0)
    if r.status_code >= 300:
        raise RuntimeError(_msg(r))
    j = r.json()
    return {"status": j.get("status") or "downloading", "total": j.get("total_size_bytes"), "done": j.get("downloaded_bytes") or 0, "speed": j.get("bytes_per_second")}


async def ollama_pull(c: httpx.AsyncClient, base: str, ref: dict, on_progress) -> None:
    """Streams /api/pull and reports {status, total, done} as it goes. Raises on an error line."""
    async with c.stream("POST", base.rstrip("/") + "/api/pull", json={"model": ref["model"], "stream": True}, timeout=httpx.Timeout(None, connect=5.0)) as r:
        if r.status_code >= 300:
            await r.aread()
            raise RuntimeError(_msg(r))
        async for line in r.aiter_lines():
            if not line.strip():
                continue
            try:
                j = json.loads(line)
            except ValueError:
                continue
            if j.get("error"):
                raise RuntimeError(j["error"])
            on_progress({"status": "completed" if j.get("status") == "success" else "downloading", "total": j.get("total"), "done": j.get("completed") or 0, "step": j.get("status")})


async def whisper_download(c: httpx.AsyncClient, base: str, model_id: str) -> None:
    """Speaches: POST /v1/models/{id} fetches a Whisper model from Hugging Face (returns when done)."""
    r = await c.post(base.rstrip("/") + f"/v1/models/{model_id}", timeout=httpx.Timeout(1800.0, connect=5.0))
    if r.status_code >= 300 and r.status_code != 409:          # 409: already there
        raise RuntimeError(_msg(r))


async def delete(c: httpx.AsyncClient, server_type: str, base: str, model: str) -> None:
    """Remove a model from the disk. Only Ollama offers this; LM Studio has no endpoint for it (its app does)."""
    if server_type == "ollama":
        r = await c.request("DELETE", base.rstrip("/") + "/api/delete", json={"model": model}, timeout=60.0)
        if r.status_code >= 300:
            raise RuntimeError(_msg(r))
        return
    if server_type == "lmstudio":
        raise ValueError("LM Studio kann Modelle nur in der App löschen: links „Meine Modelle“, beim Modell „…“ → „Löschen“.")
    raise ValueError(f"{server_type}: Löschen wird für diesen Servertyp nicht unterstützt")
