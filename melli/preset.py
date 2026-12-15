"""Preset file for organisations (F22.1, F22.2, F22.4): one YAML file sets up aliases, keys and settings.

    settings: {key: value}          # applied only while the setting does not exist yet
    locked_settings: [ssh]          # re-applied on every start, refused by PUT /api/settings
    aliases:
      - name: guard
        models: [qwen3-4b]          # may be empty
        strategy: fest
        always_local: true          # only the preset can set or clear it
    keys:
      - alias: lokal
        env: MELLI_KEY_LOKAL        # the key value comes only from this environment variable
        local_only: true

Path: env MELLI_PRESET, else <data_dir>/preset.yaml. No file: nothing happens. A broken file is logged, never fatal.
Key values are never logged and never stored by Melli; LiteLLM keeps them.
"""
import asyncio, json, logging, os
import yaml
from . import profiles

log = logging.getLogger("melli")
LOCKED = "preset_locked"          # settings key: list of setting names the preset locks
WARNINGS = "preset_warnings"      # settings key: German hints for the console (missing key variables, …)
STRATEGIES = ("schnell", "sparsam", "qualitaet", "fest", "last", "auto")


def path(cfg, env=None):
    env = os.environ if env is None else env
    return env.get("MELLI_PRESET") or os.path.join(cfg.get("data_dir") or "data", "preset.yaml")


def load(cfg, env=None):
    """The preset as a checked dict, or None (no file, or a broken one: logged)."""
    p = path(cfg, env)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return check(yaml.safe_load(f) or {})
    except Exception as ex:
        log.error("preset %s ignored: %s", p, ex)
        return None


def check(raw):
    if not isinstance(raw, dict):
        raise ValueError("top level must be a mapping")
    settings = raw.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError("settings must be a mapping")
    locked = raw.get("locked_settings") or []
    if not isinstance(locked, list):
        raise ValueError("locked_settings must be a list")
    aliases = []
    for a in raw.get("aliases") or []:
        if not isinstance(a, dict) or not str(a.get("name") or "").strip():
            raise ValueError("every alias needs a name")
        models = a.get("models") or []
        if not isinstance(models, list):
            raise ValueError(f"alias {a['name']}: models must be a list")
        strategy = a.get("strategy") or "schnell"
        if strategy not in STRATEGIES:
            raise ValueError(f"alias {a['name']}: unknown strategy {strategy}")
        al = a.get("always_local")
        aliases.append({"name": str(a["name"]).strip(), "models": [str(m) for m in models], "strategy": strategy,
                        "always_local": None if al is None else bool(al)})
    keys = []
    for k in raw.get("keys") or []:
        if not isinstance(k, dict) or not str(k.get("alias") or "").strip() or not str(k.get("env") or "").strip():
            raise ValueError("every key needs alias and env")
        if "key" in k or "value" in k:
            raise ValueError(f"key {k['alias']}: the value belongs in the environment variable, not in the file")
        keys.append({"alias": str(k["alias"]).strip(), "env": str(k["env"]).strip(), "local_only": bool(k.get("local_only"))})
    return {"settings": settings, "locked_settings": [str(x) for x in locked], "aliases": aliases, "keys": keys}


def apply_static(db, preset):
    """Settings and aliases. Runs synchronously at start, before anything reads them."""
    preset = preset or {"settings": {}, "locked_settings": [], "aliases": [], "keys": []}
    locked = preset["locked_settings"]
    for k, v in preset["settings"].items():
        exists = db.one("SELECT 1 AS x FROM settings WHERE key=?", (k,))
        if k in locked or not exists:
            db.put(k, v)
    db.put(LOCKED, locked)                    # rewritten every start: removing a lock from the file frees the field
    for a in preset["aliases"]:
        row = db.one("SELECT name FROM aliases WHERE name=?", (a["name"],))
        if not row:
            db.x("INSERT INTO aliases(name,models,strategy,always_local) VALUES(?,?,?,?)",
                 (a["name"], json.dumps(a["models"]), a["strategy"], int(bool(a["always_local"]))))
        elif a["always_local"] is not None:   # existing alias: models and strategy stay as the admin set them
            db.x("UPDATE aliases SET always_local=? WHERE name=?", (int(a["always_local"]), a["name"]))


def key_warnings(preset, env=None):
    """German hints for keys that cannot be created (F22.4). Never contains a key value."""
    env = os.environ if env is None else env
    out = []
    for k in (preset or {}).get("keys", []):
        v = env.get(k["env"]) or ""
        if not v:
            out.append(f"Schlüssel „{k['alias']}“ aus der Vorlage fehlt: die Umgebungsvariable {k['env']} ist nicht gesetzt.")
        elif not v.startswith("sk-"):
            out.append(f"Schlüssel „{k['alias']}“ aus der Vorlage fehlt: der Wert in {k['env']} muss mit „sk-“ beginnen.")
    return out


async def ensure_keys(db, cfg, sync, preset, env=None, tries=60, wait_s=5.0):
    """Create the preset's keys in LiteLLM once it answers. Existing keys (same key_alias) stay; only local_only is tightened."""
    env = os.environ if env is None else env
    keys = (preset or {}).get("keys") or []
    warn = key_warnings(preset, env)
    db.put(WARNINGS, warn)
    if not keys:
        return
    base, h = cfg["litellm_url"], sync.headers
    for attempt in range(tries):
        try:
            r = await sync.http.get(f"{base}/key/list", params={"return_full_object": "true", "size": 100}, headers=h())
            if r.status_code >= 300:
                raise RuntimeError(f"key/list {r.status_code}")
            have = {k.get("key_alias"): k for k in r.json().get("keys", [])}
            for k in keys:
                cur = have.get(k["alias"])
                if cur:
                    md = cur.get("metadata") or {}
                    if k["local_only"] and not md.get("local_only"):
                        u = await sync.http.post(f"{base}/key/update", headers=h(), json={"key": cur["token"], "metadata": {**md, "local_only": True}})
                        log.info("preset key %s set to local only (%s)", k["alias"], u.status_code)
                    continue
                value = env.get(k["env"]) or ""
                if not value.startswith("sk-"):
                    continue                  # warned above
                body = profiles.key_body({"alias": k["alias"], "local_only": k["local_only"]})
                body["key"] = value
                body["metadata"]["created_by"] = "melli-preset"
                g = await sync.http.post(f"{base}/key/generate", headers=h(), json=body)
                if g.status_code < 300:
                    log.info("preset key %s created", k["alias"])
                    db.log(None, "key-made", f"{k['alias']} (Vorlage)")
                else:                         # never log the answer: it may echo the key
                    log.warning("preset key %s not created: LiteLLM %s", k["alias"], g.status_code)
                    warn.append(f"Schlüssel „{k['alias']}“ aus der Vorlage konnte nicht angelegt werden (LiteLLM {g.status_code}).")
                    db.put(WARNINGS, warn)
            return
        except Exception as ex:
            log.info("preset keys: LiteLLM not ready (%s), try %d", type(ex).__name__, attempt + 1)
        await asyncio.sleep(wait_s)
    db.put(WARNINGS, warn + ["Schlüssel aus der Vorlage noch nicht angelegt: LiteLLM antwortet nicht. Melli versucht es beim nächsten Start wieder."])


def locked(db):
    return set(db.get(LOCKED, []) or [])
