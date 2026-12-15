"""F21 (context: prompt and answer length apart, clamping, overflow error, unknown context = 8000) and
F22.2/F22.5/F22.6 (always-local aliases, local pinning after every branch, fail-closed hook)."""
import asyncio, importlib.util, json, os, re, sys, tempfile, threading, types, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from melli.db import DB
from melli.engine import Engine
from melli.litellm_sync import Sync
from melli import tokens

CFG = {"admin_password": "pw-test", "internal_token": "tok", "data_dir": tempfile.mkdtemp(), "litellm_url": "http://127.0.0.1:1", "litellm_master_key": "k"}

# OpenCode's overflow detection (anomalyco/opencode packages/ai/src/provider-error.ts), the two patterns our message aims at
OPENCODE = [re.compile(r"maximum context length is \d+ tokens", re.I), re.compile(r"context[_ ]length[_ ]exceeded", re.I)]
OPENCODE_EXCLUDE = [re.compile(p, re.I) for p in (r"rate limit", r"too many requests", r"max[_ ]tokens must be less than")]


def hook():
    for mod in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger"):
        sys.modules.setdefault(mod, types.ModuleType(mod))
    sys.modules["litellm.integrations.custom_logger"].CustomLogger = object
    spec = importlib.util.spec_from_file_location("hook_ctx", "litellm/custom_callbacks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def engine():
    db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
    return Engine(db, dict(CFG)), db


def offer(e, db, name, model, loaded=1, ctx=None, lctx=None, server="lmstudio", ip="10.0.0.5", mac="dc:a6:32:aa:bb:cc", size=None):
    d, _ = e.device_for(ip, mac)
    db.update("devices", "id", d["id"], state="active", display_name=name)
    ep = db.one("SELECT id FROM endpoints WHERE device_id=? AND server_type=?", (d["id"], server))
    eid = ep["id"] if ep else db.x("INSERT INTO endpoints(device_id,server_type,port,base_url,status) VALUES(?,?,?,?,?)", (d["id"], server, 1234, f"http://{ip}:1234", "online"))
    db.x("INSERT INTO offers(endpoint_id,model_id,loaded,context_length,loaded_context,size_bytes) VALUES(?,?,?,?,?,?)", (eid, model, loaded, ctx, lctx, size))
    return d


SAMPLES = [
    {"messages": [{"role": "user", "content": "x" * 3500}], "max_tokens": 100},
    {"messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "data:" + "A" * 100000}}]},
                  {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "read", "arguments": "{\"path\": \"/a/b\"}"}}]},
                  {"role": "tool", "content": "file body " * 50}],
     "tools": [{"type": "function", "function": {"name": "read", "description": "Read a file", "parameters": {"type": "object"}}}], "max_completion_tokens": 32000},
    {"system": [{"type": "text", "text": "You are Claude Code"}], "messages": [{"role": "user", "content": [{"type": "tool_result", "content": [{"type": "text", "text": "ok" * 400}]}]},
                                                                             {"role": "assistant", "content": [{"type": "tool_use", "name": "bash", "input": {"cmd": "ls -la"}}]}], "max_tokens": 32000},
    {"input": [{"role": "user", "content": [{"type": "input_text", "text": "Hallo"}]}, {"type": "function_call", "name": "f", "arguments": "{}"},
               {"type": "function_call_output", "output": "x" * 700}], "instructions": "be brief", "max_output_tokens": 500},
    {"input": "plain responses input"}, {"prompt": "legacy completion"},
    {"messages": None}, {"messages": "oops"}, {"messages": [None, 3, "str", {"content": 5}, {"content": {"text": "d"}}]}, None, [], {"tools": "x", "system": 7, "max_tokens": "lots"},
]


class Estimate(unittest.TestCase):
    def test_hook_copy_matches_melli_tokens(self):
        m = hook()
        for s in SAMPLES:
            self.assertEqual(m.estimate_prompt(s), tokens.estimate_prompt(s), s if not isinstance(s, dict) else list(s))
            self.assertEqual(m.out_tokens(s), tokens.out_tokens(s))
        for have in (4096, 8000, 99584, 262144):
            self.assertEqual(m.margin(have), tokens.margin(have))
            self.assertEqual(m.fits(5000, have), tokens.fits(5000, have))
        self.assertEqual((m.MIN_OUT, m.DEFAULT_CTX, m.OUT_KEYS), (tokens.MIN_OUT, tokens.DEFAULT_CTX, tokens.OUT_KEYS))

    def test_prompt_counts_tools_tool_calls_and_overhead_but_not_the_answer(self):
        self.assertEqual(tokens.estimate_prompt(SAMPLES[0]), 1000 + tokens.MSG_OVERHEAD)       # max_tokens is NOT in the prompt any more
        self.assertEqual(tokens.out_tokens(SAMPLES[0]), 100)
        bare = {"messages": [{"role": "user", "content": "hi"}]}
        with_tools = {**bare, "tools": SAMPLES[1]["tools"]}
        self.assertGreater(tokens.estimate_prompt(with_tools), tokens.estimate_prompt(bare))
        n = tokens.estimate_prompt(SAMPLES[1])
        self.assertLess(n, 2000)                                    # the base64 image counts flat, not by its 100k characters
        self.assertGreater(n, tokens.IMAGE_TOKENS)
        self.assertGreater(tokens.estimate_prompt(SAMPLES[2]), 200)                           # tool_result text and tool_use input count
        self.assertGreater(tokens.estimate_prompt(SAMPLES[3]), 200)                           # Responses input and function_call_output count
        self.assertEqual(tokens.out_tokens(SAMPLES[1]), 32000); self.assertEqual(tokens.out_tokens(SAMPLES[3]), 500)
        self.assertEqual(tokens.out_tokens({"max_tokens": "lots"}), 0)

    def test_fits_uses_minimum_answer_and_reserve(self):
        self.assertTrue(tokens.fits(6000, 8000))                    # 6000 + 1024 + 256 <= 8000
        self.assertFalse(tokens.fits(6800, 8000))
        self.assertEqual(tokens.margin(99584), 1991)
        self.assertEqual(tokens.effective_ctx(1, 8192, 131072), 8192)
        self.assertEqual(tokens.effective_ctx(0, None, 131072), 131072)
        self.assertEqual(tokens.effective_ctx(1, None, None), tokens.DEFAULT_CTX)          # F21.4: phone, Ollama, plain OpenAI server


class RouteCheck(unittest.TestCase):
    def test_have_is_the_largest_context_and_unknown_is_8000(self):
        e, db = engine()
        offer(e, db, "Xiaomi-14T-Pro", "gemma", server="openai", ip="10.0.0.7", mac="aa:aa:aa:aa:aa:01")      # phone: no context known
        r = e.route_check("gemma", 15000)
        self.assertEqual(r["have"], 8000); self.assertEqual(r["context_short"]["have"], 8000)
        self.assertIsNone(e.route_check("gemma", 3000)["context_short"])
        offer(e, db, "pc", "gemma", lctx=32768, ip="10.0.0.8", mac="aa:aa:aa:aa:aa:02")
        r = e.route_check("gemma", 15000)
        self.assertEqual(r["have"], 32768); self.assertIsNone(r["context_short"])

    def test_opencode_case_no_longer_refused(self):
        e, db = engine()
        offer(e, db, "pc", "qwen", lctx=99584, ctx=262144)
        r = e.route_check("qwen", 67000)                            # live: ~67k prompt + 32k max_tokens was refused with 413
        self.assertIsNone(r["context_short"]); self.assertEqual(r["have"], 99584)
        cs = e.route_check("qwen", 99000)["context_short"]
        self.assertEqual((cs["need"], cs["have"], cs["reload_possible"]), (99000, 99584, True))

    def test_old_hook_until_litellm_restart_keeps_old_meaning(self):
        """deploy order: control is updated by cron, the hook only after a LiteLLM restart. An old hook sends need = prompt + max_tokens."""
        e, db = engine()
        offer(e, db, "pc", "qwen", lctx=99584, ctx=262144)
        self.assertIsNone(e.route_check("qwen", 99000, legacy=True)["context_short"])          # sum fits: no new 1024 + reserve on top
        self.assertIsNotNone(e.route_check("qwen", 99700, legacy=True)["context_short"])

    def test_alias_rows_carry_context_and_always_local(self):
        e, db = engine()
        offer(e, db, "pc", "qwen", lctx=16384)
        db.x("INSERT INTO aliases(name,models,strategy,always_local) VALUES(?,?,?,1)", ("digiwohl-chat", json.dumps(["qwen"]), "schnell"))
        db.x("INSERT INTO externals(name,litellm_model,rule) VALUES(?,?,?)", ("digiwohl-chat", "openai/gpt-4o", "lokal-sonst-extern"))
        r = e.route_check("digiwohl-chat", 20000)                    # used to raise KeyError (alias rows had no context columns)
        self.assertTrue(r["always_local"]); self.assertEqual(r["context_short"]["have"], 16384)
        self.assertEqual(r["rule"], "lokal"); self.assertFalse(r["has_external"])     # an always-local alias ignores external entries
        self.assertFalse(e.route_check("qwen")["always_local"])
        self.assertEqual(e.route_check("local/qwen")["online"], ["pc"])                # twins resolve to the same devices


class Sync22(unittest.TestCase):
    def test_twins_for_every_local_deployment_and_always_local_never_external(self):
        e, db = engine()
        offer(e, db, "pc", "qwen", lctx=16384)
        offer(e, db, "Xiaomi", "gemma", server="openai", ip="10.0.0.7", mac="aa:aa:aa:aa:aa:01")
        offer(e, db, "hoas", "Systran/faster-whisper-small", server="whisper", ip="10.0.0.9", mac="aa:aa:aa:aa:aa:03")
        db.x("INSERT INTO aliases(name,models,strategy,always_local) VALUES(?,?,?,1)", ("digiwohl-chat", json.dumps(["qwen"]), "schnell"))
        db.x("INSERT INTO aliases(name,models,strategy) VALUES(?,?,?)", ("digiwohl-stt", json.dumps(["Systran/faster-whisper-small"]), "schnell"))
        db.x("INSERT INTO externals(name,litellm_model,rule) VALUES(?,?,?)", ("digiwohl-chat", "openai/gpt-4o", "extern"))
        db.x("INSERT INTO externals(name,litellm_model,rule) VALUES(?,?,?)", ("gpt-4o", "openai/gpt-4o", "extern"))
        w = Sync(e).desired()
        names = {}
        for v in w.values():
            names.setdefault(v["model_name"], []).append(v)
        for n in ("qwen", "gemma", "digiwohl-chat", "digiwohl-stt", "whisper-1", "Systran/faster-whisper-small"):
            self.assertIn("local/" + n, names, n)
            self.assertTrue(all(x["model_info"].get("melli") and not x["model_info"].get("external") for x in names["local/" + n]))
        self.assertTrue(all(not x["model_info"].get("external") for x in names["digiwohl-chat"]))     # the always-local alias has no external row
        self.assertEqual(names["digiwohl-chat"][0]["litellm_params"]["api_base"], "http://10.0.0.5:1234/v1")   # and its "extern" rule is ignored
        self.assertEqual(names["digiwohl-stt"][0]["model_info"]["mode"], "audio_transcription")     # F22.3: speech under an alias
        self.assertNotIn("local/gpt-4o", names)                                                      # nothing local behind an external name
        self.assertEqual(names["gemma"][0]["model_info"]["ctx"], 8000)                                # F21.4: phone gets the cautious default
        self.assertEqual(names["qwen"][0]["model_info"]["ctx"], 16384)


class Auto21(unittest.TestCase):
    def test_hermes_case_big_prompt_never_goes_to_the_phone(self):
        from melli import auto
        auto.STICKY.clear()
        e, db = engine()
        offer(e, db, "Xiaomi-14T-Pro", "Gemma-4-E4B-it", server="openai", ip="10.0.0.7", mac="aa:aa:aa:aa:aa:01")
        db.update("devices", "id", 1, priority=9)
        offer(e, db, "pc", "qwen3-30b", lctx=32768, ip="10.0.0.8", mac="aa:aa:aa:aa:aa:02")
        big = {"messages": [{"role": "user", "content": "x" * (15000 * 35 // 10)}]}
        r = asyncio.run(auto.decide(e, big))
        self.assertEqual(r["model"], "qwen3-30b")
        self.assertNotIn("Gemma-4-E4B-it", r["fallbacks"])
        f = auto.features({"messages": [{"role": "user", "content": "hi"}], "max_tokens": 32000})
        self.assertLess(f["tokens"], 2000)                          # the answer length no longer counts as prompt
        self.assertEqual(auto.features({"messages": [], "prompt_tokens": 4321})["prompt"], 4321)   # the hook's estimate wins


class FakeControl:
    """/internal/* of the control plane, answers per path; records what the hook sent"""
    def __init__(self, answers):
        self.answers, self.seen = answers, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                path = self.path.split("?")[0]
                outer.seen.append((path, self.path, body))
                a = outer.answers.get(path, {"ok": True})
                code, out = (a if isinstance(a, tuple) else (200, a))
                if callable(out):
                    out = out(self.path, body)
                self.send_response(code); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(json.dumps(out).encode())
            do_GET = do_POST = _do
            def log_message(self, *a): pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()


class Key:
    def __init__(self, **md):
        self.metadata, self.key_alias = md, "test"


RC = {"online": ["pc"], "offline": [], "wake": [], "known": True, "rule": "lokal", "have": 99584, "context_short": None, "always_local": False, "alias_strategy": None, "limits": {}}


class Hook22(unittest.TestCase):
    def run_hook(self, answers, data, key=None, call_type="acompletion"):
        m = hook(); fc = FakeControl(answers); m.CP = fc.url; m.WAIT_CALLS = set()
        try:
            return m, fc, asyncio.run(m.MelliHandler()._pre_call(key or Key(), None, data, call_type))
        finally:
            fc.close()

    def test_opencode_answer_length_is_clamped(self):
        data = {"model": "qwen", "messages": [{"role": "user", "content": "x" * (67000 * 35 // 10)}], "max_tokens": 32000}
        m, fc, out = self.run_hook({"/internal/route-check": RC}, data)
        prompt = m.estimate_prompt(data)
        self.assertEqual(out["max_tokens"], 99584 - prompt - m.margin(99584))
        self.assertEqual(out["metadata"]["melli_need"], 99584)                    # pick() keeps only deployments that hold it all
        self.assertIn("gekürzt", out["metadata"]["melli_reason"])
        self.assertIn(f"need={prompt}", fc.seen[0][1])                            # route-check gets the prompt only
        small = {"model": "qwen", "messages": [{"role": "user", "content": "hi"}], "max_completion_tokens": 500}
        m, fc, out = self.run_hook({"/internal/route-check": RC}, small)
        self.assertEqual(out["max_completion_tokens"], 500)

    def test_too_big_is_an_openai_overflow_error(self):
        from fastapi import HTTPException
        rc = {**RC, "context_short": {"need": 99000, "have": 99584, "reload_possible": False}}
        data = {"model": "qwen", "messages": [{"role": "user", "content": "x" * (99000 * 35 // 10)}], "max_tokens": 32000}
        with self.assertRaises(HTTPException) as cm:
            self.run_hook({"/internal/route-check": rc}, data)
        self.assertEqual(cm.exception.status_code, 400)
        msg = cm.exception.detail
        self.assertTrue(all(p.search(msg) for p in OPENCODE), msg)
        self.assertFalse(any(p.search(msg) for p in OPENCODE_EXCLUDE))
        self.assertIn("Melli:", msg)

    def test_local_key_pins_model_and_every_fallback(self):
        data = {"model": "qwen", "messages": [{"role": "user", "content": "hi"}], "fallbacks": ["gpt-4o", {"qwen": ["mistral"]}, 7]}
        m, fc, out = self.run_hook({"/internal/route-check": {**RC, "rule": "lokal-sonst-extern"}}, data, Key(local_only=True))
        self.assertEqual(out["model"], "local/qwen")
        self.assertEqual(out["fallbacks"], ["local/gpt-4o", {"local/qwen": ["local/mistral"]}])

    def test_always_local_alias_pins_any_key_and_alias_auto_branch(self):
        rc = {**RC, "always_local": True, "alias_strategy": "auto"}
        dec = {"model": "qwen", "fallbacks": ["mistral"], "reason": "r", "private": False}
        data = {"model": "digiwohl-chat", "messages": [{"role": "user", "content": "hi"}]}
        m, fc, out = self.run_hook({"/internal/route-check": rc, "/internal/decide": dec}, data, Key())
        self.assertEqual(out["model"], "local/qwen"); self.assertEqual(out["fallbacks"], ["local/mistral"])
        self.assertTrue([b for p, _, b in fc.seen if p == "/internal/decide"][0]["local_only"])        # decide never offers the cloud
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as cm:                                                      # partners never get it
            self.run_hook({"/internal/route-check": rc}, dict(data), Key(partner="p1"))
        self.assertEqual(cm.exception.status_code, 403)

    def test_top_level_auto_private_choice_stays_local(self):
        dec = {"model": "qwen", "fallbacks": ["gpt-4o"], "reason": "r", "private": True}
        data = {"model": "auto", "messages": [{"role": "user", "content": "meine Diagnose"}]}
        m, fc, out = self.run_hook({"/internal/route-check": RC, "/internal/decide": dec}, data, Key())
        self.assertEqual(out["model"], "local/qwen"); self.assertEqual(out["fallbacks"], ["local/gpt-4o"])
        dec2 = {**dec, "private": False}
        m, fc, out = self.run_hook({"/internal/route-check": RC, "/internal/decide": dec2}, {"model": "auto", "messages": [{"role": "user", "content": "x"}]}, Key())
        self.assertEqual(out["model"], "qwen")                                                            # cleared: may fall back outside

    def test_media_calls_follow_the_same_local_rules(self):
        rc = {**RC, "always_local": True}
        data = {"model": "digiwohl-stt", "file": b"x"}
        m, fc, out = self.run_hook({"/internal/route-check": rc, "/internal/ondemand": {"ok": True}}, data, Key(), call_type="atranscription")
        self.assertEqual(out["model"], "local/digiwohl-stt")
        self.assertIn(("/internal/ondemand", "/internal/ondemand", {"model": "digiwohl-stt", "id": out["metadata"]["melli_req"]}), fc.seen)
        m, fc, out = self.run_hook({"/internal/route-check": RC, "/internal/ondemand": {"ok": True}}, {"model": "whisper-1"}, Key(profile="kind"), call_type="atranscription")
        self.assertEqual(out["model"], "local/whisper-1")

    def test_control_unreachable_or_broken_refuses_with_503(self):
        from fastapi import HTTPException
        m = hook(); m.CP = "http://127.0.0.1:9"; m.CP_RETRY_S = 0.7
        data = {"model": "qwen", "messages": [{"role": "user", "content": "hi"}]}
        with self.assertRaises(HTTPException) as cm:
            asyncio.run(m.MelliHandler().async_pre_call_hook(Key(), None, dict(data), "acompletion"))
        self.assertEqual(cm.exception.status_code, 503); self.assertIn("Steuerung nicht erreichbar", cm.exception.detail)
        for ans in ((500, {"x": 1}), (401, {"detail": "no"}), (200, ["not", "a", "dict"])):
            with self.assertRaises(HTTPException) as cm:
                m2 = hook(); m2.CP_RETRY_S = 0.5; fc = FakeControl({"/internal/route-check": ans}); m2.CP = fc.url
                try:
                    asyncio.run(m2.MelliHandler().async_pre_call_hook(Key(), None, dict(data), "acompletion"))
                finally:
                    fc.close()
            self.assertEqual(cm.exception.status_code, 503, ans)
        with self.assertRaises(HTTPException) as cm:                                     # auto decision unreachable: no free pass either
            asyncio.run(m.MelliHandler().async_pre_call_hook(Key(), None, {"model": "auto", "messages": []}, "acompletion"))
        self.assertEqual(cm.exception.status_code, 503)

    def test_hook_marks_new_need_and_internal_route_honours_it(self):
        m, fc, out = self.run_hook({"/internal/route-check": RC}, {"model": "qwen", "messages": [{"role": "user", "content": "hi"}]})
        self.assertTrue(any(p == "/internal/route-check" and "v=2" in full for p, full, _ in fc.seen), fc.seen)

    def test_slow_control_is_not_retried_and_refused(self):
        from fastapi import HTTPException
        import time as _t
        m = hook(); m.CP_RETRY_S = 5.0
        fc = FakeControl({"/internal/route-check": lambda path, body: (_t.sleep(1.5), RC)[1]}); m.CP = fc.url
        try:
            t0 = _t.monotonic()
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(m.cp_call("GET", "/internal/route-check", params={"model": "x"}, timeout=0.5))
            self.assertEqual(cm.exception.status_code, 503)
            self.assertLess(_t.monotonic() - t0, 1.4)                                         # one try, no retry loop on a read timeout
            self.assertEqual(len(fc.seen), 1)
        finally:
            fc.close()

    def test_bug_in_hook_fails_closed(self):
        from fastapi import HTTPException
        m = hook(); fc = FakeControl({"/internal/route-check": RC}); m.CP = fc.url
        def boom(_):
            raise RuntimeError("kaputt")
        m.estimate_prompt = boom
        try:
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(m.MelliHandler().async_pre_call_hook(Key(), None, {"model": "qwen", "messages": []}, "acompletion"))
        finally:
            fc.close()
        self.assertEqual(cm.exception.status_code, 503); self.assertIn("RuntimeError", cm.exception.detail)

    def test_odd_input_does_not_crash(self):
        rc = {**RC, "have": None}
        for data in ({"model": "qwen", "messages": None, "max_tokens": None}, {"model": "qwen", "messages": [{"content": [None, 1, {"type": "text"}]}], "metadata": None},
                     {"model": "qwen", "input": [{"type": "x"}], "max_output_tokens": "viel"}):
            m, fc, out = self.run_hook({"/internal/route-check": rc}, data, Key(local_only=True), call_type="aresponses")
            self.assertEqual(out["model"], "local/qwen")


class Pick21(unittest.TestCase):
    def test_unknown_context_is_not_fits(self):
        m = hook()
        phone = {"litellm_params": {"order": 1}, "model_info": {"id": "p", "device": "Xiaomi", "melli": True}}           # ctx unknown -> 8000
        pc = {"litellm_params": {"order": 9}, "model_info": {"id": "c", "device": "pc", "melli": True, "ctx": 32768}}
        ext = {"litellm_params": {"order": 900}, "model_info": {"id": "x", "melli": False, "external": True}}
        self.assertEqual(m.pick([phone, pc], need=15000)[0]["model_info"]["id"], "c")
        self.assertEqual(m.pick([phone, pc], need=4000)[0]["model_info"]["id"], "p")
        self.assertEqual(m.pick([phone, ext], need=15000)[0]["model_info"]["id"], "x")              # an external limit is not ours to guess

    def test_listing_hides_twins_from_normal_keys_only(self):
        m = hook(); h = m.MelliHandler()
        names = ["qwen", "local/qwen"]
        self.assertEqual(asyncio.run(h.async_filter_listed_models(Key(), names)), ["qwen"])
        admin = Key(); admin.user_role = "LitellmUserRoles.PROXY_ADMIN"
        self.assertEqual(asyncio.run(h.async_filter_listed_models(admin, names)), names)


if __name__ == "__main__":
    unittest.main()
