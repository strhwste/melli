"""LiteLLM hook (API-Schicht): clear 503 when no device is online (F4.4), Wake-on-LAN wait (F5.2), request log for the UI,
context check with answer-length clamping (F21), local-only pinning (F22.5).
Fail-closed (F22.6): if the Melli control plane cannot be reached (after ~3 s of retries), or this hook itself fails, the request
is refused with 503 instead of letting LiteLLM decide freely."""
import json
import os
import random
import re
import time as _time
import traceback
import uuid
import asyncio
from collections import defaultdict
import httpx
from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

CP = os.environ.get("MELLI_CONTROL_URL", "http://127.0.0.1:8770")
TOKEN = os.environ.get("MELLI_INTERNAL_TOKEN", "")
H = {"x-melli-internal": TOKEN}
CALLS = {"completion", "acompletion", "text_completion", "atext_completion", "anthropic_messages", "embeddings", "aembedding", "responses", "aresponses"}
CHAT_CALLS = {"completion", "acompletion", "anthropic_messages"}       # calls `auto` decides for


# ---- context arithmetic (F21): a COPY of melli/tokens.py. This file runs inside the LiteLLM container and cannot import melli.
# tests/test_context.py checks that both give the same numbers. Change both together.
CHARS_PER_TOKEN = 3.5
MSG_OVERHEAD = 4            # role, separators: a few tokens per message
IMAGE_TOKENS = 800          # an image part counts flat (its base64 data says nothing about tokens)
MIN_OUT = 1024              # F21.2: less room than this for the answer -> the request is too big
DEFAULT_CTX = 8000          # F21.4: context of a deployment whose server tells us nothing (phones/OlliteRT, Ollama, plain OpenAI servers)
OUT_KEYS = ("max_tokens", "max_completion_tokens", "max_output_tokens")


def _part_chars(p) -> tuple[int, int]:
    """-> (characters, flat tokens) of one content part in the OpenAI, Anthropic or Responses shape"""
    if isinstance(p, str):
        return len(p), 0
    if not isinstance(p, dict):
        return 0, 0
    t = p.get("type")
    if t in ("image_url", "image", "input_image", "input_audio", "file", "input_file", "document"):
        return 0, IMAGE_TOKENS
    n = 0
    for k in ("text", "thinking", "output", "refusal"):
        v = p.get(k)
        if isinstance(v, str):
            n += len(v)
    if t in ("tool_use", "function_call"):
        n += len(str(p.get("name") or "")) + len(_dump(p.get("input") if "input" in p else p.get("arguments")))
    if t == "tool_result" or "content" in p:
        c, f = _content_chars(p.get("content"))
        return n + c, f
    return n, 0


def _content_chars(c) -> tuple[int, int]:
    if c is None:
        return 0, 0
    if isinstance(c, str):
        return len(c), 0
    if isinstance(c, list):
        n = f = 0
        for p in c:
            a, b = _part_chars(p)
            n += a; f += b
        return n, f
    if isinstance(c, dict):
        return _part_chars(c)
    return len(str(c)), 0


def _dump(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    try:
        return json.dumps(v, default=str, ensure_ascii=False)
    except Exception:
        return str(v)


def estimate_prompt(data) -> int:
    """Prompt tokens without the answer (F21.1): messages (str or parts), system, instructions, Responses `input`, tool definitions
    and tool calls, plus a few tokens per message. ~3.5 characters per token; never throws on odd input."""
    if not isinstance(data, dict):
        return 0
    chars = flat = msgs = 0
    items = []
    for key in ("messages", "input"):
        v = data.get(key)
        if isinstance(v, list):
            items += v
        elif isinstance(v, str):
            chars += len(v); msgs += 1
    for m in items:
        msgs += 1
        if isinstance(m, str):
            chars += len(m)
            continue
        if not isinstance(m, dict):
            continue
        if "content" in m:
            a, b = _content_chars(m.get("content"))
        else:
            a, b = _part_chars(m)                   # Responses items without content: function_call, function_call_output
        chars += a; flat += b
        for tc in m.get("tool_calls") or []:
            if isinstance(tc, dict):
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                chars += len(str(fn.get("name") or "")) + len(_dump(fn.get("arguments")))
    for key in ("system", "instructions", "prompt"):          # prompt: legacy /v1/completions (str or list of str)
        a, b = _content_chars(data.get(key))
        chars += a; flat += b
    tools = data.get("tools")
    if isinstance(tools, list) and tools:
        chars += len(_dump(tools))
    return int(chars / CHARS_PER_TOKEN) + flat + MSG_OVERHEAD * msgs


def out_tokens(data) -> int:
    """the answer length the client asked for (0 = not set)"""
    if not isinstance(data, dict):
        return 0
    for k in OUT_KEYS:
        try:
            v = int(data.get(k) or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            return v
    return 0


def margin(have: int) -> int:
    """reserve between prompt + answer and the context end, for estimate errors (F21.2)"""
    return max(256, int(have * 0.02))


def fits(prompt: int, have, out: int = MIN_OUT) -> bool:
    """does a deployment with context `have` hold this prompt plus `out` answer tokens (with reserve)?"""
    if not have:
        return True
    return prompt + max(int(out or 0), 0) + margin(int(have)) <= int(have)


def effective_ctx(loaded, loaded_context, context_length) -> int:
    """Context a deployment really has (F21.4): the loaded context, else the model's maximum as the backend reports it,
    else the cautious default."""
    if loaded and loaded_context:
        return int(loaded_context)
    if context_length:
        return int(context_length)
    return DEFAULT_CTX


def estimate_tokens(data) -> int:
    """prompt plus the answer length the client asked for (what a deployment holds if nothing is clamped)"""
    return estimate_prompt(data) + out_tokens(data)


def in_window(window, hour):
    if not window:
        return True
    a, b = window
    return (a <= hour or hour < b) if a > b else (a <= hour < b)


INFLIGHT = defaultdict(int)     # deployment id -> running requests (this proxy runs ONE worker)
DEBUG_ONCE = {}
WHY = {}                        # deployment id -> why it was chosen (candidates and ranks), consumed at dispatch
ACTIVE = {}                     # call id -> (deployment id, t0)


async def post_flow(payload):
    """fire-and-forget: the UI flow must never slow down or break a request"""
    try:
        async with httpx.AsyncClient(timeout=2) as c:
            await c.post(f"{CP}/internal/flow", json=payload, headers=H)
    except Exception:
        pass


LOAD_EXTRA_S = 180              # `auto` picked a model that is loaded first: the configured maximum wait must not end the request during the load


def apply_limits(data, r):
    """Optional protection against runaway requests (set in the UI): a maximum wait per request and a cap on the answer length."""
    lim = (r or {}).get("limits") or {}
    try:
        if lim.get("timeout_s"):
            data["timeout"] = float(lim["timeout_s"]) + (LOAD_EXTRA_S if (data.get("metadata") or {}).get("melli_loading") else 0)
        cap = int(lim.get("max_tokens_cap") or 0)
        if cap:
            mt = data.get("max_tokens") or data.get("max_completion_tokens") or 0
            if not mt or int(mt) > cap:
                data["max_tokens"] = cap
                data.pop("max_completion_tokens", None)
    except Exception:
        pass
    return data


def client_identity(data, user_api_key_dict):
    """Who is asking: real IP (LiteLLM keeps it in metadata), User-Agent and an optional X-Melli-Client header."""
    md = data.get("metadata") or {}
    psr = data.get("proxy_server_request") or {}
    hd = {k.lower(): v for k, v in (psr.get("headers") or {}).items()}
    ip = md.get("requester_ip_address") or ""
    fwd = (hd.get("x-forwarded-for") or "").split(",")[0].strip() or hd.get("x-real-ip") or ""
    # Behind Docker's port proxy or `tailscale serve` the TCP peer is the host's bridge gateway (172.x.0.1) or loopback, which says nothing
    # about the real sender. Then the forwarded address (set by tailscale serve: the sender's tailnet IP) is the better answer.
    if fwd and (not ip or ip.startswith("127.") or ip == "::1" or re.match(r"^172\.(1[6-9]|2\d|3[01])\.\d+\.1$", ip)):
        ip = fwd
    if ip.startswith("172.") and (ip, hd.get("user-agent", "")[:30]) not in SEEN_BRIDGE:      # still a bridge address: show once which headers came with it
        SEEN_BRIDGE.add((ip, hd.get("user-agent", "")[:30]))
        print(f"[melli-hook] sender still {ip}; peer={md.get('requester_ip_address')} xff={hd.get('x-forwarded-for')} real-ip={hd.get('x-real-ip')} fwd={hd.get('forwarded')} "
              f"ts-user={hd.get('tailscale-user-login')} host={hd.get('host')} ua={hd.get('user-agent', '')[:40]} headers={sorted(hd)[:14]}", flush=True)
    return {"ip": ip, "ua": hd.get("user-agent", ""), "tag": hd.get("x-melli-client", ""),
            "key_alias": getattr(user_api_key_dict, "key_alias", None) or getattr(user_api_key_dict, "user_id", None) or "",
            "tools": bool(data.get("tools")), "max_tokens": data.get("max_tokens") or data.get("max_completion_tokens") or 0,
            "msgs": len(data.get("messages") or []), "chars": sum(len(str(m.get("content", ""))) for m in (data.get("messages") or []) if isinstance(m, dict))}


def apply_profile(data, meta, call_type):
    """Access profiles (#5, melli/profiles.py): the key's guardrails go into the request (LiteLLM runs request guardrails without a licence,
    key-bound ones only with one), and a child's key gets its short system note in front of the conversation."""
    guards = [g for g in (meta.get("melli_guardrails") or []) if isinstance(g, str) and g]
    if guards:
        have = data.get("guardrails") if isinstance(data.get("guardrails"), list) else []
        data["guardrails"] = list(have) + [g for g in guards if g not in have]
    hint = meta.get("melli_hint")
    if not hint or not isinstance(hint, str):
        return data
    if call_type == "anthropic_messages":
        s = data.get("system")
        data["system"] = ([{"type": "text", "text": hint}] + s) if isinstance(s, list) else (hint + ("\n\n" + s if s else ""))
    elif call_type in ("responses", "aresponses"):
        ins = data.get("instructions")
        data["instructions"] = hint + ("\n\n" + ins if ins else "")
    elif isinstance(data.get("messages"), list):
        msgs = data["messages"]
        if msgs and isinstance(msgs[0], dict) and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
            msgs[0] = {**msgs[0], "content": hint + "\n\n" + msgs[0]["content"]}
        else:
            msgs.insert(0, {"role": "system", "content": hint})
    return data


def tool_name(t):
    """name and description of a tool in the OpenAI, Responses or Anthropic shape"""
    if not isinstance(t, dict):
        return "", ""
    f = t.get("function") if isinstance(t.get("function"), dict) else t
    return str(f.get("name") or ""), str(f.get("description") or "")


def last_user_text(data):
    for m in reversed(data.get("messages") or data.get("input") or []) if isinstance(data.get("messages") or data.get("input"), list) else []:
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") in ("text", "input_text"))
    return ""


def used_tools(data):
    """tools the conversation already called: they must stay, or a multi-step task breaks halfway"""
    out = set()
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        for tc in m.get("tool_calls") or []:
            out.add(((tc or {}).get("function") or {}).get("name", ""))
        if isinstance(m.get("content"), list):
            out.update(p.get("name", "") for p in m["content"] if isinstance(p, dict) and p.get("type") == "tool_use")
    out.discard("")
    return sorted(out)


TOOLFILTER_MIN = 13          # below this many tools there is nothing worth filtering


async def filter_tools(data):
    """Tool filter (#5, melli/toolfilter.py): only the tools that fit the question go to the model. Control unreachable -> all tools."""
    tools = data.get("tools")
    if not isinstance(tools, list) or len(tools) < TOOLFILTER_MIN:
        return data
    try:
        body = {"query": last_user_text(data), "tools": [dict(zip(("name", "description"), tool_name(t))) for t in tools], "used": used_tools(data)}
        async with httpx.AsyncClient(timeout=4) as c:
            r = await c.post(f"{CP}/internal/toolfilter", content=json.dumps(body), headers={**H, "content-type": "application/json"})
        keep = r.json().get("keep") if r.status_code == 200 else None
        if keep and len(keep) < len(tools):
            data["tools"] = [tools[i] for i in keep if 0 <= i < len(tools)]
            data.setdefault("metadata", {})["melli_toolnote"] = f"Werkzeuge vorgefiltert: {len(data['tools'])} von {len(tools)}"
    except Exception as ex:
        print(f"[melli-hook] tool filter failed: {type(ex).__name__}: {ex}", flush=True)
    return data


def local_key(meta, hops=0):
    """may `auto` pick an external provider for this key? Not for "nur lokal" keys (children's keys included), partners or forwarded requests."""
    meta = meta if isinstance(meta, dict) else {}
    return bool(meta.get("local_only") or meta.get("partner") or meta.get("profile") == "kind" or hops)


def must_stay_local(meta, hops=0, r=None, private=False) -> bool:
    """F22.5: the request may only run on own devices: "nur lokal" keys, children, partners, forwarded requests (local_key),
    an alias marked "immer lokal" (route-check says so), or an `auto` choice the privacy check kept local."""
    return bool(local_key(meta, hops) or (r or {}).get("always_local") or private)


def local_name(n):
    return n if not isinstance(n, str) or n.startswith("local/") else "local/" + n


def pin_local(data):
    """F22.5: model and every fallback go to `local/<name>`. Melli registers such a twin for every local deployment and nothing else
    under that name, so a pinned request can fail, but it can never reach an external provider or a partner."""
    data["model"] = local_name(data.get("model"))
    for key in ("fallbacks", "context_window_fallbacks"):
        fb = data.get(key)
        if fb is None:
            continue
        out = []
        for x in fb if isinstance(fb, list) else []:
            if isinstance(x, str):
                out.append(local_name(x))
            elif isinstance(x, dict):
                out.append({local_name(k): [local_name(v) for v in (vs if isinstance(vs, list) else [vs]) if isinstance(v, str)]
                            for k, vs in x.items() if isinstance(k, str)})
        data[key] = out
    md = data.get("metadata") if isinstance(data.get("metadata"), dict) else data.setdefault("metadata", {})
    md["melli_local"] = True
    return data


DECIDE_TIMEOUT_S = 60.0        # `auto` may load the decision model first; slow is fine, only "unreachable" ends the request early
CP_RETRY_S = 3.0               # F22.6: how long the hook keeps trying to reach control before it refuses the request
CP_DOWN = "Melli: Steuerung nicht erreichbar, die Anfrage ist zur Sicherheit gesperrt. Bitte gleich noch einmal versuchen."


async def cp_call(method, path, body=None, params=None, timeout=5.0):
    """Ask the control plane -> its JSON object. Network trouble (and 5xx) is retried for ~3 s; after that, or on any other bad answer
    (4xx, no JSON object), the request is refused with 503 (F22.6, fail-closed). Nothing here lets a request through unchecked."""
    t0 = _time.monotonic()
    why = ""
    while True:
        try:
            hdr = {**H, "content-type": "application/json"} if body is not None else H
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=1.0)) as c:
                r = await c.request(method, CP + path, params=params, headers=hdr,
                                    content=json.dumps(body, default=str) if body is not None else None)
            if r.status_code in (502, 503, 504):        # control restarting behind a proxy: same as unreachable
                raise httpx.ConnectError(f"HTTP {r.status_code}")
            if r.status_code != 200:
                why = f"HTTP {r.status_code}"
                break
            d = r.json()
            if isinstance(d, dict):
                return d
            why = "keine gültige Antwort"
            break
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as ex:   # control is up but slow (decision model loading): do not retry, refuse once the time is up
            print(f"[melli-hook] control too slow ({path}): {type(ex).__name__} -> 503", flush=True)
            raise HTTPException(status_code=503, detail=CP_DOWN)
        except httpx.TransportError as ex:            # connect refused, connection reset: control restarting or gone
            why = f"{type(ex).__name__}: {ex}"
            if _time.monotonic() - t0 + 0.3 >= CP_RETRY_S:
                print(f"[melli-hook] control unreachable ({path}): {why} -> 503", flush=True)
                raise HTTPException(status_code=503, detail=CP_DOWN)
            await asyncio.sleep(0.3)
        except ValueError as ex:                      # not JSON
            why = f"{type(ex).__name__}"
            break
    print(f"[melli-hook] control answered badly ({path}): {why} -> 503", flush=True)
    raise HTTPException(status_code=503, detail=f"Melli: Steuerung antwortet nicht richtig ({why}), die Anfrage ist zur Sicherheit gesperrt.")


async def route_check(model, need=None):
    params = {"model": model, "v": 2}                  # v=2: need is the prompt alone (F21); without it control assumes an older hook
    if need:
        params["need"] = int(need)
    return await cp_call("GET", "/internal/route-check", params=params)


CTX_CALLS = {"completion", "acompletion", "text_completion", "atext_completion", "anthropic_messages", "responses", "aresponses"}


def too_big(prompt, have, cs=None):
    """F21.3: OpenAI-style overflow error. The English part matches what OpenCode & co. read as "context full, please compact"
    (`maximum context length is N tokens`, `context_length_exceeded`); the German part is for people."""
    extra = " Das Modell könnte mit größerem Kontext neu geladen werden, das passiert noch nicht automatisch." if (cs or {}).get("reload_possible") else ""
    need = prompt + MIN_OUT + margin(have)
    msg = (f"This model's maximum context length is {int(have)} tokens. However, your request needs about {int(need)} tokens "
           f"({int(prompt)} in the messages, at least {MIN_OUT} for the completion). Please reduce the length of the messages. "
           f"(context_length_exceeded) Melli: Die Anfrage braucht ca. {int(prompt)} Token Kontext plus mindestens {MIN_OUT} für die Antwort, "
           f"das größte passende Gerät hat {int(have)}.{extra}")
    return HTTPException(status_code=400, detail=msg)


def fit_context(data, r, prompt, call_type):
    """F21.2/F21.3: prompt does not fit at all -> 400 (context_length_exceeded). Prompt fits but prompt + answer length does not ->
    the answer length (max_tokens / max_completion_tokens / max_output_tokens) is clamped to what is left minus a reserve.
    `have` from route-check is the LARGEST context among the online deployments; melli_need (prompt + answer + reserve) then makes
    pick() send the request only to deployments that hold it, so a long answer is not cut short just because a small device exists."""
    if call_type not in CTX_CALLS:
        return data
    md = data.get("metadata") if isinstance(data.get("metadata"), dict) else data.setdefault("metadata", {})
    try:
        have = int((r or {}).get("have") or 0)
    except (TypeError, ValueError):
        have = 0
    cs = (r or {}).get("context_short")
    if cs and not have:
        try:
            have = int(cs.get("have") or 0)
        except (TypeError, ValueError, AttributeError):
            have = 0
    if not have:
        return data                                    # nothing online: the offline/wake branch below explains it
    if cs or not fits(prompt, have):
        raise too_big(prompt, have, cs if isinstance(cs, dict) else None)
    room = have - prompt - margin(have)
    out = 0
    for k in OUT_KEYS:
        if data.get(k) is None:
            continue
        try:
            v = int(data[k])
        except (TypeError, ValueError):
            continue
        if v > room:
            data[k] = room
            md["melli_reason"] = " · ".join(x for x in (md.get("melli_reason", ""), f"Antwortlänge {v} auf {room} gekürzt (Kontext {have})") if x)
            v = room
        out = max(out, v)
    md["melli_need"] = prompt + (out or MIN_OUT) + margin(have)
    return data


MEDIA_CALLS = {"transcription", "atranscription", "speech", "aspeech", "image_generation", "aimage_generation"}
AUDIO_CALLS = {"transcription", "atranscription", "speech", "aspeech"}
ONDEMAND_WAIT_S = 130          # control waits up to 90 s for the container; some headroom on top
SEEN_BRIDGE: set = set()


async def ensure_started(model, rid):
    """Speech servers Melli keeps stopped until needed: control starts the container and answers once it is ready.
    Control unreachable or too old for this -> the request goes on as before."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(ONDEMAND_WAIT_S, connect=2.0)) as c:
            r = await c.post(f"{CP}/internal/ondemand", json={"model": model, "id": rid}, headers=H)
        if r.status_code != 200:
            return                                     # older control without on-demand servers
        d = r.json()
        if not isinstance(d, dict):
            raise ValueError("keine gültige Antwort")
    except httpx.TransportError as ex:                 # F22.6: control gone -> refuse, never let LiteLLM decide alone
        print(f"[melli-hook] ondemand check failed: {type(ex).__name__}: {ex} -> 503", flush=True)
        raise HTTPException(status_code=503, detail=CP_DOWN)
    if not d.get("ok"):
        msg = "Melli: " + (d.get("error") or "Sprachdienst konnte nicht gestartet werden.")
        asyncio.create_task(post_flow({"kind": "end", "id": rid, "ok": False, "error": msg}))
        raise HTTPException(status_code=503, detail=msg)
DEVOF = {}     # deployment id -> device name, filled whenever a deployment is seen


def device_busy(device):
    """Number of running requests on a device across ALL its models."""
    return sum(n for did, n in INFLIGHT.items() if n and DEVOF.get(did) == device)


def dep_ctx(d):
    """context of a deployment for pick(). F21.4: a local device without a known context counts with the cautious default, never
    as "fits"; external providers and partners are not ours to measure (None = no limit known)."""
    mi = (d.get("model_info") or {}) if isinstance(d, dict) else {}
    if mi.get("external") or mi.get("partner") or mi.get("placeholder") or mi.get("melli") is False:
        return None
    try:
        return int(mi.get("ctx") or 0) or DEFAULT_CTX
    except (TypeError, ValueError):
        return DEFAULT_CTX


def pick(deployments, need=0, device=None):
    """Melli's own choice (the LiteLLM router in this version ignores `order`): best rank wins, ties go to the device with the
    fewest running requests, then random. Rank comes from Melli (priority, loaded, strategy) via litellm_params.order.
    `device`: the machine Melli's waiting room has reserved a slot on; only its deployments count (if it has any)."""
    if device:
        mine = [d for d in deployments if (d.get("model_info") or {}).get("device") == device]
        if mine:
            deployments = mine
    skipped = []
    if need:
        ok = [d for d in deployments if dep_ctx(d) is None or dep_ctx(d) >= need]
        skipped = [d for d in deployments if d not in ok]
        if ok:                                     # if NOTHING fits, keep everyone: the hook's context check already explained what it could
            deployments = ok
    for d in deployments:
        mi = d.get("model_info") or {}
        if mi.get("id") and mi.get("device"):
            DEVOF[mi["id"]] = mi["device"]
    # A model that is not loaded yet makes the device load it first, which stalls everything already running there
    # (a big model loading next to a busy one made the busy one time out). Prefer deployments that need no load.
    risky = [d for d in deployments if not (d.get("model_info") or {}).get("loaded") and not (d.get("model_info") or {}).get("external")
             and not (d.get("model_info") or {}).get("partner") and device_busy((d.get("model_info") or {}).get("device", "")) > 0]
    safe = [d for d in deployments if d not in risky]
    if risky and safe:
        deployments = safe
        skipped_load = [(d.get("model_info") or {}).get("device", "?") for d in risky]
    else:
        skipped_load = []
    if len(deployments) <= 1:
        if deployments and skipped_load:
            WHY[(deployments[0].get("model_info") or {}).get("id", "")] = "Laden vermieden: " + ", ".join(skipped_load) + " ist beschäftigt und müsste das Modell erst laden"
        if deployments and skipped:
            WHY[(deployments[0].get("model_info") or {}).get("id", "")] = "übersprungen wegen Kontext: " + ", ".join(f"{(d.get('model_info') or {}).get('device', '?')} (Kontext {dep_ctx(d)} < {need} nötig)" for d in skipped)
        return list(deployments)
    def key(d):
        return ((d.get("litellm_params") or {}).get("order", 999), INFLIGHT[(d.get("model_info") or {}).get("id", "")])
    best = min(key(d) for d in deployments)
    # same rank -> least busy; random among still-equal ones so idle devices are used evenly
    top = [d for d in deployments if key(d) == best]
    chosen = random.choice(top)
    label = lambda d: f"{(d.get('model_info') or {}).get('device', '?')} (Rang {(d.get('litellm_params') or {}).get('order', '?')}, {INFLIGHT[(d.get('model_info') or {}).get('id', '')]} laufen)"
    others = [label(d) for d in deployments if d is not chosen]
    WHY[(chosen.get("model_info") or {}).get("id", "")] = f"gewählt: {label(chosen)}" + (f" · Alternativen: {', '.join(others[:4])}" if others else " · einzige Möglichkeit") + (" · Gleichstand, zufällig/abwechselnd" if len(top) > 1 else "") \
        + (" · übersprungen wegen Kontext: " + ", ".join(f"{(d.get('model_info') or {}).get('device', '?')} (Kontext {dep_ctx(d)} < {need} nötig)" for d in skipped) if skipped else "") \
        + (" · Laden vermieden: " + ", ".join(skipped_load) + " ist beschäftigt" if skipped_load else "")
    return [chosen]


WAIT_CALLS = {"completion", "acompletion", "anthropic_messages", "responses", "aresponses"}
WAIT_POLL_S = 0.5


async def wait_room(data):
    """Melli's waiting room: hold the request HERE until a machine has a free slot, instead of piling it into LM Studio's queue.
    Control decides (POST /internal/admit); if it is unreachable or too old to know the endpoint, the request simply goes.
    A request whose client hangs up while waiting is withdrawn (finally -> /internal/leave), it is never sent later."""
    md = data.setdefault("metadata", {})
    rid = md.get("melli_req")
    if not rid:
        return
    body = {"id": rid, "model": data["model"], "auto": bool(md.get("melli_auto")), "cat": md.get("melli_cat"), "alias": md.get("melli_alias"),
            "need": int(md.get("melli_need") or 0) or estimate_prompt(data) + max(out_tokens(data), MIN_OUT)}
    admitted = False
    t0 = _time.time()
    try:
        while True:
            try:
                async with httpx.AsyncClient(timeout=3) as c:
                    r = await c.post(f"{CP}/internal/admit", json=body, headers=H)
                if r.status_code != 200:
                    admitted = True
                    return                                   # older control without a waiting room, or an error: do not hold anything
                d = r.json()
            except Exception:
                admitted = True
                return
            if d.get("go"):
                admitted = True
                if d.get("model") and d["model"] != data["model"]:
                    old = data["model"]
                    data["model"] = d["model"]
                    if data.get("fallbacks"):
                        data["fallbacks"] = [m for m in data["fallbacks"] if m != d["model"]] + ([old] if old not in data["fallbacks"] else [])
                if d.get("device"):
                    md["melli_device"] = d["device"]
                if d.get("note"):
                    md["melli_reason"] = " · ".join(x for x in (md.get("melli_reason", ""), d["note"]) if x)
                return
            if _time.time() - t0 > 900:
                admitted = True
                return                                       # safety net; control's own max wait ends it much earlier
            await asyncio.sleep(WAIT_POLL_S)
    finally:
        if not admitted:                                     # cancelled while waiting (client gone, proxy stopping)
            asyncio.create_task(post_leave(rid))


async def post_leave(rid):
    try:
        async with httpx.AsyncClient(timeout=2) as c:
            await c.post(f"{CP}/internal/leave", json={"id": rid}, headers=H)
    except Exception:
        pass


class MelliHandler(CustomLogger):
    async def async_filter_deployments(self, model, healthy_deployments, messages, request_kwargs=None, parent_otel_span=None):
        try:
            rk = request_kwargs or {}
            md = rk.get("metadata") if isinstance(rk.get("metadata"), dict) else {}
            try:
                need = int(md.get("melli_need") or 0)          # set by the pre-call hook after clamping (F21): prompt + answer + reserve
            except (TypeError, ValueError):
                need = 0
            if not need and messages:
                need = estimate_prompt({"messages": messages, "tools": rk.get("tools")}) + max(out_tokens(rk), MIN_OUT) + 256
            chosen = pick(healthy_deployments, need, (rk.get("metadata") or {}).get("melli_device"))
            cid = rk.get("litellm_call_id") or (rk.get("metadata") or {}).get("melli_req")
            mi = (chosen[0].get("model_info") or {}) if len(chosen) == 1 else {}
            if cid and mi.get("mode") and not messages:         # speech/image servers: LiteLLM has no pre-call deployment hook for these, so the choice is announced here
                self._dispatch({"litellm_call_id": cid, "model_info": mi, "model": model, "litellm_params": {"metadata": rk.get("metadata") or {}}}, "filter_media")
            return chosen
        except Exception:
            return healthy_deployments

    def _dispatch(self, kwargs, where):
        """A device has been chosen for this call: count it as running there and tell the UI. Idempotent per call id."""
        try:
            lp = kwargs.get("litellm_params") or {}
            info = kwargs.get("model_info") or lp.get("model_info") or {}
            cid = str(kwargs.get("litellm_call_id") or "")
            if not DEBUG_ONCE.get(where):
                DEBUG_ONCE[where] = True
                print(f"[melli-hook] {where}: call_id={cid} keys={sorted(kwargs)[:14]} info_keys={sorted(info)[:8]} lp_keys={sorted(lp)[:8]}", flush=True)
            did = info.get("id", "")
            if not cid or not did or cid in ACTIVE:
                return
            md = kwargs.get("metadata") or lp.get("metadata") or kwargs.get("litellm_metadata") or {}     # where the metadata sits differs per hook
            INFLIGHT[did] += 1
            if info.get("device"):
                DEVOF[did] = info["device"]
            ACTIVE[cid] = (did, _time.time())
            asyncio.create_task(post_flow({"kind": "dispatch", "id": cid, "device": info.get("device") or info.get("partner") or ("extern" if info.get("external") else ""),
                                           "loaded": bool(info.get("loaded")), "deployment": did, "served": kwargs.get("model", ""), "external": bool(info.get("external")),
                                           "reason": "Modell geladen" if info.get("loaded") else "Modell verfügbar",
                                           "decision": " · ".join(x for x in (md.get("melli_reason", ""), md.get("melli_toolnote", "")) if x), "why": WHY.pop(did, "") + (" · Auswahl: " + md["melli_detail"] if md.get("melli_detail") else "")}))
        except Exception as ex:
            print(f"[melli-hook] dispatch failed: {type(ex).__name__}: {ex}", flush=True)

    async def async_pre_call_deployment_hook(self, kwargs, call_type):
        self._dispatch(kwargs, "pre_call_deployment")
        return None

    async def async_log_pre_api_call(self, model, messages, kwargs):
        self._dispatch(kwargs, "log_pre_api_call")

    @staticmethod
    def _usage(resp):
        u = getattr(resp, "usage", None)
        if u is None and isinstance(resp, dict):
            u = resp.get("usage")
        g = (lambda k: (u.get(k) if isinstance(u, dict) else getattr(u, k, None))) if u is not None else (lambda k: None)
        pt = g("prompt_tokens") or g("input_tokens") or 0
        ct = g("completion_tokens") or g("output_tokens") or 0
        return int(pt or 0), int(ct or 0)

    def _done(self, kwargs, ok, err="", resp=None, t0=None, t1=None):
        cid = kwargs.get("litellm_call_id") or ""
        d = ACTIVE.pop(cid, None)
        if d:
            INFLIGHT[d[0]] = max(0, INFLIGHT[d[0]] - 1)
        for k in [k for k, v in ACTIVE.items() if _time.time() - v[1] > 900]:     # leaked entries (client vanished)
            INFLIGHT[ACTIVE[k][0]] = max(0, INFLIGHT[ACTIVE[k][0]] - 1); ACTIVE.pop(k, None)
        lp = kwargs.get("litellm_params") or {}
        rid = cid or ((lp.get("metadata") or {}).get("melli_req")) or ""
        info = lp.get("model_info") or kwargs.get("model_info") or {}
        pt, ct = self._usage(resp)
        dur = ttft = None
        try:
            if t0 and t1:
                dur = int((t1 - t0).total_seconds() * 1000)
                cs = kwargs.get("completion_start_time")
                if cs and cs > t0:
                    ttft = int((cs - t0).total_seconds() * 1000)
        except Exception:
            pass
        md = lp.get("metadata") or {}      # the success/failure event still knows the client even where the start event did not (e.g. /v1/messages)
        asyncio.create_task(post_flow({"kind": "end", "id": rid, "ok": ok, "error": err, "device": info.get("device", ""), "model": kwargs.get("model", ""),
                                       "ip": md.get("requester_ip_address", "") or "", "ua": md.get("user_agent", "") or "",
                                       "prompt_tokens": pt, "completion_tokens": ct, "duration_ms": dur, "ttft_ms": ttft}))

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        self._done(kwargs, False, (str(kwargs.get("exception") or "") + " " + str(response_obj or ""))[:300], None, start_time, end_time)

    async def async_filter_listed_models(self, user_api_key_dict, model_names):
        """`local/` twins (F22.5) exist for routing only: normal keys do not see them in /v1/models. Admins (the master key, which
        Melli's own sync uses on /model/info) see everything, so the sync keeps finding the twins it registered."""
        try:
            role = str(getattr(user_api_key_dict, "user_role", "") or "").lower()
            if "admin" in role:
                return list(model_names)
            return [n for n in model_names if not (isinstance(n, str) and n.startswith("local/"))]
        except Exception:
            return list(model_names)

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        try:
            out = await self._pre_call(user_api_key_dict, cache, data, call_type)
            if call_type in WAIT_CALLS and isinstance(out, dict) and out.get("model"):
                await wait_room(out)
            return out
        except HTTPException:
            raise                  # decisions of this hook (400/403/503/508) go to the client as they are
        except Exception as ex:    # F22.6: a bug here must not let a request through unchecked (it could leave the network)
            print(f"[melli-hook] ERROR in pre-call hook, request refused: {type(ex).__name__}: {ex}\n{traceback.format_exc()}", flush=True)
            raise HTTPException(status_code=503, detail=f"Melli: interner Fehler bei der Prüfung der Anfrage ({type(ex).__name__}), die Anfrage ist zur Sicherheit gesperrt.")

    async def _pre_call(self, user_api_key_dict, cache, data, call_type):
        if not isinstance(data, dict):
            return data
        model = data.get("model")
        if not isinstance(model, str) or not model:
            return data
        meta = getattr(user_api_key_dict, "metadata", None)
        meta = meta if isinstance(meta, dict) else {}
        psr = data.get("proxy_server_request") if isinstance(data.get("proxy_server_request"), dict) else {}
        hdrs = {str(k).lower(): v for k, v in (psr.get("headers") if isinstance(psr.get("headers"), dict) else {}).items()}
        try:
            hops = int(hdrs.get("x-melli-hops", 0) or 0)
        except (TypeError, ValueError):
            hops = 0
        if call_type not in MEDIA_CALLS and call_type not in CALLS:
            return data
        if not isinstance(data.get("metadata"), dict):
            data["metadata"] = {}
        rid = str(data.get("litellm_call_id") or uuid.uuid4().hex[:10])    # same id LiteLLM hands to the later hooks
        data["metadata"]["melli_req"] = rid
        # F16: requests that arrive from a partner (key metadata) or carry hops stay on local devices, never forwarded again
        if meta.get("partner") or hops >= 1:
            if hops > 1:
                raise HTTPException(status_code=508, detail="Melli: zu viele Spruenge (Schleife verhindert)")
            if meta.get("partner") and not in_window(meta.get("window"), _time.localtime().tm_hour):
                raise HTTPException(status_code=403, detail="Melli: ausserhalb des freigegebenen Zeitfensters")
        pinned = model.startswith("local/")             # asked for a twin directly: stays local as well
        base = model[6:] if pinned else model
        if call_type in MEDIA_CALLS:                     # speech-to-text, speech, images: no routing decisions, but the same local rules (F22.3/F22.5)
            who = client_identity(data, user_api_key_dict)
            asyncio.create_task(post_flow({"kind": "start", "id": rid, "model": model, "stream": False, "client": who["key_alias"] or "client", **who}))
            r = await route_check(base)
            if r.get("always_local") and meta.get("partner"):
                raise HTTPException(status_code=403, detail=f"Melli: {base} ist nicht für Partner freigegeben (immer lokal).")
            if pinned or must_stay_local(meta, hops, r):
                if r.get("rule") == "extern":
                    raise HTTPException(status_code=503, detail=f"Modell {base} ist nur extern verfügbar; diese Anfrage muss lokal bleiben.")
                pin_local(data)
            if call_type in AUDIO_CALLS:
                await ensure_started(base, rid)
            try:                                              # LiteLLM calls no per-deployment hook for these calls: look the server up ourselves so the flow shows where it runs
                from litellm.proxy.proxy_server import llm_router
                deps = [d for d in (llm_router.get_model_list(model_name=data["model"]) or []) if (d.get("model_info") or {}).get("mode")]
                one = pick(deps)
                if len(one) == 1:
                    self._dispatch({"litellm_call_id": rid, "model_info": one[0]["model_info"], "model": data["model"], "litellm_params": {"metadata": data["metadata"]}}, "media")
            except Exception as ex:
                print(f"[melli-hook] media dispatch failed: {type(ex).__name__}: {ex}", flush=True)
            return data
        if not DEBUG_ONCE.get("req"):
            DEBUG_ONCE["req"] = True
            print(f"[melli-hook] request shape: data_keys={sorted(data)[:25]} psr_keys={sorted(psr)} header_keys={sorted(hdrs)} ua={hdrs.get('user-agent')!r} xff={hdrs.get('x-forwarded-for')!r} host={hdrs.get('host')!r}", flush=True)
        who = client_identity(data, user_api_key_dict)
        if not DEBUG_ONCE.get("md"):
            DEBUG_ONCE["md"] = True
            print(f"[melli-hook] metadata keys={sorted((data.get('metadata') or {}))[:30]} ip={who['ip']!r} ua={who['ua']!r} tag={who['tag']!r}", flush=True)
        asyncio.create_task(post_flow({"kind": "start", "id": rid, "model": model, "stream": bool(data.get("stream")), "client": who["key_alias"] or "client", **who}))
        if call_type not in ("embeddings", "aembedding"):
            apply_profile(data, meta, call_type)
            if meta.get("melli_toolfilter"):
                await filter_tools(data)
        prompt = estimate_prompt(data)                   # after profile hint and tool filter: what really goes to the model (F21.1)
        local = pinned or local_key(meta, hops)
        md = data["metadata"]
        if base == "auto" and call_type in CHAT_CALLS:
            d = await cp_call("POST", "/internal/decide", timeout=DECIDE_TIMEOUT_S, body={**{k: data.get(k) for k in ("messages", "max_tokens", "tools", "system")}, "local_only": local, "prompt_tokens": prompt})
            if not d.get("model"):
                raise HTTPException(status_code=503, detail="auto: kein Modell im Pool verfügbar.")
            data["model"] = base = d["model"]
            md.update(melli_auto=True, melli_cat=d.get("cat"), melli_loading=bool(d.get("loading")))       # the waiting room may switch it, never to a smaller class
            data["fallbacks"] = list(d.get("fallbacks") or [])                                             # LiteLLM tries these next if the chosen model fails
            md["melli_reason"] = d.get("reason", ""); md["melli_detail"] = d.get("detail", "")
            local = local or bool(d.get("private"))     # the privacy check kept it local: no fallback may go out either
        r = await route_check(base, prompt)
        if r.get("always_local") and meta.get("partner"):
            raise HTTPException(status_code=403, detail=f"Melli: {base} ist nicht für Partner freigegeben (immer lokal).")
        local = must_stay_local(meta, hops, r, local)
        apply_limits(data, r)
        if r.get("alias_strategy") == "auto" and call_type in CHAT_CALLS:
            dd = await cp_call("POST", "/internal/decide", timeout=DECIDE_TIMEOUT_S, body={"alias": base, "local_only": local, "prompt_tokens": prompt, **{k: data.get(k) for k in ("messages", "max_tokens", "tools", "system")}})
            if dd.get("model"):
                md.update(melli_auto=True, melli_cat=dd.get("cat"), melli_alias=base, melli_loading=bool(dd.get("loading")))
                data["model"] = dd["model"]
                md["melli_reason"] = dd.get("reason", ""); md["melli_detail"] = dd.get("detail", "")
                apply_limits(data, r)                  # again: a model that is loaded first gets more time
                data["fallbacks"] = list(dd.get("fallbacks") or [])
                local = local or bool(dd.get("private"))
                r2 = await route_check(dd["model"], prompt)       # context of the model that will really answer
                fit_context(data, r2, prompt, call_type)
                if local:
                    if r2.get("rule") == "extern":
                        raise HTTPException(status_code=503, detail=f"Modell {dd['model']} ist nur extern verfügbar; diese Anfrage muss lokal bleiben.")
                    pin_local(data)
                return data
        fit_context(data, r, prompt, call_type)
        rule = r.get("rule", "lokal")
        if local:
            if rule == "extern":
                raise HTTPException(status_code=503, detail=f"Modell {base} ist nur extern verfügbar; diese Anfrage muss lokal bleiben.")
            pin_local(data)                              # F22.5/F9.6: only local deployments are candidates, fallbacks included
        if r.get("online") or not r.get("known"):
            return data
        if rule != "lokal" and not local:
            return data                                # F9.3: local first (LiteLLM order), then external
        if r.get("wake"):
            async with httpx.AsyncClient(timeout=httpx.Timeout(130, connect=2.0)) as c:
                w = (await c.post(f"{CP}/internal/wake", json={"model": base, "wait": 120}, headers=H)).json()
            if isinstance(w, dict) and w.get("woke"):
                return data
        names = ", ".join(r.get("offline") or ["unbekannt"])
        verb = "ist" if len(r.get("offline") or []) <= 1 else "sind"
        raise HTTPException(status_code=503, detail=f"Modell {base} liegt nur auf {names}, und der {verb} aus." if r.get("offline") else f"Modell {base} ist gerade nicht verfügbar.")

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._done(kwargs, True, "", response_obj, start_time, end_time)
        try:
            info = (kwargs.get("litellm_params", {}) or {}).get("model_info", {}) or {}
            body = {"model": kwargs.get("model", ""), "device": info.get("device", ""), "reason": "loaded" if info.get("loaded") else "available",
                    "external": not info.get("melli", False)}
            async with httpx.AsyncClient(timeout=3) as c:
                await c.post(f"{CP}/internal/log", json=body, headers=H)
        except Exception:
            pass


proxy_handler_instance = MelliHandler()
