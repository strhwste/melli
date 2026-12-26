# Changelog

All notable changes to Melli. Versions follow [Semantic Versioning](https://semver.org/); while Melli is below 1.0, settings and the API may still change between minor versions.

"Measured" means tried against real machines in a home pool; everything else is covered by automated tests only.

## [Unreleased]

- A model server stored as a plain "openai" server is asked again what it is: whenever its models change and every 5 minutes. Before, Strata found while it had no model loaded stayed unrecognised, counted with 8,000 tokens of context instead of its real 1,048,576, and every larger request was refused with 400 (seen on the live pool on 26 December).
- The sync releases each model as soon as LiteLLM has it, not at the end of the round, and starts with the models LiteLLM lacks. After a timeout it looks whether the model arrived anyway. Before, two hanging MCP servers (30 s each per model change) kept a running machine out of the pool for about four minutes (503).

## [0.2.0] – 2026-12-19

### Steadier on a busy pool host
Measured on 18 and 19 December: the pool host ran out of memory and swapped (load 30–35 on 4 cores, up to 60 % of the time waiting for the disk, while Jellyfin built trickplay images and SABnzbd unpacked downloads). LiteLLM then took 30 s and more for every model change, Melli itself stalled, and requests failed with 400 "Invalid model name" or 503.
- `auto` only picks models LiteLLM really serves right now (name and `local/` twin). Before, a model whose lock had just ended, or that the sync was still bringing back, was chosen and answered 400.
- The sync carries on after a failed change instead of stopping the whole round, keeps the old deployment if its replacement fails (a model group never runs empty), counts "not found" on delete as done and waits 30 s instead of 10 s. A model counts as gone for `auto` from the moment its delete starts.
- A model server counts as offline only after two missed health checks in a row (setting `offline_after`), so a short stall no longer takes its models out of LiteLLM and back.
- Waiting room: a request whose model is not in LiteLLM at the moment waits until it is back (at most `max_wait_s`); `auto` moves it to a model that is there. Also with the waiting room switched off. When it moves a request, a request pinned to local machines (`local/…`) now stays pinned; before, it lost the pin.
- LiteLLM's own retry no longer keeps a failed request "running" for 15 minutes (LiteLLM reports the failure only once per request, but the retry reports "sent" again). Before, every new request waited 120 s for a machine that was in fact free.
- Strata takes at most 12 MiB per request on its network port (measured: 11 MiB answered, 13 MiB cut off). A failed request of about two thirds of that or more no longer locks the model for everyone; the error names the size. Every failed request over 1 MB is logged with its size (`big_request_failed`). That the conversation which triggered this was really over the limit is not measured yet.
- Covered by tests; on the live pool so far only the normal path is measured (a small `auto` request through LiteLLM, 200 in 2 s, counted correctly).
- Still open: the hook inside LiteLLM keeps its own count of running requests, and LiteLLM's retry leaks it the same way. It only affects the choice between several machines for one model; the fix needs a LiteLLM restart.

### Home Assistant (issue 21)
- MQTT device "Melli" for the whole pool next to the machines: machines online, running requests, requests per minute, tokens today, savings today and over 30 days, energy cost today, share answered locally, the last 15 requests (names and numbers, never contents), LiteLLM, Hermes (if Melli runs it), version. Every pool entity carries an attribute `melli_key`, so the dashboard card finds them whatever they are called.
- **Savings now use your OpenRouter comparison models**, the same calculation as the statistics page (`openrouter.savings`). Before, Home Assistant got a figure based on a made-up example price (3/15 per million tokens), about 25 times too high on real data. Without a price list, or if no used model has a price, the value is "unknown". Both paths give the same 30-day figure on a copy of the live database (measured).
- A local model that is another quantisation of a catalog model (`qwen4-35b-a3b-…-iq3_xxs`) is matched to it automatically if the size is the same; your own choice still wins.
- Settings → Strom & Kosten: exchange rate for the dollar prices.
- For the dashboard card: tokens per hour (today, yesterday) and per day (14 days), tokens per app today, comparison with yesterday at the same time of day for tokens and savings, speed today (median tokens/s, time to first token), and the services of the pool (LLM, speech-to-text, text-to-speech, images: ready / on demand / off).
- The running requests (app, model, machine, start time; never contents) reach Home Assistant within about 2 seconds instead of 30.
- After a lost MQTT connection the old publishing loops are stopped before new ones start.
- Three states per machine: a model server answers / on, but no model server / off. "Erreichbar" now means "the machine is on".
- Button "Schlafen legen" (standby over SSH) for machines Wake-on-LAN can bring back. Covered by tests, not tried on a real machine.
- Entities of removed or renamed machines are taken back.
- `GET /api/status`: the new block `pool` (tokens, costs, savings) needs a key with the right "Status lesen" (tick it when creating the key). Version, aliases and machine count stay readable with any key.

## [0.1.9] – 2026-12-15

### `auto` reports what the pool can do
- The `auto` entry in LiteLLM now carries the biggest context any model in the pool has (`max_input_tokens`, the maximum a model supports, not what happens to be loaded) and `supports_vision` if any model reads images. Melli's sync updates it whenever the pool changes (a new value gives `auto` a new deployment id, swapped like any other change), so clients that ask LiteLLM (`/model/info`) always see the current values. Covered by a test; clients with their own setting (OpenCode reads its config file) still need the limit there.

## [0.1.8] – 2026-12-15

### `auto` and images
- Melli now reads whether a model understands images: Strata reports it in `/v1/models` (`architecture.input_modalities` contains `image`, measured against two real Strata servers), LM Studio models of type `vlm` count too; Ollama does not say, so it stays "unknown". Stored per offer (`offers.vision`, NULL = unknown).
- A request with an image part now goes only to models that read images in `auto`; if none is known, models with unknown ability come next, and if there are none either the choice stays as it was and the reason says a text model may drop the image. Covered by tests; a dry run against a copy of the live database picked a Strata model. A real image request through :4000 is not measured yet.

## [0.1.7] – 2026-12-15

### More inference engines (issue 24)
- New server type **Strata**: recognised by `owned_by: "strata"` on `/v1/models` (the network port of Strata, 47832 by default, serves only the model API and answers 404 on `/health`); the docs variant with `"loaded"` in `/health` on :8080 is accepted too. Model list, loaded state and context length come from `/v1/models`. Measured against a real Strata (Qwen4-35B-A3B).
- New server type **Xyntetik Runner**: shares port 8080 with llama.cpp, told apart by the extra fields (`active_requests`, `rss_bytes`) in `/health`. Covered by tests from the manual only, not measured.
- Load and unload for Strata (`POST /load`, `/unload`) and unload for Xyntetik Runner are wired into the model control; not yet tried against a real server.
- Strata and Xyntetik Runner send their own speed (`timings`) with every answer; Melli still computes tokens per second itself.

### Hermes
- The Hermes container runs on a derived image with a VNC + XFCE desktop baked in (TigerVNC, xfce4-panel, xfwm4, xfdesktop4, xfce4-terminal, D-Bus and X11 tools, fonts). Melli recreates the Hermes container on every start and update, so packages installed inside it were lost every time; the desktop stack is now built into the image and survives starts, updates, and reboots. The package list lives in `melli/hermes.py` (`DESKTOP_PKGS`). Measured: the packages are still present after a recreate via the update flow.

### Speech servers (STT and TTS)
- Switch "Automatisch ausschalten" per speech server in Settings → Geräte: with it off, Melli still starts that server on demand but never stops it by itself; on (default) it stops it again after the idle time. The setting belongs to each service, so one can stay on while another switches off. A global switch tried in between (never released) is migrated to the per-service setting once. Covered by tests.
- Fixed: the liveness check only tried `/health`; servers that answer on `/healthz` (Talkies) counted as broken and were stopped right after they started. Both paths are tried now. Measured against a real Talkies container.
- Fixed: a container that serves both audio routes (Talkies) was registered as STT and TTS server at the same time. The scan now tells them apart by the modality the models report on `/v1/models`. Measured: three containers of the same image are now one STT, one streaming STT and one TTS.
- Fixed: a speech server switched off in Settings could not be switched back on from the web UI. Switching off forgets the container name, and the UI had no field to enter it; auto-detection also used a shell pipe (`xargs`) that does not exist on Windows machines. The name is now remembered and offered again, the UI has a Container field, and detection runs as two plain commands. Covered by tests; measured on a Windows machine.

## [0.1.5] – 2026-12-06

### Restart
- Settings → Über Melli → Version & Neustart has a button "Melli neu starten". Melli ends itself, Docker starts it again, the page waits and reloads. Settings stay.
- Watchdog: if Melli stops answering for two minutes (something blocks it), it restarts on its own.
- After a reboot of the host Melli comes back by itself (Docker `restart: unless-stopped`); measured after a reboot of the pool host.

## [0.1.4] – 2026-12-05

### Phones in the pool (issue #14, after the first real phone test)
- Measured: an Android phone with OlliteRT is found on port 8000 and joins the pool.
- Fixed: models of the same size are in the same size class. Before, `auto` called the phone's 4B model "bigger than needed" next to a 4B model on a laptop, only because of the order.
- A device that names itself differently in the WLAN and in Tailscale ("Phone-15" vs "Phone 15") is now one device, reachable either way; the duplicate entry disappears. Melli also checks the ports where a server ran before on every address, so a phone's app on port 8000 is found over Tailscale too. Not yet tried away from home.

## [0.1.3] – 2026-12-05

Covered by automated tests and a local click-through with a stand-in server; not yet tried with a real phone.

### Phones and new hardware (issue #14)
- The Geräte page lists devices on the network that could compute but have no model server yet ("Gefunden, noch nicht eingerichtet"), guessed from the device name; TVs, routers and unknown devices are folded away, smart-home devices hidden. "Zustand" shows how many could join.
- A setup assistant walks through a new device: what it is, for phones how much memory and what to expect (model size, speed, iOS only in the foreground), a free open-source setup guide (OlliteRT or Termux + Ollama on Android; LM Studio/Ollama on computers), then checks the guide's ports and adds it to the pool. Phones join with a low priority and a memory budget of 40 % of their RAM.
- Device cards are cleaner and clickable; checkboxes look like on/off switches everywhere.

## [0.1.2] – 2026-12-05

Covered by automated tests and a local click-through; not yet looked at with real data.

### Settings tidied up (issue #13)
- Settings are grouped: Start (new "Zustand" page), Zugang, Modelle, Rechner, Dienste, Über Melli. On the phone the bar still scrolls sideways, with a divider and small group name between groups.
- "Zustand" shows at a glance whether machines answer, LiteLLM has the model list, the network scan runs, what the weekly report found, whether notifications are set up, whether data can leave the house, and the version; each line jumps to the page that fixes it. "Tools verbinden" (addresses, default key) moved here from the overview.
- Merged: everything about `auto` is one section with one save button; external providers, the cloud fallback switch and the privacy check are one page ("Cloud & Datenschutz"); the SSH and model-server guides are part of "Netz & Suche"; Home Assistant plugs moved to "Strom & Kosten"; tool pre-filtering moved to "Werkzeuge (MCP)". "Allgemein" is gone.
- Overview: "Was gerade passiert ist" shortened to 6 lines with a link to the statistics; a hint appears only when LiteLLM lacks the model list or the weekly report has important findings.
- Old addresses (`#settings/general`, `routing`, `access`, …) still work; links inside the app no longer reload the page.

## [0.1.1] – 2026-12-05

Unless marked "measured", covered by automated tests only.

### Version and weekly report
- The version number comes from the newest git tag (`v0.1.1` → 0.1.1): releasing a version means setting a tag, nothing is edited by hand; changes after it are counted ("dazu 3 Änderungen seit Version 0.1.1"). `deploy/update.sh` fetches tags and rebuilds when a new tag lands on the running commit.
- The version sits as a small pill next to the logo; Settings → "Über Melli" shows date, last change and the last 15 changes. `deploy/update.sh` and the image workflow record them at build time (`melli/_build.json`); `/api/health` carries the version as `build`.
- Settings → "Wochenbericht": what Melli noticed in the last 7 days, from fixed rules over the statistics. Split into improvements to Melli itself (with an issue draft: numbers only, machine names replaced, opened on GitHub only by the user's click) and hints for the household that never leave the house. Findings that went quiet after a newer version are kept apart as "vielleicht behoben". Measured against the real statistics.
- Settings moved to the bottom of the sidebar; the "Befehle" button is gone (⌘K still works).

### Decision models and privacy
- Model recommendations per machine from Hugging Face, downloads, storage and delete hints; decision models (LM Studio `/v1/systemone`) recognised by their GGUF header. Measured with LiquidAI d1-2B.
- `auto` asks a decision model how hard a request is and whether it is private. Private requests stay local; the cloud needs the decision model's explicit "unbedenklich" (fail-closed, check switched off = nothing goes out). The whole request is read: system prompt, tools, tool calls and results, in parts that are remembered for 24 h. Rules and own word list in the app. Measured on the Surface.
- `auto` may unload idle models to load a better-fitting one (never one used in the last 15 minutes, never the embedding model, the decision model last); speech servers keep room and are never unloaded.
- A model that failed to load is blocked for an hour and tried once more with a small context; fallbacks prefer loaded models on idle machines, also for continued conversations. LM Studio's real file sizes are used. Measured: the fallback after a load failure happens in LiteLLM 1.111.
- Agent on Windows reads graphics memory like the Task Manager (nvidia-smi showed far too little on a laptop with two graphics chips) and starts right after a reinstall.

### Pool and routing
- `auto` may now load a better-fitting model when every loaded one is too small for the task (setting, on by default). Only for a request it has sized up, only on a machine that is "frei" or in pool mode, runs nothing and has the memory. The reason says "wird geladen auf …", and the maximum wait per request grows by 180 s for that request.

- `auto` may fall back to an external provider when no local model is available at all (setting, off by default). Never for "nur lokal" keys, child keys, Stinson partners or forwarded requests.

### Tools
- Web search with one button: Melli starts SearXNG on a machine with Docker (JSON API on, limiter off), checks a real search, then adds the MCP tool "Websuche" for all clients and LiteLLM's search endpoint `/v1/search/searxng`. Removing it deletes both containers and the search tool.

### Access profiles
- Keys for children (or anyone who should not have everything): only the MCP tools you tick (read-only ones are pre-ticked), LiteLLM's built-in word filter "melli-kinderschutz" on question and answer, a short child-friendly system note, always local only. Rights can be changed later. The console stays admin-only.
- MCP servers registered by Melli now sit in the access group "melli-alle" instead of being open to every key; Melli moves existing servers and keys over once (keys first). Stinson partner keys no longer see MCP tools. Keys created directly in LiteLLM need the group to see tools.
- Tool filter per key: when a client sends many tools (Home Assistant sends about 70), only the ones that fit the question go to the model (default at most 12, tools already used in the conversation always stay). Uses the embedding model set for `auto`; without it, all tools pass. LiteLLM's own semantic tool filter is not used because it is global and also removes the client's own tools (e.g. OpenCode's).
- Guardrails per key normally need a LiteLLM Enterprise licence; Melli's hook adds a key's guardrails to each request instead, which LiteLLM runs for free.

### Skills
- New "Skills für alle" section under Werkzeuge: shows LiteLLM's skill catalog with the command to add it to Claude Code. With the newer LiteLLM Skills Hub you upload a ZIP with a SKILL.md; with v1.83 you register a Claude Code plugin from a git repository. Older LiteLLM: Melli says the catalog is missing.

## [0.1.0] – 2026-12-02

First public version.

### Pool and routing
- Finds LM Studio, Ollama, llama.cpp, vLLM, Whisper, TTS and ComfyUI servers in the home network and offers them for the pool (measured).
- One OpenAI- and Anthropic-compatible address through LiteLLM; Melli keeps LiteLLM's model list in sync (measured).
- `model: "auto"` picks among models that are already loaded, by task size, current load and past speed; every request stores the reason in German (measured). Mode "klug": a small loaded model rates the request first.
- Waiting room: chat requests wait until a machine has a free slot (off by default, measured).
- Notices sleeping machines, leaves them out and can wake them with Wake-on-LAN; smart plugs via Home Assistant with a safe switch-off.
- Speech servers on demand: Melli starts the Whisper container when a request needs it and stops it after an idle time (measured).

### Web console (German, works on a phone)
- Live flow of requests from tools to machines, statistics per sender with an OpenRouter price comparison, model load/unload per button.
- Agent for Linux, macOS and Windows (busy, battery, GPU), installable from the console over SSH.
- MCP: manage MCP servers, search the official registry, Melli itself as an MCP server.
- Hermes Agent can be started on the pool host from the settings.

### Operations
- `docker compose` setup with LiteLLM, Postgres and the control plane; `deploy/update.sh` pulls `main`, rebuilds and checks health.
- Ready-made image `ghcr.io/strhwste/melli` for x86 and ARM; agent programs for every system attached to each release.

[Unreleased]: https://github.com/strhwste/melli/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/strhwste/melli/releases/tag/v0.1.0
