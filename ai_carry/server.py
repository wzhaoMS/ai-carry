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
from ai_carry.brain.llm_commander import LocalLLMCommander, estimate_win_prob
from ai_carry.brain.votes import TacticalVoteManager
from ai_carry.broadcast.analytics import StreamAnalyticsTracker
from ai_carry.broadcast.danmaku import LiveDanmakuHub
from ai_carry.config import Settings
from ai_carry.core.models import (
    CommanderDecision,
    DanmakuMessage,
    GameCommand,
    GameSnapshot,
    HighlightEvent,
    LogEntry,
    MatchRules,
    PowerPoint,
    TACTIC_LABELS,
    TacticId,
    VOTE_KEY_TO_TACTIC,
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


class ChatIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(default="local", min_length=1, max_length=24)
    user: str = Field(default="Viewer", min_length=1, max_length=40)
    text: str = Field(..., min_length=1, max_length=160)


class BroadcastConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: Literal["bilibili", "twitch"]
    room_id: str = Field(..., min_length=1, max_length=64)


class BroadcastDemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    lang: Optional[Literal["zh", "en"]] = None


class AnalyticsExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=140)
    variant: str = Field(default="A", min_length=1, max_length=16)
    note: str = Field(default="", max_length=160)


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
            reasoning_zh="等待首轮战况采样，准备按照地图资源与敌军动向制定推进方案。",
            reasoning_en="Awaiting initial telemetry sweep to pick opening strategy.",
            win_prob=50,
            threat_level="low",
            source="fallback",
            model=self.settings.llm_model,
            timestamp=time.time(),
        )
        self.decision_history: Deque[CommanderDecision] = deque(maxlen=8)
        self.highlights: Deque[HighlightEvent] = deque(maxlen=12)
        self._highlight_seq: int = 1
        self._power_timeline_by_adapter: Dict[str, Deque[PowerPoint]] = {}
        self._last_timeline_elapsed: Dict[str, float] = {}
        self._alive_enemies_by_adapter: Dict[str, Set[str]] = {}
        self._armor_milestone_match: Dict[str, int] = {}
        self._first_blood_match: Dict[str, int] = {}
        self._rampage_tier_by_adapter: Dict[str, int] = {}
        self._showdown_match: Dict[str, int] = {}
        self._last_base_alert_ts: Dict[str, float] = {}

        self.logs: Deque[LogEntry] = deque(maxlen=60)
        self._override_seq: int = 0
        self._last_tactic_change_mono: float = 0.0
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

        self.danmaku = LiveDanmakuHub(
            on_vote=self.cast_vote,
            on_command=self.apply_chat_tactic_command,
            get_snapshot=lambda: self.current_adapter.snapshot(),
            on_state_changed=self._broadcast_warroom_state,
            on_message=self._on_danmaku_ingested,
        )
        self.analytics = StreamAnalyticsTracker(
            data_dir=self.settings.data_dir,
            get_channel=lambda: (self.danmaku.connected_platform, self.danmaku.room_id),
            get_snapshot=lambda: self.current_adapter.snapshot(),
        )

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

    def _emit_highlight(
        self,
        kind: Literal["ko", "clash", "pivot", "vote_win", "base_alert", "tech", "victory", "defeat"],
        title_zh: str,
        title_en: str,
        detail_zh: str = "",
        detail_en: str = "",
        accent: str = "#ef4444",
    ) -> HighlightEvent:
        ev = HighlightEvent(
            id=self._highlight_seq,
            ts=time.time(),
            kind=kind,
            title_zh=title_zh[:64],
            title_en=title_en[:80],
            detail_zh=detail_zh[:96],
            detail_en=detail_en[:120],
            accent=accent,
        )
        self._highlight_seq += 1
        self.highlights.append(ev)
        return ev

    def _record_decision(self, dec: CommanderDecision) -> None:
        self.decision = dec
        self.decision_history.append(dec)

    def _on_danmaku_ingested(self, msg: DanmakuMessage) -> None:
        is_vote = msg.action.startswith("vote:") or msg.action == "cmd"
        self.analytics.record_chat(msg.user, is_vote=is_vote)
        # Viewer Fame Banner: highlight real Twitch/Bilibili/live viewers when they steer AI tactics!
        if not self.danmaku.demo_chat_enabled and is_vote:
            tactic_id = (
                VOTE_KEY_TO_TACTIC.get(msg.action.split(":", 1)[1])
                if msg.action.startswith("vote:")
                else self.active_tactic
            )
            lbl = TACTIC_LABELS.get(tactic_id or self.active_tactic, TACTIC_LABELS[self.active_tactic])
            self._emit_highlight(
                "vote_win",
                f"🎮 @{msg.user} 投票操控 → {lbl['zh']}！",
                f"🎮 @{msg.user} steered AI → {lbl['en']}!",
                detail_zh="扣 1-4 即可亲自指挥本地 DeepSeek 作战",
                detail_en="Type 1-4 in Twitch chat to command DeepSeek live!",
                accent="#a855f7",
            )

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
        self._last_tactic_change_mono = time.monotonic()
        self._add_log("user", f"指挥官插话：{clean}", f"Commander Override: {clean}")
        self._wake_llm.set()
        return {"ok": True, "directive": clean, "active_tactic": self.active_tactic.value}

    def apply_chat_tactic_command(self, text: str) -> Dict[str, Any]:
        """Safe keyword-only routing for untrusted live-stream !ai chat commands (never injected into LLM prompt)."""
        low = str(text or "").strip().lower()
        tactic: Optional[TacticId] = None
        if any(k in low for k in ("发育", "补矿", "暴矿", "boom")):
            tactic = TacticId.BOOM_ECONOMY
        elif any(k in low for k in ("拆塔", "光棱", "防御塔", "核电", "电站", "turret", "prism")):
            tactic = TacticId.FOCUS_TURRETS
        elif any(k in low for k in ("断敌", "断经济", "断矿", "切矿", "采矿车", "矿车", "矿场", "raid", "harvester", "economy")):
            tactic = TacticId.RAID_ECONOMY
        elif any(k in low for k in ("总攻", "推平", "一波", "all out", "all-out", "rush", "push")):
            tactic = TacticId.ALL_OUT_ATTACK
        elif any(k in low for k in ("集火", "前线", "frontline", "focus")):
            tactic = TacticId.FRONTLINE_FOCUS
        elif any(k in low for k in ("守", "防守", "回防", "保矿", "defend", "hold")):
            tactic = TacticId.DEFEND_BASE

        if tactic is None:
            return {"ok": False, "reason": "unrecognized_tactic_keyword"}

        lbl = TACTIC_LABELS[tactic]
        self.active_tactic = tactic
        self._override_seq += 1
        self._last_tactic_change_mono = time.monotonic()
        est_prob, est_threat = estimate_win_prob(self.current_adapter.snapshot())
        self._record_decision(
            CommanderDecision(
                tactic=tactic,
                production_focus=self.production_focus,
                commentary_zh=f"采纳直播间战术指令：【{lbl['zh']}】！",
                commentary_en=f"Viewer chat tactic accepted: {lbl['en']}!",
                reasoning_zh=f"直播间观众触发安全关键词路由，已切换至【{lbl['zh']}】。",
                reasoning_en=f"Viewer chat keyword routed safely to {lbl['en']}.",
                win_prob=est_prob,
                threat_level=est_threat,  # type: ignore[arg-type]
                source="vote",
                model="live-chat",
                latency_ms=0,
                timestamp=time.time(),
            )
        )
        self._add_log("vote", f"弹幕指令生效：{lbl['zh']}", f"Chat command applied: {lbl['en']}")
        self._wake_fast.set()
        return {"ok": True, "active_tactic": tactic.value}

    def apply_tactic(self, req: TacticRequest) -> Dict[str, Any]:
        self.active_tactic = req.tactic
        self.production_focus = req.production_focus
        self.user_directive = ""
        self._override_seq += 1
        self._last_tactic_change_mono = time.monotonic()

        lbl = TACTIC_LABELS[req.tactic]
        comm_zh = req.commentary_zh.strip() or f"战术切换：【{lbl['zh']}】（生产优先：{req.production_focus}）"
        comm_en = req.commentary_en.strip() or f"Tactic set to {lbl['en']} (production: {req.production_focus})."
        reasoning = req.reasoning.strip()

        est_prob, est_threat = estimate_win_prob(self.current_adapter.snapshot())
        self._record_decision(
            CommanderDecision(
                tactic=req.tactic,
                production_focus=req.production_focus,
                commentary_zh=comm_zh[:120],
                commentary_en=comm_en[:180],
                reasoning=reasoning[:240],
                reasoning_zh=(reasoning[:140] or f"MCP 外部智能体接管战术，切换为【{lbl['zh']}】。"),
                reasoning_en=(reasoning[:180] or f"MCP agent switched tactic to {lbl['en']}."),
                win_prob=est_prob,
                threat_level=est_threat,  # type: ignore[arg-type]
                source="user",
                model="mcp-agent",
                latency_ms=0,
                timestamp=time.time(),
            )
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
        self._last_tactic_change_mono = time.monotonic()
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
                prev_tactic = self.active_tactic
                self._record_decision(dec)
                self.active_tactic = dec.tactic
                self.production_focus = dec.production_focus
                if dec.tactic != prev_tactic:
                    self._last_tactic_change_mono = time.monotonic()
                    lbl = TACTIC_LABELS[dec.tactic]
                    self._emit_highlight(
                        "pivot",
                        f"🧠 DeepSeek 变阵：{lbl['zh']}",
                        f"🧠 DeepSeek Pivot: {lbl['en']}",
                        detail_zh=dec.commentary_zh,
                        detail_en=dec.commentary_en,
                        accent="#38bdf8",
                    )
                if start_directive and self.user_directive == start_directive:
                    # Clear directive once reflected by DeepSeek or fallback so future votes can steer
                    self.user_directive = ""
                self._add_log(
                    "llm",
                    f"[{dec.source}] {dec.commentary_zh}",
                    f"[{dec.source}] {dec.commentary_en}",
                    detail=f"{dec.tactic.value} · {dec.production_focus} · 胜率{dec.win_prob}% · {dec.latency_ms}ms",
                )
                return dec
            finally:
                self.llm_thinking = False

    def _handle_snapshot_lifecycle(self, snap: GameSnapshot) -> None:
        adapter_key = snap.adapter
        prev = self._last_seen_match_by_adapter.get(adapter_key, 0)
        self._last_seen_match_by_adapter[adapter_key] = snap.match_number
        if prev != 0 and snap.match_number != prev:
            self._power_timeline_by_adapter[adapter_key] = deque(maxlen=40)
            self._last_timeline_elapsed[adapter_key] = -999.0
            self._alive_enemies_by_adapter.pop(adapter_key, None)
            self._armor_milestone_match.pop(adapter_key, None)
            self._first_blood_match.pop(adapter_key, None)
            self._rampage_tier_by_adapter[adapter_key] = 0
            self._showdown_match.pop(adapter_key, None)
            if adapter_key == self.adapter_mode:
                if self.user_directive:
                    self.user_directive = ""
                self._override_seq += 1

        # Sample win-probability & army power timeline every ~3s for sparkline chart
        timeline = self._power_timeline_by_adapter.setdefault(adapter_key, deque(maxlen=40))
        last_el = self._last_timeline_elapsed.get(adapter_key, -999.0)
        est_prob, _est_threat = estimate_win_prob(snap)
        if snap.elapsed_s < last_el:
            timeline.clear()
            last_el = -999.0
        if snap.elapsed_s - last_el >= 3.0 or not timeline:
            self._last_timeline_elapsed[adapter_key] = snap.elapsed_s
            blended = est_prob
            if adapter_key == self.adapter_mode and self.decision.source == "deepseek" and not snap.match_over:
                blended = int(round(0.45 * self.decision.win_prob + 0.55 * est_prob))
            timeline.append(
                PowerPoint(
                    elapsed_s=round(snap.elapsed_s, 1),
                    win_prob=max(0, min(100, blended)),
                    own_armor=snap.armor_count,
                    enemy_losses=snap.losses_enemy,
                    own_losses=snap.losses_own,
                    cash=snap.cash,
                )
            )

        # Event-driven broadcast highlights (active adapter only)
        if adapter_key == self.adapter_mode and not snap.match_over:
            current_alive = {p.id for p in snap.players if not p.is_self and p.alive}
            prev_alive = self._alive_enemies_by_adapter.get(adapter_key)
            if prev_alive is not None:
                eliminated_ids = prev_alive - current_alive
                for eid in eliminated_ids:
                    victim = next((p for p in snap.players if p.id == eid), None)
                    v_zh = victim.name_zh if victim else eid
                    v_en = victim.name_en if victim else eid
                    self._emit_highlight(
                        "ko",
                        f"🔥 淘汰 {v_zh}！",
                        f"🔥 ELIMINATED {v_en}!",
                        detail_zh=f"剩余 {len(current_alive)} 家敌军 · 敌损 {snap.losses_enemy}",
                        detail_en=f"{len(current_alive)} hostiles left · {snap.losses_enemy} enemy losses",
                        accent="#f97316",
                    )
                    self._wake_llm.set()
                # Final 1v1 Showdown hype alert when down to the last standing opponent
                if (
                    len(prev_alive) >= 2
                    and len(current_alive) == 1
                    and self._showdown_match.get(adapter_key) != snap.match_number
                ):
                    self._showdown_match[adapter_key] = snap.match_number
                    last_id = next(iter(current_alive))
                    boss = next((p for p in snap.players if p.id == last_id), None)
                    b_zh = boss.name_zh if boss else last_id
                    b_en = boss.name_en if boss else last_id
                    self._emit_highlight(
                        "clash",
                        f"⚡ 终局 1v1 决战：{b_zh}！",
                        f"⚡ FINAL 1v1 SHOWDOWN vs {b_en}!",
                        detail_zh="最后一家劲敌，胜者通吃全场！",
                        detail_en="Last rival standing — winner takes the crown!",
                        accent="#f43f5e",
                    )
            self._alive_enemies_by_adapter[adapter_key] = current_alive

            # First Blood dramatic highlight
            if snap.losses_enemy >= 1 and self._first_blood_match.get(adapter_key) != snap.match_number:
                self._first_blood_match[adapter_key] = snap.match_number
                self._emit_highlight(
                    "clash",
                    "🩸 一血诞生！前线正式接火！",
                    "🩸 FIRST BLOOD! Frontline Ignited!",
                    detail_zh=f"苏俄先锋率先击毁敌军单位（耗时 {int(snap.elapsed_s)}s）",
                    detail_en=f"Soviet vanguard scores first kill at {int(snap.elapsed_s)}s",
                    accent="#ef4444",
                )

            # Kill-streak Rampage milestones (every 15 enemy units destroyed)
            rampage_tier = snap.losses_enemy // 15
            prev_tier = self._rampage_tier_by_adapter.get(adapter_key, 0)
            if rampage_tier > prev_tier and rampage_tier >= 1:
                self._rampage_tier_by_adapter[adapter_key] = rampage_tier
                kills_mark = rampage_tier * 15
                self._emit_highlight(
                    "clash",
                    f"💥 战神连斩！累计歼敌 {kills_mark}+ 单位！",
                    f"💥 RAMPAGE! {kills_mark}+ Enemy Units Destroyed!",
                    detail_zh=f"当前战损比 {round(snap.losses_enemy / max(1, snap.losses_own), 1)} K/D · 全线压制",
                    detail_en=f"Live K/D {round(snap.losses_enemy / max(1, snap.losses_own), 1)} · Soviet dominance",
                    accent="#f59e0b",
                )
                self._wake_llm.set()

            # Heavy armor surge milestone
            if snap.armor_count >= 10 and self._armor_milestone_match.get(adapter_key) != snap.match_number:
                self._armor_milestone_match[adapter_key] = snap.match_number
                self._emit_highlight(
                    "tech",
                    f"🛡️ 装甲集群成型（{snap.armor_count} 辆坦克）！",
                    f"🛡️ Heavy Armor Ready ({snap.armor_count} Tanks)!",
                    detail_zh="钢铁洪流已集结，准备发起决战攻势",
                    detail_en="Armored spearhead assembled for decisive push",
                    accent="#facc15",
                )

            # Base under attack alert (25s cooldown)
            if snap.own_buildings and snap.visible_enemies:
                bx = sum(b.x for b in snap.own_buildings) / len(snap.own_buildings)
                by = sum(b.y for b in snap.own_buildings) / len(snap.own_buildings)
                near = sum(
                    1
                    for e in snap.visible_enemies
                    if (e.x - bx) * (e.x - bx) + (e.y - by) * (e.y - by) <= 24.0 * 24.0
                )
                now_mono = time.monotonic()
                if near >= 3 and now_mono - self._last_base_alert_ts.get(adapter_key, -999.0) >= 25.0:
                    self._last_base_alert_ts[adapter_key] = now_mono
                    self._emit_highlight(
                        "base_alert",
                        f"🚨 基地遇袭！{near} 支敌军逼近防线",
                        f"🚨 Base Under Attack! ({near} Hostiles)",
                        detail_zh="防线警报拉响，战情室紧急调兵回援",
                        detail_en="Emergency defense perimeter triggered",
                        accent="#ef4444",
                    )
                    self._wake_llm.set()

        if adapter_key == self.adapter_mode:
            self.analytics.update_gauntlet_from_snapshot(snap, match_ended=False, won=False)

        if snap.match_over and snap.match_number != self._recorded_match_over_by_adapter.get(adapter_key, 0):
            self._recorded_match_over_by_adapter[adapter_key] = snap.match_number
            lesson = self.commander.record_match_lesson(snap, self.active_tactic)
            won = bool(lesson.get("won"))
            if adapter_key == self.adapter_mode:
                self.analytics.update_gauntlet_from_snapshot(snap, match_ended=True, won=won)
                self._emit_highlight(
                    "victory" if won else "defeat",
                    f"🏆 第 {snap.match_number} 局大胜！K/D {lesson['kd_ratio']}" if won else f"💥 第 {snap.match_number} 局惜败",
                    f"🏆 Match #{snap.match_number} VICTORY! K/D {lesson['kd_ratio']}" if won else f"💥 Match #{snap.match_number} DEFEAT",
                    detail_zh=f"今日战绩 {self.commander.session_stats.wins}胜 {self.commander.session_stats.losses}负 · 连胜 {self.commander.session_stats.win_streak}",
                    detail_en=f"Session {self.commander.session_stats.wins}W-{self.commander.session_stats.losses}L · Streak {self.commander.session_stats.win_streak}",
                    accent="#22c55e" if won else "#ef4444",
                )
            self._add_log(
                "event",
                f"第 {snap.match_number} 局结束：{snap.winner_zh}（复盘已记录）",
                f"Match #{snap.match_number} ended: {snap.winner_en} (lesson saved)",
                detail=lesson["note"],
            )

    def build_warroom_state(self) -> WarRoomState:
        snap = self.current_adapter.snapshot()
        lbl = TACTIC_LABELS[self.active_tactic]
        timeline = list(self._power_timeline_by_adapter.get(snap.adapter, ()))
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
            decision_history=list(self.decision_history)[-6:],
            votes=self.votes.export_state(self.active_tactic),
            snapshot=snap,
            logs=list(self.logs)[-25:],
            lessons_count=len(self.commander.lessons),
            highlights=list(self.highlights)[-8:],
            power_timeline=timeline,
            session_stats=self.commander.session_stats,
            danmaku=self.danmaku.recent_messages(18),
            broadcast=self.danmaku.export_status(
                vote_round=self.votes.vote_round,
                vote_window_s=self.votes.window_s,
                vote_remaining_s=self.votes.remaining_s(),
            ),
            analytics=self.analytics.export_state(),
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
        await self.analytics.start()

    async def stop(self) -> None:
        self._running = False
        self._wake_fast.set()
        self._wake_llm.set()
        await self.analytics.stop()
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
        await self.danmaku.stop()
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

                rolled, winner_tactic, total_v, last_vote_ts = self.votes.roll_window_with_winner()
                if (
                    rolled
                    and winner_tactic is not None
                    and total_v > 0
                    and not self.user_directive
                    and last_vote_ts > self._last_tactic_change_mono
                ):
                    lbl = TACTIC_LABELS[winner_tactic]
                    self.active_tactic = winner_tactic
                    self._override_seq += 1
                    self._last_tactic_change_mono = time.monotonic()
                    est_prob, est_threat = estimate_win_prob(self.current_adapter.snapshot())
                    self._record_decision(
                        CommanderDecision(
                            tactic=winner_tactic,
                            production_focus=self.production_focus,
                            commentary_zh=f"本轮观众投票锁定：【{lbl['zh']}】（{total_v}票）！",
                            commentary_en=f"Audience vote locked: {lbl['en']} ({total_v} votes)!",
                            reasoning_zh=f"第 {self.votes.vote_round - 1} 轮投票由【{lbl['zh']}】胜出，全军执行。",
                            reasoning_en=f"Vote round #{self.votes.vote_round - 1} won by {lbl['en']}.",
                            win_prob=est_prob,
                            threat_level=est_threat,  # type: ignore[arg-type]
                            source="vote",
                            model="audience-vote",
                            latency_ms=0,
                            timestamp=time.time(),
                        )
                    )
                    self._emit_highlight(
                        "vote_win",
                        f"📣 观众投票生效：{lbl['zh']}（{total_v}票）",
                        f"📣 Audience Vote Locked: {lbl['en']} ({total_v} votes)",
                        detail_zh=f"进入第 {self.votes.vote_round} 轮战术投票",
                        detail_en=f"Starting vote round #{self.votes.vote_round}",
                        accent="#a855f7",
                    )
                    self._wake_llm.set()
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

    @app.get("/api/broadcast/status")
    async def api_broadcast_status() -> Dict[str, Any]:
        return {
            "ok": True,
            "broadcast": rt.danmaku.export_status(
                vote_round=rt.votes.vote_round,
                vote_window_s=rt.votes.window_s,
                vote_remaining_s=rt.votes.remaining_s(),
            ).model_dump(),
            "session_stats": rt.commander.session_stats.model_dump(),
            "highlights": [h.model_dump() for h in list(rt.highlights)[-8:]],
            "danmaku": [d.model_dump() for d in rt.danmaku.recent_messages(18)],
        }

    @app.post("/api/chat/ingest")
    async def api_chat_ingest(req: ChatIngestRequest) -> Dict[str, Any]:
        try:
            msg = rt.danmaku.ingest(req.platform, req.user, req.text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if rt._warroom_clients:
            await rt._broadcast_warroom_state()
        return {"ok": True, "message": msg.model_dump(), "active_tactic": rt.active_tactic.value}

    @app.post("/api/broadcast/connect")
    async def api_broadcast_connect(req: BroadcastConnectRequest) -> Dict[str, Any]:
        try:
            res = await rt.danmaku.connect(req.platform, req.room_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        rt._add_log(
            "event",
            f"已连接直播间：{req.platform} #{req.room_id}",
            f"Connected live chat: {req.platform} #{req.room_id}",
        )
        if rt._warroom_clients:
            await rt._broadcast_warroom_state()
        return res

    @app.post("/api/broadcast/disconnect")
    async def api_broadcast_disconnect() -> Dict[str, Any]:
        await rt.danmaku.disconnect()
        rt._add_log("event", "已断开直播间弹幕连接", "Disconnected live chat stream")
        if rt._warroom_clients:
            await rt._broadcast_warroom_state()
        return {"ok": True}

    @app.post("/api/broadcast/demo-chat")
    async def api_broadcast_demo_chat(req: BroadcastDemoRequest) -> Dict[str, Any]:
        enabled = rt.danmaku.set_demo_chat(req.enabled, lang=req.lang)
        rt._add_log(
            "event",
            "已开启直播弹幕模拟预览" if enabled else "已关闭直播弹幕模拟预览",
            "Enabled live broadcast demo chat" if enabled else "Disabled live broadcast demo chat",
        )
        if rt._warroom_clients:
            await rt._broadcast_warroom_state()
        return {"ok": True, "demo_chat_enabled": enabled}

    @app.get("/api/analytics")
    async def api_analytics() -> Dict[str, Any]:
        return rt.analytics.export_state().model_dump()

    @app.post("/api/analytics/poll")
    async def api_analytics_poll() -> Dict[str, Any]:
        return await rt.analytics.poll_once()

    @app.post("/api/analytics/experiment")
    async def api_analytics_experiment(req: AnalyticsExperimentRequest) -> Dict[str, Any]:
        try:
            exp = rt.analytics.register_experiment(req.title, variant=req.variant, note=req.note)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "experiment": exp.model_dump()}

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
