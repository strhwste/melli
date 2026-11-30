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
  <img src="melli/static/docs/screenshots/chats.png" width="250" alt="Chat List View">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/chat-tools.png" width="250" alt="Tools in Chat">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/chat-chart.png" width="250" alt="Chart Visualization">
</p>

<!-- Key Visual Showcase -->
<p align="center">
  <img src="melli/static/docs/screenshots/chats.png" width="250" alt="Chat List View">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/chat-tools.png" width="250" alt="Tools in Chat">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/chat-chart.png" width="250" alt="Chart Visualization">
</p>

<h1 align="center">Melli</h1>

<p align="center"><b>Routes your LLM requests to whichever machine is awake.</b><br>
<sub>Multi-Endpoint LLM Load Interface · one endpoint for all the PCs in your home network</sub></p>

---

> **Why "Melli"?** Named after **Melli Beese** (1886–1925), the first woman in Germany with a pilot's licence (1911), who later founded her own flight school. Like a pilot, Melli brings every request safely to its destination. The logo is her **Rumpler Taube** seen from above, with the machines of your pool at the wing tips and the tail. Federation between instances is called *Stinson*, after Katherine Stinson, the first woman to fly US mail (1913).

You have a gaming PC with a big GPU, a laptop, a Mac, maybe a Raspberry Pi. They are on and off all day.
Melli turns them into **one inference pool with one URL**. It finds the machines running LM Studio, Ollama,
llama.cpp or vLLM, notices when they go to sleep, and sends each request to a machine that can answer it right now.

- **Finds machines by itself.** Smart scanning that doesn't poke your smart bulbs: it reads the ARP table and only checks hosts that just appeared.
- **One endpoint, both APIs.** OpenAI (`/v1/chat/completions`) and Anthropic (`/v1/messages`) via [LiteLLM](https://github.com/BerriAI/litellm), streamed.
- **Knows what is loaded.** Prefers a machine that already has the model in memory, then your priority, then whoever is least busy.
- **Honest errors.** "Modell qwen liegt nur auf pc-3090, und der ist aus." instead of a timeout.
- **Stays out of your way.** A machine that is gaming, rendering or on battery leaves the pool by itself (Melli agent).
- **Web console.** Live view of requests, a terminal into every machine, one-click setup, install it as an app on your phone.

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

<!-- Agent Visuals -->
<div align="center">
    <img src="melli/static/docs/screenshots/agents.png" width="400" alt="Agent List View">
</div>
<p align="center">
  <img src="melli/static/docs/screenshots/editor-assistant.png" width="200" alt="Assistant Editor">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/editor-tutor.png" width="200" alt="Tutor Editor">
  &nbsp;&nbsp;
  <img src="melli/static/docs/screenshots/editor-chef.png" width="200" alt="Chef Editor">
</p>

<!-- Model & UI Visuals -->
<div align="center">
    <img src="melli/static/docs/screenshots/models.png" width="350" alt="Model Picker UI">
</div>
<p align="center">
  <img src="melli/static/docs/screenshots/assistant.png" width="200" alt="Assistant Overlay">
</p>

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
