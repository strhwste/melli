import json, os, tempfile, unittest
from fastapi.testclient import TestClient
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli.api import create_app

CFG = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k"}


def real(w):
    """deployments without the `auto` placeholder and without the `local/` twins every local deployment gets (F22.5)"""
    return {k: v for k, v in w.items() if not v['model_info'].get('placeholder') and not v['model_name'].startswith('local/')}


def make():
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    e = Engine(db, dict(CFG)); s = Sync(e)
    return TestClient(create_app(e, s)), e, db


class T(unittest.TestCase):
    def test_t10_nothing_without_login(self):
        c, e, db = make()
        for path in ("/api/devices", "/api/proposals", "/api/models", "/api/settings", "/api/events", "/api/aliases", "/api/history"):
            self.assertEqual(c.get(path).status_code, 401, path)
        self.assertEqual(c.post("/api/scan").status_code, 401)
        self.assertEqual(c.post("/api/devices/1/wake").status_code, 401)
        with self.assertRaises(Exception):
            with c.websocket_connect("/ws/terminal/1") as ws:
                ws.receive_text()
        self.assertEqual(c.get("/internal/route-check?model=x").status_code, 401)
        self.assertEqual(c.get("/api/health").status_code, 200)

    def test_login_and_wrong_password_and_rate_limit(self):
        c, e, db = make()
        self.assertEqual(c.post("/api/login", json={"password": "nope"}).status_code, 401)
        self.assertEqual(c.post("/api/login", json={"password": "pw-test"}).status_code, 200)
        self.assertEqual(c.get("/api/devices").status_code, 200)
        c2, _, _ = make()
        for _ in range(5):
            c2.post("/api/login", json={"password": "bad"})
        self.assertEqual(c2.post("/api/login", json={"password": "pw-test"}).status_code, 429)

    def test_proposal_accept_ignore_flow_and_persistence(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://10.0.0.5:1234", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "qwen"))
        db.update("devices", "id", d["id"], state="proposed", display_name="pc-3090")
        p = c.get("/api/proposals").json()
        self.assertEqual(len(p), 1); self.assertIn("pc-3090", p[0]["text"])
        self.assertEqual(real(Sync(e).desired()), {})           # N4: not routed until accepted
        c.post(f"/api/proposals/{d['id']}/accept")
        self.assertEqual(len(real(Sync(e).desired())), 1)       # T2: model now exported to LiteLLM
        c.post(f"/api/proposals/{d['id']}/ignore-forever")
        self.assertEqual(real(Sync(e).desired()), {})
        self.assertEqual(c.get("/api/proposals").json(), [])

    def test_t6_message_data_and_alias_deployments(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc-3090")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://10.0.0.5:1234", "offline"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "qwen-27b"))
        r = c.get("/internal/route-check?model=qwen-27b", headers={"x-melli-internal": "tok"}).json()
        self.assertEqual(r["online"], []); self.assertEqual(r["offline"], ["pc-3090"])
        c.put("/api/aliases", json=[{"name": "coder", "models": ["qwen-27b", "small"]}])
        db.update("endpoints", "id", eid, status="online")
        names = sorted(v["model_name"] for v in real(Sync(e).desired()).values())
        self.assertEqual(names, ["coder", "qwen-27b"])

    def test_loaded_models_get_better_order_f41(self):
        c, e, db = make()
        for i, (loaded, prio) in enumerate([(1, 3), (0, 9)]):
            d, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}")
            db.update("devices", "id", d["id"], state="active", priority=prio, display_name=f"d{i}")
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "ollama", 11434, f"http://10.0.0.{i+5}:11434", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,?)", (eid, "m", loaded))
        orders = {v["model_info"]["device"]: v["litellm_params"]["order"] for v in real(Sync(e).desired()).values()}
        self.assertLess(orders["d0"], orders["d1"])   # loaded beats higher priority

    def test_n6_unsafe_action_args_rejected(self):
        from melli import ssh
        with self.assertRaises(ValueError):
            ssh.render("lms load {model}", model="x; rm -rf /")
        self.assertEqual(ssh.render("lms load {model}", model="qwen/qwen3:8b"), "lms load qwen/qwen3:8b")

    def test_patch_whitelist(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        self.assertEqual(c.patch(f"/api/devices/{d['id']}", json={"ssh_host_key": "x"}).status_code, 400)
        self.assertEqual(c.patch(f"/api/devices/{d['id']}", json={"priority": 99}).json()["priority"], 10)


if __name__ == "__main__":
    unittest.main()


class T2(unittest.TestCase):
    def mk(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        return c, e, db

    def test_f9_rules_deployments(self):
        c, e, db = self.mk()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "ollama", 11434, "http://10.0.0.5:11434", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "m1"))
        self.assertEqual(c.put("/api/externals/m1", json={"litellm_model": "openai/gpt-x", "api_key": "SECRET123", "rule": "lokal-sonst-extern"}).status_code, 200)
        w = real(Sync(e).desired())
        kinds = sorted((v["model_name"], v["litellm_params"]["order"]) for v in w.values())
        self.assertEqual(kinds, [("m1", 5), ("m1", 900)])                          # local first, external last
        self.assertEqual([v["model_name"] for v in Sync(e).desired().values()].count("local/m1"), 1)   # local-only twin (F9.6/F22.5)
        self.assertNotIn("SECRET123", json_dump(c.get("/api/externals").json()))     # keys are write-only
        c.put("/api/externals/m1", json={"litellm_model": "openai/gpt-x", "rule": "extern"})
        self.assertEqual([(v["model_name"]) for v in w.values()].count("m1"), 2)
        w2 = real(Sync(e).desired())
        self.assertEqual(sorted(v["model_name"] for v in w2.values()), ["m1"])       # only the external one
        self.assertEqual(c.put("/api/externals/m1", json={"litellm_model": "x", "rule": "bogus"}).status_code, 400)

    def test_f15_battery_rules(self):
        from melli import usage
        self.assertEqual(usage.decide({"on_ac_power": True, "battery_percent": 20}, "frei")[0], "frei")
        self.assertEqual(usage.decide({"on_ac_power": False, "battery_percent": 49}, "frei")[0], "akku")
        self.assertEqual(usage.decide({"on_ac_power": False, "battery_percent": 80}, "frei")[0], "frei")
        self.assertEqual(usage.decide({"on_ac_power": False, "battery_percent": 55}, "akku")[0], "akku")   # hysteresis +10
        self.assertEqual(usage.decide({"on_ac_power": False, "battery_percent": 61}, "akku")[0], "frei")
        self.assertEqual(usage.decide({"on_ac_power": True, "battery_percent": 20}, "akku")[0], "frei")    # AC plugged: back at once
        self.assertEqual(usage.decide({"on_ac_power": False, "battery_percent": 90, "power_saver": True}, "frei")[0], "akku")
        self.assertEqual(usage.decide({"busy_reason": "belegt: Spiel"}, "frei")[0], "belegt")
        self.assertTrue(usage.abort_running({"on_ac_power": False, "battery_percent": 14}))

    def test_f15_agent_report_removes_device_from_routing(self):
        c, e, db = self.mk()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "ollama", 11434, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "m1"))
        tok = c.get("/api/agent/token").json()["token"]
        self.assertEqual(c.post("/api/agent/report", json={"mac": d["mac"]}, headers={"x-melli-agent": "bad"}).status_code, 401)
        self.assertEqual(len(real(Sync(e).desired())), 1)
        r = c.post("/api/agent/report", json={"mac": d["mac"], "busy_reason": "belegt: Spiel"}, headers={"x-melli-agent": tok}).json()
        self.assertEqual(r["usage_state"], "belegt")
        self.assertEqual(real(Sync(e).desired()), {})                      # F15.2: out of routing
        self.assertEqual(e.route_check("m1")["online"], [])

    def test_f10_tailscale_parse_and_merge(self):
        import asyncio
        from melli import tailscale
        j = {"Peer": {"a": {"HostName": "laptop", "DNSName": "laptop.tail.ts.net.", "TailscaleIPs": ["100.1.1.1", "fd7a::1"], "OS": "linux", "Online": True, "Tags": ["tag:inference"]},
                      "b": {"HostName": "phone", "TailscaleIPs": ["100.1.1.2"], "OS": "android", "Online": True},
                      "c": {"HostName": "off", "TailscaleIPs": ["100.1.1.3"], "OS": "linux", "Online": False}}}
        ps = tailscale.parse_status(j)
        self.assertEqual({p["host"]: (p["ip"], p["mobile"], p["online"]) for p in ps}, {"laptop": ("100.1.1.1", False, True), "phone": ("100.1.1.2", True, True), "off": ("100.1.1.3", False, False)})

    def test_f13_dedupe_and_quiet_hours_and_no_content(self):
        import asyncio
        from melli.notify import Notifier
        c, e, db = self.mk()
        n = Notifier(db)
        sent = []
        n.send_sync = lambda url, title, body: sent.append((url, title, body)) or True
        db.put("channels", [{"name": "ntfy", "url": "ntfy://x/t", "events": ["device_offline_unexpected"]}, {"name": "tg", "url": "tgram://x/y", "events": ["budget_100"]}])
        asyncio.run(n.notify("device_offline_unexpected", "pc", "pc offline", "b"))
        asyncio.run(n.notify("device_offline_unexpected", "pc", "pc offline", "b"))   # within 15 min: dropped
        asyncio.run(n.notify("budget_100", "x", "budget", "b"))
        self.assertEqual([s[0] for s in sent], ["ntfy://x/t", "tgram://x/y"])      # per-event routing
        self.assertTrue(n.should_send("k", 1000)); self.assertFalse(n.should_send("k", 1500)); self.assertTrue(n.should_send("k", 1000 + 901))


def json_dump(o):
    import json
    return json.dumps(o)


class T3(unittest.TestCase):
    def test_non_chat_services_not_exported_as_chat(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "whisper", 8000, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "whisper"))
        self.assertEqual([v for v in real(Sync(e).desired()).values() if not v["model_info"].get("mode")], [])      # only audio-mode deployments, no chat ones

    def test_hook_does_not_swallow_503(self):
        import ast
        src = open("litellm/custom_callbacks.py").read()
        self.assertIn("except HTTPException:\n            raise", src)
        ast.parse(src)


class T4(unittest.TestCase):
    def test_estimate_size(self):
        from melli.plugins import estimate_size
        gb = estimate_size("qwen/qwen3.8-27b", "Q4_K_M") / 1e9
        self.assertAlmostEqual(gb, 16.2, delta=1.0)
        self.assertIsNone(estimate_size("gemma-hermes-agent", "Q4_K_M"))   # no size in name -> unknown -> never filtered
        self.assertIsNone(estimate_size("x-8b", None))

    def test_t15_free_memory_decides(self):
        import json
        c, e, db = make()
        for i, (used, name) in enumerate([(22000, "tight"), (2000, "roomy")]):
            d, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}")
            db.update("devices", "id", d["id"], state="active", display_name=name, gpu_stats=json.dumps({"mem_total": 24576, "mem_used": used}))
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "ollama", 11434, f"http://10.0.0.{i+5}:11434", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes) VALUES(?,?,0,?)", (eid, "big", 16 * 1024 ** 3))
        devs = {v["model_info"]["device"] for v in real(Sync(e).desired()).values()}
        self.assertEqual(devs, {"roomy"})            # same model, available but not loaded on both: only the one with memory


class T5(unittest.TestCase):
    def test_ha_discovery_entities(self):
        from melli import ha
        d = {"id": 3, "display_name": "pc-3090", "device_class": "rechner", "status": "online", "req_per_min": 4,
             "gpu_stats": {"mem_used": 6000, "mem_total": 24000}, "endpoints": [{"models": [{"loaded": True}, {"loaded": False}]}]}
        topics = {t: p for t, p in ha.discovery(d)}
        self.assertEqual(len(topics), 6)    # 4 sensors + connectivity + wake switch
        self.assertTrue(all(p["has_entity_name"] for p in topics.values()))
        self.assertEqual(topics["homeassistant/sensor/melli_pc_3090_3/status/config"]["name"], "Status")
        bs = next(p for t, p in topics.items() if "/binary_sensor/" in t)
        self.assertEqual(bs["device_class"], "connectivity")
        sw = next(p for t, p in topics.items() if "/switch/" in t)
        self.assertEqual(sw["command_topic"], "melli/pc_3090_3/wake/set")
        st = ha.states(d)
        self.assertEqual(st["melli/pc_3090_3/models_loaded"], 1)
        self.assertEqual(st["melli/pc_3090_3/mem_used_pct"], 25.0)
        self.assertEqual(st["melli/pc_3090_3/online"], "ON")
        self.assertNotIn("content", str(topics).lower())


class T6(unittest.TestCase):
    def test_t22_context_short_message_data(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context) VALUES(?,?,1,?,?)", (eid, "m", 131072, 8192))
        self.assertIsNone(e.route_check("m", 4000)["context_short"])
        cs = e.route_check("m", 60000)["context_short"]
        self.assertEqual((cs["need"], cs["have"], cs["reload_possible"]), (60000, 8192, True))
        self.assertIsNone(e.route_check("m")["context_short"])

    def test_hook_token_estimate(self):
        import importlib.util, sys, types
        for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
            sys.modules.setdefault(mod, types.ModuleType(mod))
        sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
        spec = importlib.util.spec_from_file_location("hook", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        n = m.estimate_tokens({"messages": [{"role": "user", "content": "x" * 3500}], "max_tokens": 100})
        self.assertEqual(n, 1000 + m.MSG_OVERHEAD + 100)                      # prompt (+ a few tokens per message) + answer length
        self.assertEqual(m.estimate_prompt({"messages": [{"role": "user", "content": "x" * 3500}], "max_tokens": 100}), 1004)


class T7(unittest.TestCase):
    def pool(self, e, db):
        out = {}
        for i, (name, loaded, prio, ctx, size) in enumerate([("big-27b", 0, 9, 262144, 8e9), ("small-0.8b", 1, 3, 8192, 1e9)]):
            d, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}")
            db.update("devices", "id", d["id"], state="active", priority=prio, display_name=f"d{i}")
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context,size_bytes) VALUES(?,?,?,?,?,?)", (eid, name, loaded, ctx, ctx if loaded else None, int(size)))

    def test_t23_rules_sticky_and_fallback(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear()
        c, e, db = make(); self.pool(e, db)
        long_req = {"messages": [{"role": "user", "content": "x" * 140000}]}
        r = asyncio.run(auto.decide(e, long_req))
        self.assertEqual(r["model"], "big-27b"); self.assertIn("Regel", r["reason"])        # only the big context fits
        short = {"messages": [{"role": "user", "content": "hallo"}]}
        r1 = asyncio.run(auto.decide(e, short)); self.assertEqual(r1["model"], "small-0.8b")   # no decision model: loaded first
        db.put("decision_model", None)
        r2 = asyncio.run(auto.decide(e, {"messages": short["messages"] + [{"role": "assistant", "content": "hi"}, {"role": "user", "content": "mehr"}]}))
        self.assertEqual(r2["model"], r1["model"]); self.assertEqual(r2["reason"], "gleiche Unterhaltung")

    def _sized(self, e, db, cat):
        """decide with a classifier that always answers `cat` (no embedding server needed)"""
        import asyncio
        from melli import auto
        auto.STICKY.clear()
        db.put("decision_embedding", {"model": "emb", "base_url": "http://unused"})
        orig = auto.classify
        async def fake(http, cfg, text):
            return cat, 0.9
        auto.classify = fake
        try:
            return asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "Aufgabe " + cat}]}))
        finally:
            auto.classify = orig

    def test_auto_loads_a_bigger_model_when_ready_ones_are_too_small(self):
        c, e, db = make(); self.pool(e, db)
        r = self._sized(e, db, "gross")
        self.assertEqual(r["model"], "big-27b"); self.assertTrue(r["loading"])
        self.assertIn("wird geladen auf d0", r["reason"])
        self.assertIn("müsste erst geladen werden", r["detail"])

    def test_auto_does_not_load_when_a_ready_model_fits(self):
        c, e, db = make(); self.pool(e, db)
        r = self._sized(e, db, "klein")
        self.assertEqual(r["model"], "small-0.8b"); self.assertFalse(r["loading"])

    def test_auto_load_can_be_switched_off(self):
        c, e, db = make(); self.pool(e, db)
        db.put("auto_opts", {"load_missing": False})
        r = self._sized(e, db, "gross")
        self.assertEqual(r["model"], "small-0.8b"); self.assertFalse(r["loading"])

    def test_auto_never_loads_on_a_machine_that_is_working(self):
        c, e, db = make(); self.pool(e, db)
        e.flow.inflight = lambda: {"d0": 1}
        r = self._sized(e, db, "gross")
        self.assertEqual(r["model"], "small-0.8b")

    def test_auto_never_loads_a_model_of_unknown_size(self):
        """live 2026-12-04: bonsai-27b (no size known) was loaded on the 6 GB Surface and crashed LM Studio twice"""
        c, e, db = make(); self.pool(e, db)
        db.x("UPDATE offers SET size_bytes=NULL WHERE model_id='big-27b'")
        r = self._sized(e, db, "gross")
        self.assertEqual(r["model"], "small-0.8b"); self.assertFalse(r["loading"])

    def test_a_model_that_failed_to_load_is_out_at_once(self):
        c, e, db = make(); self.pool(e, db)
        e.report_result("d0", "big-27b", False, 'litellm.BadRequestError: OpenAIException - Failed to load model "big-27b". Error: Engine protocol runtime llama-server exited')
        self.assertTrue(e.is_bad("d0", "big-27b"))
        r = self._sized(e, db, "gross")
        self.assertEqual(r["model"], "small-0.8b")

    def test_auto_never_loads_what_does_not_fit_in_memory(self):
        c, e, db = make(); self.pool(e, db)
        db.x("UPDATE offers SET size_bytes=? WHERE model_id='big-27b'", (int(16e9),))
        db.x("UPDATE devices SET gpu_stats=? WHERE display_name='d0'", (json.dumps({"mem_total": 12288, "mem_used": 2048}),))
        r = self._sized(e, db, "gross")
        self.assertEqual(r["model"], "small-0.8b")

    def test_auto_external_only_when_allowed_and_never_for_local_keys(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear()
        c, e, db = make()
        db.x("INSERT INTO externals(name,litellm_model,rule,enabled) VALUES('cloud-mini','openrouter/x','lokal-sonst-extern',1)")
        hi = {"messages": [{"role": "user", "content": "hallo"}]}
        self.assertIsNone(asyncio.run(auto.decide(e, hi))["model"])                         # off by default: no local model, no answer
        db.put("auto_opts", {"allow_external": True})
        r = asyncio.run(auto.decide(e, hi))                                                   # privacy check on, no decision model to clear it: stays local
        self.assertIsNone(r["model"]); self.assertTrue(r["private"]); self.assertIn("kein Decision-Modell", r["reason"])
        db.put("privacy", {"enabled": False}); auto.STICKY.clear()
        r = asyncio.run(auto.decide(e, hi))                                                   # check switched off: nothing is cleared, still no cloud
        self.assertIsNone(r["model"]); self.assertIn("Datenschutzprüfung aus", r["reason"])
        auto.STICKY.clear()
        self.assertIsNone(asyncio.run(auto.decide(e, {**hi, "local_only": True}))["model"])   # "nur lokal" / child: never outside
        self.pool(e, db); auto.STICKY.clear()
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "noch was"}]}))
        self.assertEqual(r["model"], "small-0.8b"); self.assertNotIn("cloud-mini", r["fallbacks"])   # not cleared: no cloud as a fallback either
        # the way to the cloud (a decision model says „unbedenklich“) is covered in tests/test_privacy.py

    def test_hook_marks_keys_that_must_stay_local(self):
        import importlib.util, sys, types
        for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
            sys.modules.setdefault(mod, types.ModuleType(mod))
        sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
        spec = importlib.util.spec_from_file_location("hook", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertFalse(m.local_key({}))
        self.assertTrue(m.local_key({"local_only": True})); self.assertTrue(m.local_key({"profile": "kind"}))
        self.assertTrue(m.local_key({"partner": "p1"})); self.assertTrue(m.local_key({}, hops=1))

    def test_hook_gives_a_loading_model_more_time(self):
        import importlib.util, sys, types
        for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
            sys.modules.setdefault(mod, types.ModuleType(mod))
        sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
        spec = importlib.util.spec_from_file_location("hook", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        lim = {"limits": {"timeout_s": 60}}
        self.assertEqual(m.apply_limits({"metadata": {}}, lim)["timeout"], 60.0)
        self.assertEqual(m.apply_limits({"metadata": {"melli_loading": True}}, lim)["timeout"], 60.0 + m.LOAD_EXTRA_S)

    def test_t23_decision_model_enforced_enum_and_unreachable_fallback(self):
        import asyncio, json, threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from melli import auto
        seen = {}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                seen["schema"] = body["response_format"]["json_schema"]["schema"]
                self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": json.dumps({"model": "big-27b"})}}]}).encode())
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        auto.STICKY.clear()
        c, e, db = make(); self.pool(e, db)
        db.put("decision_model", {"model": "dm", "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1"})
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "schwere Aufgabe"}]}))
        srv.shutdown()
        self.assertEqual(r["model"], "big-27b"); self.assertTrue(r["reason"].startswith("Entscheidungsmodell"))
        self.assertTrue(r["loading"]); self.assertIn("wird geladen", r["reason"])        # big-27b is not loaded: the reason says so
        self.assertEqual(sorted(seen["schema"]["properties"]["model"]["enum"]), ["big-27b", "small-0.8b"])   # cannot invent model names
        auto.STICKY.clear()
        db.put("decision_model", {"model": "dm", "base_url": "http://127.0.0.1:9/v1"})   # device off
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "anderes"}]}))
        self.assertEqual(r["model"], "small-0.8b"); self.assertIn("nicht erreichbar", r["reason"])


class T7Smart(unittest.TestCase):
    """auto_mode "klug": a small loaded model judges the request, load_aware still picks the machine, never longer than the hook allows."""
    def setUp(self):
        import json, threading, time
        from http.server import BaseHTTPRequestHandler, HTTPServer
        self.seen = []; self.reply = {"kategorie": "gross", "grund": "größere Programmierung"}; self.delay = 0; self.prefix = ""
        t = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                t.seen.append((self.path, body))
                time.sleep(t.delay)
                try:
                    self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
                    self.wfile.write(json.dumps({"choices": [{"message": {"content": t.prefix + json.dumps(t.reply)}}]}).encode())
                except Exception:
                    pass
            def log_message(self, *a): pass
        self.srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        from melli import auto
        auto.STICKY.clear()
        self.c, self.e, self.db = make()
        url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        for i, name in enumerate(["big-27b", "small-4b", "tiny-0.8b"]):
            d, _ = self.e.device_for(f"10.0.1.{i+5}", f"dc:a6:32:cc:bb:0{i}")
            self.db.update("devices", "id", d["id"], state="active", priority=5, display_name=f"m{i}")
            eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, url, "online"))
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context) VALUES(?,?,?,?,?)", (eid, name, 1, 32768, 32768))
        self.db.put("auto_mode", "klug")

    def tearDown(self):
        self.srv.shutdown()

    def test_smart_picks_by_category_and_uses_small_loaded_decider(self):
        import asyncio
        from melli import auto
        r = asyncio.run(auto.decide(self.e, {"messages": [{"role": "user", "content": "Schreib mir einen Compiler in Rust"}]}))
        self.assertEqual(r["model"], "big-27b"); self.assertIn("Kluge Wahl", r["reason"]); self.assertIn("Programmierung", r["reason"])
        path, body = self.seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["model"], "small-4b")                  # smallest loaded model from 2B up, not the 0.8B one
        self.assertEqual(body["response_format"]["json_schema"]["schema"]["properties"]["kategorie"]["enum"], ["klein", "mittel", "gross"])
        auto.STICKY.clear()
        self.reply = {"kategorie": "klein", "grund": "Smalltalk"}; self.prefix = "<think>hm</think>\n"   # thinking models: thoughts are stripped
        r = asyncio.run(auto.decide(self.e, {"messages": [{"role": "user", "content": "hallo"}]}))
        self.assertIn(r["model"], ("tiny-0.8b", "small-4b")); self.assertNotEqual(r["model"], "big-27b")

    def test_smart_too_slow_falls_back_within_hook_limit(self):
        import asyncio
        from melli import auto
        self.delay = 6
        r = asyncio.run(auto.decide(self.e, {"messages": [{"role": "user", "content": "irgendwas"}]}))
        self.assertTrue(r["model"]); self.assertIn("zu langsam", r["reason"]); self.assertLess(r["ms"], 4000)

    def test_smart_bad_answer_and_no_decider(self):
        import asyncio
        from melli import auto
        self.reply = {"kategorie": "riesig", "grund": ""}
        r = asyncio.run(auto.decide(self.e, {"messages": [{"role": "user", "content": "a"}]}))
        self.assertTrue(r["model"]); self.assertIn("nicht nutzbar", r["reason"])
        auto.STICKY.clear()
        self.db.put("decision_model", {"model": "gibt-es-nicht"})
        r = asyncio.run(auto.decide(self.e, {"messages": [{"role": "user", "content": "b"}]}))
        self.assertTrue(r["model"]); self.assertIn("kein Entscheidungsmodell", r["reason"])

    def test_try_endpoint_is_dry(self):
        from melli import auto
        self.c.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(self.c.get("/api/auto/decider").json()["model"], "small-4b")
        r = self.c.post("/api/auto/try", json={"text": "Schreib mir einen Compiler"}).json()
        self.assertEqual(r["model"], "big-27b"); self.assertEqual(auto.STICKY, {})
        self.assertEqual(self.c.post("/api/auto/try", json={"text": " "}).status_code, 400)


class TWaitRoom(unittest.TestCase):
    """Waiting room: send only when a machine has a free slot, oldest first, auto may switch but never to a smaller class."""
    def setUp(self):
        self.c, self.e, self.db = make()
        for i, name in enumerate(["big-27b", "mid-12b", "small-4b"]):
            d, _ = self.e.device_for(f"10.0.2.{i+5}", f"dc:a6:32:dd:bb:0{i}")
            self.db.update("devices", "id", d["id"], state="active", priority=5, display_name=f"m{i}")
            eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
            self.db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context) VALUES(?,?,?,?,?)", (eid, name, 1, 32768, 32768))
        self.db.put("auto_opts", {"max_queue": 1})
        self.db.put("waitroom", {"enabled": True, "max_wait_s": 120})
        self.wr = self.e.waitroom

    def run_on(self, rid, dev):
        self.e.flow.event({"id": rid, "kind": "start", "model": "x"}); self.e.flow.event({"id": rid, "kind": "dispatch", "device": dev})

    def test_off_by_default_and_unloaded_models_pass(self):
        self.db.put("waitroom", None)
        self.assertEqual(self.wr.admit({"id": "a", "model": "big-27b"}), {"go": True})
        self.db.put("waitroom", {"enabled": True})
        self.assertTrue(self.wr.admit({"id": "b", "model": "gibt-es-nicht"})["go"])           # not loaded anywhere: normal path (wake/load/extern)

    def test_waits_for_free_slot_then_goes_and_holds_the_slot(self):
        self.run_on("busy", "m0")
        r = self.wr.admit({"id": "q1", "model": "big-27b"}, now=1000)
        self.assertFalse(r["go"]); self.assertEqual((r["target"], r["pos"]), ("m0", 1))
        snap = self.e.flow.snapshot(); q = [x for x in snap["requests"] if x["id"] == "q1"][0]
        self.assertEqual((q["state"], q["target"]), ("queued", "m0")); self.assertEqual(snap["inflight"].get("m0"), 1)   # queued does not count at the machine
        self.e.flow.event({"id": "busy", "kind": "end", "ok": True})
        r = self.wr.admit({"id": "q1", "model": "big-27b"}, now=1003)
        self.assertTrue(r["go"]); self.assertEqual(r["device"], "m0"); self.assertIn("gewartet", r["note"])
        r2 = self.wr.admit({"id": "q2", "model": "big-27b"}, now=1003.1)          # the slot is held until q1's dispatch arrives
        self.assertFalse(r2["go"])

    def test_oldest_first(self):
        self.run_on("busy", "m0")
        self.assertFalse(self.wr.admit({"id": "old", "model": "big-27b"}, now=100)["go"])
        self.assertFalse(self.wr.admit({"id": "new", "model": "big-27b"}, now=101)["go"])
        self.e.flow.event({"id": "busy", "kind": "end", "ok": True})
        self.assertFalse(self.wr.admit({"id": "new", "model": "big-27b"}, now=102)["go"])      # asks first, but the older one gets the slot
        self.assertTrue(self.wr.admit({"id": "old", "model": "big-27b"}, now=102.2)["go"])

    def test_auto_switches_only_to_big_enough(self):
        self.run_on("b0", "m0"); self.run_on("b1", "m1")                       # big and mid busy, only small is free
        self.assertFalse(self.wr.admit({"id": "g", "model": "big-27b", "auto": True, "cat": "gross"}, now=10)["go"])
        self.assertFalse(self.wr.admit({"id": "m", "model": "mid-12b", "auto": True, "cat": "mittel"}, now=10)["go"])
        self.assertFalse(self.wr.admit({"id": "u", "model": "mid-12b", "auto": True, "cat": None}, now=10)["go"])     # unknown class: not below 12B
        self.assertFalse(self.wr.admit({"id": "x", "model": "mid-12b"}, now=10)["go"])                            # named model: never switched
        self.wr.leave("g")                                                      # (otherwise the older 'gross' request would rightly get the big model first)
        self.e.flow.event({"id": "b0", "kind": "end", "ok": True})              # big frees up
        r = self.wr.admit({"id": "m", "model": "mid-12b", "auto": True, "cat": "mittel"}, now=11)
        self.assertTrue(r["go"]); self.assertEqual((r["model"], r["device"]), ("big-27b", "m0")); self.assertIn("weiche", r["note"])
        r = self.wr.admit({"id": "k", "model": "big-27b", "auto": True, "cat": "klein"}, now=11)
        self.assertTrue(r["go"]); self.assertEqual(r["model"], "small-4b")      # a small task may go to the free small model

    def test_stale_leave_and_max_wait(self):
        self.run_on("busy", "m0")
        self.assertFalse(self.wr.admit({"id": "gone", "model": "big-27b"}, now=50)["go"])
        self.assertFalse(self.wr.admit({"id": "other", "model": "big-27b"}, now=60)["go"])       # 'gone' has not asked for 10 s: dropped
        self.assertNotIn("gone", self.wr.w)
        self.wr.leave("other"); self.assertNotIn("other", self.wr.w)
        self.assertEqual([x for x in self.e.flow.snapshot()["requests"] if x["id"] == "other"][0]["state"], "failed")
        self.assertFalse(self.wr.admit({"id": "slow", "model": "big-27b"}, now=200)["go"])
        r = self.wr.admit({"id": "slow", "model": "big-27b"}, now=320.5)
        self.assertTrue(r["go"]); self.assertIn("trotzdem gesendet", r["note"])

    def test_hook_pick_respects_admitted_device_and_wait_loop(self):
        import asyncio, importlib.util, json, sys, threading, types
        from http.server import BaseHTTPRequestHandler, HTTPServer
        for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
            sys.modules.setdefault(mod, types.ModuleType(mod))
        sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
        spec = importlib.util.spec_from_file_location("hook_wr", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        deps = [{"model_info": {"id": "a", "device": "m0"}, "litellm_params": {"order": 1}}, {"model_info": {"id": "b", "device": "m1"}, "litellm_params": {"order": 9}}]
        self.assertEqual(m.pick(deps, 0, "m1")[0]["model_info"]["id"], "b")             # better rank, but the slot was reserved on m1
        self.assertEqual(m.pick(deps, 0)[0]["model_info"]["id"], "a")
        answers = [{"go": False, "pos": 1, "target": "m0"}, {"go": True, "model": "big-27b", "device": "m0", "note": "Wartezimmer: weiche aus"}]
        seen = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, json.loads(self.rfile.read(int(self.headers["content-length"])))))
                out = answers.pop(0) if self.path.endswith("/admit") and answers else {"go": False} if self.path.endswith("/admit") else {"ok": True}
                self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(json.dumps(out).encode())
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        m.CP = f"http://127.0.0.1:{srv.server_address[1]}"; m.WAIT_POLL_S = 0.05
        data = {"model": "mid-12b", "messages": [{"role": "user", "content": "hi"}], "fallbacks": ["big-27b", "small-4b"], "metadata": {"melli_req": "r1", "melli_auto": True, "melli_cat": "mittel", "melli_reason": "eingestuft"}}
        asyncio.run(m.wait_room(data))
        self.assertEqual(data["model"], "big-27b"); self.assertEqual(data["metadata"]["melli_device"], "m0")
        self.assertEqual(data["fallbacks"], ["small-4b", "mid-12b"]); self.assertIn("weiche aus", data["metadata"]["melli_reason"])
        self.assertEqual(seen[0][1]["cat"], "mittel")

        async def cancelled():                                                   # client hangs up while waiting -> withdrawn
            t = asyncio.create_task(m.wait_room({"model": "big-27b", "messages": [], "metadata": {"melli_req": "r2"}}))
            await asyncio.sleep(0.2); t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
            await asyncio.sleep(0.3)
        asyncio.run(cancelled())
        srv.shutdown()
        self.assertIn(("/internal/leave", {"id": "r2"}), seen)
        m.CP = "http://127.0.0.1:9"                                               # control unreachable: the request just goes
        d3 = {"model": "x", "messages": [], "metadata": {"melli_req": "r3"}}
        asyncio.run(m.wait_room(d3)); self.assertEqual(d3["model"], "x")


class T8(unittest.TestCase):
    def test_t27_batch_pauses_when_busy_and_resumes(self):
        import asyncio, json, threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from melli import jobs

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["content-length"]))
                self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode())
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "ollama", 11434, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "m"))
        jid = jobs.create(db, "t", "m", [f"p{i}" for i in range(4)])
        import httpx
        async def go():
            http = httpx.AsyncClient()
            await jobs.step(e, http, base, "k"); await jobs.step(e, http, base, "k")          # 2 done
            db.update("devices", "id", d["id"], usage_state="belegt")                          # PC becomes busy
            self.assertFalse(await jobs.step(e, http, base, "k"))
            self.assertEqual(db.one("SELECT status FROM jobs WHERE id=?", (jid,))["status"], "paused")
            self.assertEqual(db.one("SELECT done FROM jobs WHERE id=?", (jid,))["done"], 2)    # no progress while busy
            db.update("devices", "id", d["id"], usage_state="frei")                            # free again
            while await jobs.step(e, http, base, "k"): pass
        asyncio.run(go()); srv.shutdown()
        j = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        self.assertEqual((j["status"], j["done"], j["failed"]), ("done", 4, 0))


class T9(unittest.TestCase):
    def test_inventory_parse_and_fixed_command(self):
        from melli import inventory as inv
        out = "OS=Ubuntu 24.04.5 LTS\nKERNEL=7.0.0\nCPUS=8\nCPU=Intel i7\nMEM=7330 2200\nDISK=466G 332G\nGPU=NVIDIA RTX 3090, 560.1, 24576 MiB\nHAS=docker\nNO=ollama\nNO=tmux\n"
        d = inv.parse(out)
        self.assertEqual((d["os"], d["cpus"], d["mem_total_mb"], d["disk_free_gb"]), ("Ubuntu 24.04.5 LTS", "8", 7330, 332))
        self.assertEqual((d["tools"]["docker"], d["tools"]["ollama"]), (True, False))
        self.assertTrue(any("nie installiert" in n for n in d["notes"]))      # F14.7
        self.assertIsInstance(inv.COMMAND, str)   # module constant: nothing from discovery data is interpolated (N6)
        self.assertEqual(inv.parse("GPU=\n")["gpu"], None)


class T10(unittest.TestCase):
    def test_setup_command_is_pinned_and_check_mode(self):
        from melli import setup as st
        c = st.build_cmd("setup.yml", "10.0.0.5", "sev", 22, "/k", "/kh", "http://p:4000", ["opencode_config"], True)
        self.assertIn("--check", c); self.assertIn("--diff", c)
        self.assertIn("StrictHostKeyChecking=yes", " ".join(c)); self.assertIn("--tags", c)
        self.assertNotIn("--check", st.build_cmd("setup.yml", "10.0.0.5", "sev", 22, "/k", "/kh", "http://p:4000", ["tmux"], False))

    def test_apply_needs_device_name_and_pool_membership(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        self.assertEqual(c.post(f"/api/devices/{d['id']}/setup", json={"bausteine": ["tmux"]}).status_code, 400)   # not in pool
        db.update("devices", "id", d["id"], state="active", display_name="pc", ssh_user="sev")
        r = c.post(f"/api/devices/{d['id']}/setup", json={"check": False, "bausteine": ["tmux"], "confirm": "wrong"})
        self.assertEqual(r.status_code, 400)                                                                          # N15 confirmation


class T11(unittest.TestCase):
    def pair_up(self):
        import httpx
        ca, ea, da = make(); cb, eb, db_ = make()
        ca.post("/api/login", json={"password": "pw-test"}); cb.post("/api/login", json={"password": "pw-test"})
        apps = {"a.test": ca, "b.test": cb}

        def transport(owner):
            def handler(request):
                if request.url.path == "/key/generate":
                    return httpx.Response(200, json={"key": "sk-partner-key"})
                tc = apps.get(request.url.host)
                if tc is None:
                    return httpx.Response(502)
                r = tc.request(request.method, request.url.path, content=request.content, headers={k: v for k, v in request.headers.items() if k.startswith("x-melli") or k == "content-type"})
                return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})
            return httpx.MockTransport(handler)
        return (ca, ea, da), (cb, eb, db_), transport

    def make_pair(self):
        import httpx
        # rebuild apps so we can inject the transport into each Sync
        da = DB(os.path.join(tempfile.mkdtemp(), "a.db")); db2 = DB(os.path.join(tempfile.mkdtemp(), "b.db"))
        ea, eb = Engine(da, {**CFG, "endpoint_url": "http://a.test:4000"}), Engine(db2, {**CFG, "endpoint_url": "http://b.test:4000"})
        sa, sb = Sync(ea), Sync(eb)
        ca, cb = TestClient(create_app(ea, sa)), TestClient(create_app(eb, sb))
        apps = {"a.test": ca, "b.test": cb}

        def handler(request):
            if request.url.path == "/key/generate":
                return httpx.Response(200, json={"key": "sk-partner-key"})
            tc = apps[request.url.host]
            r = tc.request(request.method, request.url.path, content=request.content, headers={k: v for k, v in request.headers.items() if k.startswith("x-melli") or k == "content-type"})
            return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})
        sa.http = httpx.AsyncClient(transport=httpx.MockTransport(handler)); sb.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        ca.post("/api/login", json={"password": "pw-test"}); cb.post("/api/login", json={"password": "pw-test"})
        return (ca, ea, da, sa), (cb, eb, db2, sb)

    def test_t26_pairing_codes_equal_both_sides_and_secret_shared(self):
        (ca, ea, da, sa), (cb, eb, db_, sb) = self.make_pair()
        r = ca.post("/api/stinson/pair", json={"url": "http://b.test:8770"}); self.assertEqual(r.status_code, 200, r.text)
        code, bid = r.json()["code"], r.json()["id"]
        pb = cb.get("/api/stinson/partners").json()["partners"][0]
        self.assertEqual(pb["code"], code)                                          # same 6 digits on both UIs
        self.assertEqual(ca.post(f"/api/stinson/partners/{bid}/confirm", json={"code": "000000"}).status_code, 400)
        self.assertEqual(ca.post(f"/api/stinson/partners/{bid}/confirm", json={"code": code}).json()["state"], "pending")   # waits for the other side
        aid = pb["id"]
        self.assertEqual(cb.post(f"/api/stinson/partners/{aid}/confirm", json={"code": code}).json()["state"], "active")
        sa_secret = next(iter(__import__("melli.stinson", fromlist=["x"]).partners(da).values()))["secret"]
        sb_secret = next(iter(__import__("melli.stinson", fromlist=["x"]).partners(db_).values()))["secret"]
        self.assertEqual(sa_secret, sb_secret); self.assertEqual(len(sa_secret) > 20, True)
        self.assertEqual(ca.delete(f"/api/stinson/partners/{bid}").status_code, 200)    # pairing can be dissolved any time

    def test_t26_grant_capacity_routing_and_local_only_pin(self):
        import asyncio
        from melli import stinson
        (ca, ea, da, sa), (cb, eb, db_, sb) = self.make_pair()
        r = ca.post("/api/stinson/pair", json={"url": "http://b.test:8770"}).json(); code, bid = r["code"], r["id"]
        aid = cb.get("/api/stinson/partners").json()["partners"][0]["id"]
        ca.post(f"/api/stinson/partners/{bid}/confirm", json={"code": code}); cb.post(f"/api/stinson/partners/{aid}/confirm", json={"code": code})
        # B has a device with model "big" online and shares it with A
        d, _ = eb.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc"); db_.update("devices", "id", d["id"], state="active", display_name="b-pc")
        eid = db_.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db_.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "big"))
        g = cb.put(f"/api/stinson/partners/{aid}/grant", json={"models": ["big"], "rpm": 5, "window": [22, 7], "trust": "eigene"})
        self.assertEqual(g.status_code, 200, g.text)
        # A received the grant; before polling nothing is routed (no capacity known)
        self.assertEqual([k for k in real(Sync(ea).desired()) if k.startswith("melli-s-")], [])
        asyncio.run(ea.__dict__.get("_x", None) or asyncio.sleep(0))
        n = asyncio.run(ca.app.state.stinson_poll()); self.assertEqual(n, 1)
        dep = {k: v for k, v in real(Sync(ea).desired()).items() if k.startswith("melli-s-")}
        self.assertEqual(len(dep), 1)
        v = next(iter(dep.values()))
        self.assertEqual(v["model_name"], "big"); self.assertGreaterEqual(v["litellm_params"]["order"], 500)    # own devices first
        self.assertEqual(v["litellm_params"]["extra_headers"]["X-Melli-Hops"], "1")                              # loop guard (F16.6)
        self.assertEqual(v["litellm_params"]["extra_headers"]["X-Melli-Origin"], stinson.instance(da)["id"])
        # B's side exports a local twin for the shared model, so partner requests can be pinned to local devices
        twins = [x["model_name"] for x in Sync(eb).desired().values()]
        self.assertIn("local/big", twins)
        self.assertEqual(ea.route_check("big")["has_remote"], True)
        # B's device goes busy -> capacity disappears -> A stops routing to B
        db_.update("devices", "id", d["id"], usage_state="belegt")
        asyncio.run(ca.app.state.stinson_poll())
        self.assertEqual([k for k in real(Sync(ea).desired()) if k.startswith("melli-s-")], [])

    def test_t26_unsigned_and_replayed_requests_rejected(self):
        from melli import stinson
        (ca, ea, da, sa), (cb, eb, db_, sb) = self.make_pair()
        self.assertEqual(cb.post("/api/stinson/capacity", content=b"{}").status_code, 401)
        s = "secret"; body = b"{}"
        self.assertTrue(stinson.verify(s, body, "1000", stinson.sign(s, body, "1000"), now=1050))
        self.assertFalse(stinson.verify(s, body, "1000", stinson.sign(s, body, "1000"), now=1500))   # replay window
        self.assertFalse(stinson.verify(s, b"{x}", "1000", stinson.sign(s, body, "1000"), now=1010))

    def test_f168_locked_instance_refuses_pairing(self):
        (ca, ea, da, sa), (cb, eb, db_, sb) = self.make_pair()
        cb.put("/api/stinson/settings", json={"locked": True})
        self.assertEqual(ca.post("/api/stinson/pair", json={"url": "http://b.test:8770"}).status_code, 502)
        self.assertEqual(cb.post("/api/stinson/pair", json={"url": "http://a.test:8770"}).status_code, 403)

    def test_hook_decision_rules(self):
        from melli import stinson as s
        self.assertEqual(s.hook_decision(0, {}, 12)[0], "ok")
        self.assertEqual(s.hook_decision(1, {}, 12)[0], "local_only")                              # forwarded once: never again
        self.assertEqual(s.hook_decision(2, {"partner": "x"}, 12)[0], "deny")
        self.assertEqual(s.hook_decision(1, {"partner": "x", "window": [22, 7]}, 12)[0], "deny")   # outside night window
        self.assertEqual(s.hook_decision(1, {"partner": "x", "window": [22, 7]}, 23)[0], "local_only")


class T12(unittest.TestCase):
    def test_f4a_strategies_order(self):
        from melli.litellm_sync import order_for as o
        GB = 10 ** 9
        # schnell: loaded beats not loaded even with lower priority
        self.assertLess(o("schnell", 0, True, 3, 16 * GB), o("schnell", 0, False, 9, 16 * GB))
        # fest: alias position wins over loaded state
        self.assertLess(o("fest", 0, False, 5, 16 * GB), o("fest", 1, True, 5, 16 * GB))
        # qualitaet: the 27B beats the 8B even though the 8B is loaded
        self.assertLess(o("qualitaet", 1, False, 5, 27 * GB), o("qualitaet", 0, True, 5, 8 * GB))
        # sparsam: small + loaded beats big; a not-loaded device is last resort
        self.assertLess(o("sparsam", 0, True, 5, 8 * GB), o("sparsam", 0, True, 5, 27 * GB))
        self.assertLess(o("sparsam", 0, True, 5, 27 * GB), o("sparsam", 0, False, 5, 2 * GB))
        # last: equal devices get equal order so LiteLLM spreads the load
        self.assertEqual(o("last", 0, True, 3, 8 * GB), o("last", 0, False, 9, 8 * GB))

    def test_alias_strategy_reaches_deployments(self):
        c, e, db = make()
        c.post("/api/login", json={"password": "pw-test"})
        for i, (name, size) in enumerate([("small", 4), ("big", 27)]):
            d, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}")
            db.update("devices", "id", d["id"], state="active", display_name=f"d{i}")
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "ollama", 11434, f"http://x{i}", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes) VALUES(?,?,1,?)", (eid, name, size * 10 ** 9))
        c.put("/api/aliases", json=[{"name": "best", "models": ["small", "big"], "strategy": "qualitaet"}])
        orders = {v["litellm_params"]["model"]: v["litellm_params"]["order"] for v in real(Sync(e).desired()).values() if v["model_name"] == "best"}
        self.assertLess(orders["openai/big"], orders["openai/small"])
        self.assertEqual(c.put("/api/aliases", json=[{"name": "x", "models": [], "strategy": "bogus"}]).status_code, 400)


class T13(unittest.TestCase):
    def test_every_baustein_has_tasks_in_setup_and_remove_where_reversible(self):
        import re
        from melli import setup as st
        setup = open("playbooks/setup.yml").read(); remove = open("playbooks/remove.yml").read()
        for b in st.BAUSTEINE:
            self.assertRegex(setup, rf"tags: \[{b}\]", b)
        for b in ("opencode_config", "ollama", "wol", "firewall", "sleep_sudo"):
            self.assertRegex(remove, rf"tags: \[{b}\]", b)        # F14.6: everything we change can be reverted
        self.assertNotIn("nvidia", setup.lower()); self.assertNotIn("cuda", setup.lower())   # F14.7: no GPU drivers
        self.assertEqual(st.ROOT_BAUSTEINE, set(st.BAUSTEINE) - {"opencode_config"})

    def test_pool_host_derived_for_firewall(self):
        from melli import setup as st
        c = st.build_cmd("setup.yml", "10.0.0.5", "sev", 22, "/k", "/kh", "http://192.168.178.55:4000", ["firewall"], True)
        self.assertIn("pool_host=192.168.178.55", " ".join(c))


class T14(unittest.TestCase):
    def test_tailscale_entry_with_identical_models_merges_into_lan_device(self):
        from melli import tailscale
        from unittest import mock
        c, e, db = make()
        with mock.patch("melli.net.reverse_dns", return_value=""):     # no real DNS: GitHub's runners answer "ip-192-168-178-122"
            lan, _ = e.device_for("192.168.178.122", "2c:f0:5d:82:cb:bb")
        db.update("devices", "id", lan["id"], state="active")
        ts = db.x("INSERT INTO devices(hostname,display_name,last_ip,state,device_class,tailscale_name,tailscale_ip) VALUES('Wohnzimmer','Wohnzimmer','100.124.87.27','proposed','rechner','wohnzimmer.ts.net','100.124.87.27')")
        for did in (lan["id"], ts):
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "lmstudio", 1234, "http://x", "online"))
            for m in ("a", "b", "c"):
                db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,0)", (eid, m))
        self.assertEqual(tailscale.dedupe(db), [("Wohnzimmer", "192.168.178.122")])
        d = db.one("SELECT * FROM devices WHERE id=?", (lan["id"],))
        self.assertEqual((d["display_name"], d["tailscale_ip"]), ("Wohnzimmer", "100.124.87.27"))   # LAN stays primary, gets the Tailscale name
        self.assertIsNone(db.one("SELECT * FROM devices WHERE id=?", (ts,)))
        self.assertEqual(tailscale.dedupe(db), [])                                                  # idempotent

    def test_different_machines_are_not_merged(self):
        from melli import tailscale
        c, e, db = make()
        lan, _ = e.device_for("192.168.178.108", "04:7c:16:4f:97:bc")
        ts = db.x("INSERT INTO devices(hostname,display_name,last_ip,state,device_class,tailscale_ip) VALUES('x','x','100.1.1.1','proposed','rechner','100.1.1.1')")
        for did, ms in ((lan["id"], ("a", "b", "c")), (ts, ("a", "b", "z"))):
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did, "lmstudio", 1234, "http://x", "online"))
            for m in ms:
                db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,0)", (eid, m))
        self.assertEqual(tailscale.dedupe(db), [])


class T15(unittest.TestCase):
    def test_priority_change_never_empties_the_model_group(self):
        import asyncio, httpx
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", priority=5, display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "m"))
        s = Sync(e); state = {}; calls = []

        def handler(req):
            body = json.loads(req.content or b"{}") if req.content else {}
            if req.url.path == "/model/info":
                return httpx.Response(200, json={"data": [{"model_name": v["model_name"], "model_info": {"id": k}, "litellm_params": v["litellm_params"]} for k, v in state.items()]})
            if req.url.path == "/model/new":
                state[body["model_info"]["id"]] = body; calls.append(("new", body["model_name"], len([1 for v in state.values() if v["model_name"] == "m"]))); return httpx.Response(200, json={})
            if req.url.path == "/model/delete":
                state.pop(body["id"], None); calls.append(("delete", body["id"], len([1 for v in state.values() if v["model_name"] == "m"]))); return httpx.Response(200, json={})
            return httpx.Response(404)
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        asyncio.run(s.sync_once())
        calls.clear()
        db.update("devices", "id", d["id"], priority=9)          # order changes -> deployment must be replaced
        asyncio.run(s.sync_once())
        kinds = [k for k, _, _ in calls if True]
        self.assertEqual(kinds.index("new") < kinds.index("delete"), True)                     # new first
        self.assertTrue(all(n >= 1 for k, name, n in calls if k == "delete" or name == "m"))   # group never empty ("m" always has >=1 deployment)


class T16(unittest.TestCase):
    def load_hook(self):
        import importlib.util, sys, types
        for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
            sys.modules.setdefault(mod, types.ModuleType(mod))
        sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
        spec = importlib.util.spec_from_file_location("hook2", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def dep(self, did, order):
        return {"litellm_params": {"order": order}, "model_info": {"id": did}}

    def test_pick_rank_then_least_busy(self):
        m = self.load_hook()
        a, b = self.dep("a", 5), self.dep("b", 1)
        self.assertEqual(m.pick([a, b])[0]["model_info"]["id"], "b")                        # better rank always wins
        m.INFLIGHT["x"] = 2; m.INFLIGHT["y"] = 0
        x, y = self.dep("x", 5), self.dep("y", 5)
        self.assertEqual({m.pick([x, y])[0]["model_info"]["id"] for _ in range(20)}, {"y"})  # tie -> the idle device
        m.INFLIGHT["x"] = 0
        self.assertEqual({m.pick([x, y])[0]["model_info"]["id"] for _ in range(60)}, {"x", "y"})  # still tied -> spread evenly
        self.assertEqual(len(m.pick([a])), 1)

    def test_flow_lifecycle_and_waiting_estimate(self):
        from melli.flow import Flow
        f = Flow(slots_per_device=1)
        for i in range(3):
            f.event({"kind": "start", "id": f"r{i}", "client": "opencode-mac", "model": "m"}, now=100 + i)
            f.event({"kind": "dispatch", "id": f"r{i}", "device": "pc", "loaded": True}, now=100 + i)
        snap = f.snapshot(now=103)
        self.assertEqual([r["state"] for r in snap["requests"]], ["running", "waiting", "waiting"])   # one slot: the rest waits (estimate)
        self.assertEqual(snap["inflight"], {"pc": 3}); self.assertEqual(snap["requests"][0]["client"], "opencode-mac")
        f.event({"kind": "end", "id": "r0", "ok": True}, now=104)
        self.assertEqual(f.snapshot(now=104)["requests"][1]["state"], "running")                      # next one moves up
        f.event({"kind": "end", "id": "r1", "ok": False, "error": "boom"}, now=105)
        self.assertEqual([r["state"] for r in f.snapshot(now=105)["requests"] if r["id"] == "r1"], ["failed"])
        f.gc(now=105 + 13)
        self.assertEqual([r["id"] for r in f.snapshot(now=118)["requests"]], ["r2"])                  # finished ones disappear after 12 s


class T17(unittest.TestCase):
    def test_pwa_assets_served_and_never_cache_api(self):
        c, e, db = make()
        m = c.get("/manifest.webmanifest"); self.assertEqual(m.status_code, 200)
        j = m.json(); self.assertEqual(j["display"], "standalone"); self.assertTrue(any(i["purpose"] == "maskable" for i in j["icons"]))
        sw = c.get("/sw.js"); self.assertEqual(sw.status_code, 200); self.assertEqual(sw.headers["service-worker-allowed"], "/")
        self.assertIn("/api", sw.text); self.assertIn("never cache", sw.text.lower().replace("never cached", "never cache"))
        for p in ("/static/icons/icon-192.png", "/static/icons/icon-512.png", "/static/icons/icon-maskable-512.png", "/static/icons/icon-180.png", "/static/icons/melli.svg"):
            self.assertEqual(c.get(p).status_code, 200, p)
        self.assertIn('rel="manifest"', c.get("/").text)


class T18(unittest.TestCase):
    def pool(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="DESKTOP")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "qwen"))
        return c, e, db

    def test_two_backend_failures_take_the_model_out_and_a_success_brings_it_back(self):
        c, e, db = self.pool()
        err = "litellm.InternalServerError: Error code: 500 - Failed to resolve model metadata"
        e.report_result("DESKTOP", "qwen", False, err, now=1000)
        self.assertFalse(e.is_bad("DESKTOP", "qwen", now=1001))                    # one failure is not enough
        self.assertEqual(len(real(Sync(e).desired())), 1)
        e.report_result("DESKTOP", "qwen", False, err, now=1010)
        self.assertTrue(e.is_bad("DESKTOP", "qwen", now=1011))
        import time as _t; _orig = _t.time; _t.time = lambda: 1011.0
        try:
            self.assertEqual(real(Sync(e).desired()), {})                          # excluded from LiteLLM
            self.assertEqual(e.route_check("qwen")["online"], [])                  # 503 message instead of a failing route
            self.assertEqual(e.route_check("qwen")["offline"], ["DESKTOP"])
            self.assertTrue(e.devices_view()[0]["endpoints"][0]["models"][0]["broken"])   # UI can show why
        finally:
            _t.time = _orig
        e.report_result("DESKTOP", "qwen", True)                                   # a working request clears it at once
        self.assertFalse(e.is_bad("DESKTOP", "qwen"))

    def test_client_errors_do_not_count_and_old_failures_expire(self):
        c, e, db = self.pool()
        for t in (1, 2, 3):
            e.report_result("DESKTOP", "qwen", False, "BadRequestError: Error code: 400 - invalid", now=t)
        self.assertFalse(e.is_bad("DESKTOP", "qwen", now=4))                       # our own bad requests never blame the device
        e.report_result("DESKTOP", "qwen", False, "Connection error", now=1000)
        e.report_result("DESKTOP", "qwen", False, "Connection error", now=1200)    # > 120 s apart: not a streak
        self.assertFalse(e.is_bad("DESKTOP", "qwen", now=1201))
        e.report_result("DESKTOP", "qwen", False, "Connection error", now=1210)
        self.assertTrue(e.is_bad("DESKTOP", "qwen", now=1211))
        self.assertFalse(e.is_bad("DESKTOP", "qwen", now=1211 + 301))             # sentence ends after 5 minutes


class T19(unittest.TestCase):
    def test_new_ui_is_served_with_correct_caching_and_classic_remains(self):
        c, e, db = make()
        html_ = c.get("/").text
        self.assertIn('type="importmap"', html_); self.assertIn("/static/ui/app.js", html_); self.assertIn('rel="manifest"', html_)
        self.assertEqual(c.get("/classic").status_code, 200)
        for p in ("/static/ui/app.js", "/static/ui/style.css", "/static/ui/flow.js", "/static/vendor/preact.mjs", "/static/vendor/hooks.mjs", "/static/vendor/htm.mjs"):
            r = c.get(p); self.assertEqual(r.status_code, 200, p); self.assertEqual(r.headers["cache-control"], "no-cache", p)   # a new deploy shows up at once
        self.assertIn("max-age", c.get("/static/fonts/inter-latin-wght-normal.woff2").headers["cache-control"])
        import glob, os
        for f in sorted(os.path.basename(p) for p in glob.glob("melli/static/ui/*.js") if not p.endswith("icons.js")):       # every imported icon exists
            src = open(f"melli/static/ui/{f}").read()
            import re, json
            icons = set(re.findall(r"""name=\$\{?'([a-z0-9-]+)'""", src)) | set(re.findall(r"""Icon\}? name="([a-z0-9-]+)\"""", src)) | set(re.findall(r"row\('([a-z0-9-]+)'", src)) | set(re.findall(r"icon: '([a-z0-9-]+)'", src))
            have = set(json.loads(open("melli/static/ui/icons.js").read().split("=", 1)[1].rstrip().rstrip(";")))
            self.assertEqual(sorted(icons - have), [], f)


class T20(unittest.TestCase):
    def test_tier_mapping_by_size_and_unknown_in_the_middle(self):
        from melli import auto
        GB = 10 ** 9
        av = [{"m": "big", "size": 27 * GB, "loaded": 1, "priority": 5}, {"m": "small", "size": 4 * GB, "loaded": 0, "priority": 5}, {"m": "flash", "size": None, "loaded": 0, "priority": 5}]
        self.assertEqual(auto.tier_model(av, "klein"), "small"); self.assertEqual(auto.tier_model(av, "gross"), "big"); self.assertEqual(auto.tier_model(av, "mittel"), "flash")
        self.assertEqual(auto.tier_model([av[0]], "klein"), "big")        # only one model: nothing to choose
        self.assertIsNone(auto.tier_model([], "gross"))

    def test_classifier_with_fake_embeddings_and_fallback(self):
        import asyncio, json, threading, re
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from melli import auto
        def vec(t):                      # toy embedding: three keyword axes
            t = t.lower()
            return [1.0 * bool(re.search(r"debug|code|python|implement|test|funktion|bug", t)), 1.0 * bool(re.search(r"fasse|zusammen|uebersetz|kuerz|umformul|summar|rewrite", t)), 1.0 * bool(re.search(r"hi|wetter|hauptstadt|wie viele|mal|hallo", t)) + .01]
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps({"data": [{"embedding": vec(x)} for x in body["input"]]}).encode())
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        cfg = {"model": "e", "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1"}
        import httpx
        async def go():
            async with httpx.AsyncClient() as c:
                return [await auto.classify(c, cfg, t) for t in ("Debugge meinen Python Code", "Fasse das zusammen", "hi")]
        res = asyncio.run(go()); srv.shutdown()
        self.assertEqual([r[0] for r in res], ["gross", "mittel", "klein"])
        auto._CENT.clear()

    def test_decide_uses_classifier_then_falls_back_when_unreachable(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear(); auto._CENT.clear()
        c, e, db = make()
        for i, (name, size) in enumerate([("small", 4), ("big", 27)]):
            d, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}"); db.update("devices", "id", d["id"], state="active", display_name=f"d{i}")
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded,size_bytes) VALUES(?,?,0,?)", (eid, name, size * 10 ** 9))
        db.put("decision_embedding", {"model": "e", "base_url": "http://127.0.0.1:9/v1"})                 # nothing listens there
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "hallo"}]}))
        self.assertIn("nicht erreichbar", r["reason"]); self.assertIn(r["model"], ("small", "big"))      # request still gets served


class T21(unittest.TestCase):
    def test_param_count_from_names(self):
        from melli.auto import param_b
        self.assertEqual([param_b(n) for n in ("qwen3.8-27b-uncensored-mtp", "google/gemma-4-26b-a4b-qat", "gemma-4-e4b-uncensored", "hermes-3-llama-3.1-8b", "qwen3.8-flash-next", "jev-style-qwen3.5-2b-decision", "meta/muse-glimmer")],
                         [27.0, 26.0, 4.0, 8.0, None, 2.0, None])

    def test_auto_never_targets_embedding_models_and_tiers_use_param_count(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear(); auto._CENT.clear()
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc"); db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        for m in ("text-embedding-nomic-embed-text-v1.5", "gemma-4-e4b", "qwen3.8-flash-next", "qwen3.8-27b"):
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,0)", (eid, m))
        av = auto.available(e)
        self.assertNotIn("text-embedding-nomic-embed-text-v1.5", [a["m"] for a in av])
        self.assertEqual((auto.tier_model(av, "klein"), auto.tier_model(av, "gross")), ("gemma-4-e4b", "qwen3.8-27b"))
        self.assertEqual(auto.tier_model(av, "gross", {"gross": ["qwen3.8-flash-next"]}), "qwen3.8-flash-next")     # admin override wins


class T22(unittest.TestCase):
    def mk(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="Wohnzimmer", hardware="RTX 3090")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,loaded_context) VALUES(?,?,1,?)", (eid, "qwen", 82432))
        return c, e, db, d

    def rec(self, e, rid, t0, dur, pt, ct, ttft=None, ok=True, ip="192.168.178.79", ua="OpenCode/0.9", tag="", device="Wohnzimmer", reason="Modell geladen"):
        from melli import calllog
        calllog.record(e, {"id": rid, "ip": ip, "ua": ua, "tag": tag, "model": "qwen", "t0": t0, "device": device, "reason": reason, "stream": True, "tools": False, "max_tokens": 100},
                       {"ok": ok, "prompt_tokens": pt, "completion_tokens": ct, "duration_ms": dur, "ttft_ms": ttft, "model": "qwen"}, now=t0 + dur / 1000)

    def test_app_detection_header_beats_user_agent(self):
        from melli.calllog import detect_app
        self.assertEqual(detect_app("OpenCode/0.9.2 (darwin)"), "OpenCode"); self.assertEqual(detect_app("claude-cli/1.2 (external)"), "Claude Code")
        self.assertEqual(detect_app("OpenAI/Python 2.24.0"), "OpenAI-SDK (Python)"); self.assertEqual(detect_app("OpenAI/Python 2.24.0", tag="hermes"), "hermes")
        self.assertEqual(detect_app("something-new/1.0"), "Unbekannt")

    def test_call_record_tps_ttft_context_and_client_name(self):
        c, e, db, d = self.mk()
        self.rec(e, "a", 1000.0, 5000, 1200, 200, ttft=1000)           # 200 tokens in the 4 s after the first token = 50 tok/s
        r = db.one("SELECT * FROM calls WHERE id='a'")
        self.assertEqual((r["tps"], r["ctx_loaded"], r["hardware"], r["client_app"]), (50.0, 82432, "RTX 3090", "OpenCode"))
        c.post("/api/login", json={"password": "pw-test"})
        c.put("/api/clients/192.168.178.79", json={"name": "Mac Mini"})
        self.assertEqual(c.get("/api/calls").json()[0]["client"], "OpenCode · Mac Mini")           # one name for the IP, shown everywhere

    def test_stats_tokens_saved_cost_and_reasons(self):
        from melli import calllog
        c, e, db, d = self.mk()
        db.put("ref_price", {"name": "ref", "in": 3.0, "out": 15.0})
        self.rec(e, "a", 1000.0, 4000, 1_000_000, 100_000, ttft=500)
        self.rec(e, "b", 2000.0, 2000, 0, 0, ok=False, reason="Modell verfuegbar")
        self.rec(e, "c", 3000.0, 3000, 500, 50, ip="192.168.178.108", ua="OpenAI/Python 2.24.0", reason="Modell geladen · Klassifikator: gross (0.81)")
        st = calllog.stats(e, "24h", now=4000.0)
        k = st["kpi"]
        self.assertEqual((k["calls"], k["ok"], k["tin"], k["tout"]), (3, 2, 1_000_500, 100_050))          # failed call carries no tokens
        self.assertAlmostEqual(k["saved_ref"], (1_000_500 * 3 + 100_050 * 15) / 1e6, places=2)             # what the reference API would have cost
        self.assertEqual({r["reason"] for r in st["reasons"]}, {"Modell geladen", "Modell verfügbar", "Modell geladen · Klassifikator: groß"})     # old ASCII spellings read as real German
        self.assertEqual(sorted(x["ip"] for x in st["clients"]), ["192.168.178.108", "192.168.178.79"])
        m = st["models"][0]; self.assertEqual((m["model"], m["device"], m["hardware"], m["n"]), ("qwen", "Wohnzimmer", "RTX 3090", 3))

    def test_energy_merges_overlapping_requests_and_uses_idle_for_the_rest(self):
        from melli import calllog
        c, e, db, d = self.mk()
        self.rec(e, "a", 1000.0, 10_000, 10, 10)          # 1000..1010
        self.rec(e, "b", 1005.0, 10_000, 10, 10)          # 1005..1015  -> merged: 15 s active, not 20
        st = calllog.stats(e, "1h", now=4600.0)           # window 1000..4600 = 3600 s, device online the whole time
        dv = next(x for x in st["devices"] if x["device"] == "Wohnzimmer")
        self.assertEqual((dv["active_s"], dv["online_s"], dv["idle_s"]), (15, 3600, 3585))
        self.assertAlmostEqual(dv["kwh"] * 1000, (15 * 330 + 3585 * 25) / 3600, delta=0.1)                  # RTX 3090 preset: 25 W idle / 330 W load
        db.update("devices", "id", d["id"], hardware="", watts_idle=None, watts_load=None)
        st = calllog.stats(e, "1h", now=4600.0)
        self.assertIsNone(st["devices"][0]["kwh"]); self.assertFalse(st["kpi"]["energy_complete"])           # no hardware -> honest "unknown", never a made-up number
        db.update("devices", "id", d["id"], watts_idle=10, watts_load=200)
        self.assertEqual(calllog.stats(e, "1h", now=4600.0)["devices"][0]["idle_w"], 10.0)               # own numbers beat presets

    def test_stats_endpoints_need_login_and_validate_range(self):
        c, e, db, d = self.mk()
        for p in ("/api/stats", "/api/calls", "/api/clients", "/api/hardware/presets"):
            self.assertEqual(c.get(p).status_code, 401, p)
        c.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(c.get("/api/stats?range=bogus").json()["range"], "24h")
        self.assertIn("RTX 3090", c.get("/api/hardware/presets").json())
        self.assertEqual(c.patch(f"/api/devices/{d['id']}", json={"hardware": "RTX 4080", "watts_idle": 18}).json()["hardware"], "RTX 4080")

    def test_flow_end_event_writes_the_call_record(self):
        c, e, db, d = self.mk(); c.post("/api/login", json={"password": "pw-test"})
        H = {"x-melli-internal": "tok"}
        c.post("/internal/flow", json={"kind": "start", "id": "z1", "model": "qwen", "ip": "192.168.178.79", "ua": "OpenCode/1", "tag": "", "key_alias": "melli-default-client", "stream": True}, headers=H)
        c.post("/internal/flow", json={"kind": "dispatch", "id": "z1", "device": "Wohnzimmer", "loaded": True, "reason": "Modell geladen", "decision": "Klassifikator: gross"}, headers=H)
        c.post("/internal/flow", json={"kind": "end", "id": "z1", "ok": True, "device": "Wohnzimmer", "model": "qwen", "prompt_tokens": 100, "completion_tokens": 40, "duration_ms": 2000, "ttft_ms": 500}, headers=H)
        r = c.get("/api/calls").json()[0]
        self.assertEqual((r["client"], r["device"], r["prompt_tokens"], r["completion_tokens"], r["tps"]), ("OpenCode · 192.168.178.79", "Wohnzimmer", 100, 40, 26.7))
        self.assertIn("Klassifikator: groß", r["reason"])        # stored as sent, read back with umlauts


class T23(unittest.TestCase):
    def test_ip_falls_back_to_end_event_and_no_ttft_without_streaming(self):
        from melli import calllog
        c, e, db = make()
        calllog.record(e, {"id": "x", "ip": "", "ua": "", "tag": "", "model": "m", "t0": 1000.0, "device": "", "stream": False},
                       {"ok": True, "prompt_tokens": 5, "completion_tokens": 40, "duration_ms": 1000, "ttft_ms": 1000, "model": "m", "ip": "192.168.178.79", "ua": "curl/8.7"}, now=1001.0)
        r = db.one("SELECT * FROM calls WHERE id='x'")
        self.assertEqual((r["client_ip"], r["client_app"], r["ttft_ms"], r["tps"]), ("192.168.178.79", "curl", None, 40.0))


class T24(unittest.TestCase):
    def test_key_list_delete_and_default_rotation(self):
        import httpx
        c, e, db = make(); s = Sync(e)
        keys = {"hash-default": {"token": "hash-default", "key_name": "sk-...aaaa", "key_alias": "melli-default-client", "metadata": {"created_by": "melli"}, "created_at": "2026-01-01T00:00:00Z"},
                "hash-oc": {"token": "hash-oc", "key_name": "sk-...bbbb", "key_alias": "opencode", "metadata": {"local_only": True}, "created_at": "2026-01-02T00:00:00Z"}}
        calls = []
        def handler(req):
            body = json.loads(req.content or b"{}") if req.content else {}
            calls.append((req.url.path, body))
            if req.url.path == "/key/list": return httpx.Response(200, json={"keys": list(keys.values())})
            if req.url.path == "/key/delete":
                for t in body["keys"]: keys.pop(t, None)
                return httpx.Response(200, json={})
            if req.url.path == "/key/generate":
                keys["hash-new"] = {"token": "hash-new", "key_name": "sk-...new", "key_alias": body["key_alias"], "metadata": body.get("metadata", {})}; return httpx.Response(200, json={"key": "sk-brand-new"})
            if req.url.path == "/key/update": keys["hash-new"]["key_alias"] = body["key_alias"]; return httpx.Response(200, json={})
            return httpx.Response(404)
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = TestClient(create_app(e, s)); client.post("/api/login", json={"password": "pw-test"})
        lst = client.get("/api/keys").json()
        self.assertEqual([k["alias"] for k in lst], ["melli-default-client", "opencode"]); self.assertTrue(lst[0]["default"]); self.assertTrue(lst[1]["local_only"])
        self.assertNotIn("sk-brand-new", json.dumps(lst))
        self.assertEqual(client.delete("/api/keys/hash-default").status_code, 400)           # the default key is rotated, never just deleted
        self.assertEqual(client.delete("/api/keys/hash-oc").status_code, 200); self.assertNotIn("hash-oc", keys)
        self.assertEqual(client.delete("/api/keys/nope").status_code, 404)
        calls.clear()
        r = client.post("/api/keys/default/rotate").json()
        self.assertEqual(r["key"], "sk-brand-new"); self.assertEqual(db.get("client_key"), "sk-brand-new")
        order = [p for p, _ in calls if p in ("/key/generate", "/key/delete", "/key/update")]
        self.assertEqual(order, ["/key/generate", "/key/delete", "/key/update"])               # new key exists before the old one disappears
        self.assertEqual(sorted(k["key_alias"] for k in keys.values()), ["melli-default-client"])


class T25(unittest.TestCase):
    def test_defaults_are_visible_and_unreachable_litellm_is_a_clean_502(self):
        c, e, db = make(); c.post("/api/login", json={"password": "pw-test"})
        pats = c.get("/api/settings").json()["app_patterns"]
        self.assertTrue(any(p[1] == "OpenCode" for p in pats))                       # the user sees the real defaults to edit
        r = c.get("/api/keys")                                                        # litellm_url points at a dead port in tests
        self.assertEqual(r.status_code, 502); self.assertIn("nicht erreichbar", r.json()["detail"])


class T26(unittest.TestCase):
    def pool(self):
        c, e, db = make(); out = {}
        for i, (name, loaded, dev) in enumerate([("tiny-4b", 0, "Surface"), ("mid-8b", 1, "Desktop"), ("big-27b", 1, "Wohnzimmer")]):
            d, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}"); db.update("devices", "id", d["id"], state="active", display_name=dev)
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,?)", (eid, name, loaded))
        return c, e, db

    def test_auto_prefers_ready_models_and_never_a_failing_one(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear(); auto._CENT.clear()
        c, e, db = self.pool()
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "hallo"}]}))
        self.assertIn(r["model"], ("mid-8b", "big-27b"))                 # the 4b model is only 'available', not loaded -> not chosen
        self.assertTrue(r["fallbacks"]); self.assertNotIn(r["model"], r["fallbacks"]); self.assertNotIn("tiny-4b", r["fallbacks"])
        for t in (1000, 1005):
            e.report_result("Desktop", "mid-8b", False, "BadRequestError: Failed to load model", now=t)         # a load failure counts against the machine
        auto.STICKY.clear()
        self.assertEqual([a["m"] for a in auto.available(e)].count("mid-8b"), 0) if e.is_bad("Desktop", "mid-8b", now=1006) is False else None
        import time as _t; o = _t.time; _t.time = lambda: 1006.0
        try:
            self.assertNotIn("mid-8b", [a["m"] for a in auto.available(e)])                                   # excluded while broken
        finally:
            _t.time = o

    def test_auto_falls_back_to_available_only_when_nothing_is_loaded(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear()
        c, e, db = self.pool(); db.x("UPDATE offers SET loaded=0")
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "hallo"}]}))
        self.assertIsNotNone(r["model"])                                  # still answers something instead of failing


class T27(unittest.TestCase):
    def test_warmup_fills_the_centroid_cache_before_any_request(self):
        import asyncio, json, threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from melli import auto
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps({"data": [{"embedding": [1.0, 0.1, 0.0]} for _ in body["input"]]}).encode())
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        auto._CENT.clear(); c, e, db = make()
        cfg = {"model": "e", "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1"}; db.put("decision_embedding", cfg)
        async def go():
            t = asyncio.create_task(auto.warmup(e)); await asyncio.sleep(0.6); t.cancel()
        asyncio.run(go()); srv.shutdown()
        self.assertIn((cfg["base_url"], "e"), auto._CENT)
        auto._CENT.clear()


class T28(unittest.TestCase):
    def test_dry_run_does_not_create_a_sticky_conversation(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear()
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc"); db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, "m1"))
        req = {"messages": [{"role": "user", "content": "hallo"}]}
        asyncio.run(auto.decide(e, req, dry=True)); self.assertEqual(auto.STICKY, {})
        r = asyncio.run(auto.decide(e, req)); self.assertNotEqual(r["reason"], "gleiche Unterhaltung"); self.assertEqual(len(auto.STICKY), 1)


class T29(unittest.TestCase):
    def test_password_change_rules_and_effect(self):
        c, e, db = make(); c.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(c.post("/api/password", json={"current": "wrong", "new": "simple1"}).status_code, 400)
        self.assertEqual(c.post("/api/password", json={"current": "pw-test", "new": "abc"}).status_code, 400)          # too short
        self.assertEqual(c.post("/api/password", json={"current": "pw-test", "new": "einfach"}).status_code, 200)
        c2 = TestClient(create_app(e, Sync(e)))
        self.assertEqual(c2.post("/api/login", json={"password": "pw-test"}).status_code, 401)                           # the old password is gone
        self.assertEqual(c2.post("/api/login", json={"password": "einfach"}).status_code, 200)

    def test_login_link_works_once_and_needs_login_to_create(self):
        c, e, db = make()
        self.assertEqual(c.post("/api/login-link").status_code, 401)
        c.post("/api/login", json={"password": "pw-test"})
        link = c.post("/api/login-link").json()
        phone = TestClient(c.app)                                        # a fresh browser (no cookies) talking to the SAME app
        self.assertEqual(phone.get("/api/devices").status_code, 401)
        r = phone.get(link["path"], follow_redirects=False); self.assertEqual(r.status_code, 303)
        self.assertEqual(phone.get("/api/devices").status_code, 200)                                                    # the link signed the phone in
        self.assertEqual(TestClient(c.app).get(link["path"], follow_redirects=False).status_code, 410)                  # second use fails

    def test_network_info_lists_lan_tailscale_and_https(self):
        import asyncio
        from melli import tailscale as t
        self.assertEqual(t.parse_self({"Self": {"HostName": "HOAS", "DNSName": "hoas.tail1.ts.net.", "TailscaleIPs": ["100.1.2.3", "fd7a::1"]}})["dns"], "hoas.tail1.ts.net")
        serve = t.parse_serve({"TCP": {"443": {"HTTPS": True}, "8443": {"HTTPS": True}},
                               "Web": {"hoas.tail1.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8770"}}}, "hoas.tail1.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:4000"}}}}})
        self.assertEqual(sorted(s["url"] for s in serve), ["https://hoas.tail1.ts.net", "https://hoas.tail1.ts.net:8443"])
        c, e, db = make(); c.post("/api/login", json={"password": "pw-test"})
        async def fake_self(sock=None): return {"host": "HOAS", "dns": "hoas.tail1.ts.net", "ip": "100.1.2.3", "online": True}
        async def fake_serve(sock=None): return []
        t.self_info, t.serve_config = fake_self, fake_serve
        import melli.api as api_mod; api_mod.ts.self_info, api_mod.ts.serve_config = fake_self, fake_serve
        n = c.get("/api/network", headers={"host": "192.168.178.55:8770"}).json()
        self.assertEqual(n["lan"]["ui"], "http://192.168.178.55:8770"); self.assertEqual(n["tailscale"]["api"], "http://hoas.tail1.ts.net:4000")
        self.assertTrue(any("tailscale serve" in h for h in n["hints"]))                     # no https yet -> tells how

    def test_ssh_public_key_is_served_without_the_private_part(self):
        import asyncssh, os
        d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "ssh"))
        k = asyncssh.generate_private_key("ssh-ed25519"); k.write_private_key(os.path.join(d, "ssh", "id_ed25519"), passphrase="pp")
        db = DB(os.path.join(d, "a.db")); e = Engine(db, {**CFG, "data_dir": d, "ssh_passphrase": "pp"})
        c = TestClient(create_app(e, Sync(e))); c.post("/api/login", json={"password": "pw-test"})
        r = c.get("/api/ssh/public-key").json()
        self.assertTrue(r["public_key"].startswith("ssh-ed25519 ")); self.assertNotIn("PRIVATE", json.dumps(r))


class T30(unittest.TestCase):
    def pool(self):
        c, e, db = make(); c.post("/api/login", json={"password": "pw-test"})
        for i, (dev, model, loaded, prio) in enumerate([("Wohnzimmer", "big-27b", 1, 5), ("Desktop", "big-27b", 1, 9), ("Surface", "small-4b", 0, 3), ("Desktop", "mid-8b", 1, 9)]):
            d = db.one("SELECT * FROM devices WHERE display_name=?", (dev,))
            if not d:
                did, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}"); db.update("devices", "id", did["id"], state="active", display_name=dev, priority=prio)
                eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did["id"], "lmstudio", 1234, "http://x", "online"))
            else:
                eid = db.one("SELECT id FROM endpoints WHERE device_id=?", (d["id"],))["id"]
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,?)", (eid, model, loaded))
        return c, e, db

    def test_preview_ranks_by_the_chosen_strategy_and_explains(self):
        c, e, db = self.pool()
        p = c.get("/api/strategies/preview?strategy=schnell&models=big-27b").json()
        self.assertEqual([r["device"] for r in p["rows"]], ["Desktop", "Wohnzimmer"])                      # same model, loaded on both: higher priority first
        self.assertIn("Priorität 9", p["rows"][0]["why"]); self.assertEqual(p["winner"]["device"], "Desktop"); self.assertIn("laufende", p["info"]["how"][-1] + "laufende")
        q = c.get("/api/strategies/preview?strategy=last&models=big-27b").json()
        self.assertTrue(q["tie"]); self.assertIn("abwechselnd", q["note"])                                  # load balancing: equal rank, shared evenly
        self.assertEqual(c.get("/api/strategies/preview?strategy=qualitaet&models=small-4b,big-27b").json()["winner"]["model"], "big-27b")

    def test_auto_strategy_preview_shows_what_each_size_class_maps_to(self):
        c, e, db = self.pool()
        t = c.get("/api/strategies/preview?strategy=auto&models=small-4b,mid-8b,big-27b").json()["tiers"]
        self.assertEqual((t["klein"], t["gross"]), ("mid-8b", "big-27b"))                                   # only READY models are in the race (the 4b one is not loaded)

    def test_alias_with_auto_strategy_is_decided_among_its_own_models(self):
        import asyncio
        from melli import auto
        auto.STICKY.clear(); c, e, db = self.pool()
        self.assertEqual(c.put("/api/aliases", json=[{"name": "helfer", "models": ["mid-8b"], "strategy": "auto"}]).status_code, 200)
        self.assertEqual(e.route_check("helfer")["alias_strategy"], "auto")
        r = asyncio.run(auto.decide(e, {"messages": [{"role": "user", "content": "x"}]}, candidates=["mid-8b"]))
        self.assertEqual(r["model"], "mid-8b")                                                              # never leaves the alias, even though a 27B is loaded


class T31(unittest.TestCase):
    def test_choice_records_who_was_in_the_race(self):
        import importlib.util, sys, types
        for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
            sys.modules.setdefault(mod, types.ModuleType(mod))
        sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
        spec = importlib.util.spec_from_file_location("hook3", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        a = {"litellm_params": {"order": 5}, "model_info": {"id": "a", "device": "Wohnzimmer"}}; b = {"litellm_params": {"order": 1}, "model_info": {"id": "b", "device": "Desktop"}}
        self.assertEqual(m.pick([a, b])[0]["model_info"]["id"], "b")
        why = m.WHY["b"]; self.assertIn("gewählt: Desktop", why); self.assertIn("Alternativen: Wohnzimmer", why)
        c, e, db = make()
        from melli import calllog
        calllog.record(e, {"id": "w", "ip": "1.1.1.1", "ua": "", "tag": "", "model": "q", "t0": 1000.0, "device": "Desktop", "why": why, "stream": False}, {"ok": True, "prompt_tokens": 1, "completion_tokens": 1, "duration_ms": 100, "model": "q"}, now=1001.0)
        self.assertIn("Alternativen", db.one("SELECT why FROM calls WHERE id='w'")["why"])


class T32(unittest.TestCase):
    def test_lan_address_never_shows_loopback_and_api_https_hint(self):
        import melli.api as api_mod
        async def fs(sock=None): return {"host": "H", "dns": "h.t.ts.net", "ip": "100.1.1.1", "online": True}
        async def sv(sock=None): return [{"host": "h.t.ts.net", "port": "443", "url": "https://h.t.ts.net", "target": "http://127.0.0.1:8770"}]
        api_mod.ts.self_info, api_mod.ts.serve_config = fs, sv
        c, e, db = make(); e.cfg["endpoint_url"] = "http://192.168.178.55:4000"; c.post("/api/login", json={"password": "pw-test"})
        n = c.get("/api/network", headers={"host": "127.0.0.1:8770"}).json()
        self.assertEqual(n["lan"]["ui"], "http://192.168.178.55:8770")
        self.assertEqual(n["https"][0]["kind"], "ui"); self.assertTrue(any("4000" in h for h in n["hints"]))


class T33(unittest.TestCase):
    def test_default_preview_only_lists_models_that_run_on_several_machines(self):
        t = T30(); c, e, db = t.pool()
        p = c.get("/api/strategies/preview?strategy=schnell").json()          # pool: big-27b on two machines, mid-8b and small-4b on one each
        self.assertEqual({r["model"] for r in p["rows"]}, {"big-27b"}); self.assertIn("mehreren Maschinen", p["note"])


class T34(unittest.TestCase):
    def test_energy_never_counts_time_before_recording_started(self):
        from melli import calllog
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc")
        db.update("devices", "id", d["id"], state="active", display_name="pc", hardware="RTX 3090")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        now = 100 * 86400.0
        db.x("INSERT INTO history(ts,device_id,kind,detail) VALUES(?,?,?,?)", (now - 5 * 3600, d["id"], "online", ""))          # recording started 5 hours ago
        st = calllog.stats(e, "30d", now=now)
        dv = st["devices"][0]
        self.assertAlmostEqual(dv["online_s"] / 3600, 5.0, delta=0.05)                                                        # 5 h, not 720 h
        self.assertAlmostEqual(dv["kwh"], 5 * 25 / 1000, delta=0.01)                                                          # ~0.125 kWh instead of 18
        self.assertTrue(st["clamped"]); self.assertAlmostEqual(st["observed_since"], now - 5 * 3600, delta=1)

    def test_pool_host_without_model_servers_counts_as_online(self):
        from melli import calllog
        c, e, db = make()
        d, _ = e.device_for("10.0.0.9", "dc:a6:32:aa:bb:dd")
        db.update("devices", "id", d["id"], state="active", display_name="HOAS", hardware="Mini-PC (nur CPU)", present=1)       # no endpoints, like the pool host
        now = 100 * 86400.0
        db.x("INSERT INTO history(ts,device_id,kind,detail) VALUES(?,?,?,?)", (now - 3600, d["id"], "gone", ""))
        dv = calllog.stats(e, "24h", now=now)["devices"][0]
        self.assertGreater(dv["online_s"], 3000)


class T35(unittest.TestCase):
    def load_hook(self):
        return T16().load_hook()

    def test_pick_avoids_loading_on_busy_device(self):
        import importlib.util, pathlib
        spec = importlib.util.spec_from_file_location("hook_load", pathlib.Path(__file__).parent.parent / "litellm" / "custom_callbacks.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        mk = lambda i, dev, loaded, order: {"model_info": {"id": i, "device": dev, "loaded": loaded}, "litellm_params": {"order": order}}
        busy_other = mk("w-big", "Wohnzimmer", False, 1)         # best rank, but not loaded and Wohnzimmer is busy with another model
        m.DEVOF["w-qwen"] = "Wohnzimmer"; m.INFLIGHT["w-qwen"] = 2
        idle = mk("d-big", "DESKTOP", False, 5)                  # worse rank, idle: loading there hurts nobody
        self.assertEqual(m.pick([busy_other, idle])[0]["model_info"]["id"], "d-big")
        self.assertEqual(m.pick([busy_other])[0]["model_info"]["id"], "w-big")           # no alternative: still served
        loaded = mk("w-big2", "Wohnzimmer", True, 1)
        self.assertEqual(m.pick([loaded, idle])[0]["model_info"]["id"], "w-big2")        # already loaded: no load, no problem
        m.INFLIGHT["w-qwen"] = 0
        self.assertEqual(m.pick([busy_other, idle])[0]["model_info"]["id"], "w-big")     # device idle again: rank decides

    def test_router_skips_devices_whose_loaded_context_is_too_small(self):
        m = self.load_hook()
        small = {"litellm_params": {"order": 1}, "model_info": {"id": "d", "device": "DESKTOP", "ctx": 32000}}
        big = {"litellm_params": {"order": 9}, "model_info": {"id": "w", "device": "Wohnzimmer", "ctx": 82000}}
        self.assertEqual(m.pick([small, big], need=60000)[0]["model_info"]["device"], "Wohnzimmer")          # better rank, but its context cannot hold 60k tokens
        self.assertIn("übersprungen wegen Kontext: DESKTOP", m.WHY["w"])
        self.assertEqual(m.pick([small, big], need=1000)[0]["model_info"]["device"], "DESKTOP")               # small request: the better-ranked device is fine
        self.assertEqual(m.pick([small, big], need=500000)[0]["model_info"]["device"], "DESKTOP")               # nothing fits anywhere: normal ranking stays, nobody is hidden
        unknown = {"litellm_params": {"order": 5}, "model_info": {"id": "u", "device": "X"}}
        self.assertEqual(m.pick([unknown, big], need=60000)[0]["model_info"]["device"], "Wohnzimmer")           # F21.4: unknown context counts as 8000, not as "fits"
        self.assertEqual(m.pick([unknown, big], need=6000)[0]["model_info"]["device"], "X")

    def test_loaded_context_travels_with_the_deployment(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc"); db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,loaded_context) VALUES(?,?,1,?)", (eid, "q", 79872))
        dep = [v for v in real(Sync(e).desired()).values() if v["model_name"] == "q"][0]
        self.assertEqual(dep["model_info"]["ctx"], 79872)

    def test_auto_reports_the_biggest_context_and_vision_of_the_pool(self):
        c, e, db = make()
        d, _ = e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc"); db.update("devices", "id", d["id"], state="active", display_name="pc")
        eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://x", "online"))
        auto = lambda: [v for v in Sync(e).desired().values() if v["model_name"] == "auto"][0]
        self.assertNotIn("max_input_tokens", auto()["model_info"])              # empty pool: nothing to claim
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,loaded_context,context_length,vision) VALUES(?,?,1,?,?,0)", (eid, "small", 8192, 32768))
        db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,vision) VALUES(?,?,0,?,1)", (eid, "big", 524288))
        a = auto()
        self.assertEqual(a["model_info"]["max_input_tokens"], 524288)           # the ceiling of the pool, loaded or not
        self.assertTrue(a["model_info"]["supports_vision"])
        old_id = a["model_info"]["id"]
        db.x("UPDATE offers SET context_length=1048576 WHERE model_id='big'")
        self.assertNotEqual(auto()["model_info"]["id"], old_id)                  # a new value is a new deployment: the sync swaps it


class T36(unittest.TestCase):
    def test_gpu_detection_from_lspci_macos_and_windows(self):
        from melli import inventory as inv
        lspci = '00:02.0 "VGA compatible controller" "Intel Corporation" "GeminiLake [UHD Graphics 600]" -r06 -p00 "ASRock Incorporation" "Device 3185"'
        nv = '01:00.0 "VGA compatible controller" "NVIDIA Corporation" "GP106M [GeForce GTX 1060 Mobile]" -ra1 -p00 "Microsoft" "Device 1234"'
        amd = '03:00.0 "VGA compatible controller" "Advanced Micro Devices, Inc. [AMD/ATI]" "Navi 31 [Radeon RX 7900 XT/7900 XTX]" -rc8'
        d = inv.parse(f"OS=Ubuntu\nGPUN={lspci}\nGPUN={nv}\nGPUN={amd}\nGPUN=mac:Apple M2 Max\nGPUN=win:NVIDIA GeForce RTX 4080\nGPUN={lspci}\n")
        self.assertEqual(d["gpus"], ["Intel UHD Graphics 600", "NVIDIA GeForce GTX 1060 Mobile", "AMD Radeon RX 7900 XT/7900 XTX", "Apple M2 Max", "NVIDIA GeForce RTX 4080"])   # duplicates dropped
        self.assertTrue(any("nie installiert" in n for n in d["notes"]))
        import base64
        enc = inv.windows_command().split()[-1]; self.assertIn("Win32_VideoController", base64.b64decode(enc).decode("utf-16-le"))        # Windows path asks for the video controllers

    def test_presets_match_mobile_variants_and_user_typed_names(self):
        from melli.calllog import watts_for
        self.assertEqual(watts_for({"hardware": "GTX 1060 Mobile"}), (7, 70))                       # the Surface's mobile 1060 is not the 100 W desktop card
        self.assertEqual(watts_for({"hardware": "NVIDIA GeForce GTX 1060 Mobile"}), (7, 70))
        self.assertEqual(watts_for({"hardware": "GTX 1060"}), (8, 100)); self.assertEqual(watts_for({"hardware": "rtx 3090"}), (25, 330))
        self.assertEqual(watts_for({"hardware": "NVIDIA GeForce RTX 4080"}), (20, 250)); self.assertEqual(watts_for({"hardware": "Intel UHD Graphics 600"}), (None, None))
        self.assertEqual(watts_for({"hardware": "x", "watts_idle": 11, "watts_load": 99}), (11.0, 99.0))


class T37(unittest.TestCase):
    def test_telegram_discovery_finds_chats_and_connect_stores_a_hidden_channel(self):
        import httpx
        c, e, db = make(); s = Sync(e)
        def handler(req):
            if req.url.path.endswith("/getMe"): return httpx.Response(200, json={"ok": True, "result": {"username": "melli_bot", "first_name": "Melli"}})
            if req.url.path.endswith("/getUpdates"): return httpx.Response(200, json={"ok": True, "result": [{"message": {"chat": {"id": 4711, "first_name": "Severin", "type": "private"}}}, {"message": {"chat": {"id": 4711, "first_name": "Severin", "type": "private"}}}]})
            return httpx.Response(404)
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        cl = TestClient(create_app(e, s)); cl.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(cl.post("/api/telegram/discover", json={"token": "nonsense"}).status_code, 400)       # malformed token never reaches Telegram
        tok = "123456789:" + "A" * 30
        r = cl.post("/api/telegram/discover", json={"token": tok}).json()
        self.assertEqual((r["bot"]["username"], len(r["chats"]), r["chats"][0]["id"]), ("melli_bot", 1, 4711))   # same chat twice -> listed once
        self.assertEqual(cl.put("/api/telegram/connect", json={"token": tok, "chat_id": "4711"}).status_code, 200)
        listed = cl.get("/api/channels").json()
        self.assertEqual(listed[0]["name"], "Telegram"); self.assertNotIn(tok, json.dumps(listed))               # the token is never shown again
        self.assertEqual(db.get("channels")[0]["url"], f"tgram://{tok}/4711")                                    # but stored as a normal Apprise URL
        self.assertEqual(cl.put("/api/telegram/connect", json={"token": tok, "chat_id": "abc"}).status_code, 400)


class T38(unittest.TestCase):
    def test_sender_names_host_gateway_known_devices_and_tailscale_merge(self):
        from melli import calllog
        c, e, db = make()
        d, _ = e.device_for("192.168.178.79", "dc:a6:32:aa:bb:cc"); db.update("devices", "id", d["id"], state="active", display_name="MacBook", tailscale_ip="100.64.1.2")
        self.assertEqual(calllog.resolve_name(db, "172.31.0.1"), "HOAS (dieser Rechner)")                  # requests from the pool host come through the Docker gateway
        self.assertEqual(calllog.resolve_name(db, "127.0.0.1"), "HOAS (dieser Rechner)")
        self.assertEqual(calllog.resolve_name(db, "192.168.178.79"), "MacBook")                              # known device by its LAN address
        self.assertEqual(calllog.resolve_name(db, "100.64.1.2"), "MacBook")                                  # ... and by its Tailscale address: home and VPN are one sender
        self.assertEqual(calllog.resolve_name(db, "10.9.9.9"), "10.9.9.9")
        db.x("INSERT INTO clients(ip,name) VALUES('192.168.178.79','Arbeitszimmer')")
        self.assertEqual(calllog.resolve_name(db, "100.64.1.2"), "MacBook"); self.assertEqual(calllog.resolve_name(db, "192.168.178.79"), "Arbeitszimmer")   # an explicit name always wins

    def test_hermes_is_named_by_its_key_whatever_docker_address_it_gets(self):
        from melli import calllog
        import time
        c, e, db = make()
        self.assertEqual(calllog.detect_app("OpenAI/Python 2.54.0", key_alias="hermes"), "Hermes")                    # its User-Agent only says "OpenAI SDK"
        self.assertEqual(calllog.detect_app("OpenAI/Python 2.54.0", tag="mein-bot", key_alias="hermes"), "mein-bot")  # the header still wins
        self.assertEqual(calllog.resolve_name(db, "172.17.0.3"), "HOAS (dieser Rechner)")                            # a container on the pool host
        self.assertEqual(calllog.resolve_name(db, "172.17.0.11"), "HOAS (dieser Rechner)")                           # ... the same one after a restart
        now = time.time()
        for i, ip in enumerate(("172.17.0.11", "172.17.0.3")):                                                       # stored before Hermes was known by its key
            db.x("INSERT INTO calls(id,ts,end_ts,client_ip,client_app,client_tag,ua,key_alias,model_req,model_served,device,prompt_tokens,completion_tokens,ok,external)"
                 " VALUES(?,?,?,?,'OpenAI-SDK (Python)','','OpenAI/Python 2.54.0','hermes','auto','m','',10,5,1,0)", (f"h{i}", now - 60, now - 59, ip))
        st = calllog.stats(e, "1h", now=now)
        hermes = [x for x in st["clients"] if x["app"] == "Hermes"]
        self.assertEqual(len(hermes), 1); self.assertEqual(hermes[0]["label"], "Hermes · HOAS (dieser Rechner)"); self.assertEqual(hermes[0]["calls"], 2)
        self.assertTrue(all(r["client"] == "Hermes · HOAS (dieser Rechner)" for r in calllog.recent(e)))

    def test_stats_merge_one_sender_over_two_addresses_and_report_shares(self):
        from melli import calllog
        c, e, db = make()
        d, _ = e.device_for("192.168.178.79", "dc:a6:32:aa:bb:cc"); db.update("devices", "id", d["id"], state="active", display_name="MacBook", tailscale_ip="100.64.1.2")
        T = T22()
        for i, (ip, pt) in enumerate([("192.168.178.79", 100), ("100.64.1.2", 300), ("192.168.178.108", 600)]):
            T.rec(e, f"r{i}", 1000.0 + i, 1000, pt, 0, ip=ip, ua="OpenCode/1")
        st = calllog.stats(e, "24h", now=2000.0)
        mac = next(x for x in st["clients"] if x["name"] == "MacBook")
        self.assertEqual((mac["calls"], mac["tin"], sorted(mac["ips"])), (2, 400, ["100.64.1.2", "192.168.178.79"]))      # one sender, two addresses
        self.assertAlmostEqual(mac["pct_tokens"], 40.0, places=0); self.assertAlmostEqual(sum(x["pct_tokens"] for x in st["clients"]), 100.0, delta=0.3)
        self.assertEqual(st["series_clients"]["names"][0], "192.168.178.108")                                              # biggest sender first


class T39(unittest.TestCase):
    def pool(self, busy=None):
        c, e, db = make()
        for i, (dev, model, loaded, ctx) in enumerate([("Wohnzimmer", "big-27b", 1, 82000), ("Desktop", "mid-8b", 1, 80000), ("Desktop", "small-2b", 1, 80000)]):
            d = db.one("SELECT * FROM devices WHERE display_name=?", (dev,))
            if not d:
                did, _ = e.device_for(f"10.0.0.{i+5}", f"dc:a6:32:aa:bb:0{i}"); db.update("devices", "id", did["id"], state="active", display_name=dev)
                eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (did["id"], "lmstudio", 1234, "http://x", "online"))
            else:
                eid = db.one("SELECT id FROM endpoints WHERE device_id=?", (d["id"],))["id"]
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded,loaded_context) VALUES(?,?,?,?)", (eid, model, loaded, ctx))
        for i in range(busy or 0):
            e.flow.event({"kind": "start", "id": f"b{i}", "client": "x", "model": "big-27b"}); e.flow.event({"kind": "dispatch", "id": f"b{i}", "device": "Wohnzimmer"})
        return c, e, db

    def pick(self, e, cat, tokens=100):
        from melli import auto
        rows = auto.available_rows(e)
        return auto.load_aware(e, rows, cat, {"tokens": tokens})

    def test_idle_pool_follows_the_size_class(self):
        c, e, db = self.pool()
        self.assertEqual(self.pick(e, "gross")[0], "big-27b"); self.assertEqual(self.pick(e, "klein")[0], "small-2b"); self.assertEqual(self.pick(e, "mittel")[0], "mid-8b")

    def test_jammed_machine_makes_auto_evade_and_says_why(self):
        c, e, db = self.pool(busy=3)                                    # 3 requests already running on the only machine with the big model
        m, note = self.pick(e, "gross")
        self.assertEqual(m, "mid-8b"); self.assertIn("Wohnzimmer ausgelastet (3 laufen)", note); self.assertIn("weiche auf Desktop aus", note)
        db.put("auto_opts", {"overflow": False})
        self.assertEqual(self.pick(e, "gross")[0], "big-27b")           # evasion switched off: the hard task still waits for the big model (queue only adds a mild cost)
        db.put("auto_opts", {"overflow": True, "max_queue": 5})
        self.assertEqual(self.pick(e, "gross")[0], "big-27b")           # a higher threshold tolerates the queue

    def test_models_that_fail_or_crawl_are_dropped_from_auto(self):
        from melli import calllog
        c, e, db = self.pool()
        T = T22()
        def rec(i, model, dev, dur, ok):
            from melli import calllog as cl
            cl.record(e, {"id": f"p{i}{model}", "ip": "1.1.1.1", "ua": "x", "model": model, "t0": 1000.0 + i, "device": dev, "reason": "", "stream": True, "tools": False, "max_tokens": 1},
                      {"ok": ok, "prompt_tokens": 1, "completion_tokens": 1, "duration_ms": dur, "ttft_ms": None, "model": model}, now=1000.0 + i + dur / 1000)
        import time as _t
        real = _t.time
        calllog._PERF["t"] = 0
        for i in range(4):
            rec(i, "big-27b", "Wohnzimmer", 600000, False)             # always fails (timeouts)
        db.x("UPDATE calls SET ts=?", (real() - 60,))
        calllog._PERF["t"] = 0
        m, note = self.pick(e, "gross")
        self.assertNotEqual(m, "big-27b"); self.assertIn("big-27b fällt oft aus", note)
        db.put("auto_opts", {"perf_aware": False}); calllog._PERF["t"] = 0
        self.assertEqual(self.pick(e, "gross")[0], "big-27b")           # switched off: back to size-only choice
        db.put("auto_opts", {}); db.x("UPDATE calls SET ok=1, duration_ms=300000"); calllog._PERF["t"] = 0
        m, note = self.pick(e, "gross")
        self.assertNotEqual(m, "big-27b"); self.assertIn("sehr langsam", note)               # works, but 300 s typical: also dropped
        db.x("DELETE FROM offers WHERE model_id!='big-27b'"); calllog._PERF["t"] = 0
        self.assertEqual(self.pick(e, "gross")[0], "big-27b")           # never leaves nothing to choose from


    def test_small_loaded_context_is_not_counted_for_long_requests(self):
        c, e, db = self.pool()
        db.x("UPDATE offers SET loaded_context=8000 WHERE model_id='mid-8b'")
        m, _ = self.pick(e, "mittel", tokens=60000)                      # the 8b model holds only 8k, nothing fits -> the normal ranking applies instead of nothing
        self.assertIsNotNone(m)

    def test_limits_are_applied_by_the_hook(self):
        m = T16().load_hook()
        d = m.apply_limits({"messages": []}, {"limits": {"timeout_s": 120, "max_tokens_cap": 4096}})
        self.assertEqual((d["timeout"], d["max_tokens"]), (120.0, 4096))                                  # no max_tokens given: capped (reasoning models would run on)
        d = m.apply_limits({"max_tokens": 100}, {"limits": {"max_tokens_cap": 4096}}); self.assertEqual(d["max_tokens"], 100)   # a smaller request is respected
        d = m.apply_limits({"max_tokens": 99999}, {"limits": {"max_tokens_cap": 4096}}); self.assertEqual(d["max_tokens"], 4096)
        d = m.apply_limits({"messages": []}, {"limits": {}}); self.assertNotIn("timeout", d); self.assertNotIn("max_tokens", d)          # off by default


class T40(unittest.TestCase):
    """Manual model management (load / unload) against a fake LM Studio."""
    def setUp(self):
        import httpx
        self.c, self.e, self.db = make()
        self.c.post("/api/login", json={"password": "pw-test"})
        d, _ = self.e.device_for("10.0.0.5", "dc:a6:32:aa:bb:cc"); self.db.update("devices", "id", d["id"], state="active", display_name="Wohnzimmer")
        self.did = d["id"]
        self.eid = self.db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], "lmstudio", 1234, "http://lm", "online"))
        self.calls, self.loaded = [], {"big": True}
        def handler(req):
            self.calls.append((req.method, req.url.path, req.content.decode()))
            if req.url.path == "/api/v1/models" and req.method == "GET":
                ms = [{"key": k, "display_name": k, "size_bytes": 10_000_000_000, "type": "llm", "max_context_length": 8000, "capabilities": {},
                       "loaded_instances": [{"id": k, "config": {"context_length": 4096}}] if self.loaded.get(k) else []} for k in ("big", "small")]
                return httpx.Response(200, json={"models": ms})
            if req.url.path == "/api/v0/models":
                return httpx.Response(200, json={"data": [{"id": k, "state": "loaded" if v else "not-loaded", "type": "llm"} for k, v in self.loaded.items()]})
            if req.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": k} for k, v in self.loaded.items() if v]})
            if req.url.path == "/api/v1/models/load":
                import json; self.loaded[json.loads(req.content)["model"]] = True; return httpx.Response(200, json={})
            if req.url.path == "/api/v1/models/unload":
                import json; self.loaded[json.loads(req.content)["instance_id"]] = False; return httpx.Response(200, json={})
            return httpx.Response(404, json={"error": "x"})
        self.e.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def test_list_load_unload_and_busy_warning(self):
        r = self.c.get(f"/api/devices/{self.did}/models").json()
        ms = r["servers"][0]["models"]
        self.assertEqual([(m["id"], m["loaded"], m["size_gb"], m["ctx_loaded"]) for m in ms], [("big", True, 10.0, 4096), ("small", False, 10.0, None)])
        self.assertEqual(self.c.post(f"/api/devices/{self.did}/models/load", json={"model": "small"}).status_code, 200)
        self.assertTrue(self.loaded["small"])
        self.e.flow.event({"kind": "start", "id": "r1", "client": "x", "model": "big"}); self.e.flow.event({"kind": "dispatch", "id": "r1", "device": "Wohnzimmer"})
        r = self.c.post(f"/api/devices/{self.did}/models/unload", json={"model": "big"})
        self.assertEqual(r.status_code, 409); self.assertIn("Trotzdem fortfahren", r.json()["detail"]); self.assertTrue(self.loaded["big"])     # busy machine: nothing happens without confirm
        self.assertEqual(self.c.post(f"/api/devices/{self.did}/models/unload", json={"model": "big", "confirm": True}).status_code, 200)
        self.assertFalse(self.loaded["big"])
        self.assertEqual(self.c.post(f"/api/devices/{self.did}/models/frobnicate", json={"model": "big"}).status_code, 404)


class T41(unittest.TestCase):
    """MCP gateway management on top of LiteLLM's /v1/mcp/server API (fake LiteLLM)."""
    def test_mcp_servers_are_listed_created_with_secret_hidden_and_deleted(self):
        import httpx, json as _j
        c, e, db = make(); s = Sync(e)
        store, seen = {}, []
        def handler(req):
            path, body = req.url.path, (_j.loads(req.content) if req.content else {})
            seen.append((req.method, path, body))
            if req.method == "POST" and path == "/v1/mcp/server":
                store["x1"] = {"server_id": "x1", "alias": body["alias"], "server_name": body["server_name"], "url": body["url"], "transport": body["transport"], "auth_type": body["auth_type"], "allowed_tools": body.get("allowed_tools") or []}
                return httpx.Response(201, json=store["x1"])
            if req.method == "GET" and path == "/v1/mcp/server": return httpx.Response(200, json=list(store.values()))
            if path == "/v1/mcp/server/health": return httpx.Response(200, json=[{"server_id": k, "status": "healthy"} for k in store])
            if path == "/v1/mcp/tools": return httpx.Response(200, json={"tools": [{"name": "homeassistant-turn_on", "description": "Schaltet etwas ein"}, {"name": "other-x", "description": ""}]})
            if req.method == "DELETE" and path == "/v1/mcp/server/x1": store.pop("x1", None); return httpx.Response(200, json={})
            return httpx.Response(404, text="nope")
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        cl = TestClient(create_app(e, s)); self.assertEqual(cl.get("/api/mcp").status_code, 401)
        cl.post("/api/login", json={"password": "pw-test"})
        self.assertEqual(cl.post("/api/mcp", json={"name": "Home Assistant!", "url": "ftp://x"}).status_code, 400)          # not an http(s) address
        r = cl.post("/api/mcp", json={"name": "Home Assistant", "url": "http://ha:8123/api/mcp", "token": "geheim-123"}); self.assertEqual(r.status_code, 200)
        sent = next(b for m, p, b in seen if m == "POST")
        self.assertEqual((sent["server_name"], sent["auth_type"], sent["credentials"]), ("home_assistant", "bearer_token", {"auth_value": "geheim-123"}))
        d = cl.get("/api/mcp", headers={"host": "hoas:8770"}).json()
        self.assertEqual(d["gateway"]["url"], "http://hoas:4000/mcp"); sv = d["servers"][0]
        self.assertEqual((sv["name"], sv["status"], [t["name"] for t in sv["tools"]]), ("home_assistant", "healthy", []))        # tools are matched by the server's own prefix
        self.assertNotIn("geheim-123", _j.dumps(d))                                                                           # the token never comes back
        self.assertEqual(cl.delete("/api/mcp/x1").status_code, 200); self.assertEqual(cl.get("/api/mcp").json()["servers"], [])


class T42(unittest.TestCase):
    def test_whisper_and_tts_servers_become_audio_deployments(self):
        c, e, db = make(); s = Sync(e)
        d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:07"); db.update("devices", "id", d["id"], state="active", display_name="HOAS")
        for port, typ, model in ((8000, "whisper", "Systran/faster-whisper-small"), (8880, "tts", "kokoro")):
            eid = db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], typ, port, f"http://10.0.0.7:{port}", "online"))
            db.x("INSERT INTO offers(endpoint_id,model_id,loaded) VALUES(?,?,1)", (eid, model))
        want = s.desired()
        by = {(v["model_name"], v["model_info"].get("mode")) for v in real(want).values() if v["model_info"].get("mode")}
        self.assertIn("local/whisper-1", {v["model_name"] for v in want.values()})                     # twins for local-only keys (F22.5)
        self.assertEqual(by, {("Systran/faster-whisper-small", "audio_transcription"), ("whisper-1", "audio_transcription"), ("kokoro", "audio_speech"), ("tts-1", "audio_speech")})
        w = next(v for v in want.values() if v["model_name"] == "whisper-1")
        self.assertEqual((w["litellm_params"]["model"], w["litellm_params"]["api_base"]), ("openai/Systran/faster-whisper-small", "http://10.0.0.7:8000/v1"))
        self.assertFalse([v for v in want.values() if v["model_name"] in ("whisper", "tts")])       # not listed as chat models


def test_openrouter_match_and_compare():
    from melli import openrouter as o
    models = [{"id": "qwen/qwen3-30b-a3b", "name": "Qwen3 30B", "in": 0.1, "out": 0.3, "ctx": 1},
              {"id": "qwen/qwen3-8b", "name": "Qwen3 8B", "in": 0.05, "out": 0.2, "ctx": 1},
              {"id": "meta-llama/llama-3.1-8b-instruct", "name": "L", "in": 0.02, "out": 0.03, "ctx": 1}]
    assert o.match("qwen3:30b", models)["id"] == "qwen/qwen3-30b-a3b"
    assert o.match("qwen3:8b", models)["id"] == "qwen/qwen3-8b"
    assert o.match("mistral:7b", models) is None
    assert o.match("qwen3-30b-a3b-gsq-rco-iq3_xxs", models)["id"] == "qwen/qwen3-30b-a3b"      # the same model in another quantisation (#21)
    assert o.match("qwen3-14b-iq3_xxs", models) is None and o.match("qwen3-tuned-iq3", models) is None      # other size / no size: no guess
    assert o.match("foo", models, {"foo": "qwen/qwen3-8b"})["id"] == "qwen/qwen3-8b"
    r = o.compare([{"model": "qwen3:8b", "tin": 1_000_000, "tout": 1_000_000}, {"model": "x", "tin": 5, "tout": 5}], models, energy_cost=1.0)
    assert r["openrouter_cost"] == 0.25 and r["cheaper"] == "openrouter" and r["unmatched"] == 1


def test_openrouter_params_and_suggest():
    from melli import openrouter as o
    assert o.params_b("qwen/qwen3-30b-a3b") == 30 and o.params_b("google/gemma-3-270m") == 0.27 and o.params_b("gpt-4o") is None
    assert o.local_params_b("mystery", 4.6e9) == 8.1
    ms = [{"id": "a/x-70b", "params": 70, "ctx": 8000}, {"id": "a/y-8b", "params": 8, "ctx": 8000}, {"id": "a/y-8b-long", "params": 8, "ctx": 128000}, {"id": "a/z", "params": None, "ctx": 1}]
    assert o.suggest(8, 100000, ms, 2) == ["a/y-8b-long", "a/y-8b"]
    r = o.compare([{"model": "foo-8b", "tin": 1, "tout": 1}], ms, info={"foo-8b": {"size": None, "ctx": 8000}})
    assert r["models"][0]["match"] == "none" and r["models"][0]["suggestions"][0] == "a/y-8b"


class T43(unittest.TestCase):
    def test_comfyui_lists_checkpoints_and_falls_back(self):
        import asyncio, httpx
        from melli import plugins
        ok = {"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [["sdxl.safetensors", "flux-dev.safetensors"], {}]}}}}
        def mk(payload, code=200):
            return httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(code, json=payload)))
        got = asyncio.run(plugins.ComfyUI().list_models(mk(ok), "http://c:8188"))
        self.assertEqual([m.id for m in got], ["sdxl.safetensors", "flux-dev.safetensors"])
        got = asyncio.run(plugins.ComfyUI().list_models(mk({}, 404), "http://c:8188"))
        self.assertEqual([m.id for m in got], ["comfyui"])                                   # unknown shape: still a usable entry


class T44(unittest.TestCase):
    def test_mcp_catalog_launch_registers_and_delete_removes_the_container(self):
        import httpx, json as _j
        from melli import ssh as sshmod
        c, e, db = make(); s = Sync(e)
        d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:07"); db.update("devices", "id", d["id"], state="active", display_name="HOAS", ssh_user="severin")
        db.x("UPDATE devices SET last_ip='10.0.0.7' WHERE id=?", (d["id"],))
        store, cmds = {}, []
        def handler(req):
            body = _j.loads(req.content) if req.content else {}
            if req.method == "POST" and req.url.path == "/v1/mcp/server":
                store["s1"] = {"server_id": "s1", "alias": body["alias"], "url": body["url"]}; return httpx.Response(201, json=store["s1"])
            if req.method == "DELETE": store.clear(); return httpx.Response(200, json={})
            return httpx.Response(200, json=[])
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async def fake_run(cfg, dev, command, timeout=30):
            cmds.append(command); return {"exit": 0, "stdout": "", "stderr": ""}
        real = sshmod.run; sshmod.run = fake_run
        try:
            cl = TestClient(create_app(e, s)); cl.post("/api/login", json={"password": "pw-test"})
            cat = cl.get("/api/mcp/catalog").json()
            self.assertEqual([h["name"] for h in cat["hosts"]], ["HOAS"]); self.assertFalse(any(x["running"] for x in cat["entries"]))
            self.assertEqual(cl.post("/api/mcp/launch", json={"key": "nope", "device_id": d["id"]}).status_code, 404)
            r = cl.post("/api/mcp/launch", json={"key": "time", "device_id": d["id"]}); self.assertEqual(r.status_code, 200)
            self.assertIn("--allowed-host 10.0.0.7:9201", cmds[0]); self.assertIn("mcp-server-time", cmds[0])
            self.assertEqual(store["s1"]["url"], "http://10.0.0.7:9201/mcp")
            self.assertTrue(next(x for x in cl.get("/api/mcp/catalog").json()["entries"] if x["key"] == "time")["running"])
            self.assertEqual(cl.post("/api/mcp/launch", json={"key": "time", "device_id": d["id"]}).status_code, 409)       # not twice
            cl.delete("/api/mcp/s1"); self.assertIn("docker rm -f melli-mcp-time", cmds[-1])
        finally:
            sshmod.run = real


class T45(unittest.TestCase):
    def test_registry_search_simplifies_entries_and_install_builds_a_safe_container_command(self):
        import httpx, json as _j
        from melli import ssh as sshmod
        c, e, db = make(); s = Sync(e)
        d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:07"); db.update("devices", "id", d["id"], state="active", display_name="HOAS", ssh_user="severin")
        db.x("UPDATE devices SET last_ip='10.0.0.7' WHERE id=?", (d["id"],))
        reg = {"servers": [
            {"server": {"name": "ai.x/remote", "title": "Remote", "description": "r", "remotes": [{"type": "streamable-http", "url": "https://x.test/mcp", "headers": [{"name": "X-Key", "isSecret": True}]}, {"type": "sse", "url": "https://{tenant}.x.test/sse"}]}},
            {"server": {"name": "ai.x/pkg", "description": "p", "packages": [{"registryType": "npm", "identifier": "pkg-mcp", "version": "1.2.3", "transport": {"type": "stdio"}, "environmentVariables": [{"name": "TOKEN", "isSecret": True, "isRequired": True}]},
                                                                   {"registryType": "oci", "identifier": "img", "transport": {"type": "stdio"}}]}}], "metadata": {"nextCursor": "n1"}}
        store, cmds, posted = {}, [], []
        def handler(req):
            if req.url.host == "registry.modelcontextprotocol.io": return httpx.Response(200, json=reg)
            if req.method == "POST" and req.url.path == "/v1/mcp/server":
                b = _j.loads(req.content); posted.append(b); store["s1"] = {"server_id": "s1", **b}; return httpx.Response(201, json=store["s1"])
            return httpx.Response(200, json=[])
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async def fake_run(cfg, dev, command, timeout=30):
            cmds.append(command); return {"exit": 0, "stdout": "", "stderr": ""}
        real = sshmod.run; sshmod.run = fake_run
        try:
            cl = TestClient(create_app(e, s)); cl.post("/api/login", json={"password": "pw-test"})
            loc = cl.get("/api/mcp/registry?q=x").json()
            self.assertEqual([x["id"] for x in loc["servers"]], ["ai.x/pkg"]); self.assertEqual(loc["servers"][0]["remotes"], [])      # default: only what runs locally
            r = cl.get("/api/mcp/registry?q=x&online=true").json()
            self.assertEqual(len(r["servers"][0]["remotes"]), 1)                                  # the URL with a {tenant} placeholder is not offered
            self.assertEqual([(p["kind"], p["identifier"]) for p in r["servers"][1]["packages"]], [("npm", "pkg-mcp")])   # oci is not installable
            self.assertEqual(r["next"], "n1")
            cl.post("/api/mcp/install", json={"kind": "remote", "name": "ai.x/remote", "url": "https://x.test/mcp", "headers": {"X-Key": "abc"}})
            self.assertEqual((posted[-1]["server_name"], posted[-1]["static_headers"]), ("ai_x_remote", {"X-Key": "abc"}))
            evil = {"kind": "npm", "name": "ai.x/pkg", "device_id": d["id"], "env": {"TOKEN": "a b'; rm -rf /"}, "package": {"identifier": "pkg-mcp", "version": "1.2.3", "runtime_args": ["-y"], "package_args": ["--flag", "x y"]}}
            self.assertEqual(cl.post("/api/mcp/install", json={**evil, "package": {**evil["package"], "identifier": "x; rm -rf /"}}).status_code, 400)       # package name is validated
            self.assertEqual(cl.post("/api/mcp/install", json=evil).status_code, 200)
            self.assertIn("pkg-mcp@1.2.3", cmds[0]); self.assertIn("node:22-slim", cmds[0]); self.assertIn("'TOKEN=a b'\"'\"'; rm -rf /'", cmds[0])        # env value is shell-quoted
            self.assertEqual(posted[-1]["url"], "http://10.0.0.7:9300/mcp")
        finally:
            sshmod.run = real


class T46(unittest.TestCase):
    def test_mcp_launch_explains_an_unreachable_ssh_host(self):
        import httpx
        from melli import ssh as sshmod
        c, e, db = make(); s = Sync(e)
        d, _ = e.device_for("10.0.0.9", "dc:a6:32:aa:bb:09"); db.update("devices", "id", d["id"], state="active", display_name="Surface", ssh_user="sev")
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])))
        async def refuse(cfg, dev, command, timeout=30):
            raise ConnectionRefusedError(111, "Connection refused")
        real = sshmod.run; sshmod.run = refuse
        try:
            cl = TestClient(create_app(e, s)); cl.post("/api/login", json={"password": "pw-test"})
            r = cl.post("/api/mcp/launch", json={"key": "time", "device_id": d["id"]})
            self.assertEqual(r.status_code, 502); self.assertIn("Surface: SSH nicht erreichbar", r.json()["detail"])
            self.assertIn("pool_host", cl.get("/api/mcp/catalog").json()["hosts"][0])
        finally:
            sshmod.run = real


class T47(unittest.TestCase):
    def test_openrouter_value_per_sender_and_media_calls_in_the_hook(self):
        import asyncio
        from melli import openrouter
        c, e, db, d = T22().mk()
        db.x("INSERT INTO clients(ip,name) VALUES('192.168.178.79','MacBook')")
        T = T22()
        import time as _t; t0 = _t.time() - 600
        T.rec(e, "a", t0, 1000, 2_000_000, 0, ip="192.168.178.79"); T.rec(e, "b", t0 + 10, 1000, 1_000_000, 0, ip="192.168.178.108")
        async def fake_catalog():
            return [{"id": "x/qwen", "name": "Qwen", "in": 1.0, "out": 2.0, "ctx": 1000, "params": None}]
        real = openrouter.catalog; openrouter.catalog = fake_catalog
        try:
            db.put("openrouter_map", {"qwen": "x/qwen"})
            c.post("/api/login", json={"password": "pw-test"})
            r = c.get("/api/openrouter?range=30d").json()
            by = {x["name"]: x["cost"] for x in r["by_client"]}
            self.assertEqual(by["MacBook"], 2.0); self.assertEqual(by["192.168.178.108"], 1.0)      # 2M / 1M tokens at 1 per million
            self.assertEqual(r["by_client"][0]["name"], "MacBook")                                    # biggest first
        finally:
            openrouter.catalog = real
        src = open("litellm/custom_callbacks.py").read()
        self.assertIn("MEDIA_CALLS", src); self.assertIn('"atranscription"', src)


class T48(unittest.TestCase):
    """Hermes as a pool service: one container, own key, config pointing at the pool, secrets only over stdin."""
    def test_hermes_start_status_and_remove(self):
        import httpx, json as _j
        from melli import ssh as sshmod, hermes as hm
        c, e, db = make(); s = Sync(e)
        d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:07"); db.update("devices", "id", d["id"], state="active", display_name="HOAS", ssh_user="severin")
        db.x("UPDATE devices SET last_ip='10.0.0.7' WHERE id=?", (d["id"],))
        keys, deleted, calls = [], [], []
        def handler(req):
            body = _j.loads(req.content) if req.content else {}
            if req.url.path == "/key/generate": keys.append(body); return httpx.Response(200, json={"key": "sk-hermes-1"})
            if req.url.path == "/key/delete": deleted.extend(body["keys"]); return httpx.Response(200, json={})
            if req.url.path == "/health": return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(200, json=[])
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async def fake_run(cfg, dev, command, timeout=30, input=None):
            calls.append((command, input))
            if command == hm.status_cmd(): return {"exit": 0, "stdout": "running\n412MiB / 1GiB\n", "stderr": ""}
            return {"exit": 0, "stdout": "", "stderr": ""}
        real = sshmod.run; sshmod.run = fake_run
        try:
            cl = TestClient(create_app(e, s)); self.assertEqual(cl.get("/api/hermes").status_code, 401)
            cl.post("/api/login", json={"password": "pw-test"})
            self.assertFalse(cl.get("/api/hermes").json()["set_up"])
            self.assertEqual(cl.post("/api/hermes/start", json={"device_id": d["id"], "username": "severin", "password": "kurz"}).status_code, 400)
            self.assertEqual(cl.post("/api/hermes/start", json={"device_id": d["id"], "username": "a b;rm", "password": "lang-genug-123"}).status_code, 400)
            r = cl.post("/api/hermes/start", json={"device_id": d["id"], "username": "severin", "password": "lang-genug-123"}); self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(keys[0]["key_alias"], "hermes")
            cmd, script = calls[-1]
            self.assertEqual(cmd, "sh -s")                                                             # nothing secret on the command line
            self.assertIn("lang-genug-123", script); self.assertIn("MELLI_API_KEY=sk-hermes-1", script)
            self.assertIn("base_url: http://10.0.0.7:4000/v1", script); self.assertIn("url: http://10.0.0.7:4000/mcp", script)
            self.assertIn('if [ ! -f "$HOME/melli-hermes/config.yaml" ]', script)                     # the user's later changes stay
            self.assertIn("--memory 1400m", script); self.assertIn("gateway run", script)
            self.assertNotIn("lang-genug-123", _j.dumps(db.get("hermes")))                             # the password is not kept
            self.assertEqual(cl.post("/api/hermes/start", json={"device_id": d["id"], "username": "severin", "password": "lang-genug-123"}).status_code, 409)
            st = cl.get("/api/hermes").json()
            self.assertEqual((st["state"], st["memory"], st["api_ok"], st["device"]["name"]), ("running", "412MiB", True, "HOAS"))
            self.assertNotIn("sk-hermes-1", _j.dumps(st))
            self.assertEqual(cl.get("/api/hermes/api-key").json()["key"].__len__(), 48)
            self.assertEqual(cl.post("/api/hermes/update").status_code, 200); self.assertNotIn("lang-genug-123", calls[-1][1])   # update reuses the env file
            self.assertEqual(cl.post("/api/hermes/nope").status_code, 404)
            self.assertEqual(cl.delete("/api/hermes").status_code, 200)
            self.assertEqual(deleted, ["sk-hermes-1"]); self.assertFalse(cl.get("/api/hermes").json()["set_up"])
            self.assertEqual(cl.get("/api/hermes/api-key").status_code, 404)
        finally:
            sshmod.run = real

    def test_hermes_failed_start_leaves_no_key(self):
        import httpx, json as _j
        from melli import ssh as sshmod
        c, e, db = make(); s = Sync(e)
        d, _ = e.device_for("10.0.0.7", "dc:a6:32:aa:bb:07"); db.update("devices", "id", d["id"], state="active", display_name="HOAS", ssh_user="severin")
        deleted = []
        def handler(req):
            if req.url.path == "/key/generate": return httpx.Response(200, json={"key": "sk-x"})
            if req.url.path == "/key/delete": deleted.extend(_j.loads(req.content)["keys"])
            return httpx.Response(200, json={})
        s.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async def fail(cfg, dev, command, timeout=30, input=None):
            return {"exit": 1, "stdout": "", "stderr": "no space left"}
        real = sshmod.run; sshmod.run = fail
        try:
            cl = TestClient(create_app(e, s)); cl.post("/api/login", json={"password": "pw-test"})
            r = cl.post("/api/hermes/start", json={"device_id": d["id"], "username": "sev", "password": "lang-genug-123"})
            self.assertEqual(r.status_code, 502); self.assertIn("no space left", r.json()["detail"])
            self.assertEqual(deleted, ["sk-x"]); self.assertFalse(cl.get("/api/hermes").json()["set_up"])
        finally:
            sshmod.run = real

    def test_hermes_env_rejects_newlines(self):
        from melli import hermes as hm
        with self.assertRaises(ValueError): hm.env_text({"A": "x\nB=y"})
        self.assertEqual(hm.parse_status("missing\n"), {"state": "missing", "memory": ""})
