from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ai_carry.adapters.base import GameAdapter
from ai_carry.core.models import (
    BuildingState,
    EngagementInfo,
    GameCommand,
    GameSnapshot,
    MatchRules,
    PlayerStatus,
    ProjectileState,
    UnitState,
)


@dataclass
class _UnitSpec:
    code: str
    name_zh: str
    name_en: str
    category: str
    cost: int
    max_hp: float
    speed: float
    attack_range: float
    damage: float
    cooldown: float
    proj_kind: str = "shell"
    proj_color: str = "#fde047"


UNIT_SPECS: Dict[str, _UnitSpec] = {
    "APOC": _UnitSpec("APOC", "天启坦克", "Apocalypse Tank", "armor", 1750, 800, 6.0, 14.5, 62, 1.25, "shell", "#fb923c"),
    "HTNK": _UnitSpec("HTNK", "犀牛坦克", "Rhino Tank", "armor", 900, 420, 8.2, 12.0, 34, 1.05, "shell", "#facc15"),
    "FLAK": _UnitSpec("FLAK", "防空履带车", "Flak Track", "armor", 500, 240, 10.5, 13.5, 22, 0.65, "shell", "#f97316"),
    "V3": _UnitSpec("V3", "V3 火箭发射车", "V3 Launcher", "armor", 800, 200, 5.5, 22.0, 88, 2.8, "missile", "#f43f5e"),
    "HARV": _UnitSpec("HARV", "武装采矿车", "War Miner", "harvester", 1400, 900, 6.2, 8.0, 14, 1.4, "shell", "#fbbf24"),
    "MTNK": _UnitSpec("MTNK", "灰熊坦克", "Grizzly Tank", "armor", 700, 340, 9.0, 11.5, 26, 1.0, "shell", "#60a5fa"),
    "ROCK": _UnitSpec("ROCK", "火箭飞行兵", "Rocketeer", "air", 600, 165, 13.0, 13.0, 20, 0.72, "shell", "#93c5fd"),
    "MIRG": _UnitSpec("MIRG", "幻影坦克", "Mirage Tank", "armor", 1000, 280, 8.5, 13.5, 44, 1.25, "laser", "#38bdf8"),
    "CMIN": _UnitSpec("CMIN", "超时空采矿车", "Chrono Miner", "harvester", 1400, 750, 7.0, 0.0, 0, 2.0, "shell", "#94a3b8"),
}

BUILDING_SPECS: Dict[str, Tuple[str, str, str, int, float, float, float, float, str, str]] = {
    # code: (zh, en, category, cost, max_hp, range, dmg, cd, proj_kind, proj_color)
    "NACNST": ("苏军建造厂", "Soviet ConYard", "conyard", 2500, 1600, 0.0, 0.0, 9.9, "shell", "#ef4444"),
    "NAPOWR": ("磁能反应炉", "Tesla Reactor", "power", 600, 700, 0.0, 0.0, 9.9, "shell", "#ef4444"),
    "NAREFN": ("苏军矿石精炼厂", "Soviet Ore Refinery", "refinery", 2000, 1000, 0.0, 0.0, 9.9, "shell", "#ef4444"),
    "NAWEAP": ("苏军战车工厂", "Soviet War Factory", "factory", 2000, 1150, 0.0, 0.0, 9.9, "shell", "#ef4444"),
    "NATECH": ("苏军作战实验室", "Soviet Battle Lab", "tech", 2000, 850, 0.0, 0.0, 9.9, "shell", "#ef4444"),
    "TESLA": ("磁暴线圈", "Tesla Coil", "defense", 1500, 750, 16.0, 75.0, 1.45, "tesla", "#38bdf8"),
    "GACNST": ("盟军建造厂", "Allied ConYard", "conyard", 2500, 1450, 0.0, 0.0, 9.9, "shell", "#3b82f6"),
    "GAPOWR": ("盟军发电厂", "Allied Power Plant", "power", 800, 650, 0.0, 0.0, 9.9, "shell", "#3b82f6"),
    "GAREFN": ("盟军矿石精炼厂", "Allied Ore Refinery", "refinery", 2000, 900, 0.0, 0.0, 9.9, "shell", "#3b82f6"),
    "GAWEAP": ("盟军战车工厂", "Allied War Factory", "factory", 2000, 1050, 0.0, 0.0, 9.9, "shell", "#3b82f6"),
    "PRISM": ("光棱塔", "Prism Tower", "defense", 1500, 650, 16.5, 62.0, 1.5, "laser", "#e0f2fe"),
    "PATRIOT": ("爱国者导弹", "Patriot Missile", "defense", 1000, 600, 17.5, 42.0, 1.1, "missile", "#f8fafc"),
}


@dataclass
class _SimUnit:
    id: int
    code: str
    owner: str
    x: float
    y: float
    hp: float
    cooldown_left: float = 0.0
    order: str = "attack_move"
    target_id: Optional[int] = None
    dest_x: Optional[float] = None
    dest_y: Optional[float] = None
    retreating: bool = False
    harvest_timer: float = 0.0


@dataclass
class _SimBuilding:
    id: int
    code: str
    owner: str
    x: float
    y: float
    hp: float
    cooldown_left: float = 0.0


@dataclass
class _SimPlayer:
    slot: int
    id: str
    name_zh: str
    name_en: str
    faction_zh: str
    faction_en: str
    color_name_zh: str
    color_name_en: str
    color_hex: str
    base_x: float
    base_y: float
    is_self: bool = False
    cash: float = 12000.0
    alive: bool = True
    losses: int = 0
    kills: int = 0
    prod_timer: float = 0.0
    queue: List[str] = field(default_factory=list)


class SimRA2Adapter(GameAdapter):
    """Real-time 1v4 Red Alert 2 tactical sandbox (Rekoool fast layout) for instant local LLM testing."""

    game_id = "red_alert_2"
    adapter_name = "sim_ra2"

    def __init__(self, seed: int = 20261206) -> None:
        self._base_seed = seed
        self._rng = random.Random(seed)
        self._rules = MatchRules()
        self._match_number = 0
        self._next_id = 1
        self._tick = 0
        self._elapsed_s = 0.0
        self._players: Dict[str, _SimPlayer] = {}
        self._units: Dict[int, _SimUnit] = {}
        self._buildings: Dict[int, _SimBuilding] = {}
        self._projectiles: List[ProjectileState] = []
        self._director_x = 50.0
        self._director_y = 50.0
        self._engagement = EngagementInfo()
        self._match_over = False
        self._match_over_cooldown = 0.0
        self._winner_zh = ""
        self._winner_en = ""
        self.reset_match(increment_match=True)

    def _alloc_id(self) -> int:
        oid = self._next_id
        self._next_id += 1
        return oid

    def set_rules(self, rules: MatchRules) -> None:
        self._rules = rules.model_copy(deep=True)

    def reset_match(self, increment_match: bool = True) -> None:
        if increment_match:
            self._match_number += 1
        self._rng = random.Random(self._base_seed + self._match_number * 97)
        self._next_id = 1
        self._tick = 0
        self._elapsed_s = 0.0
        self._units.clear()
        self._buildings.clear()
        self._projectiles.clear()
        self._match_over = False
        self._match_over_cooldown = 0.0
        self._winner_zh = ""
        self._winner_en = ""

        self._players = {
            "self": _SimPlayer(
                slot=0,
                id="self",
                name_zh="我方·苏俄",
                name_en="Soviet (AI)",
                faction_zh="苏俄",
                faction_en="Soviet",
                color_name_zh="红",
                color_name_en="Red",
                color_hex="#ef4444",
                base_x=50.0,
                base_y=78.0,
                is_self=True,
                cash=15000.0,
            ),
            "enemy1": _SimPlayer(
                slot=1,
                id="enemy1",
                name_zh="敌1·韩国",
                name_en="Enemy 1 · Korea",
                faction_zh="韩国",
                faction_en="Korea",
                color_name_zh="黄",
                color_name_en="Yellow",
                color_hex="#eab308",
                base_x=18.0,
                base_y=20.0,
                cash=9500.0,
            ),
            "enemy2": _SimPlayer(
                slot=2,
                id="enemy2",
                name_zh="敌2·法国",
                name_en="Enemy 2 · France",
                faction_zh="法国",
                faction_en="France",
                color_name_zh="橙",
                color_name_en="Orange",
                color_hex="#f97316",
                base_x=42.0,
                base_y=15.0,
                cash=9500.0,
            ),
            "enemy3": _SimPlayer(
                slot=3,
                id="enemy3",
                name_zh="敌3·德国",
                name_en="Enemy 3 · Germany",
                faction_zh="德国",
                faction_en="Germany",
                color_name_zh="蓝",
                color_name_en="Blue",
                color_hex="#3b82f6",
                base_x=66.0,
                base_y=16.0,
                cash=9500.0,
            ),
            "enemy4": _SimPlayer(
                slot=4,
                id="enemy4",
                name_zh="敌4·英国",
                name_en="Enemy 4 · UK",
                faction_zh="英国",
                faction_en="UK",
                color_name_zh="绿",
                color_name_en="Green",
                color_hex="#22c55e",
                base_x=84.0,
                base_y=24.0,
                cash=9500.0,
            ),
        }

        # Seed Soviet base (bottom center)
        self._spawn_building("self", "NACNST", 50.0, 82.0)
        self._spawn_building("self", "NAPOWR", 43.0, 84.0)
        self._spawn_building("self", "NAPOWR", 57.0, 84.0)
        self._spawn_building("self", "NAREFN", 38.0, 78.0)
        self._spawn_building("self", "NAREFN", 62.0, 78.0)
        self._spawn_building("self", "NAWEAP", 48.0, 73.0)
        self._spawn_building("self", "NAWEAP", 55.0, 73.0)
        self._spawn_building("self", "NATECH", 50.0, 88.0)
        self._spawn_building("self", "TESLA", 42.0, 68.0)
        self._spawn_building("self", "TESLA", 58.0, 68.0)

        # Initial Soviet forces
        self._spawn_unit("self", "HARV", 36.0, 76.0)
        self._spawn_unit("self", "HARV", 64.0, 76.0)
        for i in range(4):
            self._spawn_unit("self", "APOC", 44.0 + i * 3.8, 63.0)
        for i in range(4):
            self._spawn_unit("self", "HTNK", 42.0 + i * 4.5, 59.0)
        self._spawn_unit("self", "FLAK", 47.0, 61.0)
        self._spawn_unit("self", "FLAK", 53.0, 61.0)

        # Seed 4 Allied enemy bases across top arc
        for pid in ("enemy1", "enemy2", "enemy3", "enemy4"):
            p = self._players[pid]
            bx, by = p.base_x, p.base_y
            self._spawn_building(pid, "GACNST", bx, by - 2.5)
            self._spawn_building(pid, "GAPOWR", bx - 5.0, by - 1.0)
            self._spawn_building(pid, "GAREFN", bx + 5.2, by - 0.5)
            self._spawn_building(pid, "GAWEAP", bx, by + 3.5)
            self._spawn_building(pid, "PRISM", bx - 3.5, by + 7.2)
            self._spawn_building(pid, "PATRIOT", bx + 3.5, by + 7.0)
            self._spawn_unit(pid, "CMIN", bx + 6.5, by + 1.0)
            self._spawn_unit(pid, "MTNK", bx - 2.0, by + 11.0)
            self._spawn_unit(pid, "MTNK", bx + 2.0, by + 11.0)
            self._spawn_unit(pid, "ROCK", bx - 1.0, by + 13.0)
            self._spawn_unit(pid, "ROCK", bx + 1.5, by + 13.0)
            self._spawn_unit(pid, "MIRG", bx, by + 9.5)

        self._director_x = 50.0
        self._director_y = 56.0
        self._engagement = EngagementInfo(
            active=False,
            in_camera=True,
            headline_zh="开局整备 · 装甲集结",
            headline_en="Opening Deployment · Armor Rallying",
            matchup_zh="苏俄装甲集群 对 4家盟军防线",
            matchup_en="Soviet Armor Column vs 4 Allied Forces",
            target_zh="前线推进中",
            target_en="Advancing to Frontline",
            focus_x=50.0,
            focus_y=56.0,
        )

    def _spawn_unit(self, owner: str, code: str, x: float, y: float) -> _SimUnit:
        spec = UNIT_SPECS[code]
        u = _SimUnit(
            id=self._alloc_id(),
            code=code,
            owner=owner,
            x=max(2.0, min(98.0, x)),
            y=max(2.0, min(98.0, y)),
            hp=spec.max_hp,
        )
        self._units[u.id] = u
        return u

    def _spawn_building(self, owner: str, code: str, x: float, y: float) -> _SimBuilding:
        spec = BUILDING_SPECS[code]
        b = _SimBuilding(
            id=self._alloc_id(),
            code=code,
            owner=owner,
            x=max(3.0, min(97.0, x)),
            y=max(3.0, min(97.0, y)),
            hp=spec[4],
        )
        self._buildings[b.id] = b
        return b

    def apply_commands(self, commands: List[GameCommand]) -> int:
        accepted = 0
        me = self._players["self"]
        for cmd in commands:
            if cmd.kind == "order_units":
                for uid in cmd.unit_ids:
                    u = self._units.get(uid)
                    if not u or u.owner != "self":
                        continue
                    u.order = cmd.order or "attack_move"
                    u.target_id = cmd.target_id
                    u.dest_x = cmd.target_x
                    u.dest_y = cmd.target_y
                    u.retreating = False
                    accepted += 1
            elif cmd.kind == "retreat_units":
                for uid in cmd.unit_ids:
                    u = self._units.get(uid)
                    if not u or u.owner != "self":
                        continue
                    u.order = "retreat"
                    u.target_id = None
                    u.dest_x = cmd.target_x if cmd.target_x is not None else me.base_x
                    u.dest_y = cmd.target_y if cmd.target_y is not None else me.base_y - 4.0
                    u.retreating = True
                    accepted += 1
            elif cmd.kind == "queue_production":
                code = (cmd.item_code or "").upper()
                if code in UNIT_SPECS:
                    qty = max(1, min(5, int(cmd.quantity)))
                    for _ in range(qty):
                        if len(me.queue) < 8:
                            me.queue.append(code)
                            accepted += 1
                elif code in BUILDING_SPECS:
                    spec = BUILDING_SPECS[code]
                    if me.cash >= spec[3]:
                        me.cash -= spec[3]
                        bx = me.base_x + self._rng.uniform(-14.0, 14.0)
                        by = me.base_y + self._rng.uniform(-9.0, 6.0)
                        self._spawn_building("self", code, bx, by)
                        accepted += 1
            elif cmd.kind == "focus_camera":
                if cmd.target_x is not None and cmd.target_y is not None:
                    self._director_x = self._director_x * 0.72 + cmd.target_x * 0.28
                    self._director_y = self._director_y * 0.72 + cmd.target_y * 0.28
                    accepted += 1
            elif cmd.kind == "apply_rules":
                if cmd.payload:
                    merged = self._rules.model_dump()
                    merged.update(cmd.payload)
                    self._rules = MatchRules(**merged)
                    accepted += 1
        return accepted

    def _dist(self, x1: float, y1: float, x2: float, y2: float) -> float:
        return math.hypot(x2 - x1, y2 - y1)

    def _find_target_pos(self, target_id: Optional[int]) -> Optional[Tuple[float, float, str]]:
        if target_id is None:
            return None
        if target_id in self._units:
            u = self._units[target_id]
            return u.x, u.y, u.owner
        if target_id in self._buildings:
            b = self._buildings[target_id]
            return b.x, b.y, b.owner
        return None

    def _damage_target(self, attacker_owner: str, target_id: int, dmg: float) -> bool:
        if target_id in self._units:
            tu = self._units[target_id]
            tu.hp -= dmg
            if tu.hp <= 0:
                del self._units[target_id]
                self._players[tu.owner].losses += 1
                self._players[attacker_owner].kills += 1
                return True
            return False
        if target_id in self._buildings:
            tb = self._buildings[target_id]
            tb.hp -= dmg
            if tb.hp <= 0:
                del self._buildings[target_id]
                self._players[tb.owner].losses += 1
                self._players[attacker_owner].kills += 1
                return True
        return False

    def step(self, dt: float) -> None:
        dt = max(0.01, min(0.25, dt)) * self._rules.game_speed
        if self._match_over:
            if self._rules.auto_rematch:
                self._match_over_cooldown += dt
                if self._match_over_cooldown >= 6.0:
                    self.reset_match(increment_match=True)
            return

        self._tick += 1
        self._elapsed_s += dt

        # Decay projectiles
        next_proj: List[ProjectileState] = []
        for pr in self._projectiles:
            nt = pr.ttl - dt
            if nt > 0:
                pr.ttl = nt
                next_proj.append(pr)
        self._projectiles = next_proj[-80:]

        # Economy & production
        self._step_economy_and_production(dt)
        # Enemy AI simple attack waves
        self._step_enemy_ai()
        # Unit movement, repair & combat
        best_engagement = self._step_units_and_combat(dt)
        if best_engagement is not None:
            self._engagement = best_engagement
        else:
            self._engagement.active = False

        # Check player eliminations
        for pid, p in self._players.items():
            if not p.alive:
                continue
            has_b = any(b.owner == pid for b in self._buildings.values())
            has_u = any(u.owner == pid for u in self._units.values())
            if not has_b and not has_u:
                p.alive = False

        me_alive = self._players["self"].alive
        enemies_alive = [p for pid, p in self._players.items() if pid != "self" and p.alive]
        if not me_alive:
            self._match_over = True
            self._winner_zh = "盟军联军获胜"
            self._winner_en = "Allied Coalition Victory"
        elif not enemies_alive:
            self._match_over = True
            self._winner_zh = "我方·苏俄 1v4 大获全胜！"
            self._winner_en = "Soviet AI 1v4 Victory!"

    def _step_economy_and_production(self, dt: float) -> None:
        for pid, p in self._players.items():
            if not p.alive:
                continue
            refs = [b for b in self._buildings.values() if b.owner == pid and BUILDING_SPECS[b.code][2] == "refinery"]
            harvs = [u for u in self._units.values() if u.owner == pid and UNIT_SPECS[u.code].category == "harvester"]
            # Passive ore income proportional to refineries + harvesters
            income_per_s = 120.0 + len(refs) * 165.0 + len(harvs) * 185.0
            p.cash += income_per_s * dt

            if pid == "self" and not self._rules.fair_mode and p.cash < self._rules.cash_floor:
                p.cash = float(self._rules.cash_floor)

            # Production from war factories
            factories = [b for b in self._buildings.values() if b.owner == pid and BUILDING_SPECS[b.code][2] == "factory"]
            if not factories:
                continue
            own_count = sum(1 for u in self._units.values() if u.owner == pid)
            cap = 32 if pid == "self" else 14
            if own_count >= cap:
                continue

            if pid != "self" and not p.queue:
                # Enemy auto-production roster
                choice = self._rng.choices(["MTNK", "ROCK", "MIRG", "CMIN"], weights=[40, 35, 20, 5])[0]
                if choice == "CMIN" and len(harvs) >= 2:
                    choice = "MTNK"
                p.queue.append(choice)

            if p.queue:
                mult = self._rules.prod_multiplier if (pid == "self" and not self._rules.fair_mode) else 1.0
                p.prod_timer += dt * (1.0 + 0.35 * (len(factories) - 1)) * mult
                next_code = p.queue[0]
                spec = UNIT_SPECS[next_code]
                build_time = max(1.6, spec.cost / 420.0)
                if p.prod_timer >= build_time and p.cash >= spec.cost:
                    p.cash -= spec.cost
                    p.prod_timer = 0.0
                    p.queue.pop(0)
                    fac = self._rng.choice(factories)
                    jitter_x = self._rng.uniform(-4.0, 4.0)
                    jitter_y = -4.0 if pid == "self" else 4.0
                    self._spawn_unit(pid, next_code, fac.x + jitter_x, fac.y + jitter_y)

    def _step_enemy_ai(self) -> None:
        if self._tick % 10 != 0:
            return
        self_units = [u for u in self._units.values() if u.owner == "self"]
        self_buildings = [b for b in self._buildings.values() if b.owner == "self"]
        if not self_units and not self_buildings:
            return
        for u in self._units.values():
            if u.owner == "self":
                continue
            spec = UNIT_SPECS[u.code]
            if spec.category == "harvester":
                continue
            if u.target_id is not None and self._find_target_pos(u.target_id) is not None:
                continue
            # Pick nearest Soviet unit or building
            best_id: Optional[int] = None
            best_d = 9999.0
            for su in self_units:
                d = self._dist(u.x, u.y, su.x, su.y)
                if d < best_d:
                    best_d = d
                    best_id = su.id
            if best_d > 30.0 and self_buildings:
                for sb in self_buildings:
                    d = self._dist(u.x, u.y, sb.x, sb.y)
                    if d < best_d:
                        best_d = d
                        best_id = sb.id
            u.target_id = best_id

    def _step_units_and_combat(self, dt: float) -> Optional[EngagementInfo]:
        engagement_best: Optional[EngagementInfo] = None
        best_score = -1.0

        # Defense turrets fire
        for b in list(self._buildings.values()):
            spec = BUILDING_SPECS[b.code]
            rng, dmg, cd, pkind, pcol = spec[5], spec[6], spec[7], spec[8], spec[9]
            if rng <= 0:
                continue
            b.cooldown_left = max(0.0, b.cooldown_left - dt)
            if b.cooldown_left > 0:
                continue
            # Find nearest enemy unit in range
            target_u: Optional[_SimUnit] = None
            best_d = rng
            for u in self._units.values():
                if (u.owner == "self") == (b.owner == "self"):
                    continue
                d = self._dist(b.x, b.y, u.x, u.y)
                if d <= best_d:
                    best_d = d
                    target_u = u
            if target_u is not None:
                b.cooldown_left = cd
                self._projectiles.append(
                    ProjectileState(x1=b.x, y1=b.y, x2=target_u.x, y2=target_u.y, color=pcol, kind=pkind, ttl=0.22)
                )
                self._damage_target(b.owner, target_u.id, dmg)

        # Units move, repair, & fire
        for uid in list(self._units.keys()):
            u = self._units.get(uid)
            if u is None:
                continue
            spec = UNIT_SPECS[u.code]
            u.cooldown_left = max(0.0, u.cooldown_left - dt)

            # Harvesters gently orbit near own base & heal slightly
            if spec.category == "harvester":
                p = self._players[u.owner]
                u.harvest_timer += dt
                target_x = p.base_x + math.cos(u.harvest_timer * 0.6 + u.id) * 9.0
                target_y = p.base_y + math.sin(u.harvest_timer * 0.6 + u.id) * 5.0
                d = self._dist(u.x, u.y, target_x, target_y)
                if d > 0.5:
                    step = min(d, spec.speed * dt * 0.7)
                    u.x += (target_x - u.x) / d * step
                    u.y += (target_y - u.y) / d * step
                continue

            # Repair near own war factory when retreating
            if u.retreating:
                p = self._players[u.owner]
                if self._dist(u.x, u.y, p.base_x, p.base_y) < 16.0:
                    u.hp = min(spec.max_hp, u.hp + spec.max_hp * 0.14 * dt)
                    if u.hp >= spec.max_hp * 0.78:
                        u.retreating = False
                        u.order = "attack_move"

            # Validate target
            tpos = self._find_target_pos(u.target_id)
            if tpos is not None and (tpos[2] == "self") == (u.owner == "self"):
                u.target_id = None
                tpos = None

            # Auto-acquire opportunistic nearby enemy when not retreating
            if tpos is None and not u.retreating:
                best_tid: Optional[int] = None
                best_d = 22.0
                for other in self._units.values():
                    if (other.owner == "self") == (u.owner == "self"):
                        continue
                    d = self._dist(u.x, u.y, other.x, other.y)
                    if d < best_d:
                        best_d = d
                        best_tid = other.id
                if best_tid is None:
                    for ob in self._buildings.values():
                        if (ob.owner == "self") == (u.owner == "self"):
                            continue
                        d = self._dist(u.x, u.y, ob.x, ob.y)
                        if d < best_d:
                            best_d = d
                            best_tid = ob.id
                if best_tid is not None:
                    u.target_id = best_tid
                    tpos = self._find_target_pos(best_tid)

            # Fire if in range
            if tpos is not None and not u.retreating:
                tx, ty, towner = tpos
                d = self._dist(u.x, u.y, tx, ty)
                if d <= spec.attack_range:
                    if u.cooldown_left <= 0 and u.target_id is not None:
                        u.cooldown_left = spec.cooldown
                        self._projectiles.append(
                            ProjectileState(
                                x1=u.x,
                                y1=u.y,
                                x2=tx,
                                y2=ty,
                                color=spec.proj_color,
                                kind=spec.proj_kind,
                                ttl=0.22,
                            )
                        )
                        if u.owner == "self":
                            score = spec.cost + (300.0 if u.target_id in self._units else 150.0)
                            if score > best_score:
                                best_score = score
                                ep = self._players[towner]
                                if u.target_id in self._units:
                                    tu_spec = UNIT_SPECS[self._units[u.target_id].code]
                                    def_zh = f"{ep.faction_zh}·{tu_spec.name_zh}"
                                    def_en = f"{ep.faction_en} · {tu_spec.name_en}"
                                    tgt_zh = tu_spec.name_zh
                                    tgt_en = tu_spec.name_en
                                else:
                                    tb_spec = BUILDING_SPECS[self._buildings[u.target_id].code]
                                    def_zh = f"{ep.faction_zh}·{tb_spec[0]}"
                                    def_en = f"{ep.faction_en} · {tb_spec[1]}"
                                    tgt_zh = tb_spec[0]
                                    tgt_en = tb_spec[1]
                                engagement_best = EngagementInfo(
                                    active=True,
                                    in_camera=True,
                                    headline_zh="镜头内 · 双方对射",
                                    headline_en="In Camera · Active Firefight",
                                    matchup_zh=f"我方·{spec.name_zh} 对 {def_zh}",
                                    matchup_en=f"Soviet {spec.name_en} vs {def_en}",
                                    target_zh=tgt_zh,
                                    target_en=tgt_en,
                                    focus_x=(u.x + tx) * 0.5,
                                    focus_y=(u.y + ty) * 0.5,
                                )
                        self._damage_target(u.owner, u.target_id, spec.damage)
                    continue

                # Move closer to target
                move_d = min(d - spec.attack_range * 0.85, spec.speed * dt)
                if move_d > 0 and d > 0.01:
                    u.x = max(2.0, min(98.0, u.x + (tx - u.x) / d * move_d))
                    u.y = max(2.0, min(98.0, u.y + (ty - u.y) / d * move_d))
                continue

            # Otherwise move toward destination
            if u.dest_x is not None and u.dest_y is not None:
                d = self._dist(u.x, u.y, u.dest_x, u.dest_y)
                if d > 1.5:
                    step = min(d, spec.speed * dt)
                    u.x = max(2.0, min(98.0, u.x + (u.dest_x - u.x) / d * step))
                    u.y = max(2.0, min(98.0, u.y + (u.dest_y - u.y) / d * step))

        return engagement_best

    def snapshot(self) -> GameSnapshot:
        me = self._players["self"]
        own_units: List[UnitState] = []
        vis_enemies: List[UnitState] = []
        armor_count = 0
        harvesters = 0

        for u in self._units.values():
            spec = UNIT_SPECS[u.code]
            p = self._players[u.owner]
            st = UnitState(
                id=u.id,
                code=u.code,
                name_zh=spec.name_zh,
                name_en=spec.name_en,
                owner=u.owner,
                owner_zh=p.faction_zh,
                owner_en=p.faction_en,
                color=p.color_hex,
                category=spec.category,  # type: ignore[arg-type]
                x=round(u.x, 2),
                y=round(u.y, 2),
                hp=round(u.hp, 1),
                max_hp=spec.max_hp,
                is_self=(u.owner == "self"),
                target_id=u.target_id,
                retreating=u.retreating,
            )
            if u.owner == "self":
                own_units.append(st)
                if spec.category == "armor":
                    armor_count += 1
                elif spec.category == "harvester":
                    harvesters += 1
            else:
                vis_enemies.append(st)

        own_buildings: List[BuildingState] = []
        enemy_buildings: List[BuildingState] = []
        refineries = 0
        power_provided = 0
        power_used = 0

        for b in self._buildings.values():
            spec = BUILDING_SPECS[b.code]
            p = self._players[b.owner]
            bst = BuildingState(
                id=b.id,
                code=b.code,
                name_zh=spec[0],
                name_en=spec[1],
                owner=b.owner,
                color=p.color_hex,
                category=spec[2],  # type: ignore[arg-type]
                x=round(b.x, 2),
                y=round(b.y, 2),
                hp=round(b.hp, 1),
                max_hp=spec[4],
                is_self=(b.owner == "self"),
            )
            if b.owner == "self":
                own_buildings.append(bst)
                if spec[2] == "refinery":
                    refineries += 1
                if spec[2] == "power":
                    power_provided += 150
                else:
                    power_used += 35
            else:
                enemy_buildings.append(bst)

        players_out = [
            PlayerStatus(
                slot=p.slot,
                id=p.id,
                name_zh=p.name_zh,
                name_en=p.name_en,
                faction_zh=p.faction_zh,
                faction_en=p.faction_en,
                color_name_zh=p.color_name_zh,
                color_name_en=p.color_name_en,
                color_hex=p.color_hex,
                alive=p.alive,
                is_self=p.is_self,
                losses=p.losses,
                kills=p.kills,
            )
            for p in self._players.values()
        ]
        enemy_losses = sum(p.losses for pid, p in self._players.items() if pid != "self")

        return GameSnapshot(
            game="red_alert_2",
            adapter=self.adapter_name,
            match_number=self._match_number,
            map_name="Rekoool fast (2-6)",
            mode_label_zh="1 对 4",
            mode_label_en="1 vs 4",
            tick=self._tick,
            elapsed_s=round(self._elapsed_s, 1),
            fog_safe=True,
            cash=int(me.cash),
            power_provided=power_provided,
            power_used=power_used,
            refineries=refineries,
            harvesters=harvesters,
            armor_count=armor_count,
            losses_own=me.losses,
            losses_enemy=enemy_losses,
            match_over=self._match_over,
            winner_zh=self._winner_zh,
            winner_en=self._winner_en,
            director_x=round(self._director_x, 2),
            director_y=round(self._director_y, 2),
            players=players_out,
            own_units=own_units,
            own_buildings=own_buildings,
            visible_enemies=vis_enemies,
            visible_enemy_buildings=enemy_buildings,
            projectiles=list(self._projectiles),
            engagement=self._engagement.model_copy(deep=True),
            rules=self._rules.model_copy(deep=True),
        )
