# AI Carry (AI 代打) — System Architecture / 系统架构设计

[README (EN)](../README.md) | [README (中文)](../README.zh-CN.md)

---

## 1. Design Philosophy / 设计理念

**EN:** Real-time games demand sub-second tactical reflexes (retreating wounded heavy tanks, building emergency power, focusing Prism Towers), while large language models excel at high-level strategic synthesis, human intent routing, cross-match reflection, and live commentary. **AI Carry** decouples these timescales into a **Dual-Loop Architecture** backed by a **game-agnostic `GameAdapter` contract** so the fast execution plane never waits on LLM inference latency.

**中文：** 实时游戏既需要毫秒级微操反应（重甲残血回撤、缺电秒补反应炉、集火光棱塔），又需要高层次战略统筹、人类自然语言插话理解和跨局复盘解说。**AI 代打（AI Carry）** 将两者解耦为**快慢双循环架构**，并通过游戏无关的 `GameAdapter` 抽象层隔离具体游戏引擎，确保快层微操永远不被大模型推理延迟阻塞。

---

## 2. Dual-Loop Architecture Diagram / 双层架构全景图

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                        Clients & Control Surfaces                          │
│  • War Room Browser UI (http://127.0.0.1:8790/)                            │
│  • OBS Transparent Overlay (http://127.0.0.1:8790/?overlay=1)              │
│  • Bob Mobile Remote Control / Local HTTP Automation (/api/*)              │
└───────────────────────────────┬────────────────────────────────────────────┘
                                │ HTTP REST + WebSocket (/ws/warroom)
                                ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                     CarryRuntime (ai_carry/server.py)                      │
│  Owns shared active_tactic, production_focus, user_directive, MatchRules,  │
│  TacticalVoteManager (45s rolling window), event logs & asyncio workers.   │
├─────────────────────────────────────┬──────────────────────────────────────┤
│   SLOW LOOP (Async, ~12s / event)   │      FAST LOOP (5–10 Hz, 100ms)      │
│   ai_carry/brain/llm_commander.py   │      ai_carry/brain/fast_loop.py     │
│                                     │                                      │
│  • Builds compact battlefield brief │  • Runs every tick (default 10 Hz)   │
│  • Calls ROG20 Basalt :8080/v1      │  • Macro (~every 12 ticks):          │
│    model: deepseek-v4.1-flash ($0)  │      - Low-power guard (NAPOWR)      │
│  • Strips <think>...</think> &      │      - Harvester / Refinery sustain  │
│    markdown fences before JSON parse│      - Anti-air counter (FLAK ≥3 air)│
│  • Outputs tactic, production_focus,│      - Primary queue (APOC/HTNK/V3)  │
│    bilingual commentary & reasoning │  • Micro (~every 4 ticks):           │
│  • Wakes instantly on vote switch   │      - Retreat heavy armor <28% HP   │
│    or human commander override      │      - Auto base-defense (≥3 threats)│
│  • Graceful fallback on timeout/5xx │      - Tactic priority targeting     │
│  • Atomic match lessons persistence │  • Auto-Director camera every tick   │
│    → data/lessons.json (last 12)    │                                      │
└──────────────────┬──────────────────┴───────────────────┬──────────────────┘
                   │ updates active_tactic &              │ emits GameCommand[]
                   │ production_focus                     ▼
                   │                       ┌─────────────────────────────────┐
                   └──────────────────────▶│  GameAdapter (adapters/base.py) │
                                           │  snapshot() / apply_commands()  │
                                           │  step() / set_rules() / reset() │
                                           └───────────┬──────────┬──────────┘
                                                       │          │
                      ┌────────────────────────────────┘          └──────────────────────────────┐
                      ▼                                                                          ▼
     ┌──────────────────────────────────┐                                   ┌────────────────────────────────────┐
     │     SimRA2Adapter (sim_ra2.py)   │                                   │    RA2WebAdapter (ra2_web.py)      │
     │  • Built-in 1v4 RA2 sandbox      │                                   │  • WS bridge: /ws/engine           │
     │  • Soviet vs Korea/France/       │                                   │  • Connects to ts-redalert2 (:4000)│
     │    Germany/UK (Rekoool fast)     │                                   │    via bridges/ts_redalert2/       │
     │  • Fair Mode vs Cash Floor /     │                                   │    AiCarryBot.ts                   │
     │    Prod Multiplier / Auto-Rematch│                                   │  • Strictly fog-safe LOS telemetry │
     │  • Zero external assets needed   │                                   │  • User imports legal .MIX in UI   │
     └──────────────────────────────────┘                                   └────────────────────────────────────┘
```

---

## 3. Core Components / 核心模块详解

### 3.1 Core Data Models (`ai_carry/core/models.py`)

| Model | Purpose (EN) | 职责（中文） |
|---|---|---|
| `TacticId` | 6 strategic tactics: `focus_turrets`, `raid_economy`, `all_out_attack`, `frontline_focus`, `defend_base`, `boom_economy` | 6 种战略模式（1–4 支持观众实时投票，5–6 由大模型或指挥官指令触发） |
| `GameSnapshot` | Fog-safe unified state: economy (`cash`, `power_*`, `refineries`, `harvesters`), `players`, `own_units`, `own_buildings`, `visible_enemies`, `visible_enemy_buildings`, `projectiles`, `engagement`, `rules` | 遵循战争迷雾的统一战局快照，完全屏蔽底层引擎差异 |
| `GameCommand` | Structured action envelope: `order_units`, `retreat_units`, `queue_production`, `place_building`, `focus_camera`, `set_tactic`, `apply_rules` | 标准化控制指令，适配器按目标游戏 API 翻译执行 |
| `MatchRules` | `fair_mode` (default `False`), `cash_floor` (`6000`), `prod_multiplier` (`2.0`, range `1.0–4.0`), `auto_rematch` (`True`), `game_speed` (`1.0`, range `0.25–4.0`) | 对局规则开关：公平竞技模式 vs 1v4 爽局规则 |
| `CommanderDecision` | Structured LLM output with `source` (`deepseek`/`vote`/`user`/`fallback`), `tactic`, `production_focus`, bilingual commentary, `latency_ms` | 大模型指挥官决策结构体与双语解说 |
| `WarRoomState` | Complete HUD frame broadcast over `/ws/warroom` and returned by `GET /api/state` | 战情室完整状态帧（供 Web HUD、OBS 叠层与手机端消费） |

### 3.2 Fast Tactical Loop (`ai_carry/brain/fast_loop.py`)

- **Cadence / 频率：** Driven by `CarryRuntime._fast_loop_worker` at `AI_CARRY_TICK_HZ` (default `10.0 Hz`, clamped `2.0–30.0 Hz`). Macro plans every 12 ticks, micro plans every 4 ticks, camera focus updates every tick.
- **Macro Rules / 运营策略：**
  - Low-power guard: queues `NAPOWR` whenever `power_provided < power_used + 40` and `cash >= 600`.
  - Harvester sustain: keeps 2 harvesters normally (3 under `boom_economy` plus up to 3 `NAREFN` refineries).
  - Air threat counter: when `visible_enemies` contains `>= 3` air units (`ROCK`), counts existing anti-air units (`FLAK`, `HTK`, `FV`, `FTRK`) and queues `FLAK` tracks automatically when short.
  - Siege support: queues `V3` launchers under `focus_turrets` when army size `>= 6`.
  - Primary armor queue respects LLM `production_focus` (`apocalypse` -> `APOC`, `rhino` -> `HTNK`, `flak` -> `FLAK`, `v3` -> `V3`).
- **Micro Rules / 微操策略：**
  - Non-combat protection: harvesters, `support` units, and undeployed MCVs/engineers/spies (`MCV`, `SMCV`, `AMCV`, `ENGINEER`, `SENGINEER`, `SPY`) are strictly excluded from `order_units` and `retreat_units`.
  - Heavy armor preservation: pulls units with `max_hp >= 350` and `hp / max_hp < 0.28` back to `(base_x, base_y - 4)` via `retreat_units` (excluded from attack orders until repaired; in `ra2_web`, requires a repair depot `NADEPT`/`GADEPT`/`FIX` or self-healing `APOC`).
  - Emergency base defense: overrides offensive targeting if `tactic == defend_base` or `>= 3` enemies are within distance `28` of own base center.
  - Priority target selection:
    - `focus_turrets`: nearest enemy `defense` building (`PRISM` / `PATRIOT`).
    - `raid_economy`: nearest enemy `harvester`, falling back to `refinery` / `power` buildings.
    - `all_out_attack`: nearest enemy `conyard` or `factory`.
    - `frontline_focus`: nearest enemy combat unit, then enemy buildings.
  - Auto-Director camera: tracks `engagement.focus_x/y` during active combat, else follows the northernmost combat spearhead unit.

### 3.3 Slow Async Local LLM Commander (`ai_carry/brain/llm_commander.py`)

- **ROG20 Basalt Integration:** Calls `POST {LLM_BASE_URL}/chat/completions` (default `http://127.0.0.1:8080/v1`, model `deepseek-v4.1-flash`, temperature `0.25`, `max_tokens=384`) at zero inference cost.
- **Robust Parsing (`parse_commander_json`):** Strips DeepSeek `<think>...</think>` blocks and ` ```json ` fences, extracts the JSON object, validates/coerces `tactic` and `production_focus`, and truncates commentary safely (`zh <= 80`, `en <= 120`, `reasoning <= 180`).
- **Event-Driven Wakeup & Graceful Fallback:** Runs every `LLM_INTERVAL_S` (`12s`) and wakes immediately via `asyncio.Event` on vote leader change, human override, or match reset. Any HTTP error, timeout, or non-JSON reply sets `last_ok=False` and produces a deterministic fallback decision (still routing Chinese/English commander directives) without ever raising into the runtime loop.
- **Cross-Match Memory (`data/lessons.json`):** Upon match completion, atomically writes (`lessons.tmp` -> `os.replace`) match stats (win/loss, elapsed seconds, K/D ratio, closing tactic) keeping the latest 12 entries and feeding the latest 3 into subsequent DeepSeek prompts.

### 3.4 Interactive Voting (`ai_carry/brain/votes.py`)

- Accepts choices `1`–`4`, exact tactic IDs (`focus_turrets`, `raid_economy`, `all_out_attack`, `frontline_focus`), Chinese labels (`优先拆塔`, `断敌经济`, `全军总攻`, `前线集火`), and case-insensitive English labels.
- Rolling `45.0s` vote window (`maybe_roll_window()`). Ties break in favor of the **most recent vote**.
- When an explicit human commander directive is active, votes are still recorded without overriding the commander until DeepSeek processes and clears the directive or a new match starts.

---

## 4. Network & Bridge Protocols / 接口与桥接协议

### 4.1 REST API (`http://127.0.0.1:8790`)

| Endpoint | Method | Description |
|---|---|---|
| `/` | `GET` | War Room HUD (`/?overlay=1` for OBS transparent overlay) |
| `/api/health` | `GET` | Runtime health, adapter mode, engine link status, LLM status, match & tick |
| `/api/state` | `GET` | Full `WarRoomState` JSON snapshot |
| `/api/vote` | `POST` | Cast tactical vote `{"choice": "1" \| "focus_turrets" \| "优先拆塔" \| "Focus Turrets"}` |
| `/api/command` | `POST` | Immediate human override `{"text": "..."}` (instant keyword routing + LLM wakeup) |
| `/api/rules` | `POST` | Patch `MatchRules` (`fair_mode`, `cash_floor`, `prod_multiplier`, `auto_rematch`, `game_speed`) |
| `/api/mode` | `POST` | Switch adapter mode `{"mode": "sim_ra2" \| "ra2_web"}` |
| `/api/match/reset` | `POST` | Start a new match, reset votes & human override |
| `/api/llm/think` | `POST` | Trigger an immediate async DeepSeek strategic evaluation |
| `/api/lessons` | `GET` | Retrieve persisted post-match lessons from `data/lessons.json` |

### 4.2 WebSocket `/ws/warroom`

- **Server → Client:** Pushes `{"type": "state", "data": <WarRoomState>}` immediately on connect and on every fast-loop tick.
- **Client → Server:**
  - `{"type": "vote", "choice": "1"}`
  - `{"type": "command", "text": "先拆塔"}`
  - `{"type": "ping"}` → Server replies `{"type": "pong", "ts": <unix_float>}`

### 4.3 WebSocket `/ws/engine` (`bridges/ts_redalert2/AiCarryBot.ts` ↔ `RA2WebAdapter`)

1. **Handshake:** Bot connects to `ws://127.0.0.1:8790/ws/engine` and sends `{"type": "hello", "bot": "<name>", "country": "<country>"}`. Server switches mode to `ra2_web`, marks engine connected, and replies `{"type": "ack", "version": "0.1.0", "rules": {...}}`.
2. **Telemetry & Command Loop:** Every 10 game ticks (~0.67s at 15 tps), `AiCarryBot` collects **strictly fog-safe** units/buildings via `gameApi.getVisibleUnits(this.name, 'self' | 'hostile')`, normalizes coordinates to `0..100`, and sends `{"type": "state", "payload": {...}}`.
3. **Command Batch Response:** Server ingests the state, runs `FastTacticalController.plan_tick(...)`, and replies `{"type": "commands", "tactic": "...", "production_focus": "...", "commands": [...]}`. `AiCarryBot` maps these onto `ActionsApi.orderUnits` and `ActionsApi.queueForProduction`.
4. **Resilience:** Connection timeout is 15s; disconnect immediately resets `ra2_engine_connected = False`. Inside the browser engine, `AiCarryBot` auto-reconnects every 4s and catches all errors so the game tick never crashes if AI Carry restarts.

---

## 5. Copyright & Licensing Boundary / 版权与开源协议边界

- **Zero Game Assets in Repo / 仓库零游戏素材：** `wzhaoMS/ai-carry` commits zero game assets (`engines/`, `data/`, and `*.mix` are gitignored). Cloning upstream `huangkaoya/ts-redalert2` locally includes its upstream config/string files (`public/ini.mix`, `public/general.csf`), while core game artwork/audio (`ra2.mix`, `language.mix`, `multi.mix`) comes strictly from the user's own legally obtained Red Alert 2 installation imported locally inside the browser UI (`http://127.0.0.1:4000`).
- **Clean Engine Separation / 引擎代码隔离：** `huangkaoya/ts-redalert2` (GPL-3.0) is cloned externally by `.\scripts\setup-ra2-engine.ps1` and communicates strictly over local WebSocket (`ws://127.0.0.1:8790/ws/engine`) with the thin TypeScript bridge `bridges/ts_redalert2/AiCarryBot.ts`.

---

## 6. OBS Overlay & Bob Mobile Control / OBS 叠层与手机遥控

- **OBS Studio:** Add a Browser Source at `http://127.0.0.1:8790/?overlay=1` above the game window for a clean transparent broadcast HUD (1v4 scoreboard, DeepSeek thought callout, active tactic, `1–4` vote tallies).
- **Bob Mobile Remote Control:** Because all controls are exposed via lightweight local JSON endpoints (`/api/command`, `/api/vote`, `/api/rules`, `/api/match/reset`, `/api/health`, `/api/state`), Bob running on ROG20 can relay voice/text commands from your phone straight into an active match without alt-tabbing or interrupting OBS capture.

---

## 7. Multi-Game Expansion Blueprint / 多游戏扩展蓝图

Implementing a new game requires subclassing `ai_carry.adapters.base.GameAdapter` (`snapshot`, `apply_commands`, `step`, `set_rules`, `reset_match`) without touching the LLM commander, voting engine, or War Room HUD:

| Stage | Target Game | Adapter Strategy (EN) | 适配方案（中文） |
|---|---|---|---|
| **Phase 1 (Live)** | **Red Alert 2** | `SimRA2Adapter` (1v4 sandbox) + `RA2WebAdapter` (`ts-redalert2` WS bot) | 已上线：内置 1v4 沙盘 + 网页版红警 2 WebSocket Bot 桥接 |
| **Phase 2** | **OpenRA** | C# Bot module streaming fog-safe JSON over `/ws/engine` | OpenRA 本地 Bot 插件复用 `/ws/engine` 协议，共享整套快慢双循环 |
| **Phase 3** | **Age of Empires IV** | Match telemetry / OCR state feed + build-order & tactical HUD coach | 帝国时代 IV 实时战况采集 + 运营建筑序列与双语战术教练 |
| **Phase 4** | **Black Myth: Wukong / GTA V** | Vision + Input Desktop Adapter (DXGI screen capture + local VLM/CV state extractor → `GameSnapshot`, low-latency virtual gamepad/keyboard driver → `GameCommand`) | 视觉+键鼠桌面通用适配器：低延迟抓屏与本地视觉模型解析状态，驱动键鼠/手柄动作 |
