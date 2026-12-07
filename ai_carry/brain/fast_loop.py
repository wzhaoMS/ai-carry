from __future__ import annotations

import math
from typing import List, Optional, Tuple

from ai_carry.core.models import (
    BuildingState,
    GameCommand,
    GameSnapshot,
    TacticId,
    UnitState,
)

_NON_COMBAT_CATEGORIES = frozenset({"harvester", "support"})
_NON_COMBAT_CODES = frozenset({"MCV", "SMCV", "AMCV", "ENGINEER", "SENGINEER", "SPY"})
_ANTI_AIR_CODES = frozenset({"FLAK", "HTK", "FV", "FTRK"})
_REPAIR_DEPOT_CODES = frozenset({"NADEPT", "GADEPT", "FIX"})
_SELF_HEALING_CODES = frozenset({"APOC"})
_WAR_FACTORY_CODES = frozenset({"NAWEAP", "GAWEAP"})
_TECH_BUILDING_CODES = frozenset({"NATECH", "GATECH"})
_PROGRESSIVE_CREDIT_ADAPTERS = frozenset({"ra2_web", "openra_tcp"})
_SCOUT_QUADRANTS: Tuple[Tuple[float, float], ...] = (
    (0.20, 0.20),
    (0.80, 0.20),
    (0.80, 0.80),
    (0.20, 0.80),
)
_SCOUT_ROTATE_SECONDS = 25.0
_FOCUS_HP_WEIGHT = 18.0
_RA2_RALLY_MIN_UNITS = 4
_RA2_BASE_THREAT_RADIUS = 30.0


class FastTacticalController:
    """Fast-loop deterministic macro/micro pilot (5–10 Hz, never blocked by LLM latency)."""

    def __init__(self) -> None:
        self._last_macro_tick = -999
        self._last_micro_tick = -999
        self._direct_unit_holds: dict[int, int] = {}

    def hold_units(self, unit_ids: List[int], until_tick: int) -> None:
        """Temporarily exempt directly ordered units (e.g. from MCP) from autonomous micro rewrites."""
        for uid in unit_ids:
            prev = self._direct_unit_holds.get(uid, -1)
            if until_tick > prev:
                self._direct_unit_holds[uid] = until_tick

    @staticmethod
    def _is_combat_unit(u: UnitState) -> bool:
        return u.category not in _NON_COMBAT_CATEGORIES and u.code.upper() not in _NON_COMBAT_CODES

    def plan_tick(
        self,
        snap: GameSnapshot,
        tactic: TacticId,
        production_focus: str = "apocalypse",
    ) -> List[GameCommand]:
        if snap.match_over:
            return []

        if snap.tick < self._last_macro_tick or snap.tick < self._last_micro_tick:
            self._last_macro_tick = -999
            self._last_micro_tick = -999
            self._direct_unit_holds.clear()

        commands: List[GameCommand] = []
        base_x, base_y = self._own_base_center(snap)

        # 1. Economy & production loop (every ~12 ticks)
        if snap.tick - self._last_macro_tick >= 12 or snap.tick < 2:
            self._last_macro_tick = snap.tick
            commands.extend(self._plan_macro(snap, tactic, production_focus))

        # 2. Tactical micro & targeting loop (every ~4 ticks)
        if snap.tick - self._last_micro_tick >= 4 or snap.tick < 2:
            self._last_micro_tick = snap.tick
            commands.extend(self._plan_micro(snap, tactic, base_x, base_y))

        # 3. Auto-Director camera tracking
        cam_x, cam_y = self._pick_director_focus(snap, base_x, base_y)
        commands.append(GameCommand(kind="focus_camera", target_x=cam_x, target_y=cam_y))
        return commands

    @staticmethod
    def _own_base_center(snap: GameSnapshot) -> Tuple[float, float]:
        if snap.own_buildings:
            cx = sum(b.x for b in snap.own_buildings) / len(snap.own_buildings)
            cy = sum(b.y for b in snap.own_buildings) / len(snap.own_buildings)
            return cx, cy
        return snap.map_width * 0.5, snap.map_height * 0.8

    @staticmethod
    def _plan_macro(snap: GameSnapshot, tactic: TacticId, production_focus: str) -> List[GameCommand]:
        cmds: List[GameCommand] = []
        progressive = snap.adapter in _PROGRESSIVE_CREDIT_ADAPTERS
        target_harvs = 3 if tactic == TacticId.BOOM_ECONOMY else 2
        enemy_air = sum(1 for e in snap.visible_enemies if e.category == "air")
        own_flak = sum(1 for u in snap.own_units if u.code.upper() in _ANTI_AIR_CODES)

        focus = (production_focus or "apocalypse").lower()
        if "rhino" in focus or "htnk" in focus:
            primary = "HTNK"
        elif "v3" in focus or "siege" in focus:
            primary = "V3"
        elif "flak" in focus or "anti_air" in focus:
            primary = "FLAK"
        else:
            primary = "APOC"

        if snap.adapter == "ra2_web":
            has_war_factory = any(b.code.upper() in _WAR_FACTORY_CODES for b in snap.own_buildings)
            has_battle_lab = any(b.code.upper() in _TECH_BUILDING_CODES for b in snap.own_buildings)

            # 1. Build War Factory first (never starve tank production)
            if not has_war_factory and snap.cash >= 200:
                cmds.append(GameCommand(kind="queue_production", item_code="NAWEAP", quantity=1))

            # 2. Train primary armor FIRST (Rhino HTNK before Battle Lab is up)
            armor_code = "HTNK" if (primary == "APOC" and not has_battle_lab) else primary
            if snap.cash >= 200:
                cmds.append(GameCommand(kind="queue_production", item_code=armor_code, quantity=1))

            # 3. Specialist War Factory counters (anti-air vs Rocketeers, V3 vs turret lines)
            if enemy_air >= 3 and own_flak < max(2, enemy_air // 2) and snap.cash >= 200 and armor_code != "FLAK":
                cmds.append(GameCommand(kind="queue_production", item_code="FLAK", quantity=1))
            if (
                tactic == TacticId.FOCUS_TURRETS
                and snap.cash >= 200
                and len(snap.own_units) >= 6
                and armor_code != "V3"
            ):
                cmds.append(GameCommand(kind="queue_production", item_code="V3", quantity=1))

            # 4. Cap early infantry so $100 Conscripts NEVER starve War Factory Rhino/Apocalypse Tanks
            own_infantry = sum(1 for u in snap.own_units if u.category == "infantry")
            inf_cap = 10 if (snap.armor_count >= 6 and snap.cash >= 2200) else 4
            inf_cash_gate = 2200 if (has_war_factory and own_infantry >= 3) else 300
            if snap.cash >= inf_cash_gate and own_infantry < inf_cap:
                cmds.append(GameCommand(kind="queue_production", item_code="E2", quantity=1))

            # 5. Only build NAPOWR when actually low power (< power_used + 30)
            if snap.power_provided < snap.power_used + 30 and snap.cash >= 200:
                cmds.append(GameCommand(kind="queue_production", item_code="NAPOWR", quantity=1))

            # 6. Expand harvesters & refineries without starving early Rhino production (cap at 2 per refinery)
            ra2_harv_cap = min(3, max(2, snap.refineries * 2)) if tactic == TacticId.BOOM_ECONOMY else 2
            harv_cash_gate = 250 if snap.harvesters == 0 else 900
            if snap.harvesters < ra2_harv_cap and snap.cash >= harv_cash_gate:
                cmds.append(GameCommand(kind="queue_production", item_code="HARV", quantity=1))
            if tactic == TacticId.BOOM_ECONOMY and snap.refineries < 3 and snap.cash >= 500:
                cmds.append(GameCommand(kind="queue_production", item_code="NAREFN", quantity=1))

            return cmds

        # Low power guard
        power_min_cash = 200 if progressive else 600
        if snap.power_provided < snap.power_used + 40 and snap.cash >= power_min_cash:
            cmds.append(GameCommand(kind="queue_production", item_code="NAPOWR", quantity=1))

        # Keep harvesters healthy
        harv_min_cash = 250 if progressive else 1400
        if snap.harvesters < target_harvs and snap.cash >= harv_min_cash:
            cmds.append(GameCommand(kind="queue_production", item_code="HARV", quantity=1))
        ref_min_cash = 500 if progressive else 2000
        if tactic == TacticId.BOOM_ECONOMY and snap.refineries < 3 and snap.cash >= ref_min_cash:
            cmds.append(GameCommand(kind="queue_production", item_code="NAREFN", quantity=1))

        # Counter enemy air (Rocketeers) with anti-air units
        flak_min_cash = 200 if progressive else 500
        if enemy_air >= 3 and own_flak < max(2, enemy_air // 2) and snap.cash >= flak_min_cash:
            cmds.append(GameCommand(kind="queue_production", item_code="FLAK", quantity=1))

        # Primary armor production according to LLM directive + tactic
        v3_min_cash = 200 if progressive else 800
        if tactic == TacticId.FOCUS_TURRETS and snap.cash >= v3_min_cash and len(snap.own_units) >= 6:
            cmds.append(GameCommand(kind="queue_production", item_code="V3", quantity=1))

        if progressive:
            if snap.cash >= 200:
                cmds.append(GameCommand(kind="queue_production", item_code=primary, quantity=1))
        else:
            if snap.cash >= 1750:
                cmds.append(GameCommand(kind="queue_production", item_code=primary, quantity=2))
            elif snap.cash >= 900:
                cmds.append(GameCommand(kind="queue_production", item_code="HTNK", quantity=1))
        return cmds

    def _plan_micro(
        self,
        snap: GameSnapshot,
        tactic: TacticId,
        base_x: float,
        base_y: float,
    ) -> List[GameCommand]:
        cmds: List[GameCommand] = []
        # Prune expired direct holds and exclude still-held units so MCP micro orders stick
        expired = [uid for uid, until in self._direct_unit_holds.items() if snap.tick >= until]
        for uid in expired:
            del self._direct_unit_holds[uid]
        combat_units = [
            u for u in snap.own_units if self._is_combat_unit(u) and u.id not in self._direct_unit_holds
        ]
        if not combat_units:
            return cmds

        has_repair_depot = any(b.code.upper() in _REPAIR_DEPOT_CODES for b in snap.own_buildings)
        # Pull critically damaged heavy armor (<28% HP) back to base to repair;
        # in real RA2 (ra2_web), only retreat units that can actually repair.
        wounded_ids = [
            u.id
            for u in combat_units
            if u.max_hp >= 350
            and (u.hp / max(1.0, u.max_hp)) < 0.28
            and not u.retreating
            and (
                snap.adapter != "ra2_web"
                or has_repair_depot
                or u.code.upper() in _SELF_HEALING_CODES
            )
        ]
        if wounded_ids:
            cmds.append(
                GameCommand(kind="retreat_units", unit_ids=wounded_ids, target_x=base_x, target_y=base_y - 4.0)
            )

        ready_units = [u for u in combat_units if u.id not in wounded_ids and not u.retreating]
        if not ready_units:
            return cmds

        # Base defense check
        threats_near_base = [
            e for e in snap.visible_enemies if math.hypot(e.x - base_x, e.y - base_y) < 28.0
        ]
        if tactic == TacticId.DEFEND_BASE or (threats_near_base and len(threats_near_base) >= 3):
            if threats_near_base:
                tgt = min(
                    threats_near_base,
                    key=lambda e: (
                        self._focus_score(e.x, e.y, e.hp, e.max_hp, base_x, base_y),
                        e.id,
                    ),
                )
                cmds.append(
                    GameCommand(
                        kind="order_units",
                        unit_ids=[u.id for u in ready_units],
                        order="attack",
                        target_id=tgt.id,
                        target_x=tgt.x,
                        target_y=tgt.y,
                    )
                )
            else:
                cmds.append(
                    GameCommand(
                        kind="order_units",
                        unit_ids=[u.id for u in ready_units],
                        order="move",
                        target_x=base_x,
                        target_y=max(10.0, base_y - 12.0),
                    )
                )
            return cmds

        # Anti-trickle rallying in ra2_web: form a 4+ unit armored fist near base edge
        # before pushing out, unless enemies are within 30 units of base or ALL_OUT_ATTACK.
        enemy_near_base = any(
            math.hypot(e.x - base_x, e.y - base_y) <= _RA2_BASE_THREAT_RADIUS
            for e in snap.visible_enemies
        ) or any(
            math.hypot(b.x - base_x, b.y - base_y) <= _RA2_BASE_THREAT_RADIUS
            for b in snap.visible_enemy_buildings
        )
        if (
            snap.adapter == "ra2_web"
            and len(ready_units) < _RA2_RALLY_MIN_UNITS
            and not enemy_near_base
            and tactic not in {TacticId.ALL_OUT_ATTACK, TacticId.DEFEND_BASE}
        ):
            rally_x = max(5.0, min(snap.map_width - 5.0, base_x))
            rally_y = max(5.0, min(snap.map_height - 5.0, base_y - 10.0))
            cmds.append(
                GameCommand(
                    kind="order_units",
                    unit_ids=[u.id for u in ready_units],
                    order="attack_move",
                    target_x=rally_x,
                    target_y=rally_y,
                )
            )
            return cmds

        # In fog-of-war engines, actively sweep map quadrants every 25s of game time when no enemies are visible
        if (
            snap.adapter in _PROGRESSIVE_CREDIT_ADAPTERS
            and not snap.visible_enemies
            and not snap.visible_enemy_buildings
        ):
            idx = int(max(0.0, snap.elapsed_s) // _SCOUT_ROTATE_SECONDS) % len(_SCOUT_QUADRANTS)
            qx, qy = _SCOUT_QUADRANTS[idx]
            cmds.append(
                GameCommand(
                    kind="order_units",
                    unit_ids=[u.id for u in ready_units],
                    order="attack_move",
                    target_x=snap.map_width * qx,
                    target_y=snap.map_height * qy,
                    payload={"scout": True},
                )
            )
            return cmds

        army_cx = sum(u.x for u in ready_units) / len(ready_units)
        army_cy = sum(u.y for u in ready_units) / len(ready_units)
        target_id, tx, ty = self._select_priority_target(snap, tactic, army_cx, army_cy)

        if target_id is not None:
            cmds.append(
                GameCommand(
                    kind="order_units",
                    unit_ids=[u.id for u in ready_units],
                    order="attack",
                    target_id=target_id,
                    target_x=tx,
                    target_y=ty,
                )
            )
        else:
            cmds.append(
                GameCommand(
                    kind="order_units",
                    unit_ids=[u.id for u in ready_units],
                    order="attack_move",
                    target_x=tx,
                    target_y=ty,
                )
            )
        return cmds

    @staticmethod
    def _focus_score(
        x: float,
        y: float,
        hp: float,
        max_hp: float,
        ref_x: float,
        ref_y: float,
    ) -> float:
        hp_ratio = max(0.0, min(1.0, hp / max(1.0, max_hp)))
        return math.hypot(x - ref_x, y - ref_y) + _FOCUS_HP_WEIGHT * hp_ratio

    @staticmethod
    def _select_priority_target(
        snap: GameSnapshot,
        tactic: TacticId,
        ref_x: float,
        ref_y: float,
    ) -> Tuple[Optional[int], float, float]:
        def _best_b(pool: List[BuildingState]) -> Optional[BuildingState]:
            if not pool:
                return None
            return min(
                pool,
                key=lambda b: (
                    FastTacticalController._focus_score(b.x, b.y, b.hp, b.max_hp, ref_x, ref_y),
                    b.id,
                ),
            )

        def _best_u(pool: List[UnitState]) -> Optional[UnitState]:
            if not pool:
                return None
            return min(
                pool,
                key=lambda u: (
                    FastTacticalController._focus_score(u.x, u.y, u.hp, u.max_hp, ref_x, ref_y),
                    u.id,
                ),
            )

        if tactic == TacticId.FOCUS_TURRETS:
            turrets = [b for b in snap.visible_enemy_buildings if b.category == "defense"]
            tb = _best_b(turrets) or _best_b(snap.visible_enemy_buildings)
            if tb:
                return tb.id, tb.x, tb.y

        elif tactic == TacticId.RAID_ECONOMY:
            harvs = [u for u in snap.visible_enemies if u.category == "harvester"]
            tu = _best_u(harvs)
            if tu:
                return tu.id, tu.x, tu.y
            refs = [b for b in snap.visible_enemy_buildings if b.category in {"refinery", "power"}]
            tb = _best_b(refs)
            if tb:
                return tb.id, tb.x, tb.y

        elif tactic == TacticId.ALL_OUT_ATTACK:
            cores = [b for b in snap.visible_enemy_buildings if b.category in {"conyard", "factory"}]
            tb = _best_b(cores) or _best_b(snap.visible_enemy_buildings)
            if tb:
                return tb.id, tb.x, tb.y

        elif tactic == TacticId.BOOM_ECONOMY:
            # Hold forward defensive line while expanding
            nearby = [u for u in snap.visible_enemies if math.hypot(u.x - ref_x, u.y - ref_y) < 35.0]
            tu = _best_u(nearby)
            if tu:
                return tu.id, tu.x, tu.y
            return None, snap.map_width * 0.5, snap.map_height * 0.56

        # Default / FRONTLINE_FOCUS: concentrate fire on lowest-HP/nearest combatant, then buildings
        combat_enemies = [u for u in snap.visible_enemies if u.category != "harvester"]
        tu = _best_u(combat_enemies) or _best_u(snap.visible_enemies)
        if tu:
            return tu.id, tu.x, tu.y
        tb = _best_b(snap.visible_enemy_buildings)
        if tb:
            return tb.id, tb.x, tb.y
        return None, snap.map_width * 0.5, snap.map_height * 0.25

    @staticmethod
    def _pick_director_focus(snap: GameSnapshot, base_x: float, base_y: float) -> Tuple[float, float]:
        if snap.engagement.active:
            return snap.engagement.focus_x, snap.engagement.focus_y
        combat_units = [u for u in snap.own_units if FastTacticalController._is_combat_unit(u)]
        if combat_units:
            # Focus on spearhead unit furthest north (towards enemies)
            lead = min(combat_units, key=lambda u: u.y)
            return lead.x, lead.y
        return base_x, base_y
