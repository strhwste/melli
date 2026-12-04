"""Issue #6: memory budget, fit/context estimate, quant pick, guarded LLM ranking, storage/recommend/download routes."""
import asyncio, json, unittest
import httpx
from melli import recommend as R, modelctl, downloads
from tests.test_api import make


class Budget(unittest.TestCase):
    def test_sources_in_order(self):
        self.assertEqual(R.budget({"mem_gb": 20, "hardware": "RTX 3090"})["gb"], 20)                          # the user's number wins
        self.assertEqual(R.budget({"gpu_stats": json.dumps({"mem_total": 6144}), "hardware": "RTX 3090"})["gb"], 6.0)   # measured beats table
        self.assertEqual(R.budget({"hardware": "Mac mini M4 32GB"})["gb"], 24.0)                             # unified: 3/4 of RAM
        self.assertEqual(R.budget({"hardware": "RTX 4080 Laptop"})["gb"], 12)                                  # longest name wins
        self.assertEqual(R.budget({"hardware": "RTX 4080"})["gb"], 16)
        self.assertIsNone(R.budget({"hardware": "Apple M-Serie (Pro)"})["gb"])                                 # honest unknown
        self.assertEqual(R.budget({"hardware": "Apple M-Serie (Pro)"}, {"mem_total_mb": 16384})["gb"], 11.2)  # inventory RAM

    def test_context_estimate(self):
        self.assertIsNone(R.max_ctx(20, 32, 16))                     # does not fit at all
        self.assertGreaterEqual(R.round_ctx(R.max_ctx(5, 8, 24)), 65536)
        self.assertIsNone(R.round_ctx(1000))

    def test_quant_pick_plain_ud_split_and_ignored_folders(self):
        files = [{"path": "M-UD-Q4_K_M.gguf", "size": 16e9}, {"path": "Old_Support/M-UD-Q4_K_M.gguf_file", "size": 16e9},
                 {"path": "MTP/mtp-M-Q4_K_M.gguf", "size": 1e9}, {"path": "mmproj-F16.gguf", "size": 1e9}]
        self.assertEqual(R.pick_quant(files), ("UD-Q4_K_M", 16.0))
        self.assertEqual(R.pick_quant(files + [{"path": "M-Q4_K_M.gguf", "size": 15e9}]), ("Q4_K_M", 15.0))
        split = [{"path": "Q4_K_M/M-Q4_K_M-00001-of-00002.gguf", "size": 40e9}, {"path": "Q4_K_M/M-Q4_K_M-00002-of-00002.gguf", "size": 10e9}]
        self.assertEqual(R.pick_quant(split), ("Q4_K_M", 50.0))
        self.assertIsNone(R.pick_quant([{"path": "M-Q8_0.gguf", "size": 8e9}]))
        versions = [{"path": f"Wald-4B-{v}-Q4_K_M.gguf", "size": 2.7e9} for v in ("v1.2", "v2", "v2.1")] + [{"path": "Wald-4B-v2-mmproj-F16.gguf", "size": 6e8}]
        self.assertEqual(R.pick_quant(versions), ("Q4_K_M", 2.7))                            # newest version, not the sum of three

    def test_candidate_filters(self):
        self.assertIsNone(R.candidate({"id": "x/nomic-embed-text-GGUF", "gguf": {"total": 1e8}}))
        c = R.candidate({"id": "unsloth/Qwen3-Coder-30B-GGUF", "gguf": {"total": 30.5e9, "context_length": 262144}, "pipeline_tag": "text-generation", "lastModified": "2026-10-01T00:00:00Z"})
        self.assertEqual((c["name"], c["params_b"], c["coder"]), ("qwen3-coder-30b", 30.5, True))
        self.assertEqual(R.base_name("bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF"), R.base_name("unsloth/Qwen3-4B-Instruct-2507-GGUF"))


class Ranking(unittest.TestCase):
    def test_llm_can_only_pick_from_the_list(self):
        out = R.parse_rank('<think>hm</think>{"entwicklung":[{"nr":2,"grund":"gut"},{"nr":99,"grund":"erfunden"},{"nr":2,"grund":"doppelt"}],"chat":[],"entscheidung":[{"nr":1,"grund":""}]}', 3)
        self.assertEqual(out["entwicklung"], [(1, "gut")])
        self.assertEqual(out["entscheidung"], [(0, "")])
        with self.assertRaises(ValueError):
            R.parse_rank('{"entwicklung":[{"nr":7}]}', 3)
        with self.assertRaises(ValueError):
            R.parse_rank("ich empfehle llama", 3)

    def test_rules_rank_per_use(self):
        mk = lambda repo, pb, coder=False: {"repo": repo, "params_b": pb, "size_gb": pb * 0.6, "downloads": 1000, "likes": 10, "updated": "2026-11-01",
                                            "coder": coder, "vision": False, "ctx": 65536 if pb < 20 else 8192}
        out = R.rank_rules([mk("a/big", 27), mk("a/coder", 14, True), mk("a/tiny", 4), mk("a/mid", 9)])
        self.assertEqual(out["entwicklung"][0]["repo"], "a/coder")
        self.assertEqual(out["entscheidung"][0]["repo"], "a/tiny")
        self.assertNotIn("a/big", [r["repo"] for r in out["entscheidung"]])


    def test_repeated_stock_reasons_are_replaced_by_facts(self):
        from tests.test_api import make
        _, e, _ = make()
        cands = [{"repo": f"a/m{i}", "params_b": 8, "size_gb": 5, "updated": "2026-11-01", "downloads": 1, "coder": False, "vision": False, "ctx": 32768} for i in range(3)]
        reply = '{"entwicklung":[{"nr":1,"grund":"Viel Kontext"}],"chat":[{"nr":2,"grund":"viel kontext"}],"entscheidung":[{"nr":3,"grund":"klein und flink"}]}'
        def h(req):
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
        orig_client = httpx.AsyncClient
        R.httpx.AsyncClient = lambda *a, **k: orig_client(transport=httpx.MockTransport(h))
        try:
            out = asyncio.run(R.rank_llm(e, {"name": "PC", "hardware": "", "budget": {"gb": 24}}, cands, "local-8b"))
        finally:
            R.httpx.AsyncClient = orig_client
        self.assertEqual(out["entwicklung"][0]["why"], "ca. 32k Kontext auf diesem Rechner")
        self.assertEqual(out["entscheidung"][0]["why"], "klein und flink")


class Installed(unittest.TestCase):
    def test_family(self):
        self.assertEqual(R.family("qwen3.5-9b"), ("qwen", 3.5))
        self.assertEqual(R.family("gemma3:12b"), ("gemma", 3.0))
        self.assertEqual(R.family("unsloth/gemma-4-12b-it-GGUF"), ("gemma", 4.0))
        self.assertIsNone(R.family("gpt-oss-20b"))

    def test_verdicts(self):
        inst = [{"id": "qwen3:32b", "server": "ollama", "size_gb": 19.9, "kind": "llm"},             # does not fit 16 GB
                {"id": "gemma3:12b", "server": "ollama", "size_gb": 8.1, "kind": "llm"},             # newer gemma recommended
                {"id": "qwen3.5-9b", "server": "lmstudio", "size_gb": 5.6, "kind": "llm"},
                {"id": "qwen3.5:9b", "server": "ollama", "size_gb": 5.6, "kind": "llm"},             # same model twice
                {"id": "text-embedding-nomic-embed-text-v1.5", "server": "lmstudio", "size_gb": 0.1, "kind": "embedding"}]
        recs = [{"repo": "unsloth/gemma-4-12b-it-GGUF", "params_b": 11.9, "ctx": 32768}, {"repo": "unsloth/Qwen3.8-27B-GGUF", "params_b": 27.3, "ctx": 8192}]
        out = {(x["id"]): x for x in R.check_installed(inst, 16, recs, {"qwen3.5-9b": 4})}
        self.assertEqual(out["qwen3:32b"]["verdict"], "zu_gross"); self.assertTrue(out["qwen3:32b"]["delete"])
        self.assertEqual(out["gemma3:12b"]["verdict"], "ueberholt"); self.assertIn("gemma-4-12b", out["gemma3:12b"]["note"])
        self.assertEqual(out["qwen3.5-9b"]["verdict"], "ok"); self.assertFalse(out["qwen3.5-9b"]["delete"])   # a 27B with little context is no successor of a 9B
        self.assertEqual(out["qwen3.5:9b"]["verdict"], "doppelt")
        self.assertEqual(out["text-embedding-nomic-embed-text-v1.5"]["verdict"], "hilfsmodell"); self.assertFalse(out["text-embedding-nomic-embed-text-v1.5"]["delete"])

    def test_speech_prefers_newer_models_the_server_offers(self):
        reg = ["Systran/faster-whisper-small", "istupakov/parakeet-tdt-0.6b-v3-onnx", "deepdml/faster-whisper-large-v3-turbo-ct2"]
        sp = R.speech_for({"budget": {"gb": 6, "unified": False}, "all_servers": ["whisper"]}, [], reg)
        self.assertIn("parakeet", sp["recommended"]["id"]); self.assertTrue(sp["from_server"])
        self.assertNotIn("nvidia/parakeet-tdt-0.6b-v3", [n["id"] for n in sp["newer"]])          # the server can run it: no longer a hint
        self.assertIn("Qwen/Qwen3-ASR-1.7B", [n["id"] for n in sp["newer"]])

    def test_whisper_by_hardware(self):
        self.assertIn("large-v3-turbo", R.speech_for({"budget": {"gb": 24, "unified": False}, "all_servers": ["whisper"]}, [])["recommended"]["id"])
        self.assertIn("small", R.speech_for({"budget": {"gb": 24, "unified": True}, "all_servers": []}, [])["recommended"]["id"])


def _gguf(meta: dict) -> bytes:
    import struct
    def s(x): b = x.encode(); return struct.pack("<Q", len(b)) + b
    kv = [(k, 8, s(v)) if isinstance(v, str) else (k, 4, struct.pack("<I", v)) for k, v in meta.items()] + [("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + s("a") + s("b"))]
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)) + b"".join(s(k) + struct.pack("<I", t) + v for k, t, v in kv)


class Decision(unittest.TestCase):
    def test_gguf_meta_reads_model_keys_and_survives_a_cut(self):
        d = _gguf({"general.architecture": "lfm3", "lfm3.block_count": 16, "lfm3.decision.type": "lfm3-d1"})
        self.assertEqual(R.gguf_meta(d)["lfm3.decision.type"], "lfm3-d1")
        self.assertEqual(R.gguf_meta(d[:70]), {"general.architecture": "lfm3"})
        self.assertEqual(R.gguf_meta(b"<html>"), {})

    def test_only_ggufs_with_decision_metadata_and_one_version_count(self):
        heads = {"a/D1-GGUF": {"general.architecture": "lfm3", "lfm3.decision.type": "lfm3-d1"}, "a/Plain-GGUF": {"general.architecture": "qwen35"}}
        trees = {"a/D1-GGUF": ["d1-Q4_K_M.gguf", "d1-Q8_0.gguf"], "a/Plain-GGUF": ["p-Q4_K_M.gguf"], "a/Multi-GGUF": ["m-v1-Q4_K_M.gguf", "m-v2-Q4_K_M.gguf"]}
        def h(req):
            path = req.url.path
            for repo, files in trees.items():
                if path == f"/api/models/{repo}/tree/main":
                    return httpx.Response(200, json=[{"path": f} for f in files])
                if path.startswith(f"/{repo}/resolve/main/"):
                    return httpx.Response(206, content=_gguf(heads.get(repo, {"general.architecture": "x", "x.decision.type": "y"})))
            return httpx.Response(404)
        c = httpx.AsyncClient(transport=httpx.MockTransport(h))
        got = {r: asyncio.run(R.decision_type(c, r)) for r in trees}
        self.assertEqual(got, {"a/D1-GGUF": "lfm3-d1", "a/Plain-GGUF": None, "a/Multi-GGUF": None})

    def test_decision_catalog_finds_the_gguf_sibling_and_skips_test_repos(self):
        tagged = [{"id": "org2ai/Wald-4B", "downloads": 9, "lastModified": "2026-11-01T00:00:00Z", "tags": ["systemone", "safetensors"], "gguf": {"total": 4.2e9}},
                  {"id": "ggml-org-dev/tiny-h2o-for-testing-GGUF", "downloads": 99, "lastModified": "2026-11-01T00:00:00Z", "tags": ["gguf"], "gguf": {"total": 4e9}}]
        def h(req):
            q = dict(req.url.params)
            if q.get("filter") == "systemone":
                return httpx.Response(200, json=tagged)
            if q.get("search") == "wald-4b-gguf":
                return httpx.Response(200, json=[{"id": "someone/Wald-4B-SuperX-GGUF"}, {"id": "mradermacher/Wald-4B-GGUF"}, {"id": "org2ai/Wald-4B-GGUF"}])
            if req.url.path == "/api/models/org2ai/Wald-4B-GGUF/tree/main":
                return httpx.Response(200, json=[{"path": "Wald-4B-Q4_K_M.gguf"}])
            if req.url.path.startswith("/org2ai/Wald-4B-GGUF/resolve/"):
                return httpx.Response(206, content=_gguf({"general.architecture": "qwen35", "qwen35.decision.type": "openjev"}))
            return httpx.Response(200, json=[])
        R._CACHE.pop("decision", None); R._CACHE.pop(("dtype", "org2ai/Wald-4B-GGUF"), None)
        out = asyncio.run(R.decision_catalog(httpx.AsyncClient(transport=httpx.MockTransport(h)), force=True))
        self.assertEqual([(x["repo"], x["decision"]) for x in out], [("org2ai/Wald-4B-GGUF", True)])      # own author's build first, test repo skipped
        R._CACHE.pop("decision", None)


class Ctl(unittest.TestCase):
    def test_download_refs(self):
        self.assertEqual(modelctl.download_ref("lmstudio", "u/M-GGUF", "Q4_K_M"), {"model": "https://huggingface.co/u/M-GGUF", "quantization": "Q4_K_M"})
        self.assertEqual(modelctl.download_ref("ollama", "u/M-GGUF", "UD-Q4_K_M"), {"model": "hf.co/u/M-GGUF:UD-Q4_K_M"})
        with self.assertRaises(ValueError):
            modelctl.download_ref("whisper", "u/M", "Q4_K_M")

    def test_lmstudio_download_and_ollama_pull(self):
        seen = []
        def h(req):
            seen.append((req.method, req.url.path, json.loads(req.content or b"{}")))
            if req.url.path == "/api/v1/models/download":
                return httpx.Response(200, json={"job_id": "job_1", "status": "downloading", "total_size_bytes": 100})
            if req.url.path.startswith("/api/v1/models/download/status/"):
                return httpx.Response(200, json={"job_id": "job_1", "status": "downloading", "total_size_bytes": 100, "downloaded_bytes": 40})
            if req.url.path == "/api/pull":
                lines = [{"status": "pulling manifest"}, {"status": "downloading", "total": 10, "completed": 5}, {"status": "success"}]
                return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
            return httpx.Response(404)
        async def go():
            c = httpx.AsyncClient(transport=httpx.MockTransport(h))
            r = await modelctl.lms_download(c, "http://pc:1234", {"model": "x"})
            s = await modelctl.lms_status(c, "http://pc:1234", r["job_id"])
            prog = []
            await modelctl.ollama_pull(c, "http://pc:11434", {"model": "hf.co/u/M:Q4_K_M"}, prog.append)
            return r, s, prog
        r, s, prog = asyncio.run(go())
        self.assertEqual((r["job_id"], s["done"], s["total"]), ("job_1", 40, 100))
        self.assertEqual(prog[-1]["status"], "completed")
        self.assertEqual(seen[2][2], {"model": "hf.co/u/M:Q4_K_M", "stream": True})


class Routes(unittest.TestCase):
    def setUp(self):
        self.c, self.e, self.db = make()
        self.c.post("/api/login", json={"password": "pw-test"})
        self.did = self.db.x("INSERT INTO devices(display_name,state,hardware,mac) VALUES('PC','active','RTX 3090','aa:bb:cc:dd:ee:01')")
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.did, "ollama", 11434, "http://pc:11434", "offline"))
        self.db.x("INSERT INTO devices(display_name,state) VALUES('Whisper-Box','active')")               # no LM Studio/Ollama: not a model machine

    def test_storage_shows_cached_state_of_machines_that_are_off(self):
        self.db.put(f"storage:{self.eid}", {"ts": 1000.0, "models": [{"id": "qwen3:8b", "name": "qwen3:8b", "size_gb": 5.2, "loaded": False, "kind": "llm"}]})
        r = self.c.get("/api/models/storage").json()
        self.assertEqual([m["name"] for m in r["machines"]], ["PC"])
        self.assertEqual((r["total_gb"], r["machines"][0]["servers"][0]["live"]), (5.2, False))

    def test_mem_gb_is_patchable_and_used(self):
        self.c.patch(f"/api/devices/{self.did}", json={"mem_gb": 20})
        m = self.c.get("/api/models/recommend").json()["machines"][0]
        self.assertEqual((m["budget"]["gb"], m["budget"]["source"]), (20, "von dir eingetragen"))

    def test_download_only_for_listed_models_and_needs_a_running_server(self):
        r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "evil/../x"})
        self.assertEqual(r.status_code, 400)
        r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "u/Invented-GGUF"})
        self.assertEqual(r.status_code, 400)                                                     # not on the recommendation list
        self.db.put("recommend_last", {"models": {"u/M-GGUF": {"size_gb": 5.0}}})
        r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "u/M-GGUF"})
        self.assertEqual(r.status_code, 400); self.assertIn("aus", r.json()["detail"])               # machine is off

    def test_download_warns_about_full_disk_then_starts(self):
        self.db.x("UPDATE endpoints SET status='online' WHERE id=?", (self.eid,))
        self.db.put("recommend_last", {"models": {"u/M-GGUF": {"size_gb": 50.0}}})
        self.db.put(f"inventory:{self.did}", {"disk_free_gb": 20})
        started = []
        async def fake_start(engine, d, e, repo, quant, size):
            started.append((d["display_name"], e["server_type"], repo, quant)); return {"id": "x", "status": "downloading"}
        orig = downloads.start; downloads.start = fake_start
        try:
            r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "u/M-GGUF"})
            self.assertEqual(r.status_code, 409); self.assertIn("20 GB frei", r.json()["detail"])
            r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "u/M-GGUF", "confirm": True})
            self.assertEqual(r.status_code, 200)
        finally:
            downloads.start = orig
        self.assertEqual(started, [("PC", "ollama", "u/M-GGUF", "Q4_K_M")])

    def test_download_never_switches_to_another_server(self):
        self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.did, "lmstudio", 1234, "http://pc:1234", "online"))
        self.db.put("recommend_last", {"models": {"u/M-GGUF": {"size_gb": 5.0}}})
        r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "u/M-GGUF", "server": "ollama"})   # Ollama is off, LM Studio runs
        self.assertEqual(r.status_code, 400); self.assertIn("Ollama auf PC", r.json()["detail"])

    def test_delete_asks_first_refuses_lmstudio_and_calls_ollama(self):
        from melli import modelctl as mc
        lms = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (self.did, "lmstudio", 1234, "http://pc:1234", "online"))
        self.db.x("UPDATE endpoints SET status='online' WHERE id=?", (self.eid,))
        calls = []
        async def fake_list(c, st, base): return [{"id": "gemma3:12b", "loaded": False}]
        async def fake_del(c, st, base, model):
            if st != "ollama": raise ValueError("LM Studio kann Modelle nur in der App löschen")
            calls.append(model)
        o1, o2 = mc.list_models, mc.delete; mc.list_models, mc.delete = fake_list, fake_del
        try:
            r = self.c.post(f"/api/devices/{self.did}/models/delete", json={"model": "gemma3:12b", "endpoint_id": self.eid})
            self.assertEqual(r.status_code, 409)
            r = self.c.post(f"/api/devices/{self.did}/models/delete", json={"model": "gemma3:12b", "endpoint_id": lms, "confirm": True})
            self.assertEqual(r.status_code, 400); self.assertIn("App", r.json()["detail"])
            r = self.c.post(f"/api/devices/{self.did}/models/delete", json={"model": "gemma3:12b", "endpoint_id": self.eid, "confirm": True})
            self.assertEqual(r.status_code, 200)
        finally:
            mc.list_models, mc.delete = o1, o2
        self.assertEqual(calls, ["gemma3:12b"])

    def test_whisper_download_needs_a_whisper_server(self):
        self.db.x("UPDATE endpoints SET status='online' WHERE id=?", (self.eid,))
        r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "Systran/faster-whisper-small", "server": "whisper"})
        self.assertEqual(r.status_code, 400); self.assertIn("Whisper", r.json()["detail"])

    def test_decision_models_download_only_into_lmstudio(self):
        self.db.x("UPDATE endpoints SET status='online' WHERE id=?", (self.eid,))
        self.db.put("recommend_last", {"models": {"org2ai/Wald-4B-GGUF": {"size_gb": 2.7, "decision": True}}})
        r = self.c.post(f"/api/devices/{self.did}/download", json={"repo": "org2ai/Wald-4B-GGUF", "server": "ollama"})
        self.assertEqual(r.status_code, 400); self.assertIn("LM Studio", r.json()["detail"])

    def test_ranker_never_uses_a_model_that_could_leave_the_house(self):
        self.db.x("UPDATE endpoints SET status='online' WHERE id=?", (self.eid,))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (self.eid, "qwen3-32b"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (self.eid, "gemma-12b"))
        self.assertEqual(R.ranker(self.e), "qwen3-32b")
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('qwen3-32b','openrouter/x','lokal-sonst-extern',1)")
        self.assertEqual(R.ranker(self.e), "gemma-12b")


if __name__ == "__main__":
    unittest.main()


class DecisionRouting(unittest.TestCase):
    """Decision models (LM Studio /v1/systemone) judge `auto` requests but never get chat requests themselves."""
    def setUp(self):
        self.c, self.e, self.db = make()
        did = self.db.x("INSERT INTO devices(display_name,state,mac,usage_state) VALUES('Surface','active','aa:bb:cc:dd:ee:09','frei')")
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "lmstudio", 1234, "http://s:1234", "online"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,kind) VALUES(?,?,1,'decision')", (self.eid, "wald-4b"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,kind) VALUES(?,?,1,'')", (self.eid, "qwen3.5-9b"))

    def test_kind_from_lmstudio_type(self):
        from melli.plugins import lms_kind
        self.assertEqual((lms_kind("decision"), lms_kind("llm"), lms_kind(None)), ("decision", "", ""))

    def test_decision_model_is_not_a_chat_target(self):
        from melli import auto
        from melli.litellm_sync import Sync
        self.assertEqual([a["m"] for a in auto.available(self.e)], ["qwen3.5-9b"])
        names = {v["model_name"] for v in Sync(self.e).desired().values()}
        self.assertNotIn("wald-4b", names); self.assertIn("qwen3.5-9b", names)

    def test_decision_model_is_preferred_and_asked_through_systemone(self):
        from melli import auto
        t = auto.decision_target(self.e, None)
        self.assertEqual(t, ("wald-4b", "http://s:1234/v1", "decision"))
        sent = []
        def h(req):
            sent.append((req.url.path, json.loads(req.content)))
            return httpx.Response(200, json={"answers": {"kategorie": {"choice": "gross", "confidence": 0.8}}})
        orig = auto.httpx.AsyncClient
        auto.httpx.AsyncClient = lambda *a, **k: orig(transport=httpx.MockTransport(h))
        try:
            cat, why = asyncio.run(auto.smart_category(t, {"tokens": 10, "code": True, "tools": False, "image": False, "head": "Schreib ein Programm"}))
        finally:
            auto.httpx.AsyncClient = orig
        self.assertEqual((cat, sent[0][0]), ("gross", "/v1/systemone"))
        self.assertEqual(sent[0][1]["questions"]["kategorie"]["type"], "choice")

    def test_systemone_answer_shapes(self):
        from melli.auto import systemone_choice
        opts = ("klein", "mittel", "gross")
        live = {"model": "d1-2b", "answers": {"k": {"type": "choice", "choice": "gross", "probabilities": {"klein": 0.006, "mittel": 0.019, "gross": 0.975},
                                                  "confidence": 0.975}}, "usage": {"input_tokens": 116, "output_tokens": 0}}   # LM Studio, LiquidAI d1-2B, 2026-12-04
        self.assertEqual(systemone_choice(live, "k", opts), "gross")
        from melli.plugins import lms_kind
        self.assertEqual(lms_kind("decision"), "decision")                                                 # LM Studio /api/v1/models: "type": "decision"
        self.assertEqual(systemone_choice({"answers": {"k": "mittel"}}, "k", opts), "mittel")
        self.assertEqual(systemone_choice({"answers": {"k": {"value": "klein"}}}, "k", opts), "klein")
        self.assertEqual(systemone_choice({"answers": {"k": {"probabilities": {"gross": 0.9}}}}, "k", opts), "gross")
        with self.assertRaises(ValueError):
            systemone_choice({"answers": {}}, "k", opts)


class Resume(unittest.TestCase):
    def test_failed_lmstudio_download_is_continued(self):
        calls = []
        def h(req):
            calls.append(req.url.path)
            if req.url.path == "/api/v1/models/download":
                return httpx.Response(200, json={"job_id": f"job_{len(calls)}", "status": "downloading", "total_size_bytes": 100})
            return httpx.Response(200, json={"status": "failed", "total_size_bytes": 100, "downloaded_bytes": 40})
        orig = downloads.httpx.AsyncClient
        downloads.httpx.AsyncClient = lambda *a, **k: orig(transport=httpx.MockTransport(h))
        class E:
            class db:
                @staticmethod
                def log(*a): pass
            class bus:
                @staticmethod
                def publish(*a): pass
        downloads.JOBS.clear()
        try:
            j = asyncio.run(downloads.start(E, {"id": 1, "display_name": "PC"}, {"server_type": "lmstudio", "base_url": "http://pc:1234"}, "u/M-GGUF", "Q4_K_M", 1.0))
            asyncio.run(downloads.refresh(E))
            v = downloads.view()[0]
            self.assertEqual((v["status"], v["resumed"]), ("downloading", 1))
            for _ in range(downloads.RESUME_MAX + 1):
                asyncio.run(downloads.refresh(E))
            self.assertEqual(downloads.view()[0]["status"], "failed")                     # gives up after RESUME_MAX
        finally:
            downloads.httpx.AsyncClient = orig; downloads.JOBS.clear()
