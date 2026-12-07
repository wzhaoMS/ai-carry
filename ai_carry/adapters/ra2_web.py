from __future__ import annotations

import time
from collections import deque
from typing import Any, Deque, Dict, List

from ai_carry.adapters.base import GameAdapter
from ai_carry.core.models import (
    BuildingState,
    EngagementInfo,
    GameCommand,
    GameSnapshot,
    MatchRules,
    PlayerStatus,
    UnitState,
)


class RA2WebAdapter(GameAdapter):
    """WebSocket bridge adapter connecting to the live GPL-3.0 ts-redalert2 Web RA2 engine."""

    game_id = "red_alert_2"
    adapter_name = "ra2_web"

    def __init__(self) -> None:
        self._rules = MatchRules(fair_mode=True)
        self._connected = False
        self._last_rx_ts: float = 0.0
        self._match_number = 1
        self._outbound_commands: Deque[Dict[str, Any]] = deque(maxlen=256)
        self._latest = GameSnapshot(
            game="red_alert_2",
            adapter=self.adapter_name,
            map_name="Waiting for RA2 Web Engine...",
            mode_label_zh="等待红警2引擎连接",
            mode_label_en="Awaiting RA2 Web Engine",
            engagement=EngagementInfo(
                active=False,
                in_camera=False,
                headline_zh="等待真实红警 2 引擎接入",
                headline_en="Waiting for Real RA2 Web Engine",
                matchup_zh="请在 :4000 选择 AI Carry (AI 代打) 开局",
                matchup_en="Start a skirmish on :4000 with AI Carry bot",
                target_zh="未连接",
                target_en="Disconnected",
            ),
            rules=self._rules.model_copy(deep=True),
        )

    @property
    def connected(self) -> bool:
        return self._connected and (time.monotonic() - self._last_rx_ts) < 15.0

    def mark_connected(self, state: bool) -> None:
        self._connected = state
        if state:
            self._last_rx_ts = time.monotonic()

    def ingest_engine_state(self, raw: Dict[str, Any]) -> GameSnapshot:
        """Convert raw fog-safe state pushed by AiCarryBot.ts into a normalized GameSnapshot."""
        self._connected = True
        self._last_rx_ts = time.monotonic()

        incoming_tick = int(raw.get("tick", 0))
        if self._latest.tick > 30 and incoming_tick < self._latest.tick:
            self._match_number += 1

        raw_match = raw.get("match_number")
        if isinstance(raw_match, int) and raw_match > self._match_number:
            self._match_number = raw_match

        own_units = [UnitState(**u) for u in raw.get("own_units", []) if isinstance(u, dict)]
        own_buildings = [BuildingState(**b) for b in raw.get("own_buildings", []) if isinstance(b, dict)]
        vis_enemies = [UnitState(**u) for u in raw.get("visible_enemies", []) if isinstance(u, dict)]
        vis_eb = [BuildingState(**b) for b in raw.get("visible_enemy_buildings", []) if isinstance(b, dict)]
        players = [PlayerStatus(**p) for p in raw.get("players", []) if isinstance(p, dict)]

        eng_raw = raw.get("engagement")
        engagement = EngagementInfo(**eng_raw) if isinstance(eng_raw, dict) else self._infer_engagement(own_units, vis_enemies, vis_eb)

        armor_count = sum(1 for u in own_units if u.category == "armor")
        harvesters = sum(1 for u in own_units if u.category == "harvester")
        refineries = sum(1 for b in own_buildings if b.category == "refinery")

        self._latest = GameSnapshot(
            game="red_alert_2",
            adapter=self.adapter_name,
            match_number=self._match_number,
            map_name=str(raw.get("map_name") or "Red Alert 2 Live"),
            mode_label_zh=str(raw.get("mode_label_zh") or f"1 对 {max(1, len(players) - 1)}"),
            mode_label_en=str(raw.get("mode_label_en") or f"1 vs {max(1, len(players) - 1)}"),
            tick=incoming_tick,
            elapsed_s=float(raw.get("elapsed_s", 0.0)),
            map_width=float(raw.get("map_width", 100.0)),
            map_height=float(raw.get("map_height", 100.0)),
            fog_safe=bool(raw.get("fog_safe", True)),
            cash=int(raw.get("cash", 0)),
            power_provided=int(raw.get("power_provided", 0)),
            power_used=int(raw.get("power_used", 0)),
            refineries=int(raw.get("refineries", refineries)),
            harvesters=int(raw.get("harvesters", harvesters)),
            armor_count=int(raw.get("armor_count", armor_count)),
            losses_own=int(raw.get("losses_own", 0)),
            losses_enemy=int(raw.get("losses_enemy", 0)),
            match_over=bool(raw.get("match_over", False)),
            winner_zh=str(raw.get("winner_zh", "")),
            winner_en=str(raw.get("winner_en", "")),
            director_x=float(raw.get("director_x", engagement.focus_x)),
            director_y=float(raw.get("director_y", engagement.focus_y)),
            players=players,
            own_units=own_units,
            own_buildings=own_buildings,
            visible_enemies=vis_enemies,
            visible_enemy_buildings=vis_eb,
            engagement=engagement,
            rules=self._rules.model_copy(update={"fair_mode": True}, deep=True),
        )
        return self._latest

    @staticmethod
    def _infer_engagement(
        own_units: List[UnitState],
        vis_enemies: List[UnitState],
        vis_eb: List[BuildingState],
    ) -> EngagementInfo:
        if own_units and vis_enemies:
            u = own_units[0]
            e = vis_enemies[0]
            return EngagementInfo(
                active=True,
                in_camera=True,
                headline_zh="镜头内 · 双方交火",
                headline_en="In Camera · Combat Engaged",
                matchup_zh=f"我方·{u.name_zh} 对 {e.owner_zh or '敌方'}·{e.name_zh}",
                matchup_en=f"Own {u.name_en} vs {e.owner_en or 'Enemy'} {e.name_en}",
                target_zh=e.name_zh,
                target_en=e.name_en,
                focus_x=(u.x + e.x) * 0.5,
                focus_y=(u.y + e.y) * 0.5,
            )
        if own_units and vis_eb:
            u = own_units[0]
            b = vis_eb[0]
            return EngagementInfo(
                active=True,
                in_camera=True,
                headline_zh="前线推进 · 攻城中",
                headline_en="Frontline Siege",
                matchup_zh=f"我方·{u.name_zh} 攻击 {b.name_zh}",
                matchup_en=f"Own {u.name_en} attacking {b.name_en}",
                target_zh=b.name_zh,
                target_en=b.name_en,
                focus_x=b.x,
                focus_y=b.y,
            )
        return EngagementInfo(
            active=False,
            in_camera=False,
            headline_zh="红警 2 引擎在线 · 运营侦察中",
            headline_en="RA2 Engine Online · Macro & Scouting",
            matchup_zh="等待接敌",
            matchup_en="Awaiting Contact",
            target_zh="无交火目标",
            target_en="No Active Target",
        )

    def drain_outbound_commands(self) -> List[Dict[str, Any]]:
        cmds = list(self._outbound_commands)
        self._outbound_commands.clear()
        return cmds

    def apply_commands(self, commands: List[GameCommand]) -> int:
        for cmd in commands:
            self._outbound_commands.append(cmd.model_dump(exclude_none=True))
        return len(commands)

    def snapshot(self) -> GameSnapshot:
        return self._latest.model_copy(deep=True)

    def step(self, dt: float) -> None:
        if self._connected and (time.monotonic() - self._last_rx_ts) >= 15.0:
            self._connected = False

    def set_rules(self, rules: MatchRules) -> None:
        self._rules = rules.model_copy(update={"fair_mode": True}, deep=True)
        self._latest.rules = self._rules.model_copy(deep=True)
        self._outbound_commands.append({"kind": "apply_rules", "payload": self._rules.model_dump()})

    def reset_match(self, increment_match: bool = True) -> None:
        if increment_match:
            self._match_number += 1
        self._latest.match_number = self._match_number
        self._latest.tick = 0
        self._latest.match_over = False
        self._outbound_commands.append({"kind": "reset_match", "match_number": self._match_number})
