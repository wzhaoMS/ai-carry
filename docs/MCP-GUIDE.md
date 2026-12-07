# AI Carry Universal MCP & API Guide · 全平台智能体接入指南

[English](#english) | [简体中文](#简体中文)

Connect **any** AI agent — **GitHub Copilot**, **Claude Desktop / Claude Code**, **OpenAI Codex CLI**, **Cursor**, **OpenClaw**, or **any local/cloud OpenAI-compatible LLM** — directly to **AI Carry** and play **Red Alert 2**, **OpenRA**, or the built-in **1v4 Tactical Sandbox** using only your own game files + MCP / HTTP API.

---

## English

### 1. Start the AI Carry Server First

Install dependencies once (Python 3.12+ and [`uv`](https://docs.astral.sh/uv/)):

```powershell
cd /path/to/ai-carry
uv sync --python 3.12
```

Launch AI Carry in **Pure-MCP mode** (recommended when an external agent like Copilot, Claude, Codex, or Cursor is your commander — prevents an internal LLM loop from overwriting your agent's tactics):

```powershell
uv run --python 3.12 ai-carry --no-llm
```

Or run in **Dual-Pilot mode** (built-in local LLM + MCP side-by-side):

```powershell
uv run --python 3.12 ai-carry
```

- War Room HUD: `http://127.0.0.1:8790/`
- OBS Transparent Overlay: `http://127.0.0.1:8790/?overlay=1`
- Optional Real Web RA2 Engine (`ts-redalert2`): `http://127.0.0.1:4000/` (auto-switches adapter to `ra2_web`)
- Optional Real OpenRA Engine (`OpenCodeAlert` TCP `:7445`): call `configure_match(adapter_mode="openra_tcp")`

> **Custom URL:** Set `AI_CARRY_URL=http://127.0.0.1:8790` (or pass `--url http://...` to `ai-carry-mcp`) if AI Carry runs on a custom host or port.

---

### 2. Copy-Paste MCP Configurations

Replace `/path/to/ai-carry` with your local clone path (on macOS/Linux use `/path/to/ai-carry`).

#### A. GitHub Copilot (VS Code `.vscode/mcp.json`)

```json
{
  "servers": {
    "ai-carry": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/ai-carry",
        "run",
        "--python",
        "3.12",
        "ai-carry-mcp"
      ],
      "env": {
        "AI_CARRY_URL": "http://127.0.0.1:8790"
      }
    }
  }
}
```

#### B. GitHub Copilot CLI (`~/.copilot/mcp-config.json`)

```json
{
  "mcpServers": {
    "ai-carry": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/ai-carry",
        "run",
        "--python",
        "3.12",
        "ai-carry-mcp"
      ],
      "env": {
        "AI_CARRY_URL": "http://127.0.0.1:8790"
      }
    }
  }
}
```

#### C. Claude Desktop (`claude_desktop_config.json`)

- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "ai-carry": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/ai-carry",
        "run",
        "--python",
        "3.12",
        "ai-carry-mcp"
      ],
      "env": {
        "AI_CARRY_URL": "http://127.0.0.1:8790"
      }
    }
  }
}
```

#### D. Claude Code (CLI & Project `.mcp.json`)

One-line CLI registration:

```bash
claude mcp add ai-carry -e AI_CARRY_URL=http://127.0.0.1:8790 -- \
  uv --directory /path/to/ai-carry run --python 3.12 ai-carry-mcp
```

Or commit/save a workspace `.mcp.json`:

```json
{
  "mcpServers": {
    "ai-carry": {
      "type": "stdio",
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/ai-carry",
        "run",
        "--python",
        "3.12",
        "ai-carry-mcp"
      ],
      "env": {
        "AI_CARRY_URL": "http://127.0.0.1:8790"
      }
    }
  }
}
```

#### E. OpenAI Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.ai-carry]
command = "uv"
args = [
  "--directory",
  "/path/to/ai-carry",
  "run",
  "--python",
  "3.12",
  "ai-carry-mcp",
]

[mcp_servers.ai-carry.env]
AI_CARRY_URL = "http://127.0.0.1:8790"
```

#### F. Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "ai-carry": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/ai-carry",
        "run",
        "--python",
        "3.12",
        "ai-carry-mcp"
      ],
      "env": {
        "AI_CARRY_URL": "http://127.0.0.1:8790"
      }
    }
  }
}
```

#### G. OpenClaw & Any OpenAI-Compatible API (Local or Cloud)

AI Carry's built-in commander (`LocalLLMCommander`) speaks standard OpenAI `/v1/chat/completions`. Copy `.env.example` to `.env` or set environment variables directly:

| Provider | `LLM_BASE_URL` | Example `LLM_MODEL` |
|---|---|---|
| **Local Basalt / DeepSeek** (default, $0) | `http://127.0.0.1:8080/v1` | `deepseek-v4.1-flash` |
| **Ollama** ($0 local) | `http://127.0.0.1:11434/v1` | `qwen2.5:14b` / `deepseek-r1:14b` |
| **LM Studio** ($0 local) | `http://127.0.0.1:1234/v1` | `local-model` |
| **OpenAI** | `https://api.openai.com/v1` | `gpt-4o-mini` |
| **DeepSeek Cloud** | `https://api.deepseek.com/v1` | `deepseek-chat` |
| **OpenRouter** | `https://openrouter.ai/api/v1` | `anthropic/claude-3.5-sonnet` |
| **GitHub Models** | `https://models.inference.ai.azure.com` | `gpt-4o` |

Example PowerShell launch with Ollama or OpenRouter:

```powershell
# Ollama ($0 local)
$env:LLM_BASE_URL = "http://127.0.0.1:11434/v1"
$env:LLM_MODEL    = "qwen2.5:14b"
$env:LLM_API_KEY  = "ollama"
uv run --python 3.12 ai-carry

# Any OpenClaw / MCP-capable agent: point it at `ai-carry-mcp` over stdio
# OR drive AI Carry over REST: POST /api/tactic, POST /api/orders, GET /api/state
```

---

### 3. Complete MCP Tool Reference (8 Tools)

| # | Tool | Purpose | Safety & Constraints |
|---|---|---|---|
| 1 | `get_battlefield_state(include_units=True, max_units=40)` | Fog-safe economy, power, own/enemy forces, losses, engagement, tactic, votes, commentary, adapter & engine status | Strictly fog-safe (`fog_safe=True`); `max_units` clamped `1..200` |
| 2 | `set_tactic(tactic, production_focus="apocalypse", commentary_zh="", commentary_en="", reasoning="")` | Sets strategic tactic (`focus_turrets`, `raid_economy`, `all_out_attack`, `frontline_focus`, `defend_base`, `boom_economy`) + production (`apocalypse`, `rhino`, `flak`, `v3`), updates War Room HUD commentary, wakes fast loop immediately | Strict enum + length caps (`zh<=120`, `en<=180`, `reasoning<=240`); CSRF guarded |
| 3 | `send_commander_override(instruction)` | Sends natural-language Chinese/English strategic override (`POST /api/command`) | Non-empty, `<=400` chars; instant `<100ms` keyword routing |
| 4 | `cast_tactical_vote(choice)` | Casts `1`–`4` audience tactical vote (`POST /api/vote`) | Accepts `1`–`4`, tactic IDs, or CN/EN labels |
| 5 | `issue_unit_orders(orders)` | Direct micro orders (`order_units`, `retreat_units`, `queue_production`, `focus_camera`) via `POST /api/orders` | Max **32 orders/batch**; strict kind/coord checks; **atomic server-side MCV/SMCV/AMCV & support protection** |
| 6 | `configure_match(adapter_mode="", fair_mode=None, game_speed=None, auto_rematch=None, reset_match=False)` | Switches adapter (`sim_ra2`, `ra2_web`, `openra_tcp`), adjusts rules, or resets match cleanly | `game_speed` bounded `0.25..4.0` |
| 7 | `get_post_match_lessons()` | Retrieves persisted cross-match lessons, win rate & average K/D (`GET /api/lessons`) | Read-only from `data/lessons.json` |
| 8 | `get_unit_guide(faction="soviet")` | Instant Red Alert 2 & OpenRA unit codes, costs, prerequisites, pro build order & hard counters (`soviet`, `allied`, `openra`, `all`) | Offline instant cheat sheet — zero HTTP latency |

---

### 4. Starter Prompt for External Agents (Play Like a Pro on Turn 1)

Paste this prompt into Copilot, Claude, Codex, or Cursor once `ai-carry` MCP is connected:

> You are my Red Alert 2 commander connected to AI Carry via MCP.
> 1. Call `get_unit_guide("soviet")` and `get_post_match_lessons()` once to learn unit codes, counters, and past match lessons.
> 2. Call `get_battlefield_state()` to inspect economy, power surplus, army composition, and visible enemies.
> 3. Choose the winning posture via `set_tactic(...)` with punchy bilingual Chinese/English War Room commentary (e.g., `flak` vs Rocketeers, `focus_turrets` + `v3` vs Prism Towers, `raid_economy` + `rhino` early vs Allies, `defend_base` if base is threatened).
> 4. When high-value micro opportunities appear (sniping a Chrono Miner, focusing down a Prism Tower, retreating wounded Apocalypse Tanks), send clean batches via `issue_unit_orders(...)` — never include MCV/SMCV/AMCV or support units.

---

### 5. Troubleshooting

- **`Cannot connect to AI Carry at http://127.0.0.1:8790`**: Make sure the backend is running first (`uv run --python 3.12 ai-carry --no-llm`).
- **`uv` not found by GUI apps (Claude Desktop / Cursor)**: Replace `"command": "uv"` with the full path to `uv.exe` (find via `where.exe uv` on Windows or `which uv` on macOS/Linux).
- **HTTP 400 `protected` error on `issue_unit_orders`**: You included an `MCV`, `SMCV`, `AMCV`, or `support` unit ID in `order_units` / `retreat_units`. Filter to combat categories (`armor`, `infantry`, `air`, `naval`) and exclude MCVs.
- **HTTP 403 `Forbidden origin`**: Browser requests from untrusted origins are blocked by `csrf_origin_guard`. Local MCP stdio clients and localhost War Room requests are allowed automatically.

---

## 简体中文

### 1. 先启动 AI Carry 主服务

安装依赖（需 Python 3.12+ 与 `uv`）：

```powershell
cd /path/to/ai-carry
uv sync --python 3.12
```

推荐以**纯 MCP 模式（`--no-llm`）**启动，让外部智能体（GitHub Copilot、Claude Desktop / Claude Code、OpenAI Codex CLI、Cursor、OpenClaw）100% 主导战略与战情室解说：

```powershell
uv run --python 3.12 ai-carry --no-llm
```

- 战情室 HUD：`http://127.0.0.1:8790/`
- OBS 透明叠层：`http://127.0.0.1:8790/?overlay=1`
- 真实红警 2 网页引擎：`http://127.0.0.1:4000/`（接入后自动切换 `ra2_web`）
- 真实 OpenRA 引擎：调用 `configure_match(adapter_mode="openra_tcp")` 连接 `:7445`

### 2. 各平台一键接入要点

直接复制上方英文版中对应平台的 JSON / TOML 配置块即可（只需将 `/path/to/ai-carry` 替换为你本地仓库路径）：

- **GitHub Copilot：** VS Code 放入 `.vscode/mcp.json`；Copilot CLI 放入 `~/.copilot/mcp-config.json`。
- **Claude Desktop：** 放入 `%APPDATA%\Claude\claude_desktop_config.json`（macOS 为 `~/Library/Application Support/Claude/claude_desktop_config.json`）。
- **Claude Code：** 运行 `claude mcp add ai-carry -e AI_CARRY_URL=http://127.0.0.1:8790 -- uv --directory <路径> run --python 3.12 ai-carry-mcp`。
- **OpenAI Codex CLI：** 放入 `~/.codex/config.toml` 的 `[mcp_servers.ai-carry]` 段落。
- **Cursor：** 放入 `.cursor/mcp.json`。
- **任意 OpenAI 兼容接口（本地 Basalt / Ollama / LM Studio / OpenAI / DeepSeek 云端 / OpenRouter / GitHub Models）：** 复制 `.env.example` 为 `.env`，取消注释对应预设并填入 API Key 即可即插即用。

### 3. 8 个 MCP 工具一览

1. `get_battlefield_state(include_units=True, max_units=40)`：获取严格遵循战争迷雾的战局态势（资金、电力、我方与可见敌方单位/建筑、战损、交火、当前战术、投票、解说与引擎连接状态）。
2. `set_tactic(tactic, production_focus, commentary_zh, commentary_en, reasoning)`：直接设定战略战术与主产兵种，同步刷新战情室中英双语解说，并立即唤醒快层循环。
3. `send_commander_override(instruction)`：下达中/英文自然语言指挥官插话指令。
4. `cast_tactical_vote(choice)`：投出 `1`–`4` 战术投票。
5. `issue_unit_orders(orders)`：发送直接微操指令（`order_units`、`retreat_units`、`queue_production`、`focus_camera`），单次上限 32 条，服务端强制保护 `MCV`/`SMCV`/`AMCV` 及 `support` 单位。
6. `configure_match(adapter_mode, fair_mode, game_speed, auto_rematch, reset_match)`：切换引擎适配器（`sim_ra2` / `ra2_web` / `openra_tcp`）、调整对局规则或重开对局。
7. `get_post_match_lessons()`：读取跨局复盘经验与胜率/战损比统计。
8. `get_unit_guide(faction="soviet")`：离线秒返红警 2 与 OpenRA 兵种代码、造价、前置科技、职业开局建造顺序与硬克制表（防空车克火箭飞行兵、V3/天启拆光棱塔、犀牛快攻压制盟军前期），让任意外部大模型第一回合就能打出职业水准！
