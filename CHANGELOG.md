# Changelog

All notable changes to Melli. Versions follow [Semantic Versioning](https://semver.org/); while Melli is below 1.0, settings and the API may still change between minor versions.

"Measured" means tried against real machines in a home pool; everything else is covered by automated tests only.

## [Unreleased]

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
