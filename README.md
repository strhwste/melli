<p align="center">
  <img src="docs/readme/hero.svg" width="100%" alt="Melli: requests from your tools go through Melli to the machine that is awake">
</p>

<p align="center">
  <a href="https://github.com/strhwste/melli/actions/workflows/tests.yml"><img src="https://github.com/strhwste/melli/actions/workflows/tests.yml/badge.svg" alt="tests" height="20"></a>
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

## How `auto` decides

<p align="center">
  <img src="docs/readme/auto.svg" width="88%" alt="Terminal: a request to model auto, its classification and which machine was chosen and why">
</p>

With `model: "auto"`, Melli classifies the task as small, medium or large and picks among the models that are **already loaded**, taking into account how many requests each machine is running and how fast it was before. Every request stores the reason (in German, see above); you can open it in *Statistik*. The thresholds are settings.

## Status

Melli runs every day on one home pool and is still changing. [ABNAHME.md](ABNAHME.md) lists, test by test, what was measured on real hardware and what so far only has automated tests. Not built yet: image generation through Melli, reloading a model with a larger context, a tray icon for the agent.

## Safety

The console can open SSH sessions into your machines, so treat it like root access: LAN or VPN (e.g. Tailscale) only, never forward the port to the internet. SSH uses keys only, host keys are pinned on first use, secrets stay in `.env`.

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
| `docs/readme/` | images for this page; `make_hero.py` and `make_auto.py` rebuild the animations |
| `tests/` | `pytest tests` |
