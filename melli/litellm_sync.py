"""Keeps LiteLLM's model list in sync with the pool (F4.5, API-Schicht). Our code never translates API formats."""
import asyncio, hashlib, json, logging, os, time
import httpx
from . import tokens

log = logging.getLogger("melli")
NON_CHAT = {"whisper", "tts", "comfyui"}   # F17 services are not chat deployments
AUDIO = {"whisper": ("audio_transcription", "whisper-1"), "tts": ("audio_speech", "tts-1")}   # exported with their own mode; the OpenAI default names point at them
PREFIX = "melli-"   # local: melli-d-…, external: melli-x-…
TIMEOUT = httpx.Timeout(30.0, connect=5.0)   # model changes: LiteLLM on a busy HOAS took more than 10 s (live 18.12.), and a timed-out add often still went through


def group(did: str) -> str:
    """The deployment without its content hash: the old and the new version of one deployment share it."""
    return did.rsplit("-", 1)[0]


def deployment_id(eid, model_name, model_id):
    return PREFIX + "d-" + str(eid) + "-" + hashlib.sha1(f"{model_name}|{model_id}".encode()).hexdigest()[:10]


STRATEGIES = ("schnell", "sparsam", "qualitaet", "fest", "last", "auto")


def order_for(strategy: str, idx: int, loaded: bool, priority: int, size_bytes) -> int:
    """F4a strategies as LiteLLM `order` (lower = preferred). idx = position of the model in its alias list."""
    gb = int((size_bytes or 0) / 1e9)
    base = idx * 1000
    if strategy == "fest":        # strict alias order; only priority breaks ties between devices holding the same model
        return base + (10 - int(priority))
    if strategy == "last":        # equal order -> LiteLLM shuffles evenly across equivalent devices
        return base
    if strategy == "qualitaet":   # biggest model of the list first, even if it has to be loaded or woken
        return (1000 - min(gb, 999) if size_bytes else 500) + (0 if loaded else 1)
    if strategy == "sparsam":     # smallest model that fits, already running devices first
        return (0 if loaded else 2000) + gb
    return base + (0 if loaded else 100) + (10 - int(priority))      # schnell (default): loaded first, then priority


def fits_memory(r, buffer_gb=1.0) -> bool:
    """F11.3: a model that must be loaded only counts if free GPU memory covers size + context buffer. Unknown size/stats -> allowed."""
    if r["loaded"] or not r.get("size_bytes") or not r.get("gpu_stats"):
        return True
    try:
        g = json.loads(r["gpu_stats"])
        free = (g["mem_total"] - g["mem_used"]) * 1024 * 1024       # agent reports MiB
    except Exception:
        return True
    return free >= r["size_bytes"] * 1.1 + buffer_gb * 1024 ** 3


def secrets_path(cfg):
    return os.path.join(cfg["data_dir"], "secrets.json")


def load_secrets(cfg):
    try:
        return json.load(open(secrets_path(cfg)))
    except Exception:
        return {}


def save_secret(cfg, name, value):
    d = load_secrets(cfg)
    d[name] = value
    p = secrets_path(cfg)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)


class Sync:
    def __init__(self, engine):
        self.e = engine
        self.cfg = engine.cfg
        self.dirty = asyncio.Event()
        self.http = httpx.AsyncClient(timeout=10)
        self.last_ok = 0.0
        self.last_error = ""
        engine.on_pool_change = self.dirty.set

    def headers(self):
        return {"Authorization": f"Bearer {self.cfg['litellm_master_key']}", "Content-Type": "application/json"}

    def desired(self) -> dict[str, dict]:
        db = self.e.db
        want = {}
        rows = db.q("""SELECT o.model_id, o.loaded, o.size_bytes, o.loaded_context lctx, o.context_length mctx, o.kind, o.vision, d.gpu_stats, e.id eid, e.status, e.base_url, e.server_type, d.priority, d.display_name, d.usage_state
                       FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                       WHERE d.state='active'""")
        # speech servers that start on demand stay registered while stopped: the hook starts them before the request goes out
        od = self.e.ondemand.ids() if getattr(self.e, "ondemand", None) else set()
        rows = [r for r in rows if r["status"] == "online" or (r["eid"] in od and r["server_type"] in AUDIO)]
        usable = [r for r in rows if r["usage_state"] in ("frei", "pool-modus") and (r["eid"] in od or not self.e.is_bad(r["display_name"], r["model_id"]))]
        aliases = db.q("SELECT * FROM aliases")
        alias_models = {}
        for a in aliases:
            try:
                ms = json.loads(a["models"] or "[]")
            except Exception:
                ms = []
            alias_models[a["name"]] = ms if isinstance(ms, list) else []
        always_local = {a["name"] for a in aliases if a.get("always_local")}
        for r in usable:                          # speech-to-text / text-to-speech servers: /v1/audio/* through the same endpoint
            if r["server_type"] in AUDIO:
                mode, default_name = AUDIO[r["server_type"]]
                # F22.3: an alias may hold speech models too (e.g. "digiwohl-stt" -> a whisper model)
                for name in dict.fromkeys([r["model_id"], default_name] + [a for a, ms in alias_models.items() if r["model_id"] in ms]):
                    did = deployment_id(r["eid"], name, r["model_id"]); base = r["base_url"].rstrip("/") + "/v1"
                    want[did] = {"model_name": name, "litellm_params": {"model": "openai/" + r["model_id"], "api_base": base, "api_key": "melli-local", "order": 1},
                                 "model_info": {"id": did, "melli": True, "device": r["display_name"], "loaded": True, "server": r["server_type"], "mode": mode},
                                 "sig": json.dumps([name, base, r["model_id"], mode], sort_keys=True)}
        rows = [r for r in usable if r["server_type"] not in NON_CHAT and r.get("kind") != "decision" and fits_memory(r)]   # decision models cannot chat
        exts = [x for x in db.q("SELECT * FROM externals WHERE enabled=1") if x["name"] not in always_local]   # F22.2: never external
        rules = {x["name"]: x["rule"] for x in exts}
        for r in rows:
            base = r["base_url"].rstrip("/") + "/v1"
            dflt = db.get("strategy_default", "schnell")
            order = order_for(dflt, 0, bool(r["loaded"]), r["priority"], r["size_bytes"])   # F4.1 default: loaded first, then priority
            names = [(r["model_id"], order)]
            for a in aliases:
                ms = alias_models.get(a["name"]) or []
                if r["model_id"] in ms:
                    names.append((a["name"], order_for(a["strategy"] or dflt, ms.index(r["model_id"]), bool(r["loaded"]), r["priority"], r["size_bytes"])))
            expanded = []
            for name, o in names:
                rule = rules.get(name, "lokal")
                if rule == "extern":
                    continue                      # F9.2 "immer extern": never local
                expanded.append((name, o))
            ctx = tokens.effective_ctx(r["loaded"], r["lctx"], r.get("mctx"))     # F21.4: never "unknown", the hook's pick() compares with it
            for name, o in expanded:
                did = deployment_id(r["eid"], name, r["model_id"])
                params = {"model": "openai/" + r["model_id"], "api_base": base, "api_key": "melli-local", "order": o}
                info = {"id": did, "melli": True, "device": r["display_name"], "loaded": bool(r["loaded"]), "server": r["server_type"], "ctx": ctx}
                want[did] = {"model_name": name, "litellm_params": params, "model_info": info,
                             "sig": json.dumps([name, base, r["model_id"], o, info["ctx"]], sort_keys=True)}
        # T23: `auto` must exist for LiteLLM's model check; the pre-call hook always rewrites it to the chosen model.
        # What `auto` can reach: the biggest context any model in the pool has (its maximum, not what happens to be loaded, so loading and unloading
        # does not churn this) and whether any model reads images. Clients that ask LiteLLM (/model/info) see the pool's current values; the sig
        # carries them, so a change gives `auto` a new deployment id and the sync swaps it (add first, then remove, as for every other change).
        auto_info = {}
        if rows:
            auto_info["max_input_tokens"] = max(max(int(r["mctx"] or 0), tokens.effective_ctx(r["loaded"], r["lctx"], r.get("mctx"))) for r in rows)
            vis = [r.get("vision") for r in rows]
            if any(v == 1 for v in vis):
                auto_info["supports_vision"] = True
        want[PREFIX + "d-auto"] = {"model_name": "auto", "litellm_params": {"model": "openai/auto", "api_base": "http://127.0.0.1:9/v1", "api_key": "unused", "order": 999},
                                   "model_info": {"id": PREFIX + "d-auto", "melli": True, "device": "auto", "placeholder": True, **auto_info},
                                   "sig": json.dumps(["auto", "placeholder", auto_info], sort_keys=True)}
        from . import stinson
        me = stinson.instance(db)["id"]
        want.update({k: v for k, v in stinson.deployments_for_grants(db, me).items() if v["model_name"] not in always_local})   # F22.2: never to a partner
        # F22.5: EVERY local deployment gets a `local/<name>` twin. The hook pins "nur lokal" keys, children, partners, forwarded requests,
        # always-local aliases and private `auto` choices to `local/…` (model and every fallback). A `local/` group only ever holds
        # local devices, so a pinned request can fail but never go out. (Twins are hidden from /v1/models for normal keys by the hook.)
        for k, v in list(want.items()):
            if k.startswith(PREFIX + "d-") and not v["model_name"].startswith("local/") and v["model_name"] != "auto":
                tid = k + "-t"
                if tid not in want:
                    want[tid] = {**v, "model_name": "local/" + v["model_name"], "model_info": {**v["model_info"], "id": tid},
                                 "sig": v["sig"] + "|twin"}
        secrets = load_secrets(self.cfg)
        for x in exts:
            if x["rule"] == "lokal":
                continue
            did = PREFIX + "x-" + hashlib.sha1(x["name"].encode()).hexdigest()[:10]
            order = 0 if x["rule"] == "extern" else 900   # F9.3: local first, external last
            params = {"model": x["litellm_model"], "order": order, "api_key": secrets.get(x["name"], "")}
            if x["api_base"]:
                params["api_base"] = x["api_base"]
            want[did] = {"model_name": x["name"], "litellm_params": params,
                         "model_info": {"id": did, "melli": False, "external": True},
                         "sig": json.dumps([x["name"], x["api_base"] or None, x["litellm_model"], order], sort_keys=True)}
        # content-dependent ids: when order/loaded changes, the NEW deployment gets a new id, so sync can add it
        # before removing the old one and the model group is never empty in between (no 400/503 window).
        rekeyed = {}
        for k, v in want.items():
            nid = k + "-" + hashlib.sha1(v["sig"].encode()).hexdigest()[:6]
            v["model_info"] = {**v["model_info"], "id": nid}
            rekeyed[nid] = v
        return rekeyed

    async def current(self) -> dict[str, dict]:
        r = await self.http.get(f"{self.cfg['litellm_url']}/model/info", headers=self.headers(), timeout=TIMEOUT)
        r.raise_for_status()
        out = {}
        for m in r.json().get("data", []):
            mid = (m.get("model_info") or {}).get("id", "")
            if mid.startswith(PREFIX):
                p = m.get("litellm_params", {})
                sig = json.dumps([m["model_name"], p.get("api_base"), (p.get("model") or "").replace("openai/", "", 1), p.get("order")], sort_keys=True)
                out[mid] = {"sig": sig, "name": m["model_name"]}
        return out

    def publish(self, served: dict[str, str]):
        """What LiteLLM serves, for `auto` (deployment id -> model name)."""
        self.e.litellm_models = set(served.values())

    async def sync_once(self):
        want, have = self.desired(), await self.current()
        served = {k: v["name"] for k, v in have.items()}
        self.publish(served)
        add = [k for k in want if k not in have]
        remove = [k for k in have if k not in want]
        # Models LiteLLM does not have at all come first, each next to its local/ twin (`auto` needs both); mere replacements can wait.
        plain = lambda k: want[k]["model_name"].removeprefix("local/")
        there = set(served.values())
        add.sort(key=lambda k: (want[k]["model_name"] in there, plain(k)))
        failed: dict[str, str] = {}
        for k in add:                       # add first: a failure here leaves the old, working deployments in place
            body = {kk: vv for kk, vv in want[k].items() if kk != "sig"}
            try:
                r = await self.http.post(f"{self.cfg['litellm_url']}/model/new", headers=self.headers(), json=body, timeout=TIMEOUT)
                ok, why = r.status_code < 300, f"{r.status_code} {r.text[:300]}"
            except httpx.TimeoutException as ex:
                # LiteLLM adds the model first and then waits for its MCP servers (30 s for each one that hangs), so a timed-out add mostly
                # went through. Look, instead of calling it missing until the next round (live 26.12.: 503 for minutes).
                ok, why = False, f"{type(ex).__name__}: {ex}"[:300]
                try:
                    now = await self.current()
                except Exception:
                    now = {}
                ok = k in now
                for x in [x for x in failed if x in now]:
                    del failed[x]; served[x] = want[x]["model_name"]
                self.publish(served)
            except httpx.HTTPError as ex:
                ok, why = False, f"{type(ex).__name__}: {ex}"[:300]
            if ok:
                served[k] = want[k]["model_name"]
                self.publish(served)            # usable from now on, not only when the whole round is through
            else:
                # Go on with the rest: live 18.12., one add that kept failing (LiteLLM slow, a timed-out add already half done) held back every
                # other change for a quarter of an hour. Only the old deployment this one replaces stays, so its model group never runs empty.
                failed[k] = f"model/new {k}: {why}"
        errors, held = list(failed.values()), {group(k) for k in failed}
        gone = [k for k in remove if group(k) not in held]
        for k in gone:                      # gone for `auto` from the moment the delete starts: on a slow LiteLLM it took 30 s and more, and a
            served.pop(k, None)             # request chosen meanwhile went to a model LiteLLM had already dropped (live 19.12. 08:00, Hermes: 400)
        self.publish(served)
        for k in gone:
            try:
                r = await self.http.post(f"{self.cfg['litellm_url']}/model/delete", headers=self.headers(), json={"id": k}, timeout=TIMEOUT)
            except httpx.HTTPError as ex:
                # counted as gone: a timed-out delete on a slow LiteLLM often went through (live 18.12.), and `auto` must not rely on it
                errors.append(f"model/delete {k}: {type(ex).__name__}"); served.pop(k, None); continue
            if r.status_code < 300 or "not found" in r.text.lower():           # already gone (an earlier, timed-out delete went through after all)
                served.pop(k, None)
            else:
                log.warning("model/delete %s -> %s %s", k, r.status_code, r.text[:200])
        self.publish(served)
        if add or remove:
            log.info(json.dumps({"event": "litellm_sync", "added": len(add), "removed": len(remove), "failed": len(errors)}))
        if errors:
            raise RuntimeError("; ".join(errors[:3]) + (f" (+{len(errors) - 3})" if len(errors) > 3 else ""))
        self.last_ok, self.last_error = time.time(), ""
        return {"added": len(add), "removed": len(remove)}

    async def run(self):
        # debounce; also full resync every 15 s max (F4.5) so LiteLLM restarts heal themselves
        while True:
            try:
                await asyncio.wait_for(self.dirty.wait(), 15)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(0.3)
            self.dirty.clear()
            try:
                await self.sync_once()
            except Exception as ex:
                self.last_error = f"{type(ex).__name__}: {ex}"[:300]
                log.warning("litellm sync failed: %s", self.last_error)
                await asyncio.sleep(3)
