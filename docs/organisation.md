# Running Melli for an organisation

Melli was built for a home pool, but the same setup works as a small AI gateway for a team, an association or an office: a few machines with local models, one URL, one key per program. Nothing organisation-specific is coded into Melli. An organisation ships **one preset file**, and everything else is ordinary configuration.

This page covers what changes compared with a home setup. The specification is section F22 of [lastenheft.md](lastenheft.md) (German).

## The preset file

On first start Melli reads a preset (`MELLI_PRESET`, default `data/preset.yaml`; an annotated example is in [`docs/preset.example.yaml`](preset.example.yaml)). It creates what does not exist yet; later changes made in the web console are kept. The file has four parts:

| Part | What it does |
| --- | --- |
| `settings` | Initial values for settings (the same keys as in *Einstellungen*). |
| `locked_settings` | Settings that are restored on **every** start and that the console refuses to change (HTTP 403). Use this for rules that must hold, e.g. SSH off. |
| `aliases` | Named entry points (e.g. `chat`, `embed`, `stt`) with their member models and strategy. An alias may carry `always_local: true` (see below). Aliases work for chat, embeddings, speech-to-text and text-to-speech alike. |
| `keys` | API keys to create, each with a name and properties such as `local_only`. The key **value** is never in the file: the preset names an environment variable (e.g. `env: MELLI_KEY_LOKAL`) and Melli reads the value from there. If the variable is missing, the key is not created and the console shows a notice. `docker-compose.yml` passes `MELLI_KEY_LOKAL` and `MELLI_KEY_STANDARD` into the container; a preset that uses other variable names needs its own lines there. |

Keep the preset in your own deployment repository, next to the `.env` that holds the key values.

## Turning off remote access to machines

`MELLI_SSH=off` (also a setting, which the preset can lock) switches off everything that runs commands on other machines over SSH or Ansible: the web terminal, quick actions, machine setup, agent installation, model inventory, shutdown over SSH and starting services on other machines. These routes answer 403, the console hides their buttons, and `/api/about` reports `ssh: false`. For a gateway that only routes requests, this is the recommended setting.

## Two kinds of keys

- **Normal key:** may use every model in the pool, including external providers if you added any and the rules allow them.
- **Local-only key** (`local_only`): every request with this key runs only on your own machines. If no local machine can serve it, the request fails; it is never quietly sent outside.

Give each program its own key. The key alias shows up in the statistics, so you can see which program caused which load.

## The always-local guarantee

An alias with `always_local: true` never leaves your network, whatever the key, routing rule, `auto` choice, fallback or linked Melli (Stinson) would otherwise allow. The same holds for local-only keys and child profiles. The check runs after every routing branch, and it covers the chosen model and every fallback, including embeddings, speech-to-text and text-to-speech. The console shows a lock on such an alias and cannot remove it; only the preset can.

The hook that enforces this lives inside LiteLLM and asks the Melli control plane for each request. **If the control plane cannot be reached** (after retrying for about three seconds), the hook rejects **every** request with HTTP 503 instead of letting LiteLLM decide on its own. Expect short outages while the `control` container is updated.

## Context size

Melli checks whether a request fits the context window of the machine it is sent to:

- If the prompt fits but prompt plus requested answer length does not, Melli **reduces `max_tokens`** (also `max_completion_tokens` / `max_output_tokens`) to what is left, minus a small reserve.
- If the prompt itself is too large (or too little room would be left for an answer), Melli answers **HTTP 400** in OpenAI format with a message containing `maximum context length` and `context_length_exceeded` (LiteLLM puts the HTTP status into the `code` field, so the marker is in the message). Clients such as OpenCode react to this by summarising the conversation themselves.
- Servers that do not report their context size (phones, some OpenAI-compatible servers) are treated as having a small context (8 000 tokens) until the real value is known.

## Status for other programs: `GET /api/status`

Monitoring, a gateway's health page or a client can ask Melli how the pool is doing. The endpoint is on the console port (`:8770`) and accepts either the admin login or **any valid API key** as `Authorization: Bearer <key>`. The key is checked against LiteLLM and remembered for one minute; an invalid or missing key gets 401.

```bash
curl -s -H "Authorization: Bearer $MELLI_KEY" http://melli.example:8770/api/status
```

```json
{
  "version": "0.1.4",
  "devices_online": 3,
  "aliases": [
    {"name": "chat", "available": true, "models": ["qwen3-30b-a3b", "gemma-3-12b"], "machines": 2,
     "p50_ms": 1840, "error_rate": 0.02, "requests_1h": 112, "always_local": true},
    {"name": "embed", "available": false, "models": [], "machines": 0,
     "p50_ms": null, "error_rate": null, "requests_1h": 0, "always_local": true}
  ]
}
```

A key created with **"Status lesen"** ticked (Settings → Schlüssel & Personen) also gets a block `pool` with the numbers of the whole pool: tokens today, API price, electricity cost and savings (today and 30 days), running requests, share answered locally. It contains no machine names, senders or request contents.

| Field | Meaning |
| --- | --- |
| `devices_online` | Machines that currently offer at least one model on a server that answers. Counted from current offers, not by MAC address (phones change theirs). |
| `available` | At least one machine can serve the alias right now. |
| `models` | Member models of the alias that are currently offered by a machine that is online. |
| `machines` | Number of machines that can serve the alias right now. |
| `p50_ms`, `error_rate`, `requests_1h` | Median duration of successful requests, share of failed requests, and number of requests to this alias in the last hour. `null` when there were none. |
| `always_local` | The alias never leaves your network. |

The answer contains no request contents, no addresses and no machine names.

## Network

- **Do not forward ports to the internet.** Expose only the API port `:4000` (LiteLLM) to the network your gateway or programs run in. The console (`:8770`) can control your machines; keep it on the LAN or a VPN. If the gateway needs `/api/status`, put a reverse proxy in front of `:8770` that lets only that path through.
- **macOS with Colima:** the Colima VM needs its own address in the LAN (`colima start --network-address`). Without it, Melli inside the VM cannot see the local network and ARP discovery finds no machines.

## What is stored

Melli stores **metadata about requests, not their contents**. Everything below is on the Melli host, in `data/` (SQLite) and in LiteLLM's Postgres database.

| Where | What | Contents? |
| --- | --- | --- |
| `calls` table (SQLite) | One row per request: time, sender IP address, user agent, detected program, key alias, requested and served model, machine, token counts, `max_tokens`, timings (duration, time to first token, tokens per second), success flag, error text from the backend (cut to 300 characters), and why Melli chose this machine. | No prompts and no answers. The error text is whatever the model server returned and is stored as-is. |
| `requests` table (SQLite) | Short routing log for the live view: time, model, machine, reason. | No |
| `clients` table (SQLite) | Names you gave to sender IP addresses. | No |
| `jobs`, `job_items` (SQLite) | **Batch jobs** only: each prompt you upload and its result are stored. They stay in the database; Melli does not clean them up on its own. | **Yes**, for batch jobs |
| LiteLLM Postgres | LiteLLM's own spend logs (key, model, tokens, cost) and its key and model tables. Melli does not set `store_prompts_in_spend_logs`, so LiteLLM keeps no prompts there. | No |

The privacy check for `auto` (rules plus a small local decision model) reads the request in memory to decide whether it may go to an external provider; it stores only the verdict (e.g. "e-mail address recognised, stays local") in the request's reason, not the text. A short-lived in-memory cache keeps a hash of the checked text so the same conversation is not checked twice.
