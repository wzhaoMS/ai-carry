from __future__ import annotations

from typing import List

from ai_carry.adapters.ra2_web import RA2WebAdapter
from ai_carry.adapters.sim_ra2 import SimRA2Adapter
from ai_carry.brain.fast_loop import FastTacticalController
from ai_carry.core.models import (
    BuildingState,
    EngagementInfo,
    GameCommand,
    GameSnapshot,
    MatchRules,
    TacticId,
    UnitState,
)


def _make_unit(
    uid: int,
    *,
    code: str = "APOC",
    owner: str = "self",
    category: str = "armor",
    x: float = 50.0,
    y: float = 60.0,
    hp: float = 800.0,
    max_hp: float = 800.0,
    is_self: bool = True,
    retreating: bool = False,
) -> UnitState:
    return UnitState(
        id=uid,
        code=code,
        name_zh=code,
        name_en=code,
        owner=owner,
        category=category,  # type: ignore[arg-type]
        x=x,
        y=y,
        hp=hp,
        max_hp=max_hp,
        is_self=is_self,
        retreating=retreating,
    )


def _make_building(
    bid: int,
    *,
    code: str = "PRISM",
    owner: str = "enemy1",
    category: str = "defense",
    x: float = 50.0,
    y: float = 20.0,
    hp: float = 650.0,
    max_hp: float = 650.0,
    is_self: bool = False,
) -> BuildingState:
    return BuildingState(
        id=bid,
        code=code,
        name_zh=code,
        name_en=code,
        owner=owner,
        category=category,  # type: ignore[arg-type]
        x=x,
        y=y,
        hp=hp,
        max_hp=max_hp,
        is_self=is_self,
    )


def _base_snapshot(**overrides) -> GameSnapshot:
    defaults = dict(
        tick=20,
        cash=3000,
        power_provided=300,
        power_used=180,
        refineries=2,
        harvesters=2,
        own_buildings=[
            _make_building(1, code="NACNST", owner="self", category="conyard", x=50.0, y=82.0, hp=1600, max_hp=1600, is_self=True),
        ],
        own_units=[
            _make_unit(10, code="APOC", x=50.0, y=55.0, hp=800, max_hp=800),
            _make_unit(11, code="HTNK", x=52.0, y=55.0, hp=420, max_hp=420),
        ],
        visible_enemies=[],
        visible_enemy_buildings=[],
        engagement=EngagementInfo(active=False),
    )
    defaults.update(overrides)
    return GameSnapshot(**defaults)


# ---------------------------------------------------------------------------
# SimRA2Adapter tests
# ---------------------------------------------------------------------------


def test_sim_ra2_initializes_1v4_factions_and_forces() -> None:
    sim = SimRA2Adapter(seed=42)
    snap = sim.snapshot()

    assert snap.match_number == 1
    assert snap.match_over is False
    assert len(snap.players) == 5

    factions = {p.id: (p.faction_en, p.is_self, p.alive) for p in snap.players}
    assert factions == {
        "self": ("Soviet", True, True),
        "enemy1": ("Korea", False, True),
        "enemy2": ("France", False, True),
        "enemy3": ("Germany", False, True),
        "enemy4": ("UK", False, True),
    }

    assert snap.refineries == 2
    assert snap.harvesters == 2
    assert snap.armor_count >= 10
    enemy_owners_with_buildings = {b.owner for b in snap.visible_enemy_buildings}
    assert enemy_owners_with_buildings == {"enemy1", "enemy2", "enemy3", "enemy4"}


def test_sim_ra2_fair_mode_disables_cash_floor_and_prod_multiplier() -> None:
    # 1. Verify cash floor enforcement difference
    sim_fair = SimRA2Adapter(seed=101)
    sim_fair.set_rules(MatchRules(fair_mode=True, cash_floor=8000, prod_multiplier=3.0))
    sim_fair._players["self"].cash = 500.0
    sim_fair.step(0.1)
    assert sim_fair.snapshot().cash < 1000  # Only natural ore income (~82), no jump to 8000

    sim_boost = SimRA2Adapter(seed=101)
    sim_boost.set_rules(MatchRules(fair_mode=False, cash_floor=8000, prod_multiplier=3.0))
    sim_boost._players["self"].cash = 500.0
    sim_boost.step(0.1)
    assert sim_boost.snapshot().cash == 8000

    # 2. Verify prod_multiplier speeds up unit production only when fair_mode=False
    sim_fair_p = SimRA2Adapter(seed=102)
    sim_fair_p.set_rules(MatchRules(fair_mode=True, cash_floor=0, prod_multiplier=3.0))
    sim_boost_p = SimRA2Adapter(seed=102)
    sim_boost_p.set_rules(MatchRules(fair_mode=False, cash_floor=6000, prod_multiplier=3.0))

    initial_fair_units = len(sim_fair_p.snapshot().own_units)
    initial_boost_units = len(sim_boost_p.snapshot().own_units)
    sim_fair_p.apply_commands([GameCommand(kind="queue_production", item_code="HTNK", quantity=2)])
    sim_boost_p.apply_commands([GameCommand(kind="queue_production", item_code="HTNK", quantity=2)])

    # Advance 0.8s (4 steps * 0.2s): boosted (3x * 1.35 * 0.8 = 3.24 >= 2.14s) finishes HTNK; fair (1.08 < 2.14s) does not
    for _ in range(4):
        sim_fair_p.step(0.2)
        sim_boost_p.step(0.2)

    assert len(sim_boost_p.snapshot().own_units) > initial_boost_units
    assert len(sim_fair_p.snapshot().own_units) == initial_fair_units


def test_sim_ra2_combat_produces_projectiles_damage_kills_and_losses() -> None:
    sim = SimRA2Adapter(seed=7)
    # Place a fresh Soviet Apocalypse directly facing an Allied Grizzly in weapon range
    apoc = sim._spawn_unit("self", "APOC", 50.0, 50.0)
    grizzly = sim._spawn_unit("enemy2", "MTNK", 50.0, 44.0)
    sim.apply_commands([GameCommand(kind="order_units", unit_ids=[apoc.id], order="attack", target_id=grizzly.id)])

    saw_projectile = False
    saw_damage = False
    initial_hp = grizzly.hp

    for _ in range(45):
        sim.step(0.2)
        snap = sim.snapshot()
        if snap.projectiles:
            saw_projectile = True
        if grizzly.id in sim._units and sim._units[grizzly.id].hp < initial_hp:
            saw_damage = True
        if grizzly.id not in sim._units:
            break

    snap = sim.snapshot()
    assert saw_projectile is True
    assert saw_damage is True
    assert grizzly.id not in sim._units
    assert snap.losses_enemy >= 1
    self_player = next(p for p in snap.players if p.id == "self")
    enemy2_player = next(p for p in snap.players if p.id == "enemy2")
    assert self_player.kills >= 1
    assert enemy2_player.losses >= 1


def test_sim_ra2_eliminates_faction_and_resets_match_cleanly() -> None:
    sim = SimRA2Adapter(seed=99)

    # Destroy all units and buildings belonging to enemy1 (Korea) via _damage_target
    e1_unit_ids = [uid for uid, u in list(sim._units.items()) if u.owner == "enemy1"]
    e1_bldg_ids = [bid for bid, b in list(sim._buildings.items()) if b.owner == "enemy1"]
    for uid in e1_unit_ids:
        sim._damage_target("self", uid, 99999.0)
    for bid in e1_bldg_ids:
        sim._damage_target("self", bid, 99999.0)

    sim.step(0.1)
    snap = sim.snapshot()
    players_by_id = {p.id: p for p in snap.players}
    assert players_by_id["enemy1"].alive is False
    assert players_by_id["enemy2"].alive is True
    assert snap.match_over is False

    # Eliminate remaining enemies -> Soviet wins
    for pid in ("enemy2", "enemy3", "enemy4"):
        for uid in [uid for uid, u in list(sim._units.items()) if u.owner == pid]:
            sim._damage_target("self", uid, 99999.0)
        for bid in [bid for bid, b in list(sim._buildings.items()) if b.owner == pid]:
            sim._damage_target("self", bid, 99999.0)

    sim.step(0.1)
    win_snap = sim.snapshot()
    assert win_snap.match_over is True
    assert "Soviet" in win_snap.winner_en
    assert "苏俄" in win_snap.winner_zh

    # Reset match cleanly
    sim.reset_match(increment_match=True)
    reset_snap = sim.snapshot()
    assert reset_snap.match_number == 2
    assert reset_snap.tick == 0
    assert reset_snap.elapsed_s == 0.0
    assert reset_snap.match_over is False
    assert reset_snap.winner_en == ""
    assert reset_snap.losses_own == 0
    assert reset_snap.losses_enemy == 0
    assert all(p.alive and p.losses == 0 and p.kills == 0 for p in reset_snap.players)


# ---------------------------------------------------------------------------
# FastTacticalController tests
# ---------------------------------------------------------------------------


def _find_cmds(cmds: List[GameCommand], kind: str) -> List[GameCommand]:
    return [c for c in cmds if c.kind == kind]


def test_fast_loop_focus_turrets_targets_enemy_defense_buildings() -> None:
    ctrl = FastTacticalController()
    snap = _base_snapshot(
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=48.0, is_self=False),
        ],
        visible_enemy_buildings=[
            _make_building(301, code="GACNST", owner="enemy1", category="conyard", x=50.0, y=42.0),
            _make_building(302, code="PRISM", owner="enemy1", category="defense", x=54.0, y=44.0),
        ],
    )
    cmds = ctrl.plan_tick(snap, TacticId.FOCUS_TURRETS)
    orders = _find_cmds(cmds, "order_units")
    assert len(orders) == 1
    assert orders[0].order == "attack"
    assert orders[0].target_id == 302


def test_fast_loop_raid_economy_prioritizes_harvesters_then_refineries() -> None:
    ctrl = FastTacticalController()
    snap_with_harv = _base_snapshot(
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=48.0, is_self=False),
            _make_unit(202, code="CMIN", owner="enemy1", category="harvester", x=60.0, y=35.0, is_self=False),
        ],
        visible_enemy_buildings=[
            _make_building(301, code="GAREFN", owner="enemy1", category="refinery", x=58.0, y=30.0),
        ],
    )
    orders = _find_cmds(ctrl.plan_tick(snap_with_harv, TacticId.RAID_ECONOMY), "order_units")
    assert len(orders) == 1
    assert orders[0].target_id == 202

    # When no enemy harvesters are visible, target refineries/power
    ctrl2 = FastTacticalController()
    snap_no_harv = _base_snapshot(
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=48.0, is_self=False),
        ],
        visible_enemy_buildings=[
            _make_building(301, code="PRISM", owner="enemy1", category="defense", x=50.0, y=40.0),
            _make_building(302, code="GAREFN", owner="enemy1", category="refinery", x=58.0, y=32.0),
        ],
    )
    orders2 = _find_cmds(ctrl2.plan_tick(snap_no_harv, TacticId.RAID_ECONOMY), "order_units")
    assert len(orders2) == 1
    assert orders2[0].target_id == 302


def test_fast_loop_all_out_attack_targets_conyard_and_war_factory() -> None:
    ctrl = FastTacticalController()
    snap = _base_snapshot(
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy2", category="armor", x=50.0, y=48.0, is_self=False),
        ],
        visible_enemy_buildings=[
            _make_building(301, code="PRISM", owner="enemy2", category="defense", x=50.0, y=40.0),
            _make_building(302, code="GAWEAP", owner="enemy2", category="factory", x=48.0, y=28.0),
            _make_building(303, code="GACNST", owner="enemy2", category="conyard", x=48.0, y=20.0),
        ],
    )
    orders = _find_cmds(ctrl.plan_tick(snap, TacticId.ALL_OUT_ATTACK), "order_units")
    assert len(orders) == 1
    assert orders[0].order == "attack"
    assert orders[0].target_id == 302  # nearest among conyard/factory


def test_fast_loop_retreats_wounded_heavy_armor_only() -> None:
    ctrl = FastTacticalController()
    snap = _base_snapshot(
        own_units=[
            _make_unit(10, code="APOC", hp=200.0, max_hp=800.0),   # 25% HP, heavy -> retreat
            _make_unit(11, code="HTNK", hp=120.0, max_hp=420.0),   # 28.6% HP -> stay fighting
            _make_unit(12, code="FLAK", hp=40.0, max_hp=240.0),    # light (max_hp < 350) -> do not retreat
            _make_unit(13, code="APOC", hp=100.0, max_hp=800.0, retreating=True),  # already retreating
        ],
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=45.0, is_self=False),
        ],
    )
    cmds = ctrl.plan_tick(snap, TacticId.FRONTLINE_FOCUS)

    retreats = _find_cmds(cmds, "retreat_units")
    assert len(retreats) == 1
    assert retreats[0].unit_ids == [10]
    assert retreats[0].target_x == 50.0
    assert retreats[0].target_y == 78.0  # base_y (82) - 4

    orders = _find_cmds(cmds, "order_units")
    assert len(orders) == 1
    assert set(orders[0].unit_ids) == {11, 12}


def test_fast_loop_builds_power_on_low_power_and_flak_against_heavy_air() -> None:
    ctrl = FastTacticalController()
    snap = _base_snapshot(
        cash=2000,
        power_provided=150,
        power_used=140,  # 150 < 140 + 40 -> low power
        visible_enemies=[
            _make_unit(201, code="ROCK", owner="enemy1", category="air", x=45.0, y=30.0, is_self=False),
            _make_unit(202, code="ROCK", owner="enemy1", category="air", x=48.0, y=30.0, is_self=False),
            _make_unit(203, code="ROCK", owner="enemy1", category="air", x=52.0, y=30.0, is_self=False),
            _make_unit(204, code="ROCK", owner="enemy2", category="air", x=55.0, y=30.0, is_self=False),
        ],
    )
    cmds = ctrl.plan_tick(snap, TacticId.FRONTLINE_FOCUS, production_focus="apocalypse")
    queued_codes = [c.item_code for c in _find_cmds(cmds, "queue_production")]

    assert "NAPOWR" in queued_codes
    assert "FLAK" in queued_codes
    assert "APOC" in queued_codes


def test_fast_loop_camera_tracks_active_engagement_or_spearhead() -> None:
    ctrl = FastTacticalController()
    engaged_snap = _base_snapshot(
        engagement=EngagementInfo(active=True, focus_x=33.5, focus_y=27.25),
    )
    cam_cmds = _find_cmds(ctrl.plan_tick(engaged_snap, TacticId.FRONTLINE_FOCUS), "focus_camera")
    assert len(cam_cmds) == 1
    assert cam_cmds[0].target_x == 33.5
    assert cam_cmds[0].target_y == 27.25

    # When no active engagement, camera follows furthest-north combat spearhead
    ctrl2 = FastTacticalController()
    idle_snap = _base_snapshot(
        own_units=[
            _make_unit(10, code="APOC", x=40.0, y=60.0),
            _make_unit(11, code="HTNK", x=62.0, y=34.0),  # furthest north
            _make_unit(12, code="HARV", category="harvester", x=20.0, y=10.0),  # ignored harvester
        ],
        engagement=EngagementInfo(active=False),
    )
    cam_cmds2 = _find_cmds(ctrl2.plan_tick(idle_snap, TacticId.FRONTLINE_FOCUS), "focus_camera")
    assert len(cam_cmds2) == 1
    assert cam_cmds2[0].target_x == 62.0
    assert cam_cmds2[0].target_y == 34.0


def test_fast_loop_returns_no_commands_when_match_over() -> None:
    ctrl = FastTacticalController()
    snap = _base_snapshot(match_over=True)
    assert ctrl.plan_tick(snap, TacticId.ALL_OUT_ATTACK) == []


def test_fast_loop_defends_base_when_three_or_more_threats_close_in() -> None:
    ctrl = FastTacticalController()
    snap = _base_snapshot(
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", x=50.0, y=62.0, is_self=False),  # dist 20 < 28
            _make_unit(202, code="MTNK", owner="enemy1", x=48.0, y=68.0, is_self=False),  # dist ~14 < 28 (closest)
            _make_unit(203, code="MTNK", owner="enemy1", x=55.0, y=65.0, is_self=False),  # dist ~18 < 28
        ],
        visible_enemy_buildings=[
            _make_building(301, code="GACNST", owner="enemy1", category="conyard", x=50.0, y=15.0),
        ],
    )
    # Even under ALL_OUT_ATTACK, >=3 nearby threats force immediate base defense on nearest threat
    orders = _find_cmds(ctrl.plan_tick(snap, TacticId.ALL_OUT_ATTACK), "order_units")
    assert len(orders) == 1
    assert orders[0].order == "attack"
    assert orders[0].target_id == 202


def test_fast_loop_never_orders_or_retreats_undeployed_mcv_or_support_units() -> None:
    ctrl = FastTacticalController()
    mcv_and_support_ids = {1, 2, 3, 4, 5, 6}
    for tick in (0, 10, 20, 30):
        # Include MCVs both as category="support" and defensively as category="armor" with <28% HP
        snap = _base_snapshot(
            adapter="ra2_web",
            tick=tick,
            own_buildings=[
                _make_building(90, code="NADEPT", owner="self", category="factory", x=50.0, y=82.0, is_self=True),
            ],
            own_units=[
                _make_unit(1, code="SMCV", category="support", hp=100.0, max_hp=1000.0),
                _make_unit(2, code="AMCV", category="armor", hp=100.0, max_hp=1000.0),
                _make_unit(3, code="MCV", category="support", hp=100.0, max_hp=1000.0),
                _make_unit(4, code="ENGINEER", category="infantry", hp=50.0, max_hp=100.0),
                _make_unit(5, code="SENGINEER", category="support", hp=50.0, max_hp=100.0),
                _make_unit(6, code="SPY", category="infantry", hp=50.0, max_hp=100.0),
                _make_unit(10, code="HTNK", category="armor", hp=420.0, max_hp=420.0),
            ],
            visible_enemies=[
                _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=40.0, is_self=False),
            ],
        )
        cmds = ctrl.plan_tick(snap, TacticId.ALL_OUT_ATTACK)
        for cmd in cmds:
            if cmd.kind in {"order_units", "retreat_units"}:
                assert mcv_and_support_ids.isdisjoint(set(cmd.unit_ids)), (
                    f"Tick {tick}: non-combat unit ordered via {cmd.kind}: {cmd.unit_ids}"
                )

    # Also verify when ONLY an undeployed MCV exists (no other units) -> zero order/retreat commands
    ctrl_only_mcv = FastTacticalController()
    for tick in (0, 10, 20, 30):
        snap_only = _base_snapshot(
            adapter="ra2_web",
            tick=tick,
            own_buildings=[],
            own_units=[
                _make_unit(77, code="SMCV", category="support", hp=1000.0, max_hp=1000.0),
            ],
            visible_enemies=[
                _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=40.0, is_self=False),
            ],
        )
        cmds_only = ctrl_only_mcv.plan_tick(snap_only, TacticId.FRONTLINE_FOCUS)
        assert _find_cmds(cmds_only, "order_units") == []
        assert _find_cmds(cmds_only, "retreat_units") == []


def test_fast_loop_resets_tick_guards_when_new_match_tick_wraps_back() -> None:
    ctrl = FastTacticalController()
    high_tick_snap = _base_snapshot(
        tick=200,
        cash=2500,
        visible_enemies=[_make_unit(201, code="MTNK", owner="enemy1", x=50.0, y=40.0, is_self=False)],
    )
    cmds_high = ctrl.plan_tick(high_tick_snap, TacticId.FRONTLINE_FOCUS)
    assert _find_cmds(cmds_high, "queue_production")
    assert _find_cmds(cmds_high, "order_units")

    # New match starts at tick 10 (< 200) -> controller must immediately plan macro and micro again
    new_game_snap = _base_snapshot(
        tick=10,
        cash=2500,
        visible_enemies=[_make_unit(202, code="MTNK", owner="enemy1", x=50.0, y=40.0, is_self=False)],
    )
    cmds_new = ctrl.plan_tick(new_game_snap, TacticId.FRONTLINE_FOCUS)
    assert _find_cmds(cmds_new, "queue_production")
    assert _find_cmds(cmds_new, "order_units")


def test_fast_loop_counts_real_ra2_anti_air_codes_without_spamming_flak() -> None:
    ctrl = FastTacticalController()
    air_enemies = [
        _make_unit(201 + i, code="ROCK", owner="enemy1", category="air", x=45.0 + i, y=30.0, is_self=False)
        for i in range(4)
    ]
    # Already have 2 real RA2 Flak Tracks (HTK / FV) -> max(2, 4 // 2) = 2 satisfied -> no extra FLAK
    snap_enough_aa = _base_snapshot(
        adapter="ra2_web",
        cash=2000,
        own_units=[
            _make_unit(10, code="HTK", category="armor", hp=240, max_hp=240),
            _make_unit(11, code="FV", category="armor", hp=240, max_hp=240),
        ],
        visible_enemies=air_enemies,
    )
    queued_enough = [c.item_code for c in _find_cmds(ctrl.plan_tick(snap_enough_aa, TacticId.FRONTLINE_FOCUS), "queue_production")]
    assert "FLAK" not in queued_enough

    # With only 1 HTK against 4 air enemies -> queues 1 FLAK
    ctrl2 = FastTacticalController()
    snap_low_aa = _base_snapshot(
        adapter="ra2_web",
        cash=2000,
        own_units=[_make_unit(10, code="HTK", category="armor", hp=240, max_hp=240)],
        visible_enemies=air_enemies,
    )
    queued_low = [c.item_code for c in _find_cmds(ctrl2.plan_tick(snap_low_aa, TacticId.FRONTLINE_FOCUS), "queue_production")]
    assert "FLAK" in queued_low


def test_fast_loop_ra2_web_retreat_requires_repair_depot_or_self_healing_apoc() -> None:
    enemy = _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=50.0, y=45.0, is_self=False)

    # Without repair depot in ra2_web: wounded HTNK keeps fighting; wounded self-healing APOC retreats
    ctrl_no_depot = FastTacticalController()
    snap_no_depot = _base_snapshot(
        adapter="ra2_web",
        own_buildings=[
            _make_building(1, code="NACNST", owner="self", category="conyard", x=50.0, y=82.0, is_self=True),
        ],
        own_units=[
            _make_unit(10, code="HTNK", hp=80.0, max_hp=420.0),   # <28%, no depot -> stay fighting
            _make_unit(11, code="APOC", hp=150.0, max_hp=800.0),  # <28%, self-healing -> retreat
        ],
        visible_enemies=[enemy],
    )
    cmds_no_depot = ctrl_no_depot.plan_tick(snap_no_depot, TacticId.FRONTLINE_FOCUS)
    retreats = _find_cmds(cmds_no_depot, "retreat_units")
    orders = _find_cmds(cmds_no_depot, "order_units")
    assert len(retreats) == 1
    assert retreats[0].unit_ids == [11]
    assert len(orders) == 1
    assert orders[0].unit_ids == [10]

    # With a repair depot (NADEPT) in ra2_web: wounded HTNK DOES retreat
    ctrl_with_depot = FastTacticalController()
    snap_with_depot = _base_snapshot(
        adapter="ra2_web",
        own_buildings=[
            _make_building(1, code="NACNST", owner="self", category="conyard", x=50.0, y=82.0, is_self=True),
            _make_building(2, code="NADEPT", owner="self", category="factory", x=46.0, y=82.0, is_self=True),
        ],
        own_units=[
            _make_unit(10, code="HTNK", hp=80.0, max_hp=420.0),
            _make_unit(12, code="HTNK", hp=420.0, max_hp=420.0),
        ],
        visible_enemies=[enemy],
    )
    cmds_with_depot = ctrl_with_depot.plan_tick(snap_with_depot, TacticId.FRONTLINE_FOCUS)
    retreats_d = _find_cmds(cmds_with_depot, "retreat_units")
    orders_d = _find_cmds(cmds_with_depot, "order_units")
    assert len(retreats_d) == 1
    assert retreats_d[0].unit_ids == [10]
    assert len(orders_d) == 1
    assert orders_d[0].unit_ids == [12]


def test_ra2_web_adapter_auto_increments_match_on_tick_reset_and_enforces_fair_mode() -> None:
    adapter = RA2WebAdapter()
    assert adapter.snapshot().rules.fair_mode is True

    # Even if shared rules have fair_mode=False, ra2_web snapshot rules stay fair_mode=True
    adapter.set_rules(MatchRules(fair_mode=False, cash_floor=10000, prod_multiplier=3.0))
    assert adapter.snapshot().rules.fair_mode is True

    s1 = adapter.ingest_engine_state({"match_number": 1, "tick": 120, "cash": 3000})
    assert s1.match_number == 1
    assert s1.rules.fair_mode is True

    # New browser skirmish starts sending tick=10 (< 120, with previous tick > 30) and match_number=1
    s2 = adapter.ingest_engine_state({"match_number": 1, "tick": 10, "cash": 10000})
    assert s2.match_number == 2
    assert s2.rules.fair_mode is True

    # Subsequent tick in match 2 keeps match_number=2
    s3 = adapter.ingest_engine_state({"match_number": 1, "tick": 25, "cash": 9500})
    assert s3.match_number == 2


def test_fast_loop_ra2_web_progressive_credit_production_at_low_cash() -> None:
    conyard = _make_building(1, code="NACNST", owner="self", category="conyard", x=50.0, y=82.0, is_self=True)
    war_factory = _make_building(2, code="NAWEAP", owner="self", category="factory", x=46.0, y=82.0, is_self=True)
    battle_lab = _make_building(3, code="NATECH", owner="self", category="tech", x=54.0, y=82.0, is_self=True)

    # Without a War Factory yet, NAWEAP is prioritized FIRST, followed by HTNK + parallel E2 infantry
    ctrl_opening = FastTacticalController()
    snap_opening = _base_snapshot(adapter="ra2_web", cash=350, own_buildings=[conyard])
    opening_cmds = _find_cmds(
        ctrl_opening.plan_tick(snap_opening, TacticId.FRONTLINE_FOCUS, production_focus="apocalypse"),
        "queue_production",
    )
    assert [(c.item_code, c.quantity) for c in opening_cmds] == [
        ("NAWEAP", 1),
        ("HTNK", 1),
        ("E2", 1),
    ]

    # With War Factory online but no Battle Lab yet, apocalypse focus trains HTNK Rhino Tanks first + E2 in parallel
    ctrl_phase1 = FastTacticalController()
    snap_phase1 = _base_snapshot(adapter="ra2_web", cash=350, own_buildings=[conyard, war_factory])
    phase1_cmds = _find_cmds(
        ctrl_phase1.plan_tick(snap_phase1, TacticId.FRONTLINE_FOCUS, production_focus="apocalypse"),
        "queue_production",
    )
    assert [(c.item_code, c.quantity) for c in phase1_cmds] == [
        ("HTNK", 1),
        ("E2", 1),
    ]

    # With War Factory + Battle Lab online, respects each production_focus AND runs Barracks (E2) in parallel
    for focus, expected_code in (
        ("apocalypse", "APOC"),
        ("rhino", "HTNK"),
        ("v3", "V3"),
        ("flak", "FLAK"),
    ):
        ctrl = FastTacticalController()
        snap = _base_snapshot(adapter="ra2_web", cash=350, own_buildings=[conyard, war_factory, battle_lab])
        prod_cmds = _find_cmds(ctrl.plan_tick(snap, TacticId.FRONTLINE_FOCUS, production_focus=focus), "queue_production")
        assert [(c.item_code, c.quantity) for c in prod_cmds] == [
            (expected_code, 1),
            ("E2", 1),
        ]

    # Only build NAPOWR when actually low power (power_provided < power_used + 30)
    ctrl_pwr_ok = FastTacticalController()
    snap_pwr_ok = _base_snapshot(
        adapter="ra2_web",
        cash=500,
        power_provided=130,
        power_used=100,  # +30 headroom -> NOT low power
        own_buildings=[conyard, war_factory],
    )
    pwr_ok_codes = [c.item_code for c in _find_cmds(ctrl_pwr_ok.plan_tick(snap_pwr_ok, TacticId.FRONTLINE_FOCUS), "queue_production")]
    assert "NAPOWR" not in pwr_ok_codes

    # Low power (< +30) at tight cash ($250): HTNK is STILL queued FIRST (never starved by NAPOWR or HARV)
    ctrl_eco = FastTacticalController()
    snap_eco = _base_snapshot(
        adapter="ra2_web",
        cash=250,
        power_provided=129,
        power_used=100,  # +29 < +30 -> low power
        harvesters=1,
        own_buildings=[conyard, war_factory],
    )
    eco_cmds = _find_cmds(ctrl_eco.plan_tick(snap_eco, TacticId.FRONTLINE_FOCUS, production_focus="rhino"), "queue_production")
    assert [(c.item_code, c.quantity) for c in eco_cmds] == [
        ("HTNK", 1),
        ("NAPOWR", 1),
    ]

    # Below $200 cash -> no production spam
    ctrl_broke = FastTacticalController()
    snap_broke = _base_snapshot(adapter="ra2_web", cash=150, power_provided=100, power_used=120, harvesters=0)
    assert _find_cmds(ctrl_broke.plan_tick(snap_broke, TacticId.FRONTLINE_FOCUS), "queue_production") == []

    # OpenRA TCP also uses progressive credits
    ctrl_openra = FastTacticalController()
    snap_openra = _base_snapshot(adapter="openra_tcp", cash=350)
    openra_cmds = _find_cmds(ctrl_openra.plan_tick(snap_openra, TacticId.FRONTLINE_FOCUS, production_focus="rhino"), "queue_production")
    assert [(c.item_code, c.quantity) for c in openra_cmds] == [("HTNK", 1)]

    # Sandbox sim_ra2 preserves original upfront cash thresholds (no tank at cash=350)
    ctrl_sim = FastTacticalController()
    snap_sim = _base_snapshot(adapter="sim_ra2", cash=350)
    assert _find_cmds(ctrl_sim.plan_tick(snap_sim, TacticId.FRONTLINE_FOCUS), "queue_production") == []


def test_fast_loop_ra2_web_rotates_scout_waypoints_when_no_enemies_visible() -> None:
    ctrl = FastTacticalController()
    # Full 4-unit strike wave so it unleashes and sweeps quadrants rather than rallying
    strike_wave = [
        _make_unit(10 + i, code="HTNK", x=48.0 + i * 2.0, y=55.0, hp=420.0, max_hp=420.0)
        for i in range(4)
    ]
    expected_waypoints = [
        (0, 0.0, (20.0, 20.0)),
        (240, 24.9, (20.0, 20.0)),   # High tick delta at 5x speed still < 25s -> stays in quadrant 0
        (260, 25.0, (80.0, 20.0)),
        (280, 50.0, (80.0, 80.0)),
        (300, 75.0, (20.0, 80.0)),
        (320, 100.0, (20.0, 20.0)),
    ]
    observed = []
    for tick, elapsed_s, expected_xy in expected_waypoints:
        snap = _base_snapshot(
            adapter="ra2_web",
            tick=tick,
            elapsed_s=elapsed_s,
            own_units=strike_wave,
            visible_enemies=[],
            visible_enemy_buildings=[],
        )
        orders = _find_cmds(ctrl.plan_tick(snap, TacticId.FRONTLINE_FOCUS), "order_units")
        assert len(orders) == 1
        assert orders[0].order == "attack_move"
        assert (orders[0].target_x, orders[0].target_y) == expected_xy
        observed.append((orders[0].target_x, orders[0].target_y))

    assert len(set(observed)) == 4

    # Once an enemy becomes visible, immediately switch from scouting to attacking it
    snap_contact = _base_snapshot(
        adapter="ra2_web",
        tick=340,
        elapsed_s=105.0,
        own_units=strike_wave,
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", category="armor", x=72.0, y=28.0, is_self=False),
        ],
        visible_enemy_buildings=[],
    )
    contact_orders = _find_cmds(ctrl.plan_tick(snap_contact, TacticId.FRONTLINE_FOCUS), "order_units")
    assert len(contact_orders) == 1
    assert contact_orders[0].order == "attack"
    assert contact_orders[0].target_id == 201

    # DEFEND_BASE still holds near base instead of running off to scout
    snap_def = _base_snapshot(
        adapter="ra2_web",
        tick=360,
        elapsed_s=110.0,
        own_units=strike_wave,
        visible_enemies=[],
        visible_enemy_buildings=[],
    )
    def_orders = _find_cmds(ctrl.plan_tick(snap_def, TacticId.DEFEND_BASE), "order_units")
    assert len(def_orders) == 1
    assert def_orders[0].order == "move"
    assert (def_orders[0].target_x, def_orders[0].target_y) == (50.0, 70.0)


def test_fast_loop_focus_fire_prefers_damaged_targets_over_slightly_closer_full_hp() -> None:
    ctrl = FastTacticalController()
    # Army center is (50, 55):
    # - Enemy 201 (full HP): dist 10 + 18 * 1.0 = 28.0
    # - Enemy 202 (20% HP):  dist 20 + 18 * 0.2 = 23.6  -> focus-fire winner!
    # - Enemy 203 (10% HP):  dist 45 + 18 * 0.1 = 46.8  -> too far away
    snap = _base_snapshot(
        own_units=[
            _make_unit(10, code="HTNK", x=49.0, y=55.0, hp=420, max_hp=420),
            _make_unit(11, code="HTNK", x=51.0, y=55.0, hp=420, max_hp=420),
        ],
        visible_enemies=[
            _make_unit(201, code="MTNK", owner="enemy1", x=50.0, y=45.0, hp=400.0, max_hp=400.0, is_self=False),
            _make_unit(202, code="MTNK", owner="enemy1", x=50.0, y=35.0, hp=80.0, max_hp=400.0, is_self=False),
            _make_unit(203, code="MTNK", owner="enemy1", x=50.0, y=10.0, hp=40.0, max_hp=400.0, is_self=False),
        ],
    )
    orders = _find_cmds(ctrl.plan_tick(snap, TacticId.FRONTLINE_FOCUS), "order_units")
    assert len(orders) == 1
    assert orders[0].order == "attack"
    assert orders[0].target_id == 202

    # Focus-fire also melts already-damaged turrets first under FOCUS_TURRETS
    ctrl_turret = FastTacticalController()
    snap_turret = _base_snapshot(
        own_units=[
            _make_unit(10, code="APOC", x=50.0, y=55.0, hp=800, max_hp=800),
            _make_unit(11, code="APOC", x=50.0, y=55.0, hp=800, max_hp=800),
        ],
        visible_enemy_buildings=[
            _make_building(301, code="PRISM", owner="enemy1", category="defense", x=50.0, y=45.0, hp=650.0, max_hp=650.0),
            _make_building(302, code="PRISM", owner="enemy1", category="defense", x=50.0, y=36.0, hp=100.0, max_hp=650.0),
        ],
    )
    t_orders = _find_cmds(ctrl_turret.plan_tick(snap_turret, TacticId.FOCUS_TURRETS), "order_units")
    assert len(t_orders) == 1
    assert t_orders[0].order == "attack"
    assert t_orders[0].target_id == 302


def test_fast_loop_ra2_web_anti_trickle_rally_and_overrides() -> None:
    far_enemy = _make_unit(201, code="MTNK", owner="enemy1", x=50.0, y=30.0, hp=400.0, max_hp=400.0, is_self=False)
    near_enemy = _make_unit(202, code="MTNK", owner="enemy1", x=50.0, y=58.0, hp=400.0, max_hp=400.0, is_self=False)

    # 1. < 4 ready units, no enemy within 30 of base (50, 82), FRONTLINE_FOCUS -> rallies at (50, 72)
    ctrl = FastTacticalController()
    three_tanks = [
        _make_unit(10 + i, code="HTNK", x=48.0 + i * 2.0, y=78.0, hp=420.0, max_hp=420.0)
        for i in range(3)
    ]
    snap_rally = _base_snapshot(
        adapter="ra2_web",
        own_units=three_tanks,
        visible_enemies=[far_enemy],
    )
    orders_rally = _find_cmds(ctrl.plan_tick(snap_rally, TacticId.FRONTLINE_FOCUS), "order_units")
    assert len(orders_rally) == 1
    assert orders_rally[0].order == "attack_move"
    assert orders_rally[0].target_id is None
    assert (orders_rally[0].target_x, orders_rally[0].target_y) == (50.0, 72.0)

    # 2. Top-edge base spawn clamps rally_y inside map bounds instead of going negative
    ctrl_edge = FastTacticalController()
    snap_edge = _base_snapshot(
        adapter="ra2_web",
        own_buildings=[
            _make_building(1, code="NACNST", owner="self", category="conyard", x=50.0, y=8.0, is_self=True),
        ],
        own_units=three_tanks[:2],
        visible_enemies=[],
    )
    orders_edge = _find_cmds(ctrl_edge.plan_tick(snap_edge, TacticId.FRONTLINE_FOCUS), "order_units")
    assert len(orders_edge) == 1
    assert orders_edge[0].order == "attack_move"
    assert (orders_edge[0].target_x, orders_edge[0].target_y) == (50.0, 5.0)

    # 3. Base-threat override: enemy within 30 units of base (dist=24 <= 30) unleashes even < 4 units
    ctrl_threat = FastTacticalController()
    snap_threat = _base_snapshot(
        adapter="ra2_web",
        own_units=three_tanks[:2],
        visible_enemies=[near_enemy],
    )
    orders_threat = _find_cmds(ctrl_threat.plan_tick(snap_threat, TacticId.FRONTLINE_FOCUS), "order_units")
    assert len(orders_threat) == 1
    assert orders_threat[0].order == "attack"
    assert orders_threat[0].target_id == 202

    # 4. ALL_OUT_ATTACK overrides rally even with < 4 units and distant enemy
    ctrl_allout = FastTacticalController()
    snap_allout = _base_snapshot(
        adapter="ra2_web",
        own_units=three_tanks[:2],
        visible_enemies=[far_enemy],
    )
    orders_allout = _find_cmds(ctrl_allout.plan_tick(snap_allout, TacticId.ALL_OUT_ATTACK), "order_units")
    assert len(orders_allout) == 1
    assert orders_allout[0].order == "attack"
    assert orders_allout[0].target_id == 201

    # 5. Once >= 4 ready units assemble, unleash the entire wave together!
    ctrl_wave = FastTacticalController()
    four_tanks = three_tanks + [_make_unit(13, code="HTNK", x=54.0, y=78.0, hp=420.0, max_hp=420.0)]
    snap_wave = _base_snapshot(
        adapter="ra2_web",
        own_units=four_tanks,
        visible_enemies=[far_enemy],
    )
    orders_wave = _find_cmds(ctrl_wave.plan_tick(snap_wave, TacticId.FRONTLINE_FOCUS), "order_units")
    assert len(orders_wave) == 1
    assert orders_wave[0].order == "attack"
    assert orders_wave[0].target_id == 201
    assert len(orders_wave[0].unit_ids) == 4


