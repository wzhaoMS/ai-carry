from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class TacticId(str, Enum):
    FOCUS_TURRETS = "focus_turrets"
    RAID_ECONOMY = "raid_economy"
    ALL_OUT_ATTACK = "all_out_attack"
    FRONTLINE_FOCUS = "frontline_focus"
    DEFEND_BASE = "defend_base"
    BOOM_ECONOMY = "boom_economy"


TACTIC_LABELS: Dict[TacticId, Dict[str, str]] = {
    TacticId.FOCUS_TURRETS: {"zh": "优先拆塔", "en": "Focus Turrets", "key": "1"},
    TacticId.RAID_ECONOMY: {"zh": "断敌经济", "en": "Raid Economy", "key": "2"},
    TacticId.ALL_OUT_ATTACK: {"zh": "全军总攻", "en": "All-Out Attack", "key": "3"},
    TacticId.FRONTLINE_FOCUS: {"zh": "前线集火", "en": "Frontline Focus", "key": "4"},
    TacticId.DEFEND_BASE: {"zh": "稳守基地", "en": "Defend Base", "key": "5"},
    TacticId.BOOM_ECONOMY: {"zh": "暴矿发育", "en": "Boom Economy", "key": "6"},
}

VOTE_KEY_TO_TACTIC: Dict[str, TacticId] = {
    "1": TacticId.FOCUS_TURRETS,
    "2": TacticId.RAID_ECONOMY,
    "3": TacticId.ALL_OUT_ATTACK,
    "4": TacticId.FRONTLINE_FOCUS,
}


class MatchRules(BaseModel):
    fair_mode: bool = False
    cash_floor: int = Field(default=6000, ge=0, le=200000)
    prod_multiplier: float = Field(default=2.0, ge=1.0, le=4.0)
    auto_rematch: bool = True
    game_speed: float = Field(default=1.0, ge=0.25, le=4.0)


class UnitState(BaseModel):
    id: int
    code: str
    name_zh: str
    name_en: str
    owner: str
    owner_zh: str = ""
    owner_en: str = ""
    color: str = "#ef4444"
    category: Literal["armor", "infantry", "air", "harvester", "naval", "support"] = "armor"
    x: float
    y: float
    hp: float
    max_hp: float
    is_self: bool = False
    target_id: Optional[int] = None
    retreating: bool = False


class BuildingState(BaseModel):
    id: int
    code: str
    name_zh: str
    name_en: str
    owner: str
    color: str = "#ef4444"
    category: Literal["conyard", "power", "refinery", "factory", "defense", "tech", "superweapon"] = "factory"
    x: float
    y: float
    hp: float
    max_hp: float
    is_self: bool = False


class ProjectileState(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    color: str = "#fde047"
    kind: Literal["shell", "laser", "missile", "tesla"] = "shell"
    ttl: float = 0.25


class PlayerStatus(BaseModel):
    slot: int
    id: str
    name_zh: str
    name_en: str
    faction_zh: str
    faction_en: str
    color_name_zh: str
    color_name_en: str
    color_hex: str
    alive: bool = True
    is_self: bool = False
    losses: int = 0
    kills: int = 0


class EngagementInfo(BaseModel):
    active: bool = False
    in_camera: bool = False
    headline_zh: str = "侦察推进中"
    headline_en: str = "Scouting & Advancing"
    matchup_zh: str = "部队集结整备"
    matchup_en: str = "Forces Rallying"
    target_zh: str = "无交火目标"
    target_en: str = "No Active Target"
    focus_x: float = 50.0
    focus_y: float = 50.0


class GameSnapshot(BaseModel):
    game: str = "red_alert_2"
    adapter: str = "sim_ra2"
    match_number: int = 1
    map_name: str = "Rekoool fast (2-6)"
    mode_label_zh: str = "1 对 4"
    mode_label_en: str = "1 vs 4"
    tick: int = 0
    elapsed_s: float = 0.0
    map_width: float = 100.0
    map_height: float = 100.0
    fog_safe: bool = True
    cash: int = 10000
    power_provided: int = 300
    power_used: int = 150
    refineries: int = 2
    harvesters: int = 2
    armor_count: int = 0
    losses_own: int = 0
    losses_enemy: int = 0
    match_over: bool = False
    winner_zh: str = ""
    winner_en: str = ""
    director_x: float = 50.0
    director_y: float = 50.0
    players: List[PlayerStatus] = Field(default_factory=list)
    own_units: List[UnitState] = Field(default_factory=list)
    own_buildings: List[BuildingState] = Field(default_factory=list)
    visible_enemies: List[UnitState] = Field(default_factory=list)
    visible_enemy_buildings: List[BuildingState] = Field(default_factory=list)
    projectiles: List[ProjectileState] = Field(default_factory=list)
    engagement: EngagementInfo = Field(default_factory=EngagementInfo)
    rules: MatchRules = Field(default_factory=MatchRules)


class GameCommand(BaseModel):
    kind: Literal[
        "order_units",
        "queue_production",
        "place_building",
        "retreat_units",
        "focus_camera",
        "set_tactic",
        "apply_rules",
    ]
    unit_ids: List[int] = Field(default_factory=list)
    order: str = ""
    target_id: Optional[int] = None
    target_x: Optional[float] = None
    target_y: Optional[float] = None
    item_code: Optional[str] = None
    quantity: int = 1
    payload: Dict[str, Any] = Field(default_factory=dict)


class CommanderDecision(BaseModel):
    tactic: TacticId = TacticId.FRONTLINE_FOCUS
    production_focus: str = "apocalypse"
    commentary_zh: str = "装甲集群正在前线集火推进。"
    commentary_en: str = "Armored column focusing fire on the frontline."
    reasoning: str = ""
    reasoning_zh: str = ""
    reasoning_en: str = ""
    win_prob: int = Field(default=50, ge=0, le=100)
    threat_level: Literal["low", "medium", "high", "critical"] = "low"
    priority_target_zh: str = ""
    priority_target_en: str = ""
    decision_id: int = 0
    source: Literal["deepseek", "vote", "user", "fallback"] = "fallback"
    model: str = "deepseek-v4.1-flash"
    latency_ms: int = 0
    timestamp: float = 0.0


class HighlightEvent(BaseModel):
    id: int
    ts: float
    kind: Literal["ko", "clash", "pivot", "vote_win", "base_alert", "tech", "victory", "defeat"] = "clash"
    title_zh: str
    title_en: str
    detail_zh: str = ""
    detail_en: str = ""
    accent: str = "#ef4444"


class PowerPoint(BaseModel):
    elapsed_s: float
    win_prob: int = Field(default=50, ge=0, le=100)
    own_armor: int = 0
    enemy_losses: int = 0
    own_losses: int = 0
    cash: int = 0


class SessionStats(BaseModel):
    matches_played: int = 0
    wins: int = 0
    losses: int = 0
    win_streak: int = 0
    best_streak: int = 0
    total_kills: int = 0
    total_losses: int = 0
    fastest_win_s: Optional[float] = None


class DanmakuMessage(BaseModel):
    id: int
    ts: float
    platform: str = "local"
    user: str = "Viewer"
    text: str = ""
    action: str = ""


class BroadcastStatus(BaseModel):
    connected_platform: str = ""
    room_id: str = ""
    connected: bool = False
    demo_chat_enabled: bool = False
    vote_round: int = 1
    vote_window_s: float = 45.0
    vote_remaining_s: float = 45.0
    total_danmaku: int = 0
    last_error: str = ""


class TitleExperiment(BaseModel):
    variant: str = "V1"
    title: str = ""
    note: str = ""
    started_at: float = 0.0
    ended_at: Optional[float] = None
    samples: int = 0
    avg_viewers: float = 0.0
    peak_viewers: int = 0
    chat_messages: int = 0
    votes: int = 0
    start_followers: int = 0
    follows_gained: int = 0


class StreamAnalyticsState(BaseModel):
    live: bool = False
    platform: str = ""
    channel: str = ""
    current_viewers: int = 0
    peak_viewers: int = 0
    followers: int = 0
    uptime: str = ""
    stream_title: str = ""
    stream_game: str = ""
    unique_chatters: int = 0
    chat_per_min: float = 0.0
    votes_per_min: float = 0.0
    engagement_pct: float = 0.0
    gauntlet_mode: str = "1v7"
    attempts: int = 1
    current_ko: int = 0
    total_enemies: int = 7
    best_ko: int = 0
    gauntlet_wins: int = 0
    longest_survival_s: float = 0.0
    recent_samples: List[Dict[str, Any]] = Field(default_factory=list)
    experiments: List[TitleExperiment] = Field(default_factory=list)
    last_poll_ts: float = 0.0


class VoteOptionState(BaseModel):
    key: str
    tactic: TacticId
    label_zh: str
    label_en: str
    votes: int = 0
    active: bool = False


class LogEntry(BaseModel):
    ts: float
    kind: Literal["llm", "user", "vote", "event", "engine"] = "event"
    text_zh: str
    text_en: str
    detail: str = ""


class WarRoomState(BaseModel):
    adapter_mode: Literal["sim_ra2", "ra2_web", "openra_tcp"] = "sim_ra2"
    ra2_engine_connected: bool = False
    ra2_engine_url: str = "http://127.0.0.1:4000"
    llm_model: str = "deepseek-v4.1-flash"
    llm_base_url: str = "http://127.0.0.1:8080/v1"
    llm_ok: bool = False
    llm_thinking: bool = False
    active_tactic: TacticId = TacticId.FRONTLINE_FOCUS
    active_tactic_zh: str = "前线集火"
    active_tactic_en: str = "Frontline Focus"
    user_directive: str = ""
    decision: CommanderDecision = Field(default_factory=CommanderDecision)
    decision_history: List[CommanderDecision] = Field(default_factory=list)
    votes: List[VoteOptionState] = Field(default_factory=list)
    snapshot: GameSnapshot = Field(default_factory=GameSnapshot)
    logs: List[LogEntry] = Field(default_factory=list)
    lessons_count: int = 0
    highlights: List[HighlightEvent] = Field(default_factory=list)
    power_timeline: List[PowerPoint] = Field(default_factory=list)
    session_stats: SessionStats = Field(default_factory=SessionStats)
    danmaku: List[DanmakuMessage] = Field(default_factory=list)
    broadcast: BroadcastStatus = Field(default_factory=BroadcastStatus)
    analytics: StreamAnalyticsState = Field(default_factory=StreamAnalyticsState)
