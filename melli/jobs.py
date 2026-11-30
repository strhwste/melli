"""F17 batch jobs: many requests worked off on free devices (strategy 'Sparsam'): pauses while no device is free, resumes by itself."""
import asyncio, logging, time
import httpx

log = logging.getLogger("melli")


def create(db, name, model, prompts, max_tokens=512):
    jid = db.x("INSERT INTO jobs(name,model,total,created,max_tokens) VALUES(?,?,?,?,?)", (name, model, len(prompts), time.time(), max_tokens))
    for i, p in enumerate(prompts):
        db.x("INSERT INTO job_items(job_id,idx,prompt) VALUES(?,?,?)", (jid, i, p))
    return jid


def progress(db, jid):
    j = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
    return j


def can_run(engine, model) -> tuple[bool, str]:
    r = engine.route_check(model)
    if not r["online"]:
        return False, "pausiert: kein freies Geraet" + (f" ({', '.join(r['offline'])} belegt/aus)" if r["offline"] else "")
    return True, ""


async def step(engine, http: httpx.AsyncClient, base_url: str, key: str) -> bool:
    """work one item of the oldest running job. returns True if something was done."""
    db = engine.db
    j = db.one("SELECT * FROM jobs WHERE status IN ('running','paused') ORDER BY id LIMIT 1")
    if not j:
        return False
    ok, why = can_run(engine, j["model"])
    if not ok:
        if j["status"] != "paused" or j["note"] != why:
            db.update("jobs", "id", j["id"], status="paused", note=why)
            engine.bus.publish("jobs")
        return False
    if j["status"] == "paused":
        db.update("jobs", "id", j["id"], status="running", note="")
    it = db.one("SELECT * FROM job_items WHERE job_id=? AND status='pending' ORDER BY idx LIMIT 1", (j["id"],))
    if not it:
        db.update("jobs", "id", j["id"], status="done", note="")
        engine.bus.publish("jobs")
        return True
    try:
        r = await http.post(base_url.rstrip("/") + "/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                            json={"model": j["model"], "max_tokens": j["max_tokens"], "messages": [{"role": "user", "content": it["prompt"]}]})
        r.raise_for_status()
        out = r.json()["choices"][0]["message"].get("content") or ""
        db.x("UPDATE job_items SET status='done', result=? WHERE job_id=? AND idx=?", (out, j["id"], it["idx"]))
        db.x("UPDATE jobs SET done=done+1 WHERE id=?", (j["id"],))
    except Exception as ex:
        # a device dropping away mid-item is not a failure of the item: retry later unless the job keeps erroring
        db.x("UPDATE job_items SET status='failed', result=? WHERE job_id=? AND idx=?", (f"{type(ex).__name__}: {ex}"[:300], j["id"], it["idx"]))
        db.x("UPDATE jobs SET failed=failed+1 WHERE id=?", (j["id"],))
    engine.bus.publish("jobs")
    return True


async def run(engine):
    http = httpx.AsyncClient(timeout=600)
    while True:
        try:
            did = await step(engine, http, engine.cfg["litellm_url"], engine.db.get("client_key", ""))
        except Exception:
            log.exception("job step failed"); did = False
        await asyncio.sleep(0.2 if did else 5)
