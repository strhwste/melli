# Changelog

All notable changes to Melli. Versions follow [Semantic Versioning](https://semver.org/); while Melli is below 1.0, settings and the API may still change between minor versions.

"Measured" means tried against real machines in a home pool; everything else is covered by automated tests only.

## [Unreleased]

Everything in this section is covered by automated tests only and was checked against the LiteLLM source (v1.83.14-stable and main); none of it has been tried on real machines yet.

### Dashboard
- The overview shows which Melli runs: version number, date and title of the last change, and a link to that change on GitHub. `deploy/update.sh` and the image workflow record it at build time (`melli/_build.json`); `/api/health` carries it as `build`.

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
