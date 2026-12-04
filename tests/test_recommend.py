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

    def test_candidate_filters(self):
        self.assertIsNone(R.candidate({"id": "x/nomic-embed-text-GGUF", "gguf": {"total": 1e8}}))
        c = R.candidate({"id": "unsloth/Qwen3-Coder-30B-GGUF", "gguf": {"total": 30.5e9, "context_length": 262144}, "pipeline_tag": "text-generation", "lastModified": "2026-10-01T00:00:00Z"})
        self.assertEqual((c["name"], c["params_b"], c["coder"]), ("qwen3-coder-30b", 30.5, True))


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
                                            "coder": coder, "vision": False, "fits": [{"device": "PC", "device_id": 1, "ctx": 65536 if pb < 20 else 8192}]}
        out = R.rank_rules([mk("a/big", 27), mk("a/coder", 14, True), mk("a/tiny", 4), mk("a/mid", 9)])
        self.assertEqual(out["entwicklung"][0]["repo"], "a/coder")
        self.assertEqual(out["entscheidung"][0]["repo"], "a/tiny")
        self.assertNotIn("a/big", [r["repo"] for r in out["entscheidung"]])


    def test_repeated_stock_reasons_are_replaced_by_facts(self):
        from tests.test_api import make
        _, e, _ = make()
        cands = [{"repo": f"a/m{i}", "params_b": 8, "size_gb": 5, "updated": "2026-11-01", "downloads": 1, "coder": False, "vision": False, "fits": [{"device": "PC", "ctx": 32768}]} for i in range(3)]
        reply = '{"entwicklung":[{"nr":1,"grund":"Viel Kontext"}],"chat":[{"nr":2,"grund":"viel kontext"}],"entscheidung":[{"nr":3,"grund":"klein und flink"}]}'
        orig = R.ranker; R.ranker = lambda engine: "local-8b"
        def h(req):
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
        orig_client = httpx.AsyncClient
        R.httpx.AsyncClient = lambda *a, **k: orig_client(transport=httpx.MockTransport(h))
        try:
            out, model = asyncio.run(R.rank_llm(e, [], cands))
        finally:
            R.ranker = orig; R.httpx.AsyncClient = orig_client
        self.assertEqual(out["entwicklung"][0]["why"], "auf PC ca. 32k Kontext")
        self.assertEqual(out["entscheidung"][0]["why"], "klein und flink")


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

    def test_ranker_never_uses_a_model_that_could_leave_the_house(self):
        self.db.x("UPDATE endpoints SET status='online' WHERE id=?", (self.eid,))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (self.eid, "qwen3-32b"))
        self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (self.eid, "gemma-12b"))
        self.assertEqual(R.ranker(self.e), "qwen3-32b")
        self.db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('qwen3-32b','openrouter/x','lokal-sonst-extern',1)")
        self.assertEqual(R.ranker(self.e), "gemma-12b")


if __name__ == "__main__":
    unittest.main()
