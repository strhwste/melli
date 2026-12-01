<p align="center">
  <img src="docs/readme/hero.svg" width="100%" alt="Melli: requests from OpenCode, Claude Code, Hermes and scripts fly through Melli to the machine that is awake">
</p>

<p align="center">
  <a href="https://github.com/strhwste/melli/actions/workflows/tests.yml"><img src="https://github.com/strhwste/melli/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/API-OpenAI%20%2B%20Anthropic-8B9DFF?labelColor=0B0B0C" alt="OpenAI and Anthropic API">
  <img src="https://img.shields.io/badge/backends-LM%20Studio%20·%20Ollama%20·%20Whisper-3DDC97?labelColor=0B0B0C" alt="LM Studio, Ollama, Whisper">
  <img src="https://img.shields.io/badge/runs%20on-Docker-2496ED?labelColor=0B0B0C&logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/UI-Deutsch%20·%20mobile-F5B946?labelColor=0B0B0C" alt="German, phone-friendly UI">
</p>

<p align="center">
  <b>You have a gaming PC, a Mac, a laptop, maybe a mini PC. They are on and off all day.</b><br>
  Melli turns them into <b>one inference pool behind one URL</b>, notices who is awake,<br>
  and sends every request to the machine that can answer it best <i>right now</i>.
</p>

<p align="center">
  <a href="#-quickstart">Quickstart</a> ·
  <a href="#-what-you-get">Features</a> ·
  <a href="#-how-auto-decides">How auto decides</a> ·
  <a href="#-a-tour">Tour</a> ·
  <a href="#-status">Status</a> ·
  <a href="#-why-melli">Why “Melli”?</a>
</p>

---

## 🛰️ Live, not a mock-up

<p align="center">
  <img src="docs/readme/flow.gif" width="100%" alt="Live flow of a real Melli pool: six senders on the left, Melli in the middle, five machines on the right; chat requests queue on Wohnzimmer, a voice memo is transcribed by Whisper on HOAS">
</p>

<sub>Recorded on a real home pool, with real machines and real answers. The requests were sent for this recording (the sender names come from the <code>X-Melli-Client</code> header). OpenCode, Claude Code and Hermes ask for <code>auto</code> and land on the 27B model in the living room (one running, the rest queued in yellow), embeddings go to the Surface laptop, and a voice memo is transcribed by Whisper on the pool host. The red dashed machine is switched off, so Melli leaves it out.</sub>

## ✨ What you get

<table>
<tr>
<td width="50%" valign="top">

**🔎 Finds your machines by itself**<br>
Reads the ARP table and only probes hosts that just showed up, so your smart bulbs are left alone. LM Studio, Ollama, llama.cpp, vLLM and Whisper servers are recognised. Wake-on-LAN for the sleepy ones.

</td>
<td width="50%" valign="top">

**🔌 One endpoint, both APIs**<br>
OpenAI (`/v1/chat/completions`, `/v1/embeddings`, `/v1/audio/transcriptions`) and Anthropic (`/v1/messages`), streamed, via [LiteLLM](https://github.com/BerriAI/litellm). Your tools need one base URL and one key.

</td>
</tr>
<tr>
<td valign="top">

**🧭 `auto` picks the model**<br>
Say `model: "auto"` and Melli sizes up the task, looks at what is loaded and how busy every machine is, and picks. Every choice comes with a plain-language reason.

</td>
<td valign="top">

**🧊 Doesn't jam your GPU**<br>
Never asks a busy machine to load another model, moves on when one has too many requests, warns about a queue (“Wohnzimmer staut sich”), and drops models that keep failing.

</td>
</tr>
<tr>
<td valign="top">

**👀 Knows who is asking**<br>
Per sender (phone, MacBook, OpenCode, Claude Code, Hermes …), even when the same device comes in over Tailscale and at home. Tokens, speed, share and what it would have cost on OpenRouter.

</td>
<td valign="top">

**💬 Honest errors**<br>
<code>Modell qwen liegt nur auf pc-3090, und der ist aus.</code> instead of a 60-second timeout.

</td>
</tr>
<tr>
<td valign="top">

**🎮 Stays out of your way**<br>
A machine that is gaming, rendering or on battery leaves the pool by itself (small Go agent for Linux, macOS, Windows).

</td>
<td valign="top">

**📱 Web console & phone app**<br>
Live flow of every request, model load/unload, an SSH terminal into each machine, one-click setup with Ansible, sign-in by QR code, installable as an app. German, simple, no YAML.

</td>
</tr>
<tr>
<td valign="top">

**🧰 MCP gateway**<br>
Start MCP servers from the official registry on a machine of your pool with one click; every client gets them under `/mcp`.

</td>
<td valign="top">

**🤝 Home Assistant & Stinson**<br>
MQTT sensors for Home Assistant. <i>Stinson</i> links two Melli instances (yours and a friend's) with signed requests and fair-use limits.

</td>
</tr>
</table>

## 🧭 How `auto` decides

<p align="center">
  <img src="docs/readme/auto.svg" width="88%" alt="Animated terminal: a request to model auto is classified as medium, qwen3.5-9b on DESKTOP is chosen, a bigger model is skipped because its machine is full, a flaky model is passed over">
</p>

<sub>(Example explanation in the console's language, German.)</sub>

Size class, running requests per machine, loaded context and measured speed all count. Melli only picks among models that are **already loaded**; loading a model on someone's PC is not its call. The thresholds are settings (*Einstellungen → auto*), not constants, and the explanation of every request is one click away in *Statistik*.

## 🚀 Quickstart

```bash
git clone https://github.com/strhwste/melli && cd melli
cp .env.example .env        # put long random values into it
docker compose -p melli --env-file .env up -d --build
```

Open `http://<pool-host>:8770`, sign in, accept the machines Melli found. Then point your tools at the pool:

| Client | Setting |
| --- | --- |
| **OpenCode** | provider “OpenAI-compatible”, base URL `http://<pool-host>:4000/v1`, key from *Einstellungen → Zugang* |
| **Claude Code** | `ANTHROPIC_BASE_URL=http://<pool-host>:4000` |
| **Hermes, scripts, anything OpenAI-shaped** | base URL `http://<pool-host>:4000/v1` |
| **Name your tool** | send `X-Melli-Client: Notizen` and it shows up under that name in the flow |

Needs Docker and a small always-on host in the same network as your machines (a mini PC is perfect, about 1.5 GB RAM for LiteLLM).

## 🖼️ A tour

<table>
<tr>
<td width="50%"><img src="docs/readme/overview.jpg" alt="Übersicht: status in one sentence, new machine found, live flow"><br><sub><b>Übersicht</b>: the state of the pool in one sentence, new machines to accept, the live flow.</sub></td>
<td width="50%"><img src="docs/readme/stats.jpg" alt="Statistik: requests, tokens, speed, savings, power; history by sender"><br><sub><b>Statistik</b>: tokens, speed, savings and estimated power, per sender and over time.</sub></td>
</tr>
<tr>
<td><img src="docs/readme/devices.jpg" alt="Geräte: every machine with GPU, wattage and loaded models"><br><sub><b>Geräte</b>: every machine with its GPU, power profile and loaded models (green dot = in memory).</sub></td>
<td><img src="docs/readme/models.jpg" alt="Modelle: every model in the pool and which machine serves it"><br><sub><b>Modelle</b>: every model in the pool, where it lives and whether it is loaded right now.</sub></td>
</tr>
</table>

## ⚙️ How it works

```mermaid
flowchart LR
  subgraph clients[Your tools]
    A[OpenCode]
    B[Claude Code]
    C[Hermes · scripts]
  end
  subgraph melli[Melli pool host]
    L[LiteLLM<br/>OpenAI + Anthropic API]
    H[Melli hook<br/>routing · queue · wake]
    CP[Control plane<br/>discovery · stats · UI]
  end
  subgraph pool[Your machines]
    D1[Gaming PC<br/>LM Studio]
    D2[Mac<br/>Ollama]
    D3[Mini PC<br/>Whisper]
  end
  A & B & C --> L
  L <--> H
  H <--> CP
  L --> D1 & D2 & D3
  CP -. ARP scan · health · agent .-> pool
```

LiteLLM speaks the client APIs. Melli decides **where** each request goes, keeps LiteLLM's model list in sync with what is actually online, and records every request for the live flow and the statistics. Melli never translates API formats itself.

## 📋 Status

Melli is under active development and runs every day on a real home pool. What was measured on real hardware, what is only covered by tests and what is still open is tracked honestly, test by test, in [ABNAHME.md](ABNAHME.md). The short version:

| | |
| --- | --- |
| ✅ **Measured live** | discovery and accepting machines, OpenAI + Anthropic streaming, 503s with the machine's name, `auto` classifier (12/12, ~70 ms), queue counting, sender detection over LAN and Tailscale, Whisper transcription through the pool, live flow, statistics, SSH terminal, MCP servers from the registry |
| 🧪 **Tests only** | spreading one model over two machines (only one machine has the big model loaded so far), Wake-on-LAN on a real sleeping PC, battery rules, Home Assistant MQTT, Stinson between two real instances, the macOS/Windows agent |
| 🛠️ **Not built yet** | image generation through Melli (ComfyUI is only detected), reloading a model with a bigger context, a tray icon for the agent |

## 🛩️ Why “Melli”?

<img src="melli/static/icons/melli.svg" width="96" align="right" alt="Melli logo: the Rumpler Taube from above, routing to three machines">

Named after **Melli Beese** (1886–1925), the first woman in Germany to earn a pilot's licence (1911), who went on to found her own flight school. Like a good pilot, Melli brings every request safely to where it should land. The logo is her **Rumpler Taube** seen from above, with dove-shaped wings and a fan tail, and the machines of your pool glowing at the wing tips and the tail.

Federation between two Melli instances is called **Stinson**, after Katherine Stinson, the first woman to fly US mail (1913). The name is also a backronym: **M**ulti-**E**ndpoint **L**LM **L**oad **I**nterface.

## 🗂️ Layout

| Path | What |
| --- | --- |
| `melli/` | control plane (FastAPI, SQLite): discovery, pool, sync, `auto`, statistics, API, web UI |
| `melli/static/ui/` | the web console (Preact + htm, no build step) |
| `litellm/` | the hook inside LiteLLM: routing choice, queue, sender, request lifecycle |
| `agent/go/` | Melli agent (Go): busy / battery / GPU signals for Linux, macOS, Windows |
| `playbooks/` | Ansible playbooks for one-click machine setup |
| `deploy/` | `update.sh`: pull from GitHub, rebuild, health check |
| `scripts/` | smoke and routing tests against a live pool |
| `docs/readme/` | the pictures on this page (`make_hero.py`, `make_auto.py` rebuild the animations) |
| `tests/` | `pytest tests` |

## 🔒 Safety

The console can open SSH sessions, so treat it like root access to your network: LAN or VPN (Tailscale) only, never port-forward it. SSH uses keys only, host keys are pinned on first use, secrets live in `.env` and are never shown in the UI.

<p align="center"><br>
  <a href="https://buymeacoffee.com/strhwste" target="_blank"><img src="https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png" alt="Buy Me A Coffee"></a>
</p>
