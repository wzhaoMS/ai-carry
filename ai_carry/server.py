from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Literal, Optional, Set
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ai_carry import __version__
from ai_carry.adapters.base import GameAdapter
from ai_carry.adapters.openra_tcp import OpenRATcpAdapter
from ai_carry.adapters.ra2_web import RA2WebAdapter
from ai_carry.adapters.sim_ra2 import SimRA2Adapter
from ai_carry.brain.fast_loop import FastTacticalController
from ai_carry.brain.llm_commander import LocalLLMCommander
from ai_carry.brain.votes import TacticalVoteManager
from ai_carry.config import Settings
from ai_carry.core.models import (
    CommanderDecision,
    GameCommand,
    GameSnapshot,
    LogEntry,
    MatchRules,
    TACTIC_LABELS,
    TacticId,
    WarRoomState,
)

logger = logging.getLogger(__name__)

ALLOWED_ORIGINS: Set[str] = {
    "http://127.0.0.1:4000",
    "http://localhost:4000",
    "http://127.0.0.1:8790",
    "http://localhost:8790",
}
WARROOM_WS_MAX_BYTES = 4096
ENGINE_WS_MAX_BYTES = 524288  # 512 KiB
_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _normalize_origin(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    return cleaned.lower()


def _build_allowed_origins(settings: Settings) -> Set[str]:
    origins = {_normalize_origin(o) for o in ALLOWED_ORIGINS}
    origins.add(_normalize_origin(f"http://{settings.host}:{settings.port}"))
    origins.add(_normalize_origin(f"http://localhost:{settings.port}"))
    origins.add(_normalize_origin(f"http://127.0.0.1:{settings.port}"))
    if settings.ra2_engine_url:
        origins.add(_normalize_origin(settings.ra2_engine_url))
    origins.discard("")
    return origins


def _is_allowed_ws_origin(ws: WebSocket, allowed_origins: Optional[Set[str]] = None) -> bool:
    origin = ws.headers.get("origin")
    if origin is None:
        sec_fetch_site = (ws.headers.get("sec-fetch-site") or "").strip().lower()
        return sec_fetch_site != "cross-site"
    allowed = allowed_origins if allowed_origins is not None else ALLOWED_ORIGINS
    return _normalize_origin(origin) in allowed


class VoteRequest(BaseModel):
    choice: str = Field(..., min_length=1, max_length=64)


class CommandRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=400)


AdapterMode = Literal["sim_ra2", "ra2_web", "openra_tcp"]


class ModeRequest(BaseModel):
    mode: AdapterMode


class RulesPatchRequest(BaseModel):
    fair_mode: Optional[bool] = None
    cash_floor: Optional[int] = Field(default=None, ge=0, le=200000)
    prod_multiplier: Optional[float] = Field(default=None, ge=1.0, le=4.0)
    auto_rematch: Optional[bool] = None
    game_speed: Optional[float] = Field(default=None, ge=0.25, le=4.0)


MAX_DIRECT_ORDERS = 32
_PROTECTED_ORDER_CODES = frozenset({"MCV", "SMCV", "AMCV"})
_PROTECTED_ORDER_CATEGORIES = frozenset({"support"})
_ITEM_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
AllowedProductionFocus = Literal["apocalypse", "rhino", "flak", "v3"]
AllowedOrderKind = Literal["order_units", "retreat_units", "queue_production", "focus_camera"]
AllowedUnitOrder = Literal["", "attack", "attack_move", "move", "guard", "guard_area", "stop", "scatter"]


class TacticRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tactic: TacticId
    production_focus: AllowedProductionFocus = "apocalypse"
    commentary_zh: str = Field(default="", max_length=120)
    commentary_en: str = Field(default="", max_length=180)
    reasoning: str = Field(default="", max_length=240)

    @field_validator("tactic", "production_focus", mode="before")
    @classmethod
    def _normalize_lower_str(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value


class UnitOrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: AllowedOrderKind
    unit_ids: List[int] = Field(default_factory=list, max_length=128)
    order: AllowedUnitOrder = ""
    target_id: Optional[int] = Field(default=None, ge=1)
    target_x: Optional[float] = Field(default=None, ge=0.0, le=1000.0)
    target_y: Optional[float] = Field(default=None, ge=0.0, le=1000.0)
    item_code: Optional[str] = Field(default=None, min_length=1, max_length=32)
    quantity: int = Field(default=1, ge=1, le=5)

    @field_validator("order", mode="before")
    @classmethod
    def _normalize_order(cls, value: Any) -> Any:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("unit_ids", mode="before")
    @classmethod
    def _reject_bool_unit_ids(cls, value: Any) -> Any:
        if isinstance(value, list):
            for uid in value:
                if isinstance(uid, bool):
                    raise ValueError("unit_ids must contain positive integers, not booleans")
        return value

    @field_validator("unit_ids")
    @classmethod
    def _validate_unit_ids(cls, value: List[int]) -> List[int]:
        for uid in value:
            if uid <= 0:
                raise ValueError("unit_ids must contain positive integers")
        return value

    @field_validator("target_x", "target_y")
    @classmethod
    def _validate_finite_coord(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and not math.isfinite(value):
            raise ValueError("Coordinates must be finite numbers")
        return value

    @model_validator(mode="after")
    def _validate_kind_fields(self) -> "UnitOrderItem":
        if (self.target_x is None) != (self.target_y is None):
            raise ValueError("target_x and target_y must be provided together")

        if self.kind == "order_units":
            if not self.unit_ids:
                raise ValueError("order_units requires at least one unit_id")
            if self.order not in {"stop", "scatter"} and self.target_id is None and self.target_x is None:
                raise ValueError("order_units requires target_id or (target_x, target_y)")
        elif self.kind == "retreat_units":
            if not self.unit_ids:
                raise ValueError("retreat_units requires at least one unit_id")
        elif self.kind == "queue_production":
            code = (self.item_code or "").strip()
            if not code or not _ITEM_CODE_RE.match(code):
                raise ValueError("queue_production requires a valid item_code (alphanumeric/_/-, 1-32 chars)")
            self.item_code = code.upper()
        elif self.kind == "focus_camera":
            if self.target_x is None or self.target_y is None:
                raise ValueError("focus_camera requires both target_x and target_y")
        return self


class OrdersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    orders: List[UnitOrderItem] = Field(..., min_length=1, max_length=MAX_DIRECT_ORDERS)


class CarryRuntime:
    """Owns the dual-loop lifecycle (fast tactical loop + async local DeepSeek commander)."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or Settings()
        self.settings.ensure_dirs()
        self.sim_adapter = SimRA2Adapter()
        self.ra2_adapter = RA2WebAdapter()
        self.openra_adapter = OpenRATcpAdapter()
        self.adapter_mode: AdapterMode = "sim_ra2"
        self.rules = MatchRules()
        self.sim_fast_loop = FastTacticalController()
        self.ra2_fast_loop = FastTacticalController()
        self.openra_fast_loop = FastTacticalController()
        self.votes = TacticalVoteManager()
        self.commander = LocalLLMCommander(self.settings)

        self.active_tactic: TacticId = TacticId.FRONTLINE_FOCUS
        self.production_focus: str = "apocalypse"
        self.user_directive: str = ""
        self.llm_thinking: bool = False
        self.decision = CommanderDecision(
            tactic=self.active_tactic,
            production_focus=self.production_focus,
            commentary_zh="战情室就绪，苏俄装甲集群正在集结推进。",
            commentary_en="War Room online; Soviet armor column advancing.",
            source="fallback",
            model=self.settings.llm_model,
            timestamp=time.time(),
        )
        self.logs: Deque[LogEntry] = deque(maxlen=60)
        self._override_seq: int = 0
        self._last_seen_match_by_adapter: Dict[str, int] = {
            "sim_ra2": self.sim_adapter.snapshot().match_number,
        }
        self._recorded_match_over_by_adapter: Dict[str, int] = {}
        self._warroom_clients: Set[WebSocket] = set()
        self._closing_tasks: Set[asyncio.Task[Any]] = set()
        self._engine_ws: Optional[WebSocket] = None
        self._wake_fast = asyncio.Event()
        self._wake_llm = asyncio.Event()
        self._llm_lock = asyncio.Lock()
        self._openra_io_in_flight: bool = False
        self._openra_io_task: Optional[asyncio.Task[Any]] = None
        self._tasks: List[asyncio.Task[Any]] = []
        self._running = False

        self._add_log(
            "event",
            f"AI 代打已启动 · 模型 {self.settings.llm_model}",
            f"AI Carry online · Model {self.settings.llm_model}",
        )

    @property
    def current_adapter(self) -> GameAdapter:
        if self.adapter_mode == "ra2_web":
            return self.ra2_adapter
        if self.adapter_mode == "openra_tcp":
            return self.openra_adapter
        return self.sim_adapter

    @property
    def fast_loop(self) -> FastTacticalController:
        if self.adapter_mode == "ra2_web":
            return self.ra2_fast_loop
        if self.adapter_mode == "openra_tcp":
            return self.openra_fast_loop
        return self.sim_fast_loop

    def _add_log(self, kind: Literal["llm", "user", "vote", "event", "engine"], zh: str, en: str, detail: str = "") -> None:
        self.logs.append(LogEntry(ts=time.time(), kind=kind, text_zh=zh, text_en=en, detail=detail))

    def set_mode(self, mode: AdapterMode) -> None:
        self.adapter_mode = mode
        self.current_adapter.set_rules(self.rules)
        if mode == "ra2_web":
            self._add_log("engine", "已切换至真实红警 2 网页引擎模式", "Switched to Real RA2 Web Engine mode")
        elif mode == "openra_tcp":
            self.openra_adapter.reset_backoff()
            self._add_log("engine", "已切换至真实 OpenRA TCP 引擎模式", "Switched to Real OpenRA TCP Engine mode")
        else:
            self._add_log("engine", "已切换至 1v4 红警 2 实时战术沙盘", "Switched to 1v4 RA2 Tactical Sandbox")

    def update_rules(self, patch: RulesPatchRequest) -> MatchRules:
        data = self.rules.model_dump()
        for k, v in patch.model_dump(exclude_none=True).items():
            data[k] = v
        self.rules = MatchRules(**data)
        self.sim_adapter.set_rules(self.rules)
        self.ra2_adapter.set_rules(self.rules)
        self.openra_adapter.set_rules(self.rules)
        mode_zh = "公平模式" if self.rules.fair_mode else f"资金保底 ${self.rules.cash_floor} · 生产倍率 ×{self.rules.prod_multiplier:g}"
        mode_en = "Fair Mode" if self.rules.fair_mode else f"Cash Floor ${self.rules.cash_floor} · Prod ×{self.rules.prod_multiplier:g}"
        self._add_log("event", f"规则更新：{mode_zh}", f"Rules updated: {mode_en}")
        return self.rules

    def cast_vote(self, choice: str) -> Dict[str, Any]:
        tactic, count = self.votes.cast_vote(choice)
        lbl = TACTIC_LABELS[tactic]
        leader = self.votes.leading_tactic()
        switched = False
        if leader is not None and leader != self.active_tactic and not self.user_directive:
            self.active_tactic = leader
            switched = True
            self._override_seq += 1
            self._wake_llm.set()
        self._add_log(
            "vote",
            f"投票：{lbl['key']} {lbl['zh']}（当前 {count} 票）",
            f"Vote: {lbl['key']} {lbl['en']} ({count} votes)",
        )
        return {
            "ok": True,
            "tactic": tactic.value,
            "votes": count,
            "switched": switched,
            "active_tactic": self.active_tactic.value,
        }

    def apply_user_command(self, text: str) -> Dict[str, Any]:
        clean = text.strip()
        if not clean:
            raise ValueError("Command text cannot be empty")
        self.user_directive = clean
        # Immediate deterministic keyword routing so fast loop reacts within 100ms while DeepSeek thinks
        low = clean.lower()
        if any(k in low for k in ("发育", "补矿", "暴矿", "boom")):
            self.active_tactic = TacticId.BOOM_ECONOMY
        elif any(k in low for k in ("拆塔", "光棱", "防御塔", "turret", "prism")):
            self.active_tactic = TacticId.FOCUS_TURRETS
        elif any(k in low for k in ("断敌", "断经济", "断矿", "切矿", "采矿车", "经济", "矿车", "矿场", "raid", "harvester", "economy")):
            self.active_tactic = TacticId.RAID_ECONOMY
        elif any(k in low for k in ("总攻", "推平", "一波", "all out", "all-out", "rush", "push")):
            self.active_tactic = TacticId.ALL_OUT_ATTACK
        elif any(k in low for k in ("集火", "前线", "frontline", "focus")):
            self.active_tactic = TacticId.FRONTLINE_FOCUS
        elif any(k in low for k in ("守", "防守", "回防", "defend", "hold")):
            self.active_tactic = TacticId.DEFEND_BASE

        self._override_seq += 1
        self._add_log("user", f"指挥官插话：{clean}", f"Commander Override: {clean}")
        self._wake_llm.set()
        return {"ok": True, "directive": clean, "active_tactic": self.active_tactic.value}

    def apply_tactic(self, req: TacticRequest) -> Dict[str, Any]:
        self.active_tactic = req.tactic
        self.production_focus = req.production_focus
        self.user_directive = ""
        self._override_seq += 1

        lbl = TACTIC_LABELS[req.tactic]
        comm_zh = req.commentary_zh.strip() or f"战术切换：【{lbl['zh']}】（生产优先：{req.production_focus}）"
        comm_en = req.commentary_en.strip() or f"Tactic set to {lbl['en']} (production: {req.production_focus})."
        reasoning = req.reasoning.strip()

        self.decision = CommanderDecision(
            tactic=req.tactic,
            production_focus=req.production_focus,
            commentary_zh=comm_zh[:120],
            commentary_en=comm_en[:180],
            reasoning=reasoning[:240],
            source="user",
            model="mcp-agent",
            latency_ms=0,
            timestamp=time.time(),
        )
        self._add_log(
            "user",
            f"[战术] {self.decision.commentary_zh}",
            f"[Tactic] {self.decision.commentary_en}",
            detail=f"{req.tactic.value} · {req.production_focus}",
        )
        # Force immediate fast-loop replanning on wake
        self.fast_loop._last_macro_tick = -999
        self.fast_loop._last_micro_tick = -999
        self._wake_fast.set()

        return {
            "ok": True,
            "active_tactic": self.active_tactic.value,
            "active_tactic_zh": lbl["zh"],
            "active_tactic_en": lbl["en"],
            "production_focus": self.production_focus,
            "decision": self.decision.model_dump(),
        }

    async def apply_direct_orders(self, req: OrdersRequest) -> Dict[str, Any]:
        snap = self.current_adapter.snapshot()
        own_by_id = {u.id: u for u in snap.own_units}

        # Atomic validation pass: reject the entire batch if any MCV/support unit is targeted
        cmds: List[GameCommand] = []
        for item in req.orders:
            if item.kind in ("order_units", "retreat_units"):
                for uid in item.unit_ids:
                    unit = own_by_id.get(uid)
                    if unit is not None and (
                        unit.code.upper() in _PROTECTED_ORDER_CODES
                        or unit.category in _PROTECTED_ORDER_CATEGORIES
                    ):
                        raise ValueError(
                            f"Unit {uid} ({unit.code}/{unit.category}) is protected and cannot receive {item.kind} orders"
                        )
            cmds.append(
                GameCommand(
                    kind=item.kind,
                    unit_ids=list(item.unit_ids),
                    order=item.order,
                    target_id=item.target_id,
                    target_x=item.target_x,
                    target_y=item.target_y,
                    item_code=item.item_code,
                    quantity=item.quantity,
                    payload={"source": "direct"},
                )
            )

        adapter = self.current_adapter
        if adapter is self.openra_adapter:
            accepted = await asyncio.to_thread(adapter.apply_commands, cmds)
        else:
            accepted = adapter.apply_commands(cmds)

        # Hold directly ordered units so the autonomous fast loop does not overwrite MCP micro orders
        held_ids = [
            uid
            for c in cmds
            if c.kind in ("order_units", "retreat_units")
            for uid in c.unit_ids
        ]
        if held_ids:
            self.fast_loop.hold_units(held_ids, snap.tick + 90)

        # Flush immediately to live RA2 web engine if connected
        if self._engine_ws is not None and self.adapter_mode == "ra2_web":
            outbound = self.ra2_adapter.drain_outbound_commands()
            if outbound:
                try:
                    await asyncio.wait_for(
                        self._engine_ws.send_json({"type": "commands", "commands": outbound}),
                        timeout=0.5,
                    )
                except Exception:
                    self._engine_ws = None
                    self.ra2_adapter.mark_connected(False)

        if self._warroom_clients:
            await self._broadcast_warroom_state()

        self._add_log(
            "user",
            f"直接微操指令：{len(cmds)} 条（生效 {accepted}）",
            f"Direct micro orders: {len(cmds)} ({accepted} accepted)",
        )
        return {
            "ok": True,
            "submitted": len(cmds),
            "accepted": accepted,
            "adapter_mode": self.adapter_mode,
        }

    def reset_match(self) -> None:
        self.user_directive = ""
        self.votes.reset()
        self.current_adapter.reset_match(increment_match=True)
        self._last_seen_match_by_adapter[self.adapter_mode] = self.current_adapter.snapshot().match_number
        self._recorded_match_over_by_adapter[self.adapter_mode] = 0
        self._override_seq += 1
        self._add_log("event", "已开启新对局", "Started a new match")
        self._wake_llm.set()

    async def trigger_llm_think(self) -> CommanderDecision:
        async with self._llm_lock:
            self.llm_thinking = True
            try:
                start_seq = self._override_seq
                start_directive = self.user_directive
                start_tactic = self.active_tactic
                snap = self.current_adapter.snapshot()
                vote_state = self.votes.export_state(start_tactic)
                dec = await self.commander.decide(snap, vote_state, start_directive, start_tactic)
                if self._override_seq != start_seq:
                    # A newer override/vote/reset arrived while DeepSeek was thinking:
                    # discard stale tactic overwrite and immediately re-wake the LLM loop.
                    self._wake_llm.set()
                    return dec
                self.decision = dec
                self.active_tactic = dec.tactic
                self.production_focus = dec.production_focus
                if start_directive and self.user_directive == start_directive:
                    # Clear directive once reflected by DeepSeek or fallback so future votes can steer
                    self.user_directive = ""
                self._add_log(
                    "llm",
                    f"[{dec.source}] {dec.commentary_zh}",
                    f"[{dec.source}] {dec.commentary_en}",
                    detail=f"{dec.tactic.value} · {dec.production_focus} · {dec.latency_ms}ms",
                )
                return dec
            finally:
                self.llm_thinking = False

    def _handle_snapshot_lifecycle(self, snap: GameSnapshot) -> None:
        adapter_key = snap.adapter
        prev = self._last_seen_match_by_adapter.get(adapter_key, 0)
        self._last_seen_match_by_adapter[adapter_key] = snap.match_number
        if prev != 0 and snap.match_number != prev and adapter_key == self.adapter_mode:
            if self.user_directive:
                self.user_directive = ""
            self._override_seq += 1

        if snap.match_over and snap.match_number != self._recorded_match_over_by_adapter.get(adapter_key, 0):
            self._recorded_match_over_by_adapter[adapter_key] = snap.match_number
            lesson = self.commander.record_match_lesson(snap, self.active_tactic)
            self._add_log(
                "event",
                f"第 {snap.match_number} 局结束：{snap.winner_zh}（复盘已记录）",
                f"Match #{snap.match_number} ended: {snap.winner_en} (lesson saved)",
                detail=lesson["note"],
            )

    def build_warroom_state(self) -> WarRoomState:
        snap = self.current_adapter.snapshot()
        lbl = TACTIC_LABELS[self.active_tactic]
        return WarRoomState(
            adapter_mode=self.adapter_mode,
            ra2_engine_connected=self.ra2_adapter.connected,
            ra2_engine_url=self.settings.ra2_engine_url,
            llm_model=self.settings.llm_model,
            llm_base_url=self.settings.llm_base_url,
            llm_ok=self.commander.last_ok,
            llm_thinking=self.llm_thinking,
            active_tactic=self.active_tactic,
            active_tactic_zh=lbl["zh"],
            active_tactic_en=lbl["en"],
            user_directive=self.user_directive,
            decision=self.decision,
            votes=self.votes.export_state(self.active_tactic),
            snapshot=snap,
            logs=list(self.logs)[-25:],
            lessons_count=len(self.commander.lessons),
        )

    def _schedule_ws_close(self, ws: WebSocket, code: int = 1013, timeout: float = 5.0) -> asyncio.Task[Any]:
        async def _close_one() -> None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ws.close(code=code), timeout=timeout)

        task = asyncio.create_task(_close_one(), name="ai-carry-ws-close")
        self._closing_tasks.add(task)
        task.add_done_callback(self._closing_tasks.discard)
        return task

    async def _broadcast_warroom_state(self) -> None:
        clients = list(self._warroom_clients)
        if not clients:
            return
        frame = {"type": "state", "data": self.build_warroom_state().model_dump()}

        async def _send_one(ws: WebSocket) -> Optional[WebSocket]:
            try:
                await asyncio.wait_for(ws.send_json(frame), timeout=0.5)
                return None
            except Exception:
                return ws

        results = await asyncio.gather(*(_send_one(ws) for ws in clients), return_exceptions=True)
        dropped: List[WebSocket] = []
        for ws, res in zip(clients, results):
            if res is not None:
                self._warroom_clients.discard(ws)
                dropped.append(ws)

        if dropped:
            for ws in dropped:
                self._schedule_ws_close(ws, code=1013)
            # Yield once so immediate close coroutines start without blocking behind backpressure
            await asyncio.sleep(0)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._tasks = [
            asyncio.create_task(self._fast_loop_worker(), name="ai-carry-fast-loop"),
            asyncio.create_task(self._llm_loop_worker(), name="ai-carry-llm-loop"),
        ]

    async def stop(self) -> None:
        self._running = False
        self._wake_fast.set()
        self._wake_llm.set()
        tasks = list(self._tasks)
        if self._openra_io_task is not None:
            tasks.append(self._openra_io_task)
        tasks.extend(self._closing_tasks)
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks.clear()
        self._closing_tasks.clear()
        self._openra_io_task = None
        self._openra_io_in_flight = False
        self.openra_adapter.close()

    async def _run_openra_io_cycle(self) -> None:
        try:
            ok = await asyncio.to_thread(self.openra_adapter.poll_once)
            if not ok or not self._running or self.adapter_mode != "openra_tcp":
                return
            snap = self.openra_adapter.snapshot()
            self._handle_snapshot_lifecycle(snap)
            cmds = self.openra_fast_loop.plan_tick(snap, self.active_tactic, self.production_focus)
            if cmds and self._running and self.adapter_mode == "openra_tcp":
                await asyncio.to_thread(self.openra_adapter.apply_commands, cmds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("OpenRA TCP loop iteration failed")
            self._add_log("event", f"OpenRA 同步异常：{exc}", f"OpenRA sync error: {exc}")
        finally:
            self._openra_io_in_flight = False
            if self._openra_io_task is asyncio.current_task():
                self._openra_io_task = None

    async def _fast_loop_worker(self) -> None:
        interval = 1.0 / max(2.0, min(30.0, self.settings.tick_hz))
        last_ts = time.monotonic()
        while self._running:
            try:
                now = time.monotonic()
                dt = now - last_ts
                last_ts = now

                self.votes.maybe_roll_window()
                adapter = self.current_adapter
                adapter.step(dt)

                if adapter is self.openra_adapter:
                    if not self._openra_io_in_flight and self.openra_adapter.poll_backoff_remaining() <= 0.0:
                        self._openra_io_in_flight = True
                        self._openra_io_task = asyncio.create_task(
                            self._run_openra_io_cycle(),
                            name="ai-carry-openra-io",
                        )
                else:
                    fast_loop = self.ra2_fast_loop if adapter is self.ra2_adapter else self.sim_fast_loop
                    snap = adapter.snapshot()

                    self._handle_snapshot_lifecycle(snap)

                    # Plan fast tactical commands
                    cmds = fast_loop.plan_tick(snap, self.active_tactic, self.production_focus)
                    if cmds:
                        adapter.apply_commands(cmds)

                    # Flush outbound commands to connected RA2 engine if live
                    if self._engine_ws is not None and self.adapter_mode == "ra2_web":
                        outbound = self.ra2_adapter.drain_outbound_commands()
                        if outbound:
                            try:
                                await asyncio.wait_for(
                                    self._engine_ws.send_json({"type": "commands", "commands": outbound}),
                                    timeout=0.5,
                                )
                            except Exception:
                                self._engine_ws = None
                                self.ra2_adapter.mark_connected(False)

                # Broadcast live state to War Room UI subscribers (bounded per-client timeout)
                if self._warroom_clients:
                    await self._broadcast_warroom_state()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Fast tactical loop iteration failed")
                self._add_log("event", f"快层循环异常：{exc}", f"Fast loop error: {exc}")

            try:
                await asyncio.wait_for(self._wake_fast.wait(), timeout=interval)
                self._wake_fast.clear()
            except asyncio.TimeoutError:
                pass

    async def _llm_loop_worker(self) -> None:
        # Short initial delay so match spawns cleanly, then first DeepSeek decision immediately
        await asyncio.sleep(1.5)
        while self._running:
            self._wake_llm.clear()
            try:
                if self.settings.llm_enabled or self.user_directive:
                    await self.trigger_llm_think()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._add_log("event", f"大模型周期异常：{exc}", f"LLM cycle error: {exc}")

            try:
                await asyncio.wait_for(self._wake_llm.wait(), timeout=max(3.0, self.settings.llm_interval_s))
            except asyncio.TimeoutError:
                pass


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    rt = CarryRuntime(settings=settings)
    allowed_origins = _build_allowed_origins(rt.settings)
    web_dir = Path(__file__).resolve().parent.parent / "web"

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        await rt.start()
        try:
            yield
        finally:
            await rt.stop()

    app = FastAPI(title="AI Carry · AI 代打", version=__version__, lifespan=lifespan)
    app.state.runtime = rt
    app.state.allowed_origins = allowed_origins

    @app.middleware("http")
    async def csrf_origin_guard(request: Request, call_next):
        if request.method in _STATE_CHANGING_METHODS and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            if origin is not None:
                if _normalize_origin(origin) not in allowed_origins:
                    return JSONResponse(status_code=403, content={"detail": "Forbidden origin"})
            elif sec_fetch_site == "cross-site":
                return JSONResponse(status_code=403, content={"detail": "Forbidden cross-site request"})
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(allowed_origins),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def api_health() -> Dict[str, Any]:
        snap = rt.current_adapter.snapshot()
        return {
            "ok": True,
            "version": __version__,
            "adapter_mode": rt.adapter_mode,
            "ra2_engine_connected": rt.ra2_adapter.connected,
            "openra_connected": rt.openra_adapter.connected,
            "llm_model": rt.settings.llm_model,
            "llm_base_url": rt.settings.llm_base_url,
            "llm_ok": rt.commander.last_ok,
            "active_tactic": rt.active_tactic.value,
            "match_number": snap.match_number,
            "tick": snap.tick,
        }

    @app.get("/api/state")
    async def api_state() -> Dict[str, Any]:
        return rt.build_warroom_state().model_dump()

    @app.post("/api/vote")
    async def api_vote(req: VoteRequest) -> Dict[str, Any]:
        try:
            return rt.cast_vote(req.choice)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/command")
    async def api_command(req: CommandRequest) -> Dict[str, Any]:
        try:
            return rt.apply_user_command(req.text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/tactic")
    async def api_tactic(req: TacticRequest) -> Dict[str, Any]:
        try:
            return rt.apply_tactic(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/orders")
    async def api_orders(req: OrdersRequest) -> Dict[str, Any]:
        try:
            return await rt.apply_direct_orders(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/rules")
    async def api_rules(req: RulesPatchRequest) -> Dict[str, Any]:
        rules = rt.update_rules(req)
        return {"ok": True, "rules": rules.model_dump()}

    @app.post("/api/mode")
    async def api_mode(req: ModeRequest) -> Dict[str, Any]:
        rt.set_mode(req.mode)
        return {"ok": True, "adapter_mode": rt.adapter_mode}

    @app.post("/api/match/reset")
    async def api_reset() -> Dict[str, Any]:
        rt.reset_match()
        return {"ok": True}

    @app.post("/api/llm/think")
    async def api_think() -> Dict[str, Any]:
        dec = await rt.trigger_llm_think()
        return {"ok": True, "decision": dec.model_dump()}

    @app.get("/api/lessons")
    async def api_lessons() -> Dict[str, Any]:
        return {"lessons": rt.commander.lessons}

    @app.websocket("/ws/warroom")
    async def ws_warroom(ws: WebSocket) -> None:
        if not _is_allowed_ws_origin(ws, allowed_origins):
            await ws.close(code=1008)
            return
        await ws.accept()
        rt._warroom_clients.add(ws)
        try:
            await ws.send_json({"type": "state", "data": rt.build_warroom_state().model_dump()})
            while True:
                raw_text = await ws.receive_text()
                if ws not in rt._warroom_clients:
                    break
                if len(raw_text.encode("utf-8")) > WARROOM_WS_MAX_BYTES:
                    await ws.send_json({"type": "error", "detail": "Message too large"})
                    continue
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    await ws.send_json({"type": "error", "detail": "Invalid JSON"})
                    continue
                if not isinstance(msg, dict):
                    await ws.send_json({"type": "error", "detail": "Invalid message format"})
                    continue
                mtype = msg.get("type")
                if mtype == "vote":
                    try:
                        vote_req = VoteRequest(choice=msg.get("choice"))
                        rt.cast_vote(vote_req.choice)
                    except (ValidationError, ValueError):
                        await ws.send_json({"type": "error", "detail": "Invalid vote"})
                elif mtype == "command":
                    try:
                        cmd_req = CommandRequest(text=msg.get("text"))
                        rt.apply_user_command(cmd_req.text)
                    except (ValidationError, ValueError):
                        await ws.send_json({"type": "error", "detail": "Invalid command"})
                elif mtype == "ping":
                    await ws.send_json({"type": "pong", "ts": time.time()})
        except (WebSocketDisconnect, RuntimeError, KeyError):
            pass
        finally:
            rt._warroom_clients.discard(ws)

    @app.websocket("/ws/engine")
    async def ws_engine(ws: WebSocket) -> None:
        if not _is_allowed_ws_origin(ws, allowed_origins):
            await ws.close(code=1008)
            return
        await ws.accept()
        rt._engine_ws = ws
        rt.ra2_adapter.mark_connected(True)
        rt.set_mode("ra2_web")
        rt._add_log("engine", "真实红警 2 引擎已接入！", "Real RA2 Web Engine connected!")
        try:
            while True:
                raw_text = await ws.receive_text()
                if len(raw_text.encode("utf-8")) > ENGINE_WS_MAX_BYTES:
                    await ws.send_json({"type": "error", "detail": "Message too large"})
                    await ws.close(code=1009)
                    return
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    await ws.send_json({"type": "error", "detail": "Invalid JSON"})
                    continue
                if not isinstance(msg, dict):
                    await ws.send_json({"type": "error", "detail": "Invalid message format"})
                    continue
                mtype = msg.get("type")
                if mtype == "state" and isinstance(msg.get("payload"), dict):
                    try:
                        snap = rt.ra2_adapter.ingest_engine_state(msg["payload"])
                    except (ValidationError, ValueError, TypeError):
                        await ws.send_json({"type": "error", "detail": "Invalid state payload"})
                        continue
                    rt._handle_snapshot_lifecycle(snap)
                    cmds = rt.ra2_fast_loop.plan_tick(snap, rt.active_tactic, rt.production_focus)
                    rt.ra2_adapter.apply_commands(cmds)
                    outbound = rt.ra2_adapter.drain_outbound_commands()
                    await ws.send_json(
                        {
                            "type": "commands",
                            "tactic": rt.active_tactic.value,
                            "production_focus": rt.production_focus,
                            "commands": outbound,
                        }
                    )
                elif mtype == "hello":
                    await ws.send_json(
                        {
                            "type": "ack",
                            "version": __version__,
                            "rules": rt.ra2_adapter.snapshot().rules.model_dump(),
                        }
                    )
        except (WebSocketDisconnect, RuntimeError, KeyError):
            pass
        finally:
            if rt._engine_ws is ws:
                rt._engine_ws = None
                rt.ra2_adapter.mark_connected(False)
                rt._add_log("engine", "红警 2 引擎连接已断开", "RA2 Web Engine disconnected")

    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/")
        async def serve_index() -> FileResponse:
            return FileResponse(str(web_dir / "index.html"))

    return app
