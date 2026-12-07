from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ai_carry.config import Settings
from ai_carry.core.models import CommanderDecision, GameSnapshot, TacticId
from ai_carry.server import CarryRuntime, create_app


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(llm_enabled=False, data_dir=tmp_path, tick_hz=10.0)
    app = create_app(settings=settings)
    return TestClient(app)


def _receive_until_type(ws, target_type: str, max_frames: int = 20) -> Dict[str, Any]:
    for _ in range(max_frames):
        msg = ws.receive_json()
        if msg.get("type") == target_type:
            return msg
    raise AssertionError(f"Did not receive WebSocket message of type {target_type!r} within {max_frames} frames")


def test_http_api_lifecycle_endpoints(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # /api/health & /api/state
        health = client.get("/api/health")
        assert health.status_code == 200
        hdata = health.json()
        assert hdata["ok"] is True
        assert hdata["adapter_mode"] == "sim_ra2"
        assert hdata["ra2_engine_connected"] is False

        state = client.get("/api/state")
        assert state.status_code == 200
        sdata = state.json()
        assert sdata["adapter_mode"] == "sim_ra2"
        assert len(sdata["votes"]) == 4
        assert len(sdata["snapshot"]["players"]) == 5

        # /api/vote valid & 400 invalid
        v_ok = client.post("/api/vote", json={"choice": "1"})
        assert v_ok.status_code == 200
        assert v_ok.json()["tactic"] == "focus_turrets"
        assert v_ok.json()["votes"] == 1
        assert v_ok.json()["switched"] is True
        assert v_ok.json()["active_tactic"] == "focus_turrets"

        v_bad = client.post("/api/vote", json={"choice": "invalid_choice"})
        assert v_bad.status_code == 400

        # /api/command valid CN & EN immediate tactic switch + 400 blank
        cmd_cn = client.post("/api/command", json={"text": "断敌经济，切矿车"})
        assert cmd_cn.status_code == 200
        assert cmd_cn.json()["active_tactic"] == "raid_economy"

        cmd_allout_cn = client.post("/api/command", json={"text": "果断总攻"})
        assert cmd_allout_cn.status_code == 200
        assert cmd_allout_cn.json()["active_tactic"] == "all_out_attack"

        cmd_boom_cn = client.post("/api/command", json={"text": "先补矿发育"})
        assert cmd_boom_cn.status_code == 200
        assert cmd_boom_cn.json()["active_tactic"] == "boom_economy"

        cmd_en = client.post("/api/command", json={"text": "All-out push their ConYard!"})
        assert cmd_en.status_code == 200
        assert cmd_en.json()["active_tactic"] == "all_out_attack"

        cmd_blank = client.post("/api/command", json={"text": "    "})
        assert cmd_blank.status_code == 400

        # While a human directive is still active, votes are counted without overriding active_tactic
        v_during_override = client.post("/api/vote", json={"choice": "4"})
        assert v_during_override.status_code == 200
        assert v_during_override.json()["switched"] is False
        assert v_during_override.json()["active_tactic"] == "all_out_attack"

        # /api/rules toggles fair_mode, cash_floor, prod_multiplier
        rules_res = client.post(
            "/api/rules",
            json={"fair_mode": True, "cash_floor": 9000, "prod_multiplier": 3.5},
        )
        assert rules_res.status_code == 200
        rules = rules_res.json()["rules"]
        assert rules["fair_mode"] is True
        assert rules["cash_floor"] == 9000
        assert rules["prod_multiplier"] == 3.5

        # /api/mode switch ra2_web <-> sim_ra2
        m_web = client.post("/api/mode", json={"mode": "ra2_web"})
        assert m_web.status_code == 200
        assert m_web.json()["adapter_mode"] == "ra2_web"
        web_state = client.get("/api/state").json()
        assert web_state["snapshot"]["adapter"] == "ra2_web"
        assert web_state["snapshot"]["rules"]["fair_mode"] is True

        m_sim = client.post("/api/mode", json={"mode": "sim_ra2"})
        assert m_sim.status_code == 200
        assert m_sim.json()["adapter_mode"] == "sim_ra2"

        # /api/llm/think triggers fallback decision (llm_enabled=False) respecting directive,
        # then clears user_directive so subsequent audience votes can steer again
        think_res = client.post("/api/llm/think")
        assert think_res.status_code == 200
        dec = think_res.json()["decision"]
        assert dec["source"] == "fallback"
        assert dec["tactic"] == "all_out_attack"
        assert client.get("/api/state").json()["user_directive"] == ""

        # Now that fallback processed the directive, a vote can steer again
        v_after_fallback = client.post("/api/vote", json={"choice": "4"})
        assert v_after_fallback.status_code == 200
        assert v_after_fallback.json()["switched"] is True
        assert v_after_fallback.json()["active_tactic"] == "frontline_focus"

        # /api/lessons returns stored lessons list
        lessons_res = client.get("/api/lessons")
        assert lessons_res.status_code == 200
        assert isinstance(lessons_res.json()["lessons"], list)

        # /api/match/reset increments match_number and clears votes/directive
        before_match = client.get("/api/health").json()["match_number"]
        reset_res = client.post("/api/match/reset")
        assert reset_res.status_code == 200
        after_state = client.get("/api/state").json()
        assert after_state["snapshot"]["match_number"] == before_match + 1
        assert after_state["user_directive"] == ""
        assert all(v["votes"] == 0 for v in after_state["votes"])


def test_ws_warroom_initial_state_ping_and_vote(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        with client.websocket_connect("/ws/warroom") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "state"
            assert initial["data"]["adapter_mode"] == "sim_ra2"

            ws.send_json({"type": "ping"})
            pong = _receive_until_type(ws, "pong")
            assert isinstance(pong["ts"], float)

            ws.send_json({"type": "vote", "choice": "2"})
            # Wait for a state frame reflecting the cast vote (or read via HTTP after ping round-trip)
            ws.send_json({"type": "ping"})
            _receive_until_type(ws, "pong")

        state = client.get("/api/state").json()
        raid_opt = next(v for v in state["votes"] if v["key"] == "2")
        assert raid_opt["votes"] == 1
        assert state["active_tactic"] == "raid_economy"


def test_ws_engine_bridge_handshake_state_commands_and_disconnect(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        with client.websocket_connect("/ws/engine") as ws:
            ws.send_json({"type": "hello", "bot": "AiCarryBot", "country": "Russia"})
            ack = _receive_until_type(ws, "ack")
            assert ack["version"]
            assert "rules" in ack

            ws.send_json(
                {
                    "type": "state",
                    "payload": {
                        "match_number": 1,
                        "map_name": "Rekoool fast (2-6)",
                        "tick": 30,
                        "elapsed_s": 2.0,
                        "cash": 4500,
                        "power_provided": 300,
                        "power_used": 120,
                        "own_units": [
                            {
                                "id": 101,
                                "code": "APOC",
                                "name_zh": "天启坦克",
                                "name_en": "Apocalypse Tank",
                                "owner": "AiCarryBot",
                                "category": "armor",
                                "x": 50.0,
                                "y": 65.0,
                                "hp": 800.0,
                                "max_hp": 800.0,
                                "is_self": True,
                            }
                        ],
                        "own_buildings": [
                            {
                                "id": 100,
                                "code": "NACNST",
                                "name_zh": "苏军建造厂",
                                "name_en": "Soviet ConYard",
                                "owner": "AiCarryBot",
                                "category": "conyard",
                                "x": 50.0,
                                "y": 82.0,
                                "hp": 1600.0,
                                "max_hp": 1600.0,
                                "is_self": True,
                            }
                        ],
                        "visible_enemies": [
                            {
                                "id": 201,
                                "code": "MTNK",
                                "name_zh": "灰熊坦克",
                                "name_en": "Grizzly Tank",
                                "owner": "Korea",
                                "category": "armor",
                                "x": 50.0,
                                "y": 40.0,
                                "hp": 340.0,
                                "max_hp": 340.0,
                                "is_self": False,
                            }
                        ],
                        "visible_enemy_buildings": [],
                    },
                }
            )
            cmd_frame = _receive_until_type(ws, "commands")
            assert isinstance(cmd_frame["commands"], list)
            assert len(cmd_frame["commands"]) > 0
            kinds = {c["kind"] for c in cmd_frame["commands"]}
            assert "order_units" in kinds
            assert "focus_camera" in kinds

            health_live = client.get("/api/health").json()
            assert health_live["ra2_engine_connected"] is True
            assert health_live["adapter_mode"] == "ra2_web"

        # After engine WebSocket disconnects, connected flag resets cleanly
        health_after = client.get("/api/health").json()
        assert health_after["ra2_engine_connected"] is False


@pytest.mark.asyncio
async def test_slow_llm_decision_does_not_overwrite_midflight_user_override(tmp_path: Path) -> None:
    settings = Settings(llm_enabled=True, data_dir=tmp_path)
    rt = CarryRuntime(settings=settings)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_decide(*_args: Any, **_kwargs: Any) -> CommanderDecision:
        started.set()
        await release.wait()
        return CommanderDecision(
            tactic=TacticId.ALL_OUT_ATTACK,
            production_focus="v3",
            commentary_zh="过期的总攻建议",
            commentary_en="Stale all-out attack decision",
            source="deepseek",
        )

    rt.commander.decide = slow_decide  # type: ignore[method-assign]
    rt._wake_llm.clear()

    think_task = asyncio.create_task(rt.trigger_llm_think())
    await started.wait()

    # Mid-flight commander override arrives while slow LLM request is in flight
    rt.apply_user_command("defend base")
    rt._wake_llm.clear()  # Simulate _llm_loop_worker having cleared before trigger_llm_think
    assert rt.active_tactic is TacticId.DEFEND_BASE
    assert rt.user_directive == "defend base"

    release.set()
    await think_task

    # Stale decision must be discarded, tactic & directive preserved, and LLM woken to re-think
    assert rt.active_tactic is TacticId.DEFEND_BASE
    assert rt.user_directive == "defend base"
    assert rt.production_focus == "apocalypse"
    assert rt._wake_llm.is_set() is True


def test_security_origin_csrf_and_ws_origin_guards(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Cross-site Origin rejected with 403 on state-changing POST endpoints (including body-less)
        for path in ("/api/match/reset", "/api/llm/think"):
            res = client.post(path, headers={"Origin": "https://evil.example"})
            assert res.status_code == 403

        res_cmd = client.post(
            "/api/command",
            json={"text": "all out"},
            headers={"Origin": "https://evil.example"},
        )
        assert res_cmd.status_code == 403

        # Absent Origin with Sec-Fetch-Site: cross-site also rejected with 403
        res_sfs = client.post("/api/match/reset", headers={"Sec-Fetch-Site": "cross-site"})
        assert res_sfs.status_code == 403

        # Allowed local Origin succeeds cleanly
        res_ok = client.post("/api/match/reset", headers={"Origin": "http://127.0.0.1:8790"})
        assert res_ok.status_code == 200

        # Cross-site Origin on /ws/warroom rejected with WS code 1008
        with pytest.raises(WebSocketDisconnect) as exc_war:
            with client.websocket_connect("/ws/warroom", headers={"Origin": "https://evil.example"}):
                pass
        assert exc_war.value.code == 1008

        # Cross-site Origin on /ws/engine rejected with WS code 1008
        with pytest.raises(WebSocketDisconnect) as exc_eng:
            with client.websocket_connect("/ws/engine", headers={"Origin": "https://evil.example"}):
                pass
        assert exc_eng.value.code == 1008

        # Allowed local Origins connect cleanly to both WebSockets
        with client.websocket_connect("/ws/warroom", headers={"Origin": "http://127.0.0.1:8790"}) as ws_w:
            assert ws_w.receive_json()["type"] == "state"

        with client.websocket_connect("/ws/engine", headers={"Origin": "http://127.0.0.1:4000"}) as ws_e:
            ws_e.send_json({"type": "hello"})
            assert _receive_until_type(ws_e, "ack")["version"]


def test_ws_warroom_and_engine_message_validation_and_size_caps(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        with client.websocket_connect("/ws/warroom") as ws:
            assert ws.receive_json()["type"] == "state"

            # Command exceeding 400 chars rejected cleanly via CommandRequest validation
            ws.send_json({"type": "command", "text": "x" * 401})
            err = _receive_until_type(ws, "error")
            assert "command" in err["detail"].lower()
            assert client.get("/api/state").json()["user_directive"] == ""

            # Vote exceeding 64 chars rejected cleanly via VoteRequest validation
            ws.send_json({"type": "vote", "choice": "1" * 65})
            err_vote = _receive_until_type(ws, "error")
            assert "vote" in err_vote["detail"].lower()

            # Payload exceeding 4096 bytes rejected cleanly without crashing socket
            ws.send_text(json.dumps({"type": "command", "text": "a" * 5000}))
            err_big = _receive_until_type(ws, "error")
            assert "large" in err_big["detail"].lower()

            # Connection remains healthy after rejections
            ws.send_json({"type": "ping"})
            assert _receive_until_type(ws, "pong")["type"] == "pong"

        # /ws/engine rejects messages > 512 KiB and closes with 1009
        with client.websocket_connect("/ws/engine") as ws_eng:
            ws_eng.send_text("{" + (" " * 530000) + "}")
            err_eng = _receive_until_type(ws_eng, "error")
            assert "large" in err_eng["detail"].lower()
            with pytest.raises(WebSocketDisconnect) as exc_big:
                ws_eng.receive_json()
            assert exc_big.value.code == 1009


@pytest.mark.asyncio
async def test_broadcast_drops_stalled_ws_client_without_blocking_healthy_client(tmp_path: Path) -> None:
    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path))
    received: list[Dict[str, Any]] = []

    class _HealthyWS:
        async def send_json(self, data: Dict[str, Any]) -> None:
            received.append(data)

    class _StalledWS:
        async def send_json(self, _data: Dict[str, Any]) -> None:
            await asyncio.sleep(5.0)

    healthy = _HealthyWS()
    stalled = _StalledWS()
    rt._warroom_clients.add(healthy)  # type: ignore[arg-type]
    rt._warroom_clients.add(stalled)  # type: ignore[arg-type]

    await rt._broadcast_warroom_state()

    assert len(received) == 1
    assert received[0]["type"] == "state"
    assert healthy in rt._warroom_clients
    assert stalled not in rt._warroom_clients


@pytest.mark.asyncio
async def test_fast_loop_worker_survives_exception_and_clears_directive_on_auto_rematch(tmp_path: Path) -> None:
    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path, tick_hz=30.0))
    assert rt.sim_fast_loop is not rt.ra2_fast_loop

    # Verify auto-rematch clears user_directive
    rt.apply_user_command("先拆塔")
    assert rt.user_directive == "先拆塔"
    rt.sim_adapter.reset_match(increment_match=True)  # Simulates sandbox auto-rematch to match #2
    rt._handle_snapshot_lifecycle(rt.sim_adapter.snapshot())
    assert rt.user_directive == ""

    # Verify _fast_loop_worker catches unexpected exceptions without dying
    calls = 0
    orig_step = rt.sim_adapter.step

    def _flaky_step(dt: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient sim hiccup")
        orig_step(dt)

    rt.sim_adapter.step = _flaky_step  # type: ignore[method-assign]
    await rt.start()
    try:
        for _ in range(30):
            if calls >= 3:
                break
            await asyncio.sleep(0.02)
        assert calls >= 3
        fast_task = next(t for t in rt._tasks if t.get_name() == "ai-carry-fast-loop")
        assert not fast_task.done()
    finally:
        await rt.stop()


def test_ws_engine_records_separate_lessons_across_ra2_rematches(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        with client.websocket_connect("/ws/engine") as ws:
            # Match 1 finishes at tick 200
            ws.send_json(
                {
                    "type": "state",
                    "payload": {
                        "match_number": 1,
                        "tick": 200,
                        "elapsed_s": 13.3,
                        "match_over": True,
                        "winner_zh": "AI 代打胜利！",
                        "winner_en": "AI Carry Victory!",
                        "players": [
                            {
                                "slot": 0,
                                "id": "self",
                                "name_zh": "AI 代打",
                                "name_en": "AI Carry",
                                "faction_zh": "苏俄",
                                "faction_en": "Soviet",
                                "color_name_zh": "红",
                                "color_name_en": "Red",
                                "color_hex": "#ef4444",
                                "alive": True,
                                "is_self": True,
                            }
                        ],
                    },
                }
            )
            _receive_until_type(ws, "commands")

            # Match 2 begins at tick 10 (payload still sends match_number=1) and ends at tick 150
            ws.send_json({"type": "state", "payload": {"match_number": 1, "tick": 10, "match_over": False}})
            _receive_until_type(ws, "commands")
            ws.send_json(
                {
                    "type": "state",
                    "payload": {
                        "match_number": 1,
                        "tick": 150,
                        "elapsed_s": 10.0,
                        "match_over": True,
                        "winner_zh": "AI 代打胜利！",
                        "winner_en": "AI Carry Victory!",
                        "players": [
                            {
                                "slot": 0,
                                "id": "self",
                                "name_zh": "AI 代打",
                                "name_en": "AI Carry",
                                "faction_zh": "苏俄",
                                "faction_en": "Soviet",
                                "color_name_zh": "红",
                                "color_name_en": "Red",
                                "color_hex": "#ef4444",
                                "alive": True,
                                "is_self": True,
                            }
                        ],
                    },
                }
            )
            _receive_until_type(ws, "commands")

        lessons = client.get("/api/lessons").json()["lessons"]
        assert [l["match"] for l in lessons] == [1, 2]


def test_interleaved_adapter_snapshots_do_not_thrash_override_seq_or_directive(tmp_path: Path) -> None:
    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path))
    assert rt.adapter_mode == "sim_ra2"

    # Establish sim_ra2 at match 5, then apply a commander directive
    rt._handle_snapshot_lifecycle(GameSnapshot(adapter="sim_ra2", match_number=5, tick=40))
    rt.apply_user_command("先拆塔")
    seq_before = rt._override_seq
    assert rt.user_directive == "先拆塔"

    # Interleave sim_ra2 (match 5) and ra2_web (match 1 & match 2) snapshots while adapter_mode == "sim_ra2"
    for ra2_match in (1, 1, 2, 1):
        rt._handle_snapshot_lifecycle(GameSnapshot(adapter="ra2_web", match_number=ra2_match, tick=15))
        rt._handle_snapshot_lifecycle(GameSnapshot(adapter="sim_ra2", match_number=5, tick=45))
        assert rt._override_seq == seq_before
        assert rt.user_directive == "先拆塔"

    # A genuine match transition on the active adapter (sim_ra2: 5 -> 6) still clears directive & bumps seq
    rt._handle_snapshot_lifecycle(GameSnapshot(adapter="sim_ra2", match_number=6, tick=1))
    assert rt._override_seq == seq_before + 1
    assert rt.user_directive == ""


@pytest.mark.asyncio
async def test_broadcast_closes_timed_out_and_errored_warroom_clients(tmp_path: Path) -> None:
    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path))
    received: list[Dict[str, Any]] = []

    class _HealthyWS:
        def __init__(self) -> None:
            self.closed_codes: list[int] = []

        async def send_json(self, data: Dict[str, Any]) -> None:
            received.append(data)

        async def close(self, code: int = 1000) -> None:
            self.closed_codes.append(code)

    class _SlowWS:
        def __init__(self) -> None:
            self.closed_codes: list[int] = []

        async def send_json(self, _data: Dict[str, Any]) -> None:
            await asyncio.sleep(5.0)

        async def close(self, code: int = 1000) -> None:
            self.closed_codes.append(code)

    class _ErroredWS:
        def __init__(self) -> None:
            self.closed_codes: list[int] = []

        async def send_json(self, _data: Dict[str, Any]) -> None:
            raise RuntimeError("broken pipe")

        async def close(self, code: int = 1000) -> None:
            self.closed_codes.append(code)

    class _BackpressuredCloseWS:
        def __init__(self) -> None:
            self.closed_codes: list[int] = []

        async def send_json(self, _data: Dict[str, Any]) -> None:
            raise RuntimeError("backpressure")

        async def close(self, code: int = 1000) -> None:
            # Exceeds the old 0.25s inline timeout — must finish cleanly in background task
            await asyncio.sleep(0.35)
            self.closed_codes.append(code)

    class _HangingCloseWS:
        def __init__(self) -> None:
            self.close_attempted = False

        async def send_json(self, _data: Dict[str, Any]) -> None:
            raise RuntimeError("stalled socket")

        async def close(self, code: int = 1000) -> None:
            self.close_attempted = True
            await asyncio.sleep(5.0)

    healthy = _HealthyWS()
    slow = _SlowWS()
    errored = _ErroredWS()
    backpressured = _BackpressuredCloseWS()
    hanging_close = _HangingCloseWS()
    for ws in (healthy, slow, errored, backpressured, hanging_close):
        rt._warroom_clients.add(ws)  # type: ignore[arg-type]

    try:
        await rt._broadcast_warroom_state()

        assert len(received) == 1
        assert healthy in rt._warroom_clients
        assert healthy.closed_codes == []

        assert slow not in rt._warroom_clients
        assert slow.closed_codes == [1013]

        assert errored not in rt._warroom_clients
        assert errored.closed_codes == [1013]

        # Background close did not block _broadcast_warroom_state, and completes past 0.25s
        assert backpressured not in rt._warroom_clients
        assert backpressured.closed_codes == []
        assert hanging_close not in rt._warroom_clients
        assert hanging_close.close_attempted is True

        await asyncio.sleep(0.45)
        assert backpressured.closed_codes == [1013]
    finally:
        await rt.stop()


@pytest.mark.asyncio
async def test_ws_warroom_handles_runtime_error_disconnect_quietly(tmp_path: Path) -> None:
    app = create_app(settings=Settings(llm_enabled=False, data_dir=tmp_path, tick_hz=10.0))
    rt: CarryRuntime = app.state.runtime
    ws_route = next(r for r in app.routes if getattr(r, "path", None) == "/ws/warroom")
    endpoint = ws_route.endpoint

    class _DroppedClientWS:
        def __init__(self, *, fail_on_pong: bool) -> None:
            self.headers: Dict[str, str] = {"origin": "http://127.0.0.1:8790"}
            self.fail_on_pong = fail_on_pong
            self.sent: list[Dict[str, Any]] = []
            self.accepted = False
            self._recv_count = 0

        async def accept(self) -> None:
            self.accepted = True

        async def send_json(self, data: Dict[str, Any]) -> None:
            if self.fail_on_pong and data.get("type") == "pong":
                raise RuntimeError(
                    "Unexpected ASGI message 'websocket.send', after sending 'websocket.close'"
                )
            self.sent.append(data)

        async def receive_text(self) -> str:
            self._recv_count += 1
            if self._recv_count == 1:
                return json.dumps({"type": "ping"})
            raise RuntimeError('Cannot call "receive" once a disconnect message has been received.')

        async def close(self, code: int = 1000) -> None:
            pass

    # 1. RuntimeError raised when replying pong to a previously closed slow client exits cleanly
    ws_pong_err = _DroppedClientWS(fail_on_pong=True)
    await endpoint(ws_pong_err)
    assert ws_pong_err.accepted is True
    assert ws_pong_err not in rt._warroom_clients

    # 2. RuntimeError raised by receive_text on a disconnected socket also exits cleanly
    ws_recv_err = _DroppedClientWS(fail_on_pong=False)
    await endpoint(ws_recv_err)
    assert ws_recv_err.accepted is True
    assert ws_recv_err not in rt._warroom_clients
    assert any(m.get("type") == "pong" for m in ws_recv_err.sent)

    # 3. Client already dropped from _warroom_clients exits quietly on next ping without sending pong
    class _AlreadyDiscardedWS(_DroppedClientWS):
        async def receive_text(self) -> str:
            rt._warroom_clients.discard(self)  # type: ignore[arg-type]
            return json.dumps({"type": "ping"})

    ws_discarded = _AlreadyDiscardedWS(fail_on_pong=True)
    await endpoint(ws_discarded)
    assert ws_discarded not in rt._warroom_clients
    assert all(m.get("type") != "pong" for m in ws_discarded.sent)


@pytest.mark.asyncio
async def test_openra_tcp_mode_runs_in_thread_with_single_inflight_guard(tmp_path: Path) -> None:
    import threading
    import time

    from ai_carry.core.models import BuildingState, UnitState

    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path, tick_hz=30.0))
    assert rt.openra_fast_loop is not rt.sim_fast_loop
    assert rt.openra_fast_loop is not rt.ra2_fast_loop

    main_tid = threading.get_ident()
    poll_tids: list[int] = []
    apply_tids: list[int] = []
    applied_batches: list[list[Any]] = []
    in_flight = 0
    max_concurrent = 0
    tick_counter = 0
    lock = threading.Lock()

    def _mock_poll_once() -> bool:
        nonlocal in_flight, max_concurrent, tick_counter
        with lock:
            in_flight += 1
            max_concurrent = max(max_concurrent, in_flight)
            poll_tids.append(threading.get_ident())
            tick_counter += 1
            t = tick_counter
        time.sleep(0.12)
        with rt.openra_adapter._lock:
            rt.openra_adapter._connected = True
            rt.openra_adapter._latest = GameSnapshot(
                game="openra_ra",
                adapter="openra_tcp",
                match_number=1,
                tick=t * 15,
                cash=1200,
                power_provided=300,
                power_used=100,
                own_buildings=[
                    BuildingState(
                        id=1,
                        code="FACT",
                        name_zh="建造厂",
                        name_en="ConYard",
                        owner="self",
                        category="conyard",
                        x=50.0,
                        y=80.0,
                        hp=1500.0,
                        max_hp=1500.0,
                        is_self=True,
                    )
                ],
                own_units=[
                    UnitState(
                        id=10,
                        code="3TNK",
                        name_zh="重型坦克",
                        name_en="Heavy Tank",
                        owner="self",
                        category="armor",
                        x=50.0,
                        y=60.0,
                        hp=400.0,
                        max_hp=400.0,
                        is_self=True,
                    )
                ],
            )
        with lock:
            in_flight -= 1
        return True

    def _mock_apply_commands(cmds: list[Any]) -> int:
        with lock:
            apply_tids.append(threading.get_ident())
            applied_batches.append(list(cmds))
        return len(cmds)

    rt.openra_adapter.poll_once = _mock_poll_once  # type: ignore[method-assign]
    rt.openra_adapter.apply_commands = _mock_apply_commands  # type: ignore[method-assign]
    rt.set_mode("openra_tcp")
    assert rt.current_adapter is rt.openra_adapter
    assert rt.fast_loop is rt.openra_fast_loop

    await rt.start()
    try:
        for _ in range(40):
            if len(applied_batches) >= 2:
                break
            await asyncio.sleep(0.03)
        assert len(applied_batches) >= 2
        assert max_concurrent == 1
        assert all(tid != main_tid for tid in poll_tids)
        assert all(tid != main_tid for tid in apply_tids)
        state = rt.build_warroom_state()
        assert state.adapter_mode == "openra_tcp"
        assert state.snapshot.adapter == "openra_tcp"
    finally:
        await rt.stop()


def test_http_api_mode_switch_supports_openra_tcp(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        rt: CarryRuntime = client.app.state.runtime  # type: ignore[attr-defined]
        rt.openra_adapter.poll_once = lambda: False  # type: ignore[method-assign]
        res = client.post("/api/mode", json={"mode": "openra_tcp"})
        assert res.status_code == 200
        assert res.json()["adapter_mode"] == "openra_tcp"

        health = client.get("/api/health").json()
        assert health["adapter_mode"] == "openra_tcp"
        assert health["openra_connected"] is False

        state = client.get("/api/state").json()
        assert state["adapter_mode"] == "openra_tcp"
        assert state["snapshot"]["adapter"] == "openra_tcp"

