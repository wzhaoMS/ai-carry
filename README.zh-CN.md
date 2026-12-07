<div align="center">

# ★ AI 代打 · AI Carry

**让任意 AI 智能体或大模型直连实战打即时战略游戏——自带双语战情室 HUD、虚拟 AI 鼠标与 OBS 直播透明叠层。**

*从《红色警戒 2》与 OpenRA 起步的**快慢双循环**游戏 AI 代打框架：10 Hz 零卡顿微操、严格遵循战争迷雾、原生支持 **MCP** 与任意 OpenAI 兼容大模型接口。*

<p>
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md"><strong>简体中文</strong></a> ·
  <a href="docs/BROADCAST-GUIDE.md">直播演播室与弹幕接入指南</a> ·
  <a href="docs/MCP-GUIDE.md">MCP 与智能体接入指南</a> ·
  <a href="docs/ARCHITECTURE.md">系统架构文档</a>
</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB.svg?logo=python&logoColor=white" alt="Python 3.12+" />
  <a href="docs/MCP-GUIDE.md"><img src="https://img.shields.io/badge/MCP-8%20Tools%20Ready-00B4D8.svg" alt="MCP 8 Tools Ready" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://github.com/wzhaoMS/ai-carry/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
</p>

<br />

<img src="docs/media/ra2-live-demo-zh.gif" alt="AI Carry 中文实战演示 — 本地 DeepSeek 实机代打真实红警 2 网页引擎，实时展示虚拟 AI 鼠标、双方虚线意图箭头、观众无迷雾、10 倍速、自动导播与双语战情室 HUD" width="100%" />

<sub><em><strong>真实《红色警戒 2》实机代打演示（<code>/?lang=zh</code>）：</strong>AI Carry + 本地 <code>deepseek-v4.1-flash</code> 实时接管真实红警 2 战场——完整呈现<strong>虚拟 AI 鼠标</strong>、<strong>敌我双方虚线意图箭头</strong>、<strong>观众无迷雾</strong>（AI 决策严格遵守战争迷雾）、<strong>10× 极速对战</strong>、电竞<strong>自动导播镜头</strong>、1–4 观众实时投票与大模型战况解说。</em></sub>

</div>

---

## 为什么选择 AI Carry？

纯大模型单循环响应太慢（动辄数秒），根本跟不上即时战略游戏的高频交火；而传统规则脚本又缺乏大局观、无法临场解说，也听不懂人类指挥官的自然语言插话。**AI Carry 采用快慢双循环架构**，并通过可插拔 `GameAdapter` 统一对接多款游戏引擎：

```text
   人类指挥官插话 / 弹幕投票 (1–4) / 任意 MCP 智能体（Copilot · Claude · Codex · Cursor）
                                              │
                                              ▼
               ┌────────────────────────────────────────────────────────┐
               │           FastAPI 战情室与控制面 (:8790)                │
               │   战情室 HUD (/)  ·  OBS 透明叠层 (/?overlay=1)         │
               │   REST /api/*  ·  WS /ws/warroom & /ws/engine  ·  MCP  │
               └──────────────┬───────────────────────────┬─────────────┘
                              │                           │
            慢层战略大脑 (~12s / 触发唤醒)           快层战术循环 (5–10 Hz)
            （绝不阻塞前线微操）                     （确定性运营 / 集火 / 拉扯）
                              │                           │
                              ▼                           ▼
         ┌─────────────────────────────────┐  ┌────────────────────────────────┐
         │   本地 / 云端 LLM 战略指挥官     │  │    FastTacticalController      │
         │   或外部 MCP 智能体全权接管       │─▶│  自动运营 · 集火拆塔 · 防空掩护  │
         │  （Basalt · Ollama · OpenAI 等） │  │  残血<28%回撤 · 自动导播镜头    │
         │   + data/lessons.json 跨局复盘  │  └───────────────┬────────────────┘
         └─────────────────────────────────┘                  │ GameCommand[]
                                                              ▼
                        ┌──────────────────────────────────────────────────────┐
                        │                  可插拔 GameAdapter 层                │
                        ├───────────────────┬──────────────────┬───────────────┤
                        │  RA2WebAdapter    │ OpenRATcpAdapter │ SimRA2Adapter │
                        │  ts-redalert2     │ OpenCodeAlert    │ 内置 1v4 沙盘  │
                        │  WS :8790 ← :4000 │ TCP JSON :7445   │ 零依赖秒开演示  │
                        └───────────────────┴──────────────────┴───────────────┘
```

- **零卡顿快慢双循环**：慢层大模型或外部 MCP 智能体按战略节奏（约 12 秒或按需唤醒）规划宏观方向与双语解说；快层 5–10 Hz 持续执行暴兵、防空、拆塔集火、残血重甲回撤（`<28% HP`）与自动导播追踪，战斗永不掉帧。
- **严格战争迷雾公平机制**：所有输入给大脑与 MCP 工具的敌军情报均经 `getVisibleUnits` 过滤（`fog_safe: true`）——即使在观战界面开启「无迷雾」方便观众看清全局，AI 依然 100% 遵守迷雾规则、绝不作弊。
- **跨局复盘记忆**：每局结束以原子写盘方式将胜负、战损比（K/D）、时长与终局战术写入 `data/lessons.json`（保留最近 12 局，并将最近 3 局经验注入下局战略简报）。
- **电竞级直播演播室（`?broadcast=1`）与全平台弹幕互动**：一键开启电视级 16:9 直播画面——自带顶部**实时胜率拉锯条 + 今日战绩**、右下角**DeepSeek 实时决策舱**（实时中文解说 + 透明中文决策思路 + 锁敌目标 + 胜率走势折线图）、高光淘汰横幅、内置 **AI 语音解说（TTS，快捷键 `V`）**，并原生支持 **B站 / Twitch 直连弹幕**与 **小红书 / 抖音 / YouTube Webhook（`POST /api/chat/ingest`）**、一键生成 OBS 场景包（`scripts/generate-obs-scene.ps1`）。详见 [直播接入指南](docs/BROADCAST-GUIDE.md)。
- **中英文双语战情室 + OBS 透明叠层**：支持 `?lang=zh` / `?lang=en` 一键切换，并将 `/?broadcast=1` 或 `/?overlay=1` 直接作为 1920×1080 浏览器源接入 OBS Studio。

---

## 60 秒快速开始（无需任何游戏文件）

需预先安装 **Python 3.12+** 与 [`uv`](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/wzhaoMS/ai-carry.git
cd ai-carry
uv sync --python 3.12
```

开箱即内置 **1v4《红色警戒 2》实时战术沙盘（`sim_ra2`）**，一行命令即可体验完整战情室：

```bash
# 默认模式：连接本地 OpenAI 兼容大模型（默认 http://127.0.0.1:8080/v1）
uv run --python 3.12 ai-carry

# 纯 MCP / 无内置大模型模式（推荐给 GitHub Copilot、Claude、Codex、Cursor 外部智能体全权指挥）
uv run --python 3.12 ai-carry --no-llm

# 指定自定义大模型地址或端口（Ollama / LM Studio / vLLM / OpenAI / DeepSeek 云端 / OpenRouter 等）
uv run --python 3.12 ai-carry --host 127.0.0.1 --port 8790 --llm-url http://127.0.0.1:11434/v1 --model qwen2.5:14b
```

Windows PowerShell 也可直接运行一键启动脚本：

```powershell
.\scripts\start-ai-carry.ps1
```

在浏览器中打开：
- **电竞直播演播室（推荐 OBS 单源直推）**：`http://127.0.0.1:8790/?broadcast=1&lang=zh`
- **中文战情室**：`http://127.0.0.1:8790/?lang=zh`
- **英文战情室**：`http://127.0.0.1:8790/?lang=en`
- **OBS 透明直播叠层**：`http://127.0.0.1:8790/?overlay=1&lang=zh`（追加 `&panels=1` 可同步显示胜率条、实时弹幕与 AI 决策舱）

<div align="center">
  <img src="docs/media/broadcast-studio-zh.gif" alt="AI Carry 电竞级直播演播室（?broadcast=1）实时演示 — DeepSeek 实时中文决策舱、胜率拉锯条、淘汰高光横幅、实时直播弹幕 1–4 投票、虚拟 AI 鼠标与双边虚线意图" width="100%" />
  <sub><em><strong>电竞直播演播室（<code>/?broadcast=1&amp;lang=zh</code>）：</strong>一键切换纯正 16:9 直播间画面——顶部实时胜率拉锯条 + 今日战绩、右下角 DeepSeek 实时决策舱（中文思考链 + 胜率折线）、右上角实时滚动弹幕（观众扣 1–4 自动改战术）与 45 秒轮次投票倒计时。</em></sub>
</div>

<br />

<div align="center">
  <img src="docs/media/sandbox-1v4-zh.gif" alt="AI Carry 中文战情室 HUD 实时动图 — 内置 1v4 红警 2 实时战术沙盘、激光/导弹/磁暴交火、DeepSeek 实时中文战略解说、战术雷达与 1–4 观众投票" width="100%" />
  <sub><em>内置 1v4 战术沙盘战情室（<code>/?lang=zh</code>）：零游戏文件开箱即玩——实时 1v4 混战动图、自动导播镜头、DeepSeek 实时中文战略指挥、严格战争迷雾 HUD、1–4 观众实时投票与底部直播数据条。</em></sub>
</div>

---

## 通过 MCP 接入任意 AI 智能体（`ai-carry-mcp`）

AI Carry 内置原生 **Model Context Protocol（MCP）** stdio 服务端 `ai-carry-mcp`，让 **任意支持 MCP 的 AI 编程或桌面智能体** 都能实时读取战争迷雾战况、切换战略、直接下达兵团微操，并在战情室播报中英双语解说。

> **推荐搭配**：使用 `uv run --python 3.12 ai-carry --no-llm` 启动后端，让外部智能体 100% 掌控战术与战情室播报，避免内置大模型覆盖你的智能体决策。请将下方配置中的 `/path/to/ai-carry` 替换为你本地克隆路径。

<details open>
<summary><strong>GitHub Copilot</strong> — VS Code（<code>.vscode/mcp.json</code>）与 Copilot CLI（<code>~/.copilot/mcp-config.json</code>）</summary>

**VS Code `.vscode/mcp.json`：**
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

**GitHub Copilot CLI `~/.copilot/mcp-config.json`：**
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
<summary><strong>Claude Desktop 与 Claude Code</strong> — <code>claude_desktop_config.json</code> / CLI</summary>

**Claude Code 一行命令注册：**
```bash
claude mcp add ai-carry -e AI_CARRY_URL=http://127.0.0.1:8790 -- \
  uv --directory /path/to/ai-carry run --python 3.12 ai-carry-mcp
```

**Claude Desktop（`claude_desktop_config.json`）或项目 `.mcp.json`：**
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
<summary><strong>Cursor</strong> — <code>.cursor/mcp.json</code> 或 <code>~/.cursor/mcp.json</code></summary>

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

完整的开局提示词模板、排障说明与 OpenClaw / HTTP 接入方式详见 **[docs/MCP-GUIDE.md](docs/MCP-GUIDE.md)**。

### 8 个内置 MCP 工具一览

| # | 工具名 | 功能说明 | 安全边界与约束 |
|---|---|---|---|
| 1 | `get_battlefield_state(include_units=True, max_units=40)` | 读取严格遵循战争迷雾的战局态势（资金、电力、我方与可见敌军单位/建筑、战损、交火、战术、投票、解说及引擎状态） | 严格迷雾安全（`fog_safe=True`）；`max_units` 限制 `1..200` |
| 2 | `set_tactic(tactic, production_focus, commentary_zh, commentary_en, reasoning)` | 设定战略姿态（`focus_turrets`、`raid_economy`、`all_out_attack`、`frontline_focus`、`defend_base`、`boom_economy`）与主产兵种（`apocalypse`、`rhino`、`flak`、`v3`），并同步刷新双语战情室解说 | 严格枚举与长度上限（`zh<=120`、`en<=180`、`reasoning<=240`）；立即唤醒快层 |
| 3 | `send_commander_override(instruction)` | 下达中/英文自然语言指挥官插话指令（`POST /api/command`） | `<=400` 字符；`<100ms` 确定性关键词快速响应 |
| 4 | `cast_tactical_vote(choice)` | 投出 `1`–`4` 观众战术票（`POST /api/vote`） | 支持 `1`–`4`、战术 ID 或中英文标签 |
| 5 | `issue_unit_orders(orders)` | 下发直接兵团微操批次（`order_units`、`retreat_units`、`queue_production`、`focus_camera`） | 单批上限 **32 条**；严格字段/坐标校验；**服务端原子级保护 MCV/SMCV/AMCV 与后勤单位** |
| 6 | `configure_match(adapter_mode, fair_mode, game_speed, auto_rematch, reset_match)` | 切换引擎适配器（`sim_ra2`、`ra2_web`、`openra_tcp`）、调整对局规则或重置对局 | `game_speed` 限制 `0.25..4.0` |
| 7 | `get_post_match_lessons()` | 读取跨局复盘记录、胜率与平均战损比（`GET /api/lessons`） | 只读 `data/lessons.json` |
| 8 | `get_unit_guide(faction="soviet")` | 离线秒返《红警 2》与 OpenRA 兵种代码、造价、科技前置、职业开局建造顺序与硬克制表（`soviet`、`allied`、`openra`、`all`） | 零网络延迟——让任意外部智能体第一回合就能打出职业水准 |

---

## 即插即用任意大模型 API（本地 / 云端）

`LocalLLMCommander` 原生兼容标准 OpenAI `/v1/chat/completions` 接口，自动剥离 DeepSeek `<think>...</think>` 思考块与 Markdown 代码围栏，并在接口离线或超时时平滑降级为确定性规则路由（绝不卡死微操）。复制 **[`.env.example`](.env.example)** 为 `.env` 即可一键切换：

| 模型后端 | `LLM_BASE_URL` | 推荐 `LLM_MODEL` 示例 | 费用 / 说明 |
|---|---|---|---|
| **本地 Basalt / DeepSeek** *(默认)* | `http://127.0.0.1:8080/v1` | `deepseek-v4.1-flash` | 本机 GPU 推理零 API 费用（`LLM_API_KEY=local-basalt`） |
| **Ollama** | `http://127.0.0.1:11434/v1` | `qwen2.5:14b` / `deepseek-r1:14b` | 本机零费用（`LLM_API_KEY=ollama`） |
| **LM Studio** | `http://127.0.0.1:1234/v1` | `local-model` | 本机图形化本地服务（`LLM_API_KEY=lm-studio`） |
| **vLLM** | `http://127.0.0.1:8000/v1` | 任意已部署 Hugging Face 模型 | 自托管 OpenAI 兼容高性能推理服务 |
| **OpenAI** | `https://api.openai.com/v1` | `gpt-4o-mini` / `gpt-4o` | 云端 API（`sk-...`） |
| **DeepSeek 云端** | `https://api.deepseek.com/v1` | `deepseek-chat` | 云端 API（`sk-...`） |
| **OpenRouter** | `https://openrouter.ai/api/v1` | `anthropic/claude-3.5-sonnet` | 多模型聚合路由（Claude / GPT / Gemini / Qwen / Llama） |
| **GitHub Models** | `https://models.inference.ai.azure.com` | `gpt-4o` | 使用 GitHub PAT 接入 Azure AI 推理端点 |
| **纯 MCP / 无内置大模型模式** | *(关闭)* | `LLM_ENABLED=false` 或 `--no-llm` | 零内置大模型调用，100% 由外部 MCP 智能体 + 快层循环主导 |

---

## 支持的游戏引擎

### 1. 真实《红色警戒 2》网页引擎（`huangkaoya/ts-redalert2`）

一键将外部 GPL-3.0 开源网页版红警 2 引擎安装到 gitignored 目录 `engines/ts-redalert2/`，并自动接入 `AiCarryBot.ts`、`AiCarryOverlay.ts` 与 `AiCarryDemoHooks.ts`：

```powershell
# 1. 本地拉取引擎、注入 AI Carry 桥接并完成构建（全部位于 gitignored engines/）
.\scripts\setup-ra2-engine.ps1

# 2. 可选（Steam 正版玩家）：100% 本地扫描并校验 IEEE CRC-32 自动关联 Steam 红警 2 素材（零网络下载）
.\scripts\link-steam-ra2.ps1
```

你也可以在 `ts-redalert2` 浏览器界面（`http://127.0.0.1:4000`）中直接导入个人合法拥有的 `RA2.MIX`、`LANGUAGE.MIX`、`MULTI.MIX`。遭遇战选择 **AI Carry** 机器人开局后，战情室将通过 `ws://127.0.0.1:8790/ws/engine` 自动切换至 `ra2_web` 实战模式。

**真实红警 2 专属代打与观战黑科技：**
- **虚拟 AI 鼠标 + 敌我双方动态虚线意图箭头**：实时呈现苏军风格发光 AI 鼠标与双语动作气泡——我方进攻/推进路线以**赤红 / 金色**动态虚线箭头绘制，可见敌军动向以**电青 / 天蓝色**矢量线标注，AI 每一步思考一目了然。
- **仅观战显示无迷雾（AI 依然 100% 遵守迷雾）**：战情室工具栏支持一键切换「**无迷雾**」方便直播与观战，而 `AiCarryBot` 上传的战场情报始终严格调用 `GameApi.getVisibleUnits('enemy')`，确保 AI 绝不作弊。
- **真实 1×–10× 游戏倍速与自动导播**：在战情室控制条即可实时切换 `1×`、`2×`、`3×`、`5×`、`10×` 倍速，并一键开关模拟鼠标与自动导播镜头。
- **职业苏军闪电战运营 + 矿车防卡死看门狗**：紧凑职业开局（基地展开 → 电厂 → 兵营 → 矿场 → 战车工厂 → 二矿 → 双重工 2× 犀牛/天启暴兵 → 雷达 → 作战实验室），动态防空反制与集火拆塔，并内置 **矿车看门狗（Harvester Watchdog）**，自动发现并解救卡住/发呆的 `HARV`/`CMIN` 矿车，杜绝经济停摆。

### 2. OpenRA / OpenCodeAlert（100% 免费正版《红警 1》）

通过 **OpenCodeAlert**（OpenRA + 本机 TCP JSON 接口 `:7445`）直连 EA 免费发布的《命令与征服：红色警戒 1》：

```powershell
# 自动下载、校验 SHA-256 并解压至 gitignored engines/opencodealert/
.\scripts\setup-openra.ps1
```

随后通过 MCP（`configure_match(adapter_mode="openra_tcp")`）或 REST（`POST /api/mode` 传入 `{"mode":"openra_tcp"}`）即可接管 OpenRA 对局。

### 3. 内置 1v4 红警 2 实时战术沙盘（`sim_ra2`）

无需任何外部游戏引擎或素材文件，启动即在 `http://127.0.0.1:8790/` 运行 60fps 1v4 实时混战画布、经典战术雷达、光棱/防空交火、观众投票与跨局复盘——非常适合零门槛演示、调试 MCP 智能体策略与自动化 CI 测试。

---

## OBS 透明直播叠层与远程遥控 API

<div align="center">
  <img src="docs/media/obs-overlay-demo.gif" alt="AI Carry OBS Studio 实时透明直播叠层动图（?overlay=1&lang=en）展示交火脉动、实时投票、计时与敌方淘汰徽章" width="100%" />
  <sub><em>无边框 Alpha 透明背景 OBS 浏览器源（<code>http://127.0.0.1:8790/?overlay=1&amp;lang=en</code>，中文可用 <code>&amp;lang=zh</code>）——实时动态 HUD 与数据条，直接叠加在红警 2 游戏画面之上。</em></sub>
</div>

### OBS Studio 配置步骤
1. 新建 **浏览器源（Browser Source）**，URL 填写 `http://127.0.0.1:8790/?overlay=1&lang=zh`（或 `lang=en`）。
2. 将宽高设为与直播画布一致（如 `1920×1080` 或 `1440×900`），背景已内置真透明。
3. 直接叠加在《红色警戒 2》或 OpenRA 采集窗口上层，即可实时展示 1v4 态势、交火横幅、`1–4` 观众投票与底部实时战损条。

### HTTP 远程控制接口（弹幕机器人 / 手机助手 / 自动化脚本）

无需切出全屏游戏，任意本地脚本、直播弹幕机器人或手机助手均可直接调用 `:8790` REST API 实时指挥：

```bash
# 发送中/英文自然语言插话指令（<100ms 触发快层战术切换）
curl -X POST http://127.0.0.1:8790/api/command \
  -H "Content-Type: application/json" \
  -d '{"text":"先拆塔，优先打掉光棱塔，防空车掩护"}'

# 投 1–4 号战术票（1 优先拆塔 / 2 断敌经济 / 3 全军总攻 / 4 前线集火）
curl -X POST http://127.0.0.1:8790/api/vote \
  -H "Content-Type: application/json" \
  -d '{"choice":"1"}'

# 切换公平模式或 1v4 爽局规则（资金保底 / 生产倍率 / 自动连开）
curl -X POST http://127.0.0.1:8790/api/rules \
  -H "Content-Type: application/json" \
  -d '{"fair_mode":false,"cash_floor":6000,"prod_multiplier":2.0,"auto_rematch":true}'

# 手动触发一次大模型立即复盘，或查看健康状态
curl -X POST http://127.0.0.1:8790/api/llm/think
curl http://127.0.0.1:8790/api/health
```

---

## 版权与合规边界说明

> **严格区分原创代码、第三方开源引擎与受版权保护的游戏素材**
> - **MIT 许可证（AI Carry 原创代码）**：本仓库全部原创代码（`ai_carry/`、`web/`、`bridges/`、`scripts/`、`tests/`、`docs/`）均采用 [MIT License](LICENSE) 开源。
> - **零 EA / Westwood 受版权保护素材**：本仓库**不包含**任何 `.MIX` 文件（`RA2.MIX`、`LANGUAGE.MIX`、`MULTI.MIX`）、音频、过场动画、地图或美术素材。用户必须在本机自行提供合法拥有的正版游戏文件。
> - **上游 GPL-3.0 引擎绝不混入仓库**：可选第三方开源游戏引擎（`huangkaoya/ts-redalert2` 与 `OpenRA` / `OpenCodeAlert`，均为 GPL-3.0）通过 `scripts/setup-*.ps1` 在本地独立安装到 gitignored 目录 `engines/`，遵循各自上游许可证；AI Carry 仅通过本机 IPC（WebSocket / TCP）与其通信。
> - *Command & Conquer* 与 *Red Alert* 为 Electronic Arts Inc. 的注册商标；本项目为独立、非官方的开源研究与游戏 AI 框架。

---

## 多游戏演进路线图

由于核心双循环大脑、MCP 服务端与战情室完全解耦，仅通过 `GameAdapter` 读写统一的 `GameSnapshot` / `GameCommand`，接入新游戏只需新增一个适配器：

1. **《红色警戒 2》（已上线）**：内置 1v4 实时战术沙盘（`SimRA2Adapter`）+ 真实网页引擎桥接（`RA2WebAdapter` + `AiCarryBot.ts` / `AiCarryOverlay.ts`）。
2. **OpenRA（已接入 / 持续扩展）**：通过 `OpenCodeAlert` 本机 TCP JSON-RPC（`OpenRATcpAdapter`，`:7445`）支持免费正版《红警 1》《泰伯利亚黎明》《沙丘 2000》。
3. **《帝国时代 IV》（规划中）**：接入结构化经济/兵种态势与运营建造顺序顾问，提供实时双语战情室教练。
4. **视觉 + 键鼠桌面通用适配器（规划中）**：结合本地屏幕采集、视觉状态提取（`GameSnapshot`）与低延迟系统输入驱动（`GameCommand`），将同一套双层代打框架扩展至动作 RPG 与开放世界桌面游戏。

---

## 开发、测试与贡献

```bash
# 创建 / 同步 Python 3.12 环境
uv sync --python 3.12

# 运行完整自动化测试套件
uv run --python 3.12 pytest -q

# 检查战情室前端 JS 语法
node --check web/app.js
```

完整架构设计、通信协议规范与贡献指南请参阅 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**、**[docs/MCP-GUIDE.md](docs/MCP-GUIDE.md)** 与 **[CONTRIBUTING.md](CONTRIBUTING.md)**。


