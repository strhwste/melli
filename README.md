<p align="center">
  <img src="melli/static/icons/icon-512.png" width="128" alt="Melli">
</p>

<!-- Added Buy Me A Coffee link -->
<div align="center">
    <a href="https://buymeacoffee.com/strhwste" target="_blank"><img src="https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png" alt="Buy Me A Coffee" style="height: auto !important;width: auto !important;" ></a>
</div>

<!-- Added banner image for visual flair, inspired by MD3-Agent -->
<div align="center">
    <img src="melli/static/docs/banner.svg" width="100%" alt="Melli - Multi-Endpoint LLM Load Interface">
</div>

<!-- Key Visual Showcase -->
<p align="center">
  <img src="melli/static/docs/screenshots/overview.jpg" width="250" alt="Live overview: who asks, Melli routes, who answers">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/devices.jpg" width="250" alt="The pool: every machine with its GPU and loaded models">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/models.jpg" width="250" alt="Model picker: every model in the pool and which machine serves it">
</p>

<p align="center">
  <img src="melli/static/docs/screenshots/terminal.jpg" width="400" alt="SSH terminal into any machine of the pool">
</p>

<p align="center">
  <img src="melli/static/docs/screenshots/stats.jpg" width="400" alt="Statistics: tokens, speed and savings over time">
</p>

<h1 align="center">Melli</h1>

<p align="center"><b>Routes your LLM requests to whichever machine is awake.</b><br>
<sub>Multi-Endpoint LLM Load Interface · one endpoint for all the PCs in your home network</sub></p>

---

> **Why "Melli"?** Named after **Melli Beese** (1886–1925), the first woman in Germany with a pilot's licence (1911), who later founded her own flight school. Like a pilot, Melli brings every request safely to its destination. The logo is her **Rumpler Taube** seen from above, with the machines of your pool at the wing tips and the tail. Federation between instances is called *Stinson*, after Katherine Stinson, the first woman to fly US mail (1913).

You have a gaming PC with a big GPU, a laptop, a Mac, maybe a Raspberry Pi. They are on and off all day.
Melli turns them into **one inference pool with one URL**. It finds the machines running LM Studio, Ollama,
llama.cpp or vLLM, notices when they go to sleep, and sends each request to the machine that can answer it best *right now*.
Built for people who want it to just work: German web console, phone-friendly, no YAML.

## What you get

| | |
| --- | --- |
| **Finds machines by itself** | Smart scanning that doesn't poke your smart bulbs: it reads the ARP table and only checks hosts that just appeared. Wake-on-LAN for sleeping ones. |
| **One endpoint, both APIs** | OpenAI (`/v1/chat/completions`) and Anthropic (`/v1/messages`) via [LiteLLM](https://github.com/BerriAI/litellm), streamed. |
| **`auto` picks the model** | Say `model: "auto"` and Melli classifies the task (small / medium / hard), looks at what is loaded and how busy each machine is, and picks. Every choice comes with a plain-language reason. |
| **Doesn't jam your GPU** | Never asks a busy machine to load another model (that stalls what already runs), moves on when a machine has too many running requests, and drops models that keep failing or crawl. |
| **Knows who is asking** | Per sender (phone, MacBook, desktop, OpenCode, Hermes …), also when one device comes in over Tailscale and at home. Tokens, shares and a monthly overview in the statistics. |
| **Stats without guessing** | Tokens in/out, speed per model and machine, context sizes, saved money versus a reference price, estimated power draw from your hardware (no smart plug needed). |
| **Model management** | Load and unload models on every machine by hand (LM Studio, Ollama), with size and a warning when the machine is busy. |
| **Honest errors** | "Modell qwen liegt nur auf pc-3090, und der ist aus." instead of a timeout. |
| **Stays out of your way** | A machine that is gaming, rendering or on battery leaves the pool by itself (Melli agent). |
| **Web console and phone app** | Live flow of requests, a terminal into every machine, one-click setup with Ansible, QR sign-in, installable as an app. |
| **Home Assistant, Stinson** | MQTT sensors for Home Assistant; Stinson links two Melli instances (e.g. yours and a friend's) with signed requests. |

## How `auto` decides

Every request gets a short, readable explanation (statistics → click a request). Example:

```
Aufgabe eingestuft als „mittel“ (82 % sicher, ~15000 Token, Werkzeuge)
· gewählt: qwen3.5-9b auf DESKTOP: Größenklasse mittel (passt), typisch 8 s
· nicht gewählt: qwen3.8-27b auf Wohnzimmer: Größenklasse groß (größer als nötig), 2 laufen auf Wohnzimmer (voll)
· übergangen: inkling-2-mini fällt oft aus (80 % Fehler)
```

Size class, running requests per machine, loaded context and measured speed all count; the thresholds are
settings (*Settings → Load and protection*), not constants.

## Quickstart

```bash
git clone <this repo> melli && cd melli
cp .env.example .env        # then put real random values into it
docker compose -p melli --env-file .env up -d --build
```

Open `http://<pool-host>:8770`, sign in, accept the machines Melli found.
Point your tools at the pool:

| Client | Setting |
| --- | --- |
| OpenCode | provider "OpenAI-compatible", base URL `http://<pool-host>:4000/v1`, key from *Settings → Client keys* |
| Claude Code | `ANTHROPIC_BASE_URL=http://<pool-host>:4000` |
| anything OpenAI-shaped | base URL `http://<pool-host>:4000/v1` |

Needs: Docker, a host in the same network as your machines (a mini PC is perfect), about 1.5 GB RAM for LiteLLM.

## How it works

```mermaid
flowchart LR
  subgraph clients[Clients]
    A[OpenCode]
    B[Claude Code]
    C[Scripts]
  end
  subgraph melli[Melli pool host]
    L[LiteLLM<br/>OpenAI + Anthropic API]
    H[Melli hook<br/>routing · wake · limits]
    CP[Control plane<br/>discovery · pool · UI]
  end
  subgraph pool[Your machines]
    D1[Gaming PC<br/>LM Studio]
    D2[Mac<br/>Ollama]
    D3[Laptop]
  end
  A --> L
  B --> L
  C --> L
  L <--> H
  H <--> CP
  L --> D1
  L --> D2
  L --> D3
  CP -. scans ARP, health checks .-> pool
```

LiteLLM speaks the client APIs, Melli decides **where** a request goes and keeps LiteLLM's model list in sync with
what is actually online. Melli never translates API formats itself.

## Not built yet

Planned, in this order: speech-to-text (Whisper, incl. streaming), image generation (ComfyUI) and speech synthesis as
pool services, so Melli can route them like models. Today Melli routes **text models only**. Gemma E2B/E4B accept audio in
theory, but LM Studio's API currently rejects audio input (tested), so a dedicated Whisper server is the way.

## Updates

Push to GitHub, then `deploy/update.sh` on the pool host pulls it, rebuilds the control plane and checks health
(optionally every 10 minutes via the systemd timer in `deploy/`). Setup steps and the rules for sessions that continue the work:
[CLAUDE.md](CLAUDE.md).

## Status

Melli is under active development. What works, what was verified on real hardware and what is still open is tracked
honestly in [ABNAHME.md](ABNAHME.md), test by test. The full specification is the Lastenheft in this repo.

## Layout

| Path | What |
| --- | --- |
| `melli/` | control plane (FastAPI): discovery, pool, sync, API, web UI |
| `litellm/` | the LiteLLM hook (routing choice, 503 messages, request flow) |
| `agent/go/` | Melli agent (Go): busy / battery / GPU signals for Linux, macOS, Windows |
| `playbooks/` | Ansible playbooks for one-click machine setup |
| `scripts/` | smoke and routing tests against a live pool |
| `tests/` | `pytest tests` |

## Safety

The UI can open SSH sessions, so treat it like root access to your network: LAN or VPN only, never port-forward it.
SSH uses keys only, host keys are pinned on first use, secrets live in `.env` and are never shown in the UI.
