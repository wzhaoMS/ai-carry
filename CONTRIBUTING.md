# Contributing to AI Carry · 参与贡献指南

[English](#english) | [简体中文](#简体中文)

---

## English

Thank you for your interest in contributing to **AI Carry (AI 代打)**! Our goal is to make AI Carry the cleanest, safest, game-agnostic AI piloting & MCP control plane for classic RTS and desktop games.

### 1. Non-Negotiable Copyright & Safety Rules

- **Zero Copyrighted Game Assets:** NEVER commit `.MIX` files (`RA2.MIX`, `LANGUAGE.MIX`, `MULTI.MIX`), game audio, cinematics, proprietary maps, or ripped artwork.
- **Zero Vendored GPL Engines:** Keep external engines (`ts-redalert2`, `OpenRA`) outside the repository (`engines/` is gitignored) and communicate strictly through local WebSocket / TCP protocols.
- **Fog-of-War Fair Play:** Every game adapter must report **only** fog-safe visible telemetry (`fog_safe=True`). Do not expose shrouded enemy units or map-hack coordinates.
- **MCV & Non-Combat Safety:** Direct micro endpoints (`POST /api/orders`) and `FastTacticalController` must never issue combat or retreat orders on `MCV`, `SMCV`, `AMCV`, or `support` units.

### 2. Local Development Setup

Requires **Python 3.12+**, [`uv`](https://docs.astral.sh/uv/), and **Node.js 20+** (for War Room JS checks).

```powershell
# Clone & install dependencies (including MCP SDK and dev test suite)
uv sync --python 3.12

# Run the full pytest suite
uv run --python 3.12 pytest -q

# Verify MCP server registers all 8 tools cleanly
uv run --python 3.12 python -c "import ai_carry.mcp_server as m; print(len(m.mcp._tool_manager.list_tools()))"

# Syntax-check the War Room frontend
node --check web/app.js
```

### 3. Project Layout

| Path | Responsibility |
|---|---|
| `ai_carry/core/models.py` | Shared game-agnostic Pydantic models (`GameSnapshot`, `GameCommand`, `WarRoomState`, `TacticId`, `MatchRules`) |
| `ai_carry/adapters/` | Pluggable `GameAdapter` implementations (`sim_ra2.py`, `ra2_web.py`, `openra_tcp.py`) |
| `ai_carry/brain/` | `FastTacticalController` (5–10 Hz deterministic macro/micro), `LocalLLMCommander` (slow async loop), `TacticalVoteManager` |
| `ai_carry/server.py` | FastAPI control plane, REST `/api/*`, WebSocket `/ws/warroom` & `/ws/engine`, CSRF/Origin guard |
| `ai_carry/mcp_server.py` | Universal `FastMCP("ai-carry")` stdio server (`ai-carry-mcp`) for Copilot, Claude, Codex, Cursor, OpenClaw |
| `bridges/` | Thin engine-side bridge shims (e.g., `ts_redalert2/AiCarryBot.ts`) |
| `web/` | Bilingual War Room HUD + OBS transparent overlay (`/?overlay=1`) |
| `tests/` | Automated unit, integration, WebSocket, security, and MCP tests |

### 4. Adding a New Game Adapter (Step-by-Step)

Because the tactical brain, War Room HUD, and MCP tools speak only `GameSnapshot` and `GameCommand`, adding a new game (e.g., Age of Empires IV, StarCraft II, Dune 2000, or a vision/input desktop adapter) takes 5 clean steps:

1. **Subclass `GameAdapter`** in `ai_carry/adapters/<your_game>.py`:
   ```python
   from ai_carry.adapters.base import GameAdapter
   from ai_carry.core.models import GameCommand, GameSnapshot, MatchRules

   class MyGameAdapter(GameAdapter):
       game_id = "my_game"
       adapter_name = "my_game_ipc"

       def snapshot(self) -> GameSnapshot: ...
       def apply_commands(self, commands: list[GameCommand]) -> int: ...
       def step(self, dt: float) -> None: ...
       def set_rules(self, rules: MatchRules) -> None: ...
       def reset_match(self, increment_match: bool = True) -> None: ...
   ```
2. **Normalize Coordinates & Categories:** Map positions into `0.0..100.0` (`map_width=100.0`, `map_height=100.0`), set `fog_safe=True`, and classify units (`armor`, `infantry`, `air`, `harvester`, `naval`, `support`) and buildings (`conyard`, `power`, `refinery`, `factory`, `defense`, `tech`, `superweapon`).
3. **Keep Event Loops Non-Blocking:** If your adapter performs blocking socket/IPC I/O (like `openra_tcp.py`), protect internal state with a lock, implement connection backoff, and invoke blocking I/O via `asyncio.to_thread` inside `CarryRuntime`.
4. **Wire into `CarryRuntime` & MCP:** Register the mode in `AdapterMode` (`ai_carry/server.py`) and `VALID_ADAPTER_MODES` (`ai_carry/mcp_server.py`), plus add faction/unit codes to `get_unit_guide()`.
5. **Write Tests:** Add focused tests in `tests/test_<your_game>_adapter.py` covering snapshot normalization, command translation, disconnect recovery, and MCV/support protection.

### 5. Pull Request Checklist

- [ ] `uv run --python 3.12 pytest -q` passes 100% with new tests for added/changed behavior.
- [ ] `node --check web/app.js` passes cleanly.
- [ ] New HTTP endpoints enforce strict Pydantic validation and remain protected by `csrf_origin_guard`.
- [ ] MCP stdout remains completely clean (diagnostics go to `stderr` only).
- [ ] Zero secrets, `.env` credentials, `.MIX` assets, or vendored GPL engine files are committed.
- [ ] Bilingual EN / 中文 docs updated where relevant.

---

## 简体中文

欢迎为 **AI Carry（AI 代打）** 贡献代码、游戏适配器与文档！我们的目标是打造最简洁、安全、游戏无关的开源 AI 游戏代打与 MCP 控制平面。

### 1. 版权与安全红线

- **零游戏版权素材：** 严禁提交任何 `.MIX` 文件（`RA2.MIX`、`LANGUAGE.MIX`、`MULTI.MIX`）、音效、过场动画、原版地图或美术素材。
- **零内嵌 GPL 引擎：** 外部引擎（`ts-redalert2`、`OpenRA`）一律独立安装于本地（`engines/` 已加入 `.gitignore`），仅通过本地 WebSocket / TCP 协议通信。
- **严格遵守战争迷雾：** 所有适配器必须仅上报战争迷雾内可见单位（`fog_safe=True`），禁止全图透视。
- **基地车与支援单位保护：** `POST /api/orders` 与 `FastTacticalController` 禁止对 `MCV`、`SMCV`、`AMCV` 或 `support` 单位下达进攻/撤退指令。

### 2. 本地开发环境

需要 **Python 3.12+**、[`uv`](https://docs.astral.sh/uv/) 与 **Node.js 20+**。

```powershell
# 同步依赖（含 MCP SDK 与测试依赖）
uv sync --python 3.12

# 运行全量自动化测试
uv run --python 3.12 pytest -q

# 冒烟验证 8 个 MCP 工具正常注册
uv run --python 3.12 python -c "import ai_carry.mcp_server as m; print(len(m.mcp._tool_manager.list_tools()))"

# 检查战情室前端语法
node --check web/app.js
```

### 3. 新增游戏适配器步骤

AI Carry 的战术大脑、战情室 HUD 与 MCP 服务全部基于统一的 `GameSnapshot` 与 `GameCommand` 协议。接入新游戏只需 5 步：

1. 在 `ai_carry/adapters/<your_game>.py` 中继承 `GameAdapter`，实现 `snapshot()`、`apply_commands()`、`step()`、`set_rules()`、`reset_match()`。
2. 将游戏坐标归一化至 `0.0..100.0`，标记 `fog_safe=True`，并把单位与建筑映射到标准类别。
3. 若涉及阻塞式 Socket / 进程通信（参考 `openra_tcp.py`），务必加锁、做断线退避，并在 `CarryRuntime` 中通过 `asyncio.to_thread` 执行，避免阻塞 FastAPI 事件循环。
4. 在 `ai_carry/server.py` 的 `AdapterMode` 与 `ai_carry/mcp_server.py` 的 `VALID_ADAPTER_MODES` 注册新模式，并在 `get_unit_guide()` 中补充该游戏的兵种速查表。
5. 在 `tests/` 下补充针对状态解析、指令转换、断线恢复与基地车保护的自动化测试。

### 4. 提交 PR 检查清单

- [ ] `uv run --python 3.12 pytest -q` 全部通过，且新增行为包含对应测试。
- [ ] `node --check web/app.js` 语法检查通过。
- [ ] 新增写接口具备严格的 Pydantic 校验，且受 `csrf_origin_guard` 保护。
- [ ] MCP 进程绝不向 `stdout` 打印日志（所有诊断输出仅走 `stderr`）。
- [ ] 未提交任何密钥、`.env`、`.MIX` 素材或外部引擎源码。
- [ ] 相关中英双语文档已同步更新。
