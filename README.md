<div align="center">

# ★ AI Carry · AI 代打

**Plug ANY AI Agent or LLM into Real-Time Strategy Games — with a Live Bilingual War Room HUD, Virtual AI Cursor & OBS Broadcast Overlay.**

*Dual-loop RTS game-piloting framework starting with **Command & Conquer: Red Alert 2** and **OpenRA**, built for zero-stall 10 Hz micro, fog-safe telemetry, and universal **MCP** / OpenAI-compatible AI control.*

<p>
  <a href="README.md"><strong>English</strong></a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="docs/BROADCAST-GUIDE.md">Broadcast &amp; Live Stream Guide</a> ·
  <a href="docs/MCP-GUIDE.md">MCP &amp; Agent Guide</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a>
</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB.svg?logo=python&logoColor=white" alt="Python 3.12+" />
  <a href="docs/MCP-GUIDE.md"><img src="https://img.shields.io/badge/MCP-8%20Tools%20Ready-00B4D8.svg" alt="MCP 8 Tools Ready" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://github.com/wzhaoMS/ai-carry/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
</p>

<br />

<img src="docs/media/ra2-live-demo-en.gif" alt="AI Carry live Red Alert 2 gameplay demo — real ts-redalert2 combat piloted by local DeepSeek with Virtual AI Cursor, Both-Sides Dashed Intention Arrows, Viewer No-Fog, 10× Speed, Auto-Director Cam, and War Room HUD" width="100%" />

<sub><em><strong>Live Red Alert 2 Gameplay (<code>/?lang=en</code>):</strong> Real Red Alert 2 piloted live by AI Carry + local <code>deepseek-v4.1-flash</code> — showcasing the <strong>Virtual AI Cursor</strong>, <strong>Both-Sides Dashed Intention Arrows</strong>, <strong>Viewer No-Fog</strong> (AI stays strictly fog-safe), <strong>10× Speed</strong>, esports <strong>Auto-Director Cam</strong>, live 1–4 audience votes, and automated cross-match victory lessons.</em></sub>

</div>

---

## Why AI Carry?

Pure LLM loops are too slow for real-time combat (seconds per token), while pure scripted bots cannot reason strategically, narrate plays, or obey natural-language human overrides. **AI Carry splits cognition into two cooperative loops** behind a single pluggable `GameAdapter` interface:

```text
  Human Commander / Audience Votes (1–4) / External MCP Agent (Copilot · Claude · Codex · Cursor)
                                              │
                                              ▼
               ┌────────────────────────────────────────────────────────┐
               │        FastAPI War Room & Control Plane (:8790)        │
               │  War Room HUD (/)  ·  OBS Overlay (/?overlay=1)        │
               │  REST /api/*  ·  WS /ws/warroom & /ws/engine  ·  MCP   │
               └──────────────┬───────────────────────────┬─────────────┘
                              │                           │
            Slow Strategic Brain (~12s / event)    Fast Tactical Loop (5–10 Hz)
            (Never blocks combat micro)            (Deterministic macro & micro)
                              │                           │
                              ▼                           ▼
         ┌─────────────────────────────────┐  ┌────────────────────────────────┐
         │  Local / Cloud LLM Commander    │  │    FastTacticalController      │
         │  OR External Agent via MCP      │─▶│  Macro · Focus-Fire · Flak AA  │
         │  (Basalt · Ollama · OpenAI ...) │  │  Retreat <28% · Auto-Director  │
         │  + data/lessons.json memory     │  └───────────────┬────────────────┘
         └─────────────────────────────────┘                  │ GameCommand[]
                                                              ▼
                        ┌──────────────────────────────────────────────────────┐
                        │               Pluggable GameAdapter Layer            │
                        ├───────────────────┬──────────────────┬───────────────┤
                        │  RA2WebAdapter    │ OpenRATcpAdapter │ SimRA2Adapter │
                        │  ts-redalert2     │ OpenCodeAlert    │ Built-in 1v4  │
                        │  WS :8790 ← :4000 │ TCP JSON :7445   │ Sandbox Demo  │
                        └───────────────────┴──────────────────┴───────────────┘
```

- **Zero-Stall Dual-Loop Architecture:** Your LLM or external MCP agent thinks at strategic cadence (~12s or on demand), while the deterministic 5–10 Hz fast loop handles production, flak screening, turret focus-fire, wounded-unit retreats (`<28% HP`), and auto-director camera tracking without ever stalling.
- **Strictly Fog-Safe AI Telemetry:** All enemy state exposed to the brain and MCP tools is filtered through `getVisibleUnits` (`fog_safe: true`) — even when spectator no-fog rendering is turned on for viewers.
- **Cross-Match Memory:** Completed matches atomically persist outcome, K/D, duration, and closing tactic to `data/lessons.json` (last 12 retained; last 3 injected into future strategic briefs).
- **Esports Broadcast Live Studio (`?broadcast=1`) & Live Danmaku:** One-click TV-grade live-stream layout featuring a real-time **Win-Probability Tug-of-War Bar**, floating **Live AI Brain Cabin** (showing DeepSeek's live tactical callout, chain-of-thought reasoning, priority target, sparkline trend & decision trail), event-driven **Highlight Kill-Feed** banners, Web Speech **AI Voice Caster** (`V`), built-in **Bilibili / Twitch / Webhook Danmaku** (`POST /api/chat/ingest`), and a 1-click OBS Scene generator (`scripts/generate-obs-scene.ps1`). See [Broadcast Guide](docs/BROADCAST-GUIDE.md).
- **Bilingual Broadcast HUD + OBS Overlay:** Switch seamlessly between English (`?lang=en`) and Simplified Chinese (`?lang=zh`), or drop `/?broadcast=1` / `/?overlay=1` straight into OBS Studio as a 1920×1080 Browser Source.

---

## 60-Second Quickstart (Zero Game Files Needed)

Requires **Python 3.12+** and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/wzhaoMS/ai-carry.git
cd ai-carry
uv sync --python 3.12
```

Launch AI Carry with the built-in **1v4 Red Alert 2 Tactical Sandbox** (`sim_ra2`) right out of the box:

```bash
# Default: connects to local OpenAI-compatible LLM (http://127.0.0.1:8080/v1)
uv run --python 3.12 ai-carry

# Pure-MCP / zero-LLM mode (ideal when GitHub Copilot, Claude, Codex, or Cursor is your commander)
uv run --python 3.12 ai-carry --no-llm

# Custom endpoint or port (Ollama, LM Studio, vLLM, OpenAI, DeepSeek Cloud, OpenRouter, etc.)
uv run --python 3.12 ai-carry --host 127.0.0.1 --port 8790 --llm-url http://127.0.0.1:11434/v1 --model qwen2.5:14b
```

On Windows PowerShell, you can also run the convenience launcher:

```powershell
.\scripts\start-ai-carry.ps1
```

Open the War Room in your browser:
- **Esports Broadcast Live Studio (1-source OBS / Livestream):** `http://127.0.0.1:8790/?broadcast=1&lang=en`
- **English War Room:** `http://127.0.0.1:8790/?lang=en`
- **Chinese War Room:** `http://127.0.0.1:8790/?lang=zh`
- **OBS Transparent Overlay:** `http://127.0.0.1:8790/?overlay=1&lang=en` (add `&panels=1` to also display the Win-Prob bar, Danmaku rail & AI Brain Cabin)

<div align="center">
  <img src="docs/media/broadcast-studio-zh.gif" alt="AI Carry Esports Broadcast Live Studio (?broadcast=1) — real-time DeepSeek AI Brain Cabin, Win-Probability Tug-of-War Bar, Highlight Kill-Feed, live audience danmaku voting, Virtual AI Cursor, and both-sides dashed intention arrows" width="100%" />
  <sub><em><strong>Esports Broadcast Live Studio (<code>/?broadcast=1</code>):</strong> 1-click TV-grade broadcast frame with real-time Win-Probability Tug-of-War bar, floating DeepSeek Live AI Brain Cabin (live callout + transparent reasoning + sparkline), scrolling Bilibili/Twitch/Webhook danmaku with 1–4 vote integration, and 45s vote round timer.</em></sub>
</div>

<br />

<div align="center">
  <img src="docs/media/sandbox-1v4-en.gif" alt="AI Carry English War Room HUD live demo — built-in 1v4 Red Alert 2 tactical sandbox with real-time DeepSeek strategic commentary, laser/missile/Tesla firefights, radar minimap, and 1–4 tactical votes" width="100%" />
  <sub><em>Built-in 1v4 Tactical Sandbox War Room (<code>/?lang=en</code>): zero game files required — live animated 1v4 battlefield, auto-director camera, real-time DeepSeek strategic callout, fog-safe tactical HUD, live 1–4 audience votes, and broadcast telemetry ticker.</em></sub>
</div>

---

## Plug-in ANY AI Agent via MCP (`ai-carry-mcp`)

AI Carry ships a native **Model Context Protocol (MCP)** stdio server (`ai-carry-mcp`) so **any MCP-capable AI coding or desktop agent** can inspect the live fog-safe battlefield, change tactics, issue direct micro orders, and narrate bilingual War Room callouts.

> **Recommended:** Start the backend with `uv run --python 3.12 ai-carry --no-llm` so your external agent owns 100% of strategy and War Room commentary without an internal LLM loop overwriting it. Replace `/path/to/ai-carry` below with your local clone directory.

<details open>
<summary><strong>GitHub Copilot</strong> — VS Code (<code>.vscode/mcp.json</code>) &amp; Copilot CLI (<code>~/.copilot/mcp-config.json</code>)</summary>

**VS Code `.vscode/mcp.json`:**
```json
{
  "servers": {
    "ai-carry": {
      "type": "stdio",
      "command": "uv",
      "args": ["--directory", "/path/to/ai-carry", "run", "--python", "3.12", "ai-carry-mcp"],
      "env": { "AI_CARRY_URL": "http://127.0.0.1:8790" }
    }
  }
}
```

**GitHub Copilot CLI `~/.copilot/mcp-config.json`:**
```json
{
  "mcpServers": {
    "ai-carry": {
      "command": "uv",
      "args": ["--directory", "/path/to/ai-carry", "run", "--python", "3.12", "ai-carry-mcp"],
      "env": { "AI_CARRY_URL": "http://127.0.0.1:8790" }
    }
  }
}
```
</details>

<details>
<summary><strong>Claude Desktop &amp; Claude Code</strong> — <code>claude_desktop_config.json</code> / CLI</summary>

**Claude Code one-line CLI:**
```bash
claude mcp add ai-carry -e AI_CARRY_URL=http://127.0.0.1:8790 -- \
  uv --directory /path/to/ai-carry run --python 3.12 ai-carry-mcp
```

**Claude Desktop (`claude_desktop_config.json`) or project `.mcp.json`:**
```json
{
  "mcpServers": {
    "ai-carry": {
      "command": "uv",
      "args": ["--directory", "/path/to/ai-carry", "run", "--python", "3.12", "ai-carry-mcp"],
      "env": { "AI_CARRY_URL": "http://127.0.0.1:8790" }
    }
  }
}
```
</details>

<details>
<summary><strong>OpenAI Codex CLI</strong> — <code>~/.codex/config.toml</code></summary>

```toml
[mcp_servers.ai-carry]
command = "uv"
args = ["--directory", "/path/to/ai-carry", "run", "--python", "3.12", "ai-carry-mcp"]

[mcp_servers.ai-carry.env]
AI_CARRY_URL = "http://127.0.0.1:8790"
```
</details>

<details>
<summary><strong>Cursor</strong> — <code>.cursor/mcp.json</code> or <code>~/.cursor/mcp.json</code></summary>

```json
{
  "mcpServers": {
    "ai-carry": {
      "command": "uv",
      "args": ["--directory", "/path/to/ai-carry", "run", "--python", "3.12", "ai-carry-mcp"],
      "env": { "AI_CARRY_URL": "http://127.0.0.1:8790" }
    }
  }
}
```
</details>

Full starter prompts, troubleshooting, and OpenClaw / HTTP integration details live in **[docs/MCP-GUIDE.md](docs/MCP-GUIDE.md)**.

### All 8 MCP Tools

| # | Tool | Purpose | Safety &amp; Constraints |
|---|---|---|---|
| 1 | `get_battlefield_state(include_units=True, max_units=40)` | Fog-safe economy, power, own/visible enemy forces, losses, engagement, active tactic, votes, commentary &amp; engine status | Strictly fog-safe (`fog_safe=True`); `max_units` clamped `1..200` |
| 2 | `set_tactic(tactic, production_focus, commentary_zh, commentary_en, reasoning)` | Sets strategic tactic (`focus_turrets`, `raid_economy`, `all_out_attack`, `frontline_focus`, `defend_base`, `boom_economy`) + production focus (`apocalypse`, `rhino`, `flak`, `v3`) and updates bilingual HUD commentary | Strict enum &amp; length caps (`zh<=120`, `en<=180`, `reasoning<=240`); immediately wakes fast loop |
| 3 | `send_commander_override(instruction)` | Natural-language Chinese/English strategic override (`POST /api/command`) | `<=400` chars; instant `<100ms` deterministic keyword routing |
| 4 | `cast_tactical_vote(choice)` | Casts `1`–`4` audience tactical vote (`POST /api/vote`) | Accepts `1`–`4`, tactic IDs, or CN/EN labels |
| 5 | `issue_unit_orders(orders)` | Direct micro batches (`order_units`, `retreat_units`, `queue_production`, `focus_camera`) via `POST /api/orders` | Max **32 orders/batch**; strict schema &amp; coord checks; **atomic server-side MCV/SMCV/AMCV &amp; support protection** |
| 6 | `configure_match(adapter_mode, fair_mode, game_speed, auto_rematch, reset_match)` | Switches engine adapter (`sim_ra2`, `ra2_web`, `openra_tcp`), tunes rules, or resets the match | `game_speed` bounded `0.25..4.0` |
| 7 | `get_post_match_lessons()` | Retrieves cross-match lessons, win rate &amp; average K/D (`GET /api/lessons`) | Read-only from `data/lessons.json` |
| 8 | `get_unit_guide(faction="soviet")` | Offline instant Red Alert 2 &amp; OpenRA unit codes, costs, tech tree, pro build order &amp; hard counters (`soviet`, `allied`, `openra`, `all`) | Zero HTTP latency — lets any agent play like a veteran on Turn 1 |

---

## Plug-in ANY LLM API (Local or Cloud)

`LocalLLMCommander` speaks standard OpenAI `/v1/chat/completions`, automatically strips DeepSeek `<think>...</think>` blocks and markdown code fences, and falls back deterministically with zero combat stall if a backend is offline or slow. Copy **[`.env.example`](.env.example)** to `.env` and pick any preset:

| Provider | `LLM_BASE_URL` | Example `LLM_MODEL` | Cost / Notes |
|---|---|---|---|
| **Local Basalt / DeepSeek** *(default)* | `http://127.0.0.1:8080/v1` | `deepseek-v4.1-flash` | `$0` local GPU inference (`LLM_API_KEY=local-basalt`) |
| **Ollama** | `http://127.0.0.1:11434/v1` | `qwen2.5:14b` / `deepseek-r1:14b` | `$0` local (`LLM_API_KEY=ollama`) |
| **LM Studio** | `http://127.0.0.1:1234/v1` | `local-model` | `$0` local GUI server (`LLM_API_KEY=lm-studio`) |
| **vLLM** | `http://127.0.0.1:8000/v1` | Any served Hugging Face model | `$0` self-hosted OpenAI-compatible server |
| **OpenAI** | `https://api.openai.com/v1` | `gpt-4o-mini` / `gpt-4o` | Cloud API (`sk-...`) |
| **DeepSeek Cloud** | `https://api.deepseek.com/v1` | `deepseek-chat` | Cloud API (`sk-...`) |
| **OpenRouter** | `https://openrouter.ai/api/v1` | `anthropic/claude-3.5-sonnet` | Multi-model router (Claude, GPT, Gemini, Qwen, Llama) |
| **GitHub Models** | `https://models.inference.ai.azure.com` | `gpt-4o` | Azure AI Inference endpoint with GitHub PAT |
| **Pure-MCP / No-LLM Mode** | *(disabled)* | `LLM_ENABLED=false` or `--no-llm` | Zero internal LLM calls — 100% driven by external MCP agent + fast loop |

---

## Game Engines Supported

### 1. Real Red Alert 2 Web Engine (`huangkaoya/ts-redalert2`)

Bootstrap the external GPL-3.0 Web Red Alert 2 engine into gitignored `engines/ts-redalert2/` and automatically wire `AiCarryBot.ts`, `AiCarryOverlay.ts`, and `AiCarryDemoHooks.ts`:

```powershell
# 1. Clone, wire bridges, and build ts-redalert2 locally (into gitignored engines/)
.\scripts\setup-ra2-engine.ps1

# 2. Optional (Steam owners): 100% local, zero-download CRC-32 verified Steam RA2 asset linker
.\scripts\link-steam-ra2.ps1
```

Or import your own legally owned `RA2.MIX`, `LANGUAGE.MIX`, and `MULTI.MIX` directly through the `ts-redalert2` browser UI (`http://127.0.0.1:4000`). Once a skirmish starts with the **AI Carry** bot, the War Room automatically switches to `ra2_web` mode over `ws://127.0.0.1:8790/ws/engine`.

**Built-in Real-RA2 Pilot & Spectator Superpowers:**
- **Virtual AI Cursor + Both-Sides Animated Dashed Intention Arrows:** Watch AI Carry's glowing Soviet RTS cursor glide across the battlefield with live bilingual action pills, **Crimson / Gold** animated dashed arrows for our attacks & advances, and **Electric Cyan / Sky Blue** intention vectors for visible enemy units.
- **Display-Only Viewer No-Fog:** Toggle **No-Fog** in the War Room toolbar for full spectator map visibility while `AiCarryBot`'s telemetry remains **100% fog-safe** (`GameApi.getVisibleUnits('enemy')` — the AI never cheats).
- **Real 1×–10× Game Speed & Auto-Director Camera:** Switch live between `1×`, `2×`, `3×`, `5×`, and `10×` speeds and toggle Virtual Cursor / Auto-Director right from the embedded RA2 control bar.
- **Pro Soviet Blitz Tactics & Harvester Anti-Stall Watchdog:** Tight Soviet opening (ConYard → Power → Barracks → Refinery → War Factory → 2nd Refinery → 2nd War Factory `2×` tank flood → Radar → Battle Lab), dynamic counter-flak & turret focus, plus an automated **Harvester Watchdog** that detects and recovers stuck/idle `HARV`/`CMIN` harvesters so your economy never freezes.

### 2. OpenRA / OpenCodeAlert (100% Freeware Red Alert 1)

Run EA's freeware *Command & Conquer: Red Alert* via **OpenCodeAlert** (OpenRA + local TCP JSON API on `127.0.0.1:7445`):

```powershell
# Downloads, SHA-256 verifies, and extracts OpenCodeAlert into gitignored engines/opencodealert/
.\scripts\setup-openra.ps1
```

Then switch AI Carry's adapter via MCP (`configure_match(adapter_mode="openra_tcp")`) or REST (`POST /api/mode` with `{"mode":"openra_tcp"}`).

### 3. Built-in 1v4 RA2 Tactical Sandbox (`sim_ra2`)

Zero external engine or game files required. Launches immediately at `http://127.0.0.1:8790/` with a 60fps 1v4 battlefield canvas, tactical radar minimap, prism beams, air/armor combat, live votes, and cross-match lessons — ideal for instant demos, developing MCP commander prompts, and automated CI testing.

---

## OBS Studio Transparent Overlay & Remote Control API

<div align="center">
  <img src="docs/media/obs-overlay-demo.gif" alt="AI Carry OBS Studio live broadcast overlay (?overlay=1&lang=en) showing pulsing active combat badge, live vote increments, ticking timer, and enemy KO elimination" width="100%" />
  <sub><em>Frameless alpha-transparent OBS Browser Source (<code>http://127.0.0.1:8790/?overlay=1&amp;lang=en</code>) — live animated HUD &amp; telemetry ticker ready to layer directly over Red Alert 2 gameplay.</em></sub>
</div>

### OBS Studio Setup
1. Add a **Browser Source** pointing to `http://127.0.0.1:8790/?overlay=1&lang=en` (or `?overlay=1&lang=zh`).
2. Match your stream canvas resolution (e.g., `1920×1080` or `1440×900`) — background transparency is built in.
3. Layer directly over your Red Alert 2 or OpenRA capture window for live 1v4 status, active firefight banner, `1–4` audience votes, and bottom telemetry ticker.

### HTTP Remote Control API (Stream Bots / Mobile / Automation)

Steer AI Carry from chat bots, mobile assistants, or custom scripts without ever leaving fullscreen gameplay:

```bash
# Natural-language Chinese or English commander override (<100ms fast-loop reaction)
curl -X POST http://127.0.0.1:8790/api/command \
  -H "Content-Type: application/json" \
  -d '{"text":"Focus Prism Towers first, flak screen the push"}'

# Cast an audience tactical vote (1=Focus Turrets, 2=Raid Economy, 3=All-Out Attack, 4=Frontline Focus)
curl -X POST http://127.0.0.1:8790/api/vote \
  -H "Content-Type: application/json" \
  -d '{"choice":"1"}'

# Toggle Fair Mode vs 1v4 Boost Rules
curl -X POST http://127.0.0.1:8790/api/rules \
  -H "Content-Type: application/json" \
  -d '{"fair_mode":false,"cash_floor":6000,"prod_multiplier":2.0,"auto_rematch":true}'

# Force an immediate LLM strategic re-evaluation or inspect live health
curl -X POST http://127.0.0.1:8790/api/llm/think
curl http://127.0.0.1:8790/api/health
```

---

## Legal & Copyright Boundary

> **Strict Separation of Code, Engines, and Game Assets**
> - **MIT License (AI Carry Original Code):** All original source code in this repository (`ai_carry/`, `web/`, `bridges/`, `scripts/`, `tests/`, `docs/`) is licensed under the [MIT License](LICENSE).
> - **Zero Copyrighted EA / Westwood Assets:** This repository contains **ZERO** `.MIX` archives (`RA2.MIX`, `LANGUAGE.MIX`, `MULTI.MIX`), audio, cinematics, maps, or proprietary artwork. You must supply your own legally obtained game files locally on your machine.
> - **External GPL-3.0 Engines Never Vendored:** Optional upstream open-source game engines (`huangkaoya/ts-redalert2` and `OpenRA` / `OpenCodeAlert`, both GPL-3.0) are bootstrapped locally into the gitignored `engines/` directory via `scripts/setup-*.ps1` and remain governed by their upstream licenses. AI Carry communicates with them solely over local IPC (WebSocket / TCP).
> - *Command & Conquer* and *Red Alert* are trademarks of Electronic Arts Inc. This project is an independent, non-affiliated open-source research and gaming framework.

---

## Multi-Game Roadmap

Because the dual-loop brain, MCP server, and War Room HUD speak only `GameSnapshot` and `GameCommand` through `GameAdapter`, adding a new game requires only an adapter:

1. **Red Alert 2 *(Available Now)*** — Built-in 1v4 tactical sandbox (`SimRA2Adapter`) + real Web RA2 bridge (`RA2WebAdapter` + `AiCarryBot.ts` / `AiCarryOverlay.ts`).
2. **OpenRA *(Available / Expanding)*** — Local TCP JSON-RPC adapter (`OpenRATcpAdapter` on `:7445` via `OpenCodeAlert`) for freeware Red Alert 1, Tiberian Dawn, and Dune 2000.
3. **Age of Empires IV *(Planned)*** — Structured match telemetry, build-order advisor, and live bilingual War Room HUD coaching.
4. **Vision + Input Desktop Adapter *(Planned)*** — Local screen capture + vision-state extractor (`GameSnapshot`) paired with a low-latency OS input driver (`GameCommand`) for action-RPG boss piloting and open-world sandbox games.

---

## Development, Testing & Contributing

```bash
# Install / sync Python 3.12 dependencies
uv sync --python 3.12

# Run the automated pytest suite
uv run --python 3.12 pytest -q

# Verify War Room frontend syntax
node --check web/app.js
```

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**, **[docs/MCP-GUIDE.md](docs/MCP-GUIDE.md)**, and **[CONTRIBUTING.md](CONTRIBUTING.md)** for full architecture diagrams, protocol schemas, and contributor guidelines.


