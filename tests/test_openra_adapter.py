from __future__ import annotations

import json
import socket
import socketserver
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from ai_carry.adapters.openra_tcp import OpenRATcpAdapter, map_item_code_to_openra
from ai_carry.brain.fast_loop import FastTacticalController
from ai_carry.core.models import GameCommand, MatchRules, TacticId


class MockOpenCodeAlertState:
    """Thread-safe mutable state backing the ephemeral OpenCodeAlert TCP mock server."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.map_width: int = 128
        self.map_height: int = 96
        self.cash: int = 2500
        self.resources: int = 750
        self.power_provided: int = 300
        self.power_drained: int = 140
        self.own_actors: List[Dict[str, Any]] = []
        self.enemy_actors: List[Dict[str, Any]] = []
        self.hidden_fog_enemies: List[Dict[str, Any]] = []
        self.fail_commands: set[str] = set()
        self.requests: List[Dict[str, Any]] = []

    def record(self, req: Dict[str, Any]) -> None:
        with self.lock:
            self.requests.append(req)

    def commands_matching(self, cmd_name: str) -> List[Dict[str, Any]]:
        with self.lock:
            return [r for r in self.requests if r.get("command") == cmd_name]

    def clear_requests(self) -> None:
        with self.lock:
            self.requests.clear()


class _OpenCodeAlertHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        state: MockOpenCodeAlertState = self.server.mock_state  # type: ignore[attr-defined]
        raw = self.request.recv(16384)
        if not raw:
            return

        req = json.loads(raw.decode("utf-8"))
        state.record(req)

        req_id = req.get("requestId", "")
        api_version = req.get("apiVersion")
        cmd = req.get("command", "")
        params = req.get("params") or {}

        if api_version != "1.0":
            self._send_json(
                {
                    "status": -1,
                    "requestId": req_id,
                    "error": {"code": "INVALID_VERSION", "message": "Unsupported API version"},
                }
            )
            return

        with state.lock:
            if cmd in state.fail_commands:
                self._send_json(
                    {
                        "status": -1,
                        "requestId": req_id,
                        "error": {"code": "COMMAND_EXECUTION_ERROR", "message": f"Mock failure on {cmd}"},
                    }
                )
                return

            if cmd == "ping":
                data: Dict[str, Any] = {"timestamp": "2026-12-06 20:00:00"}
            elif cmd == "map_query":
                data = {
                    "MapWidth": state.map_width,
                    "MapHeight": state.map_height,
                    "Height": [[0]],
                    "IsVisible": [[True]],
                    "IsExplored": [[True]],
                }
            elif cmd == "player_baseinfo_query":
                data = {
                    "Cash": state.cash,
                    "Resources": state.resources,
                    "Power": state.power_provided - state.power_drained,
                    "PowerDrained": state.power_drained,
                    "PowerProvided": state.power_provided,
                }
            elif cmd == "query_actor":
                targets = params.get("targets") or {}
                faction = targets.get("faction")
                if faction == "己方":
                    actors = [dict(a) for a in state.own_actors]
                elif faction == "敌方":
                    # Strictly fog-safe: never leak hidden_fog_enemies
                    actors = [dict(a) for a in state.enemy_actors]
                else:
                    actors = [dict(a) for a in state.own_actors] + [dict(a) for a in state.enemy_actors]
                data = {"actors": actors}
            elif cmd in {"deploy", "start_production", "move_actor", "attack", "camera_move", "place_building", "stop"}:
                data = {"accepted": True}
                if cmd == "start_production":
                    data["waitId"] = 1001
            else:
                self._send_json(
                    {
                        "status": -1,
                        "requestId": req_id,
                        "error": {"code": "INVALID_COMMAND", "message": f"Unknown command: {cmd}"},
                    }
                )
                return

        self._send_json(
            {
                "status": 1,
                "requestId": req_id,
                "response": "ok",
                "data": data,
            }
        )

    def _send_json(self, obj: Dict[str, Any]) -> None:
        self.request.sendall(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class MockOpenCodeAlertServer:
    """Context manager running an ephemeral local TCP mock server on 127.0.0.1:0."""

    def __init__(self, state: Optional[MockOpenCodeAlertState] = None) -> None:
        self.state = state or MockOpenCodeAlertState()
        self._server: Optional[_ThreadedTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.host = "127.0.0.1"
        self.port = 0

    def start(self) -> Tuple[str, int]:
        srv = _ThreadedTCPServer((self.host, 0), _OpenCodeAlertHandler)
        srv.mock_state = self.state  # type: ignore[attr-defined]
        self._server = srv
        self.port = int(srv.server_address[1])
        self._thread = threading.Thread(target=srv.serve_forever, daemon=True)
        self._thread.start()
        return (self.host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> "MockOpenCodeAlertServer":
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.stop()


def _actor(
    aid: int,
    atype: str,
    faction: str,
    x: int,
    y: int,
    hp: int = 400,
    max_hp: int = 400,
    is_dead: bool = False,
) -> Dict[str, Any]:
    return {
        "id": aid,
        "type": atype,
        "faction": faction,
        "hp": hp,
        "maxHp": max_hp,
        "isDead": is_dead,
        "position": {"x": x, "y": y},
    }


def _unused_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_poll_once_economy_protocol_and_map_caching() -> None:
    state = MockOpenCodeAlertState()
    state.map_width = 200
    state.map_height = 100
    state.cash = 2400
    state.resources = 850
    state.power_provided = 250
    state.power_drained = 110
    state.own_actors = [
        _actor(1, "建造厂", "己方", 100, 80, hp=1500, max_hp=1500),
        _actor(2, "3tnk", "己方", 50, 25, hp=400, max_hp=400),
    ]

    with MockOpenCodeAlertServer(state) as srv:
        with OpenRATcpAdapter(srv.host, srv.port, timeout_s=1.0) as adapter:
            assert adapter.ping() is True
            assert adapter.connected is True

            assert adapter.poll_once() is True
            snap1 = adapter.snapshot()
            assert snap1.adapter == "openra_tcp"
            assert snap1.fog_safe is True
            assert snap1.tick == 1
            assert snap1.cash == 3250  # Cash (2400) + Resources (850)
            assert snap1.power_provided == 250
            assert snap1.power_used == 110
            assert snap1.map_width == 100.0
            assert snap1.map_height == 100.0
            assert adapter.raw_map_size == (200, 100)
            assert adapter.map_cached is True

            # Normalized coordinates: (100/200)*100=50.0, (80/100)*100=80.0
            assert len(snap1.own_buildings) == 1
            assert snap1.own_buildings[0].x == 50.0
            assert snap1.own_buildings[0].y == 80.0
            assert len(snap1.own_units) == 1
            assert snap1.own_units[0].x == 25.0
            assert snap1.own_units[0].y == 25.0

            # Reverse coordinate conversion + boundary clamping
            assert adapter.to_raw_coords(25.0, 25.0) == (50, 25)
            assert adapter.to_raw_coords(100.0, 100.0) == (199, 99)
            assert adapter.to_raw_coords(-10.0, -5.0) == (0, 0)

            # Second poll must NOT re-query map_query (cached once per match)
            assert adapter.poll_once() is True
            assert adapter.snapshot().tick == 2
            assert len(state.commands_matching("map_query")) == 1

            # Verify wire protocol envelope fields
            for req in state.requests:
                assert req["apiVersion"] == "1.0"
                assert isinstance(req["requestId"], str) and len(req["requestId"]) >= 8
                assert req["language"] == "zh"

            # After reset_match(), map_query IS queried again for the new match
            adapter.reset_match(increment_match=True)
            assert adapter.map_cached is False
            assert adapter.poll_once() is True
            assert adapter.snapshot().match_number == 2
            assert len(state.commands_matching("map_query")) == 2


def test_fog_safe_actor_parsing_chinese_and_codes() -> None:
    state = MockOpenCodeAlertState()
    state.map_width = 100
    state.map_height = 100
    state.own_actors = [
        _actor(10, "建造厂", "己方", 50, 85, hp=1500, max_hp=1500),
        _actor(11, "发电厂", "己方", 44, 85, hp=500, max_hp=500),
        _actor(12, "矿场", "己方", 56, 85, hp=900, max_hp=900),
        _actor(13, "战车工厂", "己方", 50, 78, hp=1000, max_hp=1000),
        _actor(14, "采矿车", "己方", 60, 82, hp=600, max_hp=600),
        _actor(15, "超重型坦克", "己方", 50, 55, hp=800, max_hp=800),
        _actor(16, "防空车", "己方", 52, 56, hp=240, max_hp=240),
        _actor(17, "v2rl", "己方", 48, 58, hp=200, max_hp=200),
        _actor(18, "米格战机", "己方", 45, 50, hp=180, max_hp=180),
        _actor(19, "步兵", "己方", 53, 57, hp=50, max_hp=50),
        # Dead actor must be ignored
        _actor(20, "重型坦克", "己方", 50, 50, hp=0, max_hp=400, is_dead=True),
    ]
    state.enemy_actors = [
        _actor(101, "特斯拉塔", "敌方", 50, 35, hp=600, max_hp=600),
        _actor(102, "ftur", "敌方", 54, 36, hp=400, max_hp=400),
        _actor(103, "3tnk", "敌方", 50, 45, hp=400, max_hp=400),
        _actor(104, "采矿车", "敌方", 65, 25, hp=600, max_hp=600),
        _actor(105, "e3", "敌方", 51, 44, hp=0, max_hp=60, is_dead=True),
    ]
    # Fog-hidden enemies stay invisible to query_actor
    state.hidden_fog_enemies = [
        _actor(999, "建造厂", "敌方", 10, 10, hp=1500, max_hp=1500),
    ]

    with MockOpenCodeAlertServer(state) as srv:
        with OpenRATcpAdapter(srv.host, srv.port, timeout_s=1.0) as adapter:
            assert adapter.poll_once() is True
            snap = adapter.snapshot()

            assert snap.fog_safe is True
            assert len(snap.own_buildings) == 4
            assert {b.category for b in snap.own_buildings} == {"conyard", "power", "refinery", "factory"}
            assert snap.refineries == 1

            assert len(snap.own_units) == 6  # dead actor #20 excluded
            assert {u.id for u in snap.own_units} == {14, 15, 16, 17, 18, 19}
            assert snap.harvesters == 1
            assert snap.armor_count == 3  # 4tnk, ftrk, v2rl
            flak = next(u for u in snap.own_units if u.id == 16)
            assert flak.code == "FLAK"
            assert flak.category == "armor"
            mig = next(u for u in snap.own_units if u.id == 18)
            assert mig.category == "air"

            # Only visible alive enemies appear; fog-hidden #999 and dead #105 are absent
            assert {b.id for b in snap.visible_enemy_buildings} == {101, 102}
            assert all(b.category == "defense" for b in snap.visible_enemy_buildings)
            assert {u.id for u in snap.visible_enemies} == {103, 104}
            assert 999 not in {b.id for b in snap.visible_enemy_buildings}

            # Engagement focuses on nearest combat pair: own MiG #18 @ (45,50) vs enemy #103 @ (50,45)
            assert snap.engagement.active is True
            assert snap.engagement.focus_x == 47.5
            assert snap.engagement.focus_y == 47.5
            assert "Heavy Tank" in snap.engagement.target_en


def test_loss_counting_disappearing_ids_fog_correction_and_mcv_deploy() -> None:
    state = MockOpenCodeAlertState()
    state.map_width = 100
    state.map_height = 100
    state.own_actors = [
        _actor(1, "基地车", "己方", 50, 80, hp=600, max_hp=600),
        _actor(2, "3tnk", "己方", 50, 60),
        _actor(3, "4tnk", "己方", 52, 60),
    ]
    state.enemy_actors = [
        _actor(201, "3tnk", "敌方", 50, 40),
        _actor(202, "3tnk", "敌方", 55, 40),
    ]

    with MockOpenCodeAlertServer(state) as srv:
        with OpenRATcpAdapter(srv.host, srv.port, timeout_s=1.0) as adapter:
            # Poll 1: initial baseline
            assert adapter.poll_once() is True
            snap = adapter.snapshot()
            assert snap.losses_own == 0
            assert snap.losses_enemy == 0

            # Poll 2: MCV #1 deploys into ConYard #10 at (50, 80) -> NOT a loss;
            # own tank #2 dies (disappears) -> +1 own loss;
            # enemy #201 disappears -> +1 enemy loss.
            state.own_actors = [
                _actor(10, "建造厂", "己方", 50, 80, hp=1500, max_hp=1500),
                _actor(3, "4tnk", "己方", 52, 60),
            ]
            state.enemy_actors = [
                _actor(202, "3tnk", "敌方", 55, 40),
            ]
            assert adapter.poll_once() is True
            snap = adapter.snapshot()
            assert snap.losses_own == 1
            assert snap.losses_enemy == 1

            # Poll 3: own tank #3 marked isDead=True -> +1 own loss (total 2);
            # enemy #201 reappears out of fog -> self-corrects losses_enemy back to 0!
            state.own_actors = [
                _actor(10, "建造厂", "己方", 50, 80, hp=1500, max_hp=1500),
                _actor(3, "4tnk", "己方", 52, 60, hp=0, max_hp=800, is_dead=True),
            ]
            state.enemy_actors = [
                _actor(201, "3tnk", "敌方", 49, 39),
                _actor(202, "3tnk", "敌方", 55, 40),
            ]
            assert adapter.poll_once() is True
            snap = adapter.snapshot()
            assert snap.losses_own == 2
            assert snap.losses_enemy == 0

            # Poll 4: both enemies destroyed
            state.enemy_actors = []
            assert adapter.poll_once() is True
            snap = adapter.snapshot()
            assert snap.losses_own == 2
            assert snap.losses_enemy == 2
            self_p = next(p for p in snap.players if p.is_self)
            assert self_p.losses == 2
            assert self_p.kills == 2

            # Reset clears counters
            adapter.reset_match()
            reset_snap = adapter.snapshot()
            assert reset_snap.losses_own == 0
            assert reset_snap.losses_enemy == 0
            assert reset_snap.match_number == 2


def test_apply_commands_all_actions_and_item_code_mapping() -> None:
    expected_item_map = {
        "NAPOWR": "powr",
        "NAREFN": "proc",
        "NAWEAP": "weap",
        "HARV": "harv",
        "FLAK": "ftrk",
        "HTNK": "3tnk",
        "APOC": "4tnk",
        "V3": "v2rl",
    }
    for ra2_code, openra_code in expected_item_map.items():
        assert map_item_code_to_openra(ra2_code) == openra_code

    state = MockOpenCodeAlertState()
    state.map_width = 128
    state.map_height = 64
    state.own_actors = [
        _actor(10, "4tnk", "己方", 64, 32, hp=200, max_hp=800),
        _actor(11, "3tnk", "己方", 64, 34, hp=400, max_hp=400),
    ]

    with MockOpenCodeAlertServer(state) as srv:
        with OpenRATcpAdapter(srv.host, srv.port, timeout_s=1.0) as adapter:
            assert adapter.poll_once() is True
            state.clear_requests()

            cmds = [
                # Attack explicit target_id -> `attack`
                GameCommand(kind="order_units", unit_ids=[11], order="attack", target_id=201),
                # Attack-move to normalized (50, 25) -> `move_actor` (rx=64, ry=16, isAttackMove=1)
                GameCommand(kind="order_units", unit_ids=[11], order="attack_move", target_x=50.0, target_y=25.0),
                # Normal move -> `move_actor` (isAttackMove=0)
                GameCommand(kind="order_units", unit_ids=[11], order="move", target_x=25.0, target_y=50.0),
                # Retreat wounded heavy armor -> `move_actor` (isAttackMove=0)
                GameCommand(kind="retreat_units", unit_ids=[10], target_x=50.0, target_y=75.0),
                # Camera focus -> `camera_move`
                GameCommand(kind="focus_camera", target_x=50.0, target_y=50.0),
                # Deploy MCV via order_units
                GameCommand(kind="order_units", order="deploy"),
                # Queue every fast_loop.py production code
                *[GameCommand(kind="queue_production", item_code=code, quantity=1) for code in expected_item_map],
            ]

            accepted = adapter.apply_commands(cmds)
            assert accepted == len(cmds)

            # Verify `attack`
            attacks = state.commands_matching("attack")
            assert len(attacks) == 1
            assert attacks[0]["params"] == {"attackers": {"actorId": [11]}, "targets": {"actorId": [201]}}

            # Verify `move_actor` (attack_move, move, retreat)
            moves = state.commands_matching("move_actor")
            assert len(moves) == 3
            assert moves[0]["params"] == {
                "targets": {"actorId": [11]},
                "location": {"x": 64, "y": 16},
                "isAttackMove": 1,
            }
            assert moves[1]["params"] == {
                "targets": {"actorId": [11]},
                "location": {"x": 32, "y": 32},
                "isAttackMove": 0,
            }
            assert moves[2]["params"] == {
                "targets": {"actorId": [10]},
                "location": {"x": 64, "y": 48},
                "isAttackMove": 0,
            }

            # Verify `camera_move`
            cams = state.commands_matching("camera_move")
            assert len(cams) == 1
            assert cams[0]["params"] == {"location": {"x": 64, "y": 32}}

            # Verify `deploy`
            deploys = state.commands_matching("deploy")
            assert len(deploys) == 1
            assert deploys[0]["params"] == {"targets": {"type": ["基地车"]}}

            # Verify `start_production` mapped all 8 fast_loop.py codes with autoPlaceBuilding=True
            prods = state.commands_matching("start_production")
            assert len(prods) == len(expected_item_map)
            produced_types = [p["params"]["units"][0]["unit_type"] for p in prods]
            assert produced_types == list(expected_item_map.values())
            assert all(p["params"]["autoPlaceBuilding"] is True for p in prods)

            # Retreating flag is reflected on next poll so fast_loop won't re-spam retreats
            assert adapter.poll_once() is True
            unit10 = next(u for u in adapter.snapshot().own_units if u.id == 10)
            assert unit10.retreating is True

            # Server-side command error (`status: -1`) is handled cleanly without disconnecting
            state.fail_commands.add("start_production")
            err_accepted = adapter.apply_commands([GameCommand(kind="queue_production", item_code="APOC", quantity=1)])
            assert err_accepted == 0
            assert adapter.connected is True
            assert "COMMAND_EXECUTION_ERROR" in adapter.last_error


def test_fast_loop_end_to_end_with_openra_adapter() -> None:
    state = MockOpenCodeAlertState()
    state.map_width = 100
    state.map_height = 100
    state.cash = 3500
    state.resources = 500
    state.power_provided = 120
    state.power_drained = 110  # Low power -> fast_loop queues NAPOWR -> powr
    state.own_actors = [
        _actor(1, "建造厂", "己方", 50, 82, hp=1500, max_hp=1500),
        _actor(10, "4tnk", "己方", 50, 55, hp=180, max_hp=800),  # <28% HP -> retreat
        _actor(11, "3tnk", "己方", 52, 55, hp=420, max_hp=420),  # attack turret
    ]
    state.enemy_actors = [
        _actor(301, "特斯拉塔", "敌方", 54, 40, hp=600, max_hp=600),
    ]

    with MockOpenCodeAlertServer(state) as srv:
        with OpenRATcpAdapter(srv.host, srv.port, timeout_s=1.0) as adapter:
            assert adapter.poll_once() is True
            state.clear_requests()

            ctrl = FastTacticalController()
            cmds = ctrl.plan_tick(adapter.snapshot(), TacticId.FOCUS_TURRETS, production_focus="apocalypse")
            accepted = adapter.apply_commands(cmds)

            assert accepted == len(cmds)
            assert any(
                r["params"]["units"][0]["unit_type"] == "powr"
                for r in state.commands_matching("start_production")
            )
            assert any(
                r["params"]["units"][0]["unit_type"] == "4tnk"
                for r in state.commands_matching("start_production")
            )
            assert any(
                r["params"] == {"attackers": {"actorId": [11]}, "targets": {"actorId": [301]}}
                for r in state.commands_matching("attack")
            )
            assert any(
                r["params"]["targets"] == {"actorId": [10]} and r["params"]["isAttackMove"] == 0
                for r in state.commands_matching("move_actor")
            )
            assert len(state.commands_matching("camera_move")) == 1


def test_offline_resilience_and_mid_session_disconnect() -> None:
    dead_port = _unused_ephemeral_port()

    # 1. Completely offline engine: never raises, returns False/0, valid fog-safe snapshot
    with OpenRATcpAdapter("127.0.0.1", dead_port, timeout_s=0.25, offline_backoff_s=5.0) as adapter:
        assert adapter.connected is False
        assert adapter.ping() is False
        assert adapter.poll_once() is False
        assert adapter.connected is False
        assert adapter.last_error != ""

        accepted = adapter.apply_commands(
            [
                GameCommand(kind="queue_production", item_code="APOC", quantity=1),
                GameCommand(kind="focus_camera", target_x=50.0, target_y=50.0),
                GameCommand(kind="apply_rules", payload={"fair_mode": True}),
            ]
        )
        # Only local apply_rules succeeds; TCP commands skip cleanly without throwing
        assert accepted == 1
        assert adapter.snapshot().rules.fair_mode is True
        assert adapter.snapshot().fog_safe is True
        adapter.step(0.1)
        adapter.set_rules(MatchRules(fair_mode=False, cash_floor=5000))
        assert adapter.snapshot().rules.cash_floor == 5000

    # 2. Live server disconnects mid-session -> adapter gracefully transitions to offline
    state = MockOpenCodeAlertState()
    state.own_actors = [_actor(1, "建造厂", "己方", 50, 80, hp=1500, max_hp=1500)]
    srv = MockOpenCodeAlertServer(state)
    host, port = srv.start()
    try:
        with OpenRATcpAdapter(host, port, timeout_s=0.25) as adapter:
            assert adapter.poll_once() is True
            assert adapter.connected is True
            assert adapter.snapshot().tick == 1

            srv.stop()
            assert adapter.poll_once() is False
            assert adapter.connected is False
            snap = adapter.snapshot()
            assert snap.fog_safe is True
            assert snap.engagement.active is False
            assert snap.engagement.target_en == "Disconnected"
    finally:
        srv.stop()


def test_background_polling_thread_non_blocking() -> None:
    state = MockOpenCodeAlertState()
    state.own_actors = [_actor(1, "3tnk", "己方", 64, 48)]

    with MockOpenCodeAlertServer(state) as srv:
        with OpenRATcpAdapter(
            srv.host,
            srv.port,
            timeout_s=1.0,
            poll_interval_s=0.05,
            start_poller=True,
        ) as adapter:
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and adapter.snapshot().tick < 2:
                time.sleep(0.03)

            snap = adapter.snapshot()
            assert adapter.connected is True
            assert snap.tick >= 2
            assert len(snap.own_units) == 1

            adapter.stop_polling(join_timeout_s=2.0)
            assert adapter._poll_thread is None
