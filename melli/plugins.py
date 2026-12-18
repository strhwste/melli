"""Server-type plugins (F1.3): probe(), list_models(), health(). New type = new class."""
from dataclasses import dataclass, field
import httpx


@dataclass
class Model:
    id: str
    loaded: bool = True
    context_length: int | None = None
    loaded_context: int | None = None
    size_bytes: int | None = None
    kind: str = ""                 # "decision" for LM Studio decision models (/v1/systemone): they cannot chat
    vision: bool | None = None     # reads images? None = the server does not say (Ollama /api/tags), never guessed


@dataclass
class ProbeResult:
    server_type: str
    models: list[Model] = field(default_factory=list)


import re
BITS = {"Q2": 3.0, "Q3": 3.9, "Q4": 4.8, "IQ4": 4.4, "Q5": 5.7, "Q6": 6.6, "Q8": 8.5, "F16": 16, "BF16": 16, "FP8": 8}


def estimate_size(model_id: str, quant: str | None) -> int | None:
    """LM Studio gives no size: parameters from the name (27b) x bits of the quantization. None = unknown -> no filtering."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*b(?![a-z])", model_id.lower())
    if not m or not quant:
        return None
    key = next((k for k in sorted(BITS, key=len, reverse=True) if quant.upper().startswith(k)), None)
    return int(float(m.group(1)) * 1e9 * BITS[key] / 8) if key else None


class ServerPlugin:
    type = "openai"
    default_port = 0
    max_request_bytes: int | None = None     # largest request body the server takes, where it is known

    async def probe(self, c: httpx.AsyncClient, base: str) -> bool:
        raise NotImplementedError

    async def list_models(self, c: httpx.AsyncClient, base: str) -> list[Model]:
        r = await c.get(f"{base}/v1/models")
        r.raise_for_status()
        return [Model(m["id"]) for m in r.json().get("data", [])]

    async def health(self, c: httpx.AsyncClient, base: str) -> bool:
        r = await c.get(f"{base}/v1/models")
        return r.status_code == 200


def lms_kind(t) -> str:
    """LM Studio model type -> our kind. Decision models answer typed questions (/v1/systemone) and must never get chat requests."""
    t = str(t or "").lower()
    return "decision" if "decision" in t or "systemone" in t else ""


class LMStudio(ServerPlugin):
    type, default_port = "lmstudio", 1234

    async def probe(self, c, base):
        # native REST API is LM Studio specific
        r = await c.get(f"{base}/api/v0/models")
        return r.status_code == 200 and "data" in r.json()

    async def list_models(self, c, base):
        r = await c.get(f"{base}/api/v0/models")
        r.raise_for_status()
        real = {}
        try:                                       # newer LM Studio: the real file size (the name-based guess missed e.g. a 1-bit 27B, live)
            v1 = await c.get(f"{base}/api/v1/models")
            if v1.status_code == 200:
                real = {m.get("key"): m.get("size_bytes") for m in v1.json().get("models", []) if m.get("key") and m.get("size_bytes")}
        except Exception:
            pass
        out = []
        for m in r.json().get("data", []):
            out.append(Model(m["id"], loaded=m.get("state") == "loaded", size_bytes=real.get(m["id"]) or estimate_size(m["id"], m.get("quantization")),
                             context_length=m.get("max_context_length"),
                             loaded_context=m.get("loaded_context_length"), kind=lms_kind(m.get("type")),
                             vision=True if str(m.get("type") or "").lower() == "vlm" else (False if m.get("type") else None)))
        return out


class Ollama(ServerPlugin):
    type, default_port = "ollama", 11434

    async def probe(self, c, base):
        r = await c.get(f"{base}/api/version")
        return r.status_code == 200 and "version" in r.json()

    async def list_models(self, c, base):
        r = await c.get(f"{base}/api/tags")
        r.raise_for_status()
        names = [m["name"] for m in r.json().get("models", [])]
        loaded = set()
        try:
            ps = await c.get(f"{base}/api/ps")
            loaded = {m["name"] for m in ps.json().get("models", [])}
        except Exception:
            pass
        sizes = {m["name"]: m.get("size") for m in r.json().get("models", [])}
        return [Model(n, loaded=n in loaded, size_bytes=sizes.get(n)) for n in names]

    async def health(self, c, base):
        return (await c.get(f"{base}/api/version")).status_code == 200


class LlamaCpp(ServerPlugin):
    type, default_port = "llamacpp", 8080

    async def probe(self, c, base):
        r = await c.get(f"{base}/health")
        return r.status_code == 200 and "status" in r.json() and (await c.get(f"{base}/props")).status_code == 200

    async def health(self, c, base):
        r = await c.get(f"{base}/health")
        return r.status_code == 200


class XyntetikRunner(ServerPlugin):
    """Xyntetik Runner (GGUF, CPU/CUDA/Metal). Same default port as llama.cpp, so it is told apart by /health:
    llama.cpp answers {"status": "ok"}, Runner adds active_requests / requests / rss_bytes (its MANUAL, not yet checked against a live Runner)."""
    type, default_port = "xyntetik", 8080

    async def probe(self, c, base):
        r = await c.get(f"{base}/health")
        if r.status_code != 200:
            return False
        j = r.json()
        return isinstance(j, dict) and any(k in j for k in ("active_requests", "rss_bytes", "peak_rss_bytes"))

    async def health(self, c, base):
        return (await c.get(f"{base}/health")).status_code == 200


class Strata(ServerPlugin):
    """Strata (github.com/Niko1221/Strata). Default port 47832 in a live check: no /health, /props, /v1/status there (404), but
    /v1/models says owned_by "strata", status.value "loaded"/"unloaded", context_length. The docs also name :8080 with /health {"loaded": ...} - both are accepted."""
    type, default_port = "strata", 47832
    # its network share reads at most 12 MiB per request (app/host/server/local-share.mjs, readBody(req, 12*1024*1024)); above that it
    # answers 500 "Request failed" or drops the connection, and the engine never sees the request. Measured 18.12.: 11 MiB ok, 13 MiB cut off.
    max_request_bytes = 12 * 1024 * 1024

    async def _models(self, c, base):
        r = await c.get(f"{base}/v1/models")
        if r.status_code != 200:
            return None
        return r.json().get("data", [])

    async def probe(self, c, base):
        ms = await self._models(c, base)
        if ms and any(m.get("owned_by") == "strata" for m in ms):
            return True
        r = await c.get(f"{base}/health")                    # docs variant (:8080): "loaded" in /health, which llama.cpp does not have
        return r.status_code == 200 and isinstance(r.json(), dict) and isinstance(r.json().get("loaded"), bool)

    async def list_models(self, c, base):
        out = []
        for m in await self._models(c, base) or []:
            v = (m.get("status") or {}).get("value")
            ctx = m.get("context_length") or (m.get("meta") or {}).get("n_ctx")
            mods = (m.get("architecture") or {}).get("input_modalities")          # live: ["text", "image"] on a vision model
            out.append(Model(m["id"], loaded=v != "unloaded", context_length=ctx, loaded_context=ctx if v != "unloaded" else None,
                             vision=("image" in mods) if isinstance(mods, list) else None))
        return out


class VLLM(ServerPlugin):
    type, default_port = "vllm", 8000

    async def probe(self, c, base):
        r = await c.get(f"{base}/version")
        return r.status_code == 200 and "version" in r.json() and (await c.get(f"{base}/health")).status_code == 200


class OpenAICompat(ServerPlugin):
    type = "openai"

    async def probe(self, c, base):
        r = await c.get(f"{base}/v1/models")
        return r.status_code == 200 and isinstance(r.json().get("data"), list)


async def _audio_models(c, base, fallback):
    """Speaches-style servers list their installed models at /v1/models; others get one generic entry."""
    try:
        r = await c.get(f"{base}/v1/models")
        ids = [m["id"] for m in r.json().get("data", []) if m.get("id")]
        if ids:
            return [Model(i, loaded=True) for i in ids]
    except Exception:
        pass
    return [Model(fallback, loaded=True)]


async def _talkies_is_tts(c, base):
    """Talkies registers both audio routes on every container; only its /v1/models modality tells them apart. None = not Talkies."""
    try:
        r = await c.get(f"{base}/v1/models")
        if r.status_code != 200:
            return None
        data = r.json().get("data", [])
        mods = [x.get("modality") for x in data if x.get("modality")]
        return bool(mods) and all(m == "tts" for m in mods)
    except Exception:
        return None


class Whisper(ServerPlugin):
    type, default_port = "whisper", 8000

    async def probe(self, c, base):
        r = await c.get(f"{base}/openapi.json")
        if not (r.status_code == 200 and "/v1/audio/transcriptions" in r.json().get("paths", {})):
            return False
        return await _talkies_is_tts(c, base) is not True      # a Talkies container with TTS models only is not a whisper server

    async def list_models(self, c, base):
        return await _audio_models(c, base, "whisper")


class Kokoro(ServerPlugin):
    type, default_port = "tts", 8880

    async def probe(self, c, base):
        r = await c.get(f"{base}/openapi.json")
        if not (r.status_code == 200 and "/v1/audio/speech" in r.json().get("paths", {})):
            return False
        return await _talkies_is_tts(c, base) is not False     # a Talkies container with ASR models only is not a tts server

    async def list_models(self, c, base):
        return await _audio_models(c, base, "tts")


class ComfyUI(ServerPlugin):
    type, default_port = "comfyui", 8188

    async def probe(self, c, base):
        r = await c.get(f"{base}/system_stats")
        return r.status_code == 200 and "system" in r.json()

    async def list_models(self, c, base):
        """Installed checkpoints, read from the loader node's input options (shape from the ComfyUI docs, not yet checked against a live server)."""
        try:
            r = await c.get(f"{base}/object_info/CheckpointLoaderSimple")
            opts = r.json()["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
            names = [n for n in opts if isinstance(n, str)]
            if names:
                return [Model(n, loaded=False) for n in names]
        except Exception:
            pass
        return [Model("comfyui", loaded=True)]

    async def health(self, c, base):
        return (await c.get(f"{base}/system_stats")).status_code == 200


# order matters: specific before generic
PLUGINS: list[ServerPlugin] = [Ollama(), LMStudio(), VLLM(), XyntetikRunner(), Strata(), LlamaCpp(), ComfyUI(), Whisper(), Kokoro(), OpenAICompat()]
DEFAULT_PORTS = {1234: "lmstudio", 11434: "ollama", 8080: "llamacpp", 47832: "strata", 8000: "vllm", 8880: "tts", 8188: "comfyui", 7997: "openai", 8001: "whisper"}


def by_type(t: str) -> ServerPlugin:
    for p in PLUGINS:
        if p.type == t:
            return p
    return OpenAICompat()


async def fingerprint(c: httpx.AsyncClient, host: str, port: int) -> ProbeResult | None:
    base = f"http://{host}:{port}"
    for p in PLUGINS:
        try:
            if await p.probe(c, base):
                return ProbeResult(p.type, await p.list_models(c, base))
        except Exception:
            continue
    return None
