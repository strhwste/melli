"""LiteLLM hook (API-Schicht): clear 503 when no device is online (F4.4), Wake-on-LAN wait (F5.2), request log for the UI.
If the Melli control plane is unreachable, requests pass through to LiteLLM's own balancing."""
import json
import os
import random
import re
import time as _time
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


def estimate_tokens(data) -> int:
    """~3.5 chars per token over all message text plus max_tokens (F4a step 1; exact tokenizer later)."""
    n = 0
    for m in data.get("messages") or []:
        c = m.get("content")
        n += len(c) if isinstance(c, str) else sum(len(p.get("text", "")) for p in (c or []) if isinstance(p, dict))
    n += len(str(data.get("system") or ""))
    return int(n / 3.5) + int(data.get("max_tokens") or 0)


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
    return bool(meta.get("local_only") or meta.get("partner") or meta.get("profile") == "kind" or hops)


MEDIA_CALLS = {"transcription", "atranscription", "speech", "aspeech", "image_generation", "aimage_generation"}
AUDIO_CALLS = {"transcription", "atranscription", "speech", "aspeech"}
ONDEMAND_WAIT_S = 130          # control waits up to 90 s for the container; some headroom on top
SEEN_BRIDGE: set = set()


async def ensure_started(model, rid):
    """Speech servers Melli keeps stopped until needed: control starts the container and answers once it is ready.
    Control unreachable or too old for this -> the request goes on as before."""
    try:
        async with httpx.AsyncClient(timeout=ONDEMAND_WAIT_S) as c:
            r = await c.post(f"{CP}/internal/ondemand", json={"model": model, "id": rid}, headers=H)
        if r.status_code != 200:
            return
        d = r.json()
    except Exception as ex:
        print(f"[melli-hook] ondemand check failed: {type(ex).__name__}: {ex}", flush=True)
        return
    if not d.get("ok"):
        msg = "Melli: " + (d.get("error") or "Sprachdienst konnte nicht gestartet werden.")
        asyncio.create_task(post_flow({"kind": "end", "id": rid, "ok": False, "error": msg}))
        raise HTTPException(status_code=503, detail=msg)
DEVOF = {}     # deployment id -> device name, filled whenever a deployment is seen


def device_busy(device):
    """Number of running requests on a device across ALL its models."""
    return sum(n for did, n in INFLIGHT.items() if n and DEVOF.get(did) == device)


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
        fits = [d for d in deployments if not (d.get("model_info") or {}).get("ctx") or (d.get("model_info") or {})["ctx"] >= need]
        skipped = [d for d in deployments if d not in fits]
        if fits:                                   # if NOTHING fits, keep everyone: the control plane's 413 message explains it better than a silent failure
            deployments = fits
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
            WHY[(deployments[0].get("model_info") or {}).get("id", "")] = "übersprungen wegen Kontext: " + ", ".join(f"{(d.get('model_info') or {}).get('device', '?')} (Kontext {(d.get('model_info') or {}).get('ctx')} < {need} nötig)" for d in skipped)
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
        + (" · übersprungen wegen Kontext: " + ", ".join(f"{(d.get('model_info') or {}).get('device', '?')} (Kontext {(d.get('model_info') or {}).get('ctx')} < {need} nötig)" for d in skipped) if skipped else "") \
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
            "need": estimate_tokens(data)}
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
            need = estimate_tokens({"messages": messages or [], "max_tokens": (request_kwargs or {}).get("max_tokens") or (request_kwargs or {}).get("max_completion_tokens") or 0})
            rk = request_kwargs or {}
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

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        out = await self._pre_call(user_api_key_dict, cache, data, call_type)
        if call_type in WAIT_CALLS and isinstance(out, dict) and out.get("model"):
            await wait_room(out)
        return out

    async def _pre_call(self, user_api_key_dict, cache, data, call_type):
        model = data.get("model")
        if model and call_type in MEDIA_CALLS:       # speech-to-text, speech, images: no routing decisions here, but they belong in the live flow and the statistics
            rid = str(data.get("litellm_call_id") or uuid.uuid4().hex[:10])
            data.setdefault("metadata", {})["melli_req"] = rid
            who = client_identity(data, user_api_key_dict)
            asyncio.create_task(post_flow({"kind": "start", "id": rid, "model": model, "stream": False, "client": who["key_alias"] or "client", **who}))
            if call_type in AUDIO_CALLS:
                await ensure_started(model, rid)
            try:                                              # LiteLLM calls no per-deployment hook for these calls: look the server up ourselves so the flow shows where it runs
                from litellm.proxy.proxy_server import llm_router
                deps = [d for d in (llm_router.get_model_list(model_name=model) or []) if (d.get("model_info") or {}).get("mode")]
                one = pick(deps)
                if len(one) == 1:
                    self._dispatch({"litellm_call_id": rid, "model_info": one[0]["model_info"], "model": model, "litellm_params": {"metadata": data["metadata"]}}, "media")
            except Exception as ex:
                print(f"[melli-hook] media dispatch failed: {type(ex).__name__}: {ex}", flush=True)
            return data
        if not model or call_type not in {"completion", "acompletion", "text_completion", "atext_completion", "anthropic_messages", "embeddings", "aembedding", "responses", "aresponses"}:
            return data
        rid = str(data.get("litellm_call_id") or uuid.uuid4().hex[:10])    # same id LiteLLM hands to the later hooks
        data.setdefault("metadata", {})["melli_req"] = rid
        if not DEBUG_ONCE.get("req"):
            DEBUG_ONCE["req"] = True
            psr = data.get("proxy_server_request") or {}
            hd = {k.lower(): v for k, v in (psr.get("headers") or {}).items()}
            print(f"[melli-hook] request shape: data_keys={sorted(data)[:25]} psr_keys={sorted(psr)} header_keys={sorted(hd)} ua={hd.get('user-agent')!r} xff={hd.get('x-forwarded-for')!r} host={hd.get('host')!r} client={psr.get('client')!r} ip_fields={[ (k, str(v)[:40]) for k, v in data.items() if 'ip' in k.lower() or 'client' in k.lower() ]}", flush=True)
        if not DEBUG_ONCE.get("start"):
            DEBUG_ONCE["start"] = True
            print(f"[melli-hook] ids at start: litellm_call_id={data.get('litellm_call_id')} rid={rid} keys={sorted(k for k in data if 'id' in k.lower())}", flush=True)
        who = client_identity(data, user_api_key_dict)
        if not DEBUG_ONCE.get("md"):
            DEBUG_ONCE["md"] = True
            print(f"[melli-hook] metadata keys={sorted((data.get('metadata') or {}))[:30]} ip={who['ip']!r} ua={who['ua']!r} tag={who['tag']!r}", flush=True)
        asyncio.create_task(post_flow({"kind": "start", "id": rid, "model": model, "stream": bool(data.get("stream")), "client": who["key_alias"] or "client", **who}))
        # F16: requests that arrive from a partner (key metadata) or carry hops are pinned to local devices, never forwarded again
        import time as _t
        meta = (getattr(user_api_key_dict, "metadata", None) or {})
        if call_type not in ("embeddings", "aembedding"):
            apply_profile(data, meta, call_type)
            if meta.get("melli_toolfilter"):
                await filter_tools(data)
        hdrs = {k.lower(): v for k, v in ((data.get("proxy_server_request") or {}).get("headers") or {}).items()}
        try:
            hops = int(hdrs.get("x-melli-hops", 0))
        except ValueError:
            hops = 0
        if meta.get("partner") or hops >= 1:
            if hops > 1:
                raise HTTPException(status_code=508, detail="Melli: zu viele Spruenge (Schleife verhindert)")
            if meta.get("partner") and not in_window(meta.get("window"), _t.localtime().tm_hour):
                raise HTTPException(status_code=403, detail="Melli: ausserhalb des freigegebenen Zeitfensters")
            if not model.startswith("local/"):
                data["model"] = model = "local/" + model
        if model == "auto" and call_type in ("completion", "acompletion", "anthropic_messages"):
            try:
                payload = {**{k: data.get(k) for k in ("messages", "max_tokens", "tools", "system")}, "local_only": local_key(meta, hops)}
                async with httpx.AsyncClient(timeout=5) as c:
                    d = (await c.post(f"{CP}/internal/decide", content=json.dumps(payload, default=str), headers={**H, "content-type": "application/json"})).json()
                if d.get("model"):
                    data["model"] = model = d["model"]
                    data.setdefault("metadata", {}).update(melli_auto=True, melli_cat=d.get("cat"), melli_loading=bool(d.get("loading")))       # the waiting room may switch it, never to a smaller class
                    if d.get("fallbacks"):
                        data["fallbacks"] = list(d["fallbacks"])          # LiteLLM tries these next if the chosen model fails
                    data.setdefault("metadata", {})["melli_reason"] = d.get("reason", ""); data["metadata"]["melli_detail"] = d.get("detail", "")
                else:
                    raise HTTPException(status_code=503, detail="auto: kein Modell im Pool verfügbar.")
            except HTTPException:
                raise
            except Exception as ex:
                print(f"[melli-hook] auto decision failed: {type(ex).__name__}: {ex}", flush=True)
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = (await c.get(f"{CP}/internal/route-check", params={"model": model, "need": estimate_tokens(data)}, headers=H)).json()
                cs = r.get("context_short")
                if cs and call_type in ("completion", "acompletion", "anthropic_messages"):
                    extra = " (das Modell könnte mit größerem Kontext neu geladen werden, das passiert noch nicht automatisch)" if cs.get("reload_possible") else ""
                    raise HTTPException(status_code=413, detail=f"Anfrage braucht ca. {cs['need']} Token Kontext, verfügbar sind {cs['have']}{extra}.")
                apply_limits(data, r)
                if r.get("alias_strategy") == "auto" and call_type in ("completion", "acompletion", "anthropic_messages"):
                    dd = (await c.post(f"{CP}/internal/decide", content=json.dumps({"alias": model, "local_only": local_key(meta, hops), **{k: data.get(k) for k in ("messages", "max_tokens", "tools", "system")}}, default=str), headers={**H, "content-type": "application/json"})).json()
                    if dd.get("model"):
                        data.setdefault("metadata", {}).update(melli_auto=True, melli_cat=dd.get("cat"), melli_alias=model, melli_loading=bool(dd.get("loading")))
                        data["model"] = dd["model"]
                        data.setdefault("metadata", {})["melli_reason"] = dd.get("reason", ""); data["metadata"]["melli_detail"] = dd.get("detail", "")
                        apply_limits(data, r)                  # again: a model that is loaded first gets more time
                        if dd.get("fallbacks"):
                            data["fallbacks"] = list(dd["fallbacks"])
                        return data
                local_only = bool((getattr(user_api_key_dict, "metadata", None) or {}).get("local_only"))
                rule = r.get("rule", "lokal")
                if local_only and rule == "extern":
                    raise HTTPException(status_code=503, detail=f"Modell {model} ist nur extern verfügbar; dieser Schlüssel ist auf lokal beschränkt.")
                if local_only and (rule == "lokal-sonst-extern" or r.get("has_remote")) and not model.startswith("local/"):
                    data["model"] = "local/" + model          # F9.6: only local deployments are candidates
                if r.get("online") or not r.get("known"):
                    return data
                if rule != "lokal" and not local_only:
                    return data                                # F9.3: local first (LiteLLM order), then external
                if r.get("wake"):
                    w = (await httpx.AsyncClient(timeout=130).post(f"{CP}/internal/wake", json={"model": model, "wait": 120}, headers=H)).json()
                    if w.get("woke"):
                        return data
        except HTTPException:
            raise                  # decisions of this hook (503) must never be swallowed
        except Exception:
            return data  # scheduler unreachable -> LiteLLM decides
        names = ", ".join(r.get("offline") or ["unbekannt"])
        verb = "ist" if len(r.get("offline") or []) <= 1 else "sind"
        raise HTTPException(status_code=503, detail=f"Modell {model} liegt nur auf {names}, und der {verb} aus." if r.get("offline") else f"Modell {model} ist gerade nicht verfügbar.")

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
