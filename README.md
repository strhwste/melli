<p align="center">
  <img src="docs/readme/hero.svg" width="100%" alt="Melli: requests from your tools go through Melli to the machine that is awake">
</p>

<p align="center">
  <a href="https://github.com/strhwste/melli/actions/workflows/tests.yml"><img src="https://github.com/strhwste/melli/actions/workflows/tests.yml/badge.svg" alt="tests" height="20"></a>
  <a href="https://github.com/strhwste/melli/releases/latest"><img src="https://img.shields.io/github/v/release/strhwste/melli?label=release" alt="latest release" height="20"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/strhwste/melli" alt="license AGPL-3.0" height="20"></a>
  <a href="https://github.com/strhwste/melli/pkgs/container/melli"><img src="https://img.shields.io/badge/image-ghcr.io-2496ED?logo=docker&logoColor=white" alt="container image on ghcr.io" height="20"></a>
  &nbsp;
  <a href="https://buymeacoffee.com/strhwste"><img src="https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png" alt="Buy Me A Coffee" height="32"></a>
</p>

Melli turns the computers in your home network (gaming PC, Mac, laptop, mini PC) into one pool for local AI models with one URL.
It finds the machines running LM Studio, Ollama, llama.cpp, vLLM or Whisper, notices when they go to sleep,
and sends each request to a machine that has the model loaded and isn't busy.
The web console is in German and works on a phone.

<p align="center">
  <img src="docs/readme/flow.jpg" width="100%" alt="Live view of a real pool: tools on the left, Melli in the middle, machines on the right">
</p>

<sub>The live view on a real pool. Chat requests to <code>auto</code> queue up on the living-room PC, embeddings go to a laptop, a voice memo goes to Whisper. The machine that is switched off is left out.</sub>

## Quickstart

```bash
git clone https://github.com/strhwste/melli && cd melli
cp .env.example .env        # put long random values into it
docker compose -p melli --env-file .env up -d --build
```

Prefer not to build? Put `MELLI_IMAGE=ghcr.io/strhwste/melli:latest` into `.env` (x86 and ARM, e.g. Raspberry Pi) and start without `--build`. The machine agent for Linux, macOS and Windows is attached to every [release](https://github.com/strhwste/melli/releases); Melli can also install it for you over SSH.

Open `http://<pool-host>:8770`, sign in and accept the machines Melli found. Then point your tools at the pool:

| Client | Setting |
| --- | --- |
| OpenCode | provider "OpenAI-compatible", base URL `http://<pool-host>:4000/v1`, key from *Einstellungen → Zugang* |
| Claude Code | `ANTHROPIC_BASE_URL=http://<pool-host>:4000` |
| anything OpenAI-compatible | base URL `http://<pool-host>:4000/v1` |

The pool host needs Docker, has to be in the same network as your machines and should stay on (a mini PC is enough; LiteLLM needs about 1.5 GB RAM).

## What it does

- **Finds machines** from the ARP table and only probes hosts that just appeared. Can wake sleeping ones (Wake-on-LAN).
- **One endpoint** for the OpenAI API (chat, embeddings, speech-to-text) and the Anthropic API, streamed, via [LiteLLM](https://github.com/BerriAI/litellm).
- **Leaves busy machines alone:** no model loading on a machine that is working, a warning when requests queue up, models that keep failing are taken out for a while. With the small agent, a PC that is gaming or on battery leaves the pool.
- **Clear errors:** `Modell qwen liegt nur auf pc-3090, und der ist aus.` instead of a timeout.
- **Statistics** per sender and machine: tokens, speed, estimated power, and what the same tokens would have cost on OpenRouter.
- **Console:** live view, load/unload models, SSH terminal per machine, setup with Ansible, sign-in by QR code, MCP servers for all clients under `/mcp`.
- **Family and team:** keys for children with only the tools you tick, a word filter and a child-friendly note; a tool filter per key for clients that send many tools (Home Assistant); your own web search (SearXNG) with one button; a shared skill catalog for Claude Code.

## How `auto` decides

<p align="center">
  <img src="docs/readme/auto.svg" width="88%" alt="Terminal: a request to model auto, its classification and which machine was chosen and why">
</p>

With `model: "auto"`, Melli classifies the task as small, medium or large and picks among the models that are **already loaded**, taking into account how many requests each machine is running and how fast it was before. If every loaded model is too small for the task, it may load a bigger one on a machine that is idle and has the memory (a setting, on by default). Every request stores the reason (in German, see above); you can open it in *Statistik*. The thresholds are settings. Melli is an interface to [LiteLLM](https://github.com/BerriAI/litellm): anything LiteLLM can reach (OpenAI, Anthropic, OpenRouter including its free models) can be added under *Einstellungen → Externe Anbieter*, and `auto` can be allowed to use it when nothing local is available. That is off by default, because the point of a home pool is that your data stays at home.

## Status

Melli runs every day on one home pool and is still changing. Every feature is checked against real machines before it counts as done; what has only automated tests so far is marked as such in the [changelog](CHANGELOG.md). The full specification (German) is in [docs/lastenheft.md](docs/lastenheft.md). Not built yet: image generation through Melli, reloading a model with a larger context, a tray icon for the agent.

## Safety

The console can open SSH sessions into your machines, so treat it like root access: LAN or VPN (e.g. Tailscale) only, never forward the port to the internet. SSH uses keys only, host keys are pinned on first use, secrets stay in `.env`.

Melli stores metadata about each request (sender, program, models, token counts, timings, errors), not prompts or answers; only batch jobs keep their prompts. Running Melli as a gateway for a team or organisation (preset file, always-local aliases, SSH off, `/api/status`, what is stored where): [docs/organisation.md](docs/organisation.md).

## Screenshots

<table>
<tr>
<td width="33%"><img src="docs/readme/stats.jpg" alt="Statistik"><br><sub>Statistik</sub></td>
<td width="33%"><img src="docs/readme/devices.jpg" alt="Geräte"><br><sub>Geräte</sub></td>
<td width="33%"><img src="docs/readme/models.jpg" alt="Modelle"><br><sub>Modelle</sub></td>
</tr>
</table>

## The name

<img src="melli/static/icons/melli.svg" width="80" align="right" alt="Melli logo">

After **Melli Beese** (1886–1925), the first woman in Germany with a pilot's licence. The logo is her aircraft, a Rumpler Taube, seen from above, with three machines at the wing tips and the tail. Linking two Melli instances is called **Stinson**, after Katherine Stinson, the first woman to fly US mail.

## Repository

| Path | What |
| --- | --- |
| `melli/` | control plane (FastAPI, SQLite) and web console (`static/ui/`) |
| `litellm/` | hook inside LiteLLM: routing, queue, sender |
| `agent/go/` | agent for Linux, macOS, Windows (busy, battery, GPU) |
| `playbooks/` | Ansible setup for machines |
| `deploy/` | `update.sh`: pull, rebuild, health check |
| `docs/lastenheft.md` | specification (German) |
| `docs/organisation.md` | running Melli for an organisation, what is stored |
| `docs/readme/` | images for this page; `make_hero.py` and `make_auto.py` rebuild the animations |
| `tests/` | `pytest tests` |

## License

Copyright © 2026 strhwste. Melli is free software under the [GNU Affero General Public License v3.0](LICENSE): you may use, change and share it, also commercially, but anyone who passes on a changed version or runs it as a service for others has to publish their source code under the same license.
