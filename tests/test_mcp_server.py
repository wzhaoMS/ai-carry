from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import ai_carry.mcp_server as mcp_mod
from ai_carry.config import Settings
from ai_carry.core.models import TacticId
from ai_carry.server import CarryRuntime, MAX_DIRECT_ORDERS, create_app


def _make_app(tmp_path: Path):
    settings = Settings(llm_enabled=False, data_dir=tmp_path, tick_hz=10.0)
    return create_app(settings=settings)


@pytest.fixture
def mcp_asgi_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Wire ai_carry.mcp_server directly to an in-process FastAPI app via ASGITransport."""
    app = _make_app(tmp_path)
    transport = httpx.ASGITransport(app=app)
    monkeypatch.setattr(mcp_mod, "_http_transport", transport)
    monkeypatch.setattr(mcp_mod, "_base_url_override", "http://testserver")
    return app


def _seed_ra2_protected_units(rt: CarryRuntime) -> None:
    """Populate ra2_web adapter with normal armor plus protected MCV/SMCV/AMCV/support units."""
    rt.set_mode("ra2_web")
    rt.ra2_adapter.ingest_engine_state(
        {
            "match_number": 1,
            "map_name": "Rekoool fast (2-6)",
            "tick": 50,
            "elapsed_s": 3.3,
            "cash": 5000,
            "power_provided": 300,
            "power_used": 100,
            "own_units": [
                {
                    "id": 10,
                    "code": "HTNK",
                    "name_zh": "犀牛坦克",
                    "name_en": "Rhino Tank",
                    "owner": "self",
                    "category": "armor",
                    "x": 50.0,
                    "y": 70.0,
                    "hp": 420.0,
                    "max_hp": 420.0,
                    "is_self": True,
                },
                {
                    "id": 91,
                    "code": "MCV",
                    "name_zh": "基地车",
                    "name_en": "MCV",
                    "owner": "self",
                    "category": "armor",  # OpenRA-style MCV with category=armor must still be blocked
                    "x": 50.0,
                    "y": 85.0,
                    "hp": 1000.0,
                    "max_hp": 1000.0,
                    "is_self": True,
                },
                {
                    "id": 92,
                    "code": "SMCV",
                    "name_zh": "苏军基地车",
                    "name_en": "Soviet MCV",
                    "owner": "self",
                    "category": "support",
                    "x": 52.0,
                    "y": 85.0,
                    "hp": 1000.0,
                    "max_hp": 1000.0,
                    "is_self": True,
                },
                {
                    "id": 93,
                    "code": "AMCV",
                    "name_zh": "盟军基地车",
                    "name_en": "Allied MCV",
                    "owner": "self",
                    "category": "armor",
                    "x": 54.0,
                    "y": 85.0,
                    "hp": 1000.0,
                    "max_hp": 1000.0,
                    "is_self": True,
                },
                {
                    "id": 94,
                    "code": "ENGINEER",
                    "name_zh": "工程师",
                    "name_en": "Engineer",
                    "owner": "self",
                    "category": "support",
                    "x": 48.0,
                    "y": 82.0,
                    "hp": 100.0,
                    "max_hp": 100.0,
                    "is_self": True,
                },
            ],
            "own_buildings": [],
            "visible_enemies": [
                {
                    "id": 201,
                    "code": "MTNK",
                    "name_zh": "灰熊坦克",
                    "name_en": "Grizzly Tank",
                    "owner": "Korea",
                    "category": "armor",
                    "x": 50.0,
                    "y": 30.0,
                    "hp": 340.0,
                    "max_hp": 340.0,
                    "is_self": False,
                }
            ],
            "visible_enemy_buildings": [],
        }
    )
    rt.ra2_adapter.drain_outbound_commands()


# ---------------------------------------------------------------------------
# 1. MCP Server Registration & Protocol Dispatch
# ---------------------------------------------------------------------------


def test_mcp_server_registers_all_8_tools() -> None:
    tools = mcp_mod.mcp._tool_manager.list_tools()
    names = {t.name for t in tools}
    assert len(tools) == 8
    assert names == {
        "get_battlefield_state",
        "set_tactic",
        "send_commander_override",
        "cast_tactical_vote",
        "issue_unit_orders",
        "configure_match",
        "get_post_match_lessons",
        "get_unit_guide",
    }


@pytest.mark.asyncio
async def test_mcp_protocol_call_tool_dispatch() -> None:
    res = await mcp_mod.mcp.call_tool("get_unit_guide", {"faction": "soviet"})
    # Works across mcp 1.x (list[Content]) and mcp 2.x (CallToolResult)
    contents = res.content if hasattr(res, "content") else res
    assert len(contents) >= 1
    payload = json.loads(contents[0].text)
    assert payload["guide"]["faction"] == "Soviet"


# ---------------------------------------------------------------------------
# 2. HTTP Endpoint Tests: POST /api/tactic & POST /api/orders
# ---------------------------------------------------------------------------


def test_api_tactic_valid_validation_and_csrf(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    rt: CarryRuntime = app.state.runtime
    with TestClient(app) as client:
        # Seed a pending human directive and stale fast-loop ticks
        rt.apply_user_command("先防守")
        rt.sim_fast_loop._last_macro_tick = 100
        rt.sim_fast_loop._last_micro_tick = 100
        rt._wake_fast.clear()
        seq_before = rt._override_seq

        res = client.post(
            "/api/tactic",
            json={
                "tactic": "FOCUS_TURRETS",
                "production_focus": "V3",
                "commentary_zh": "V3火箭集火拆光棱塔！",
                "commentary_en": "V3 launchers clearing Prism Towers!",
                "reasoning": "Two enemy Prism Towers block northern ramp.",
            },
            headers={"Origin": "http://127.0.0.1:8790"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["active_tactic"] == "focus_turrets"
        assert body["production_focus"] == "v3"
        assert body["decision"]["commentary_zh"] == "V3火箭集火拆光棱塔！"
        assert body["decision"]["commentary_en"] == "V3 launchers clearing Prism Towers!"
        assert body["decision"]["reasoning"] == "Two enemy Prism Towers block northern ramp."
        assert body["decision"]["source"] == "user"
        assert rt.user_directive == ""
        assert rt._override_seq == seq_before + 1

        # Default commentary populated when omitted
        res_default = client.post("/api/tactic", json={"tactic": "raid_economy"})
        assert res_default.status_code == 200
        assert res_default.json()["decision"]["commentary_zh"]
        assert res_default.json()["decision"]["commentary_en"]

        # Strict Pydantic validation failures
        assert client.post("/api/tactic", json={"tactic": "invalid_tactic"}).status_code == 422
        assert client.post("/api/tactic", json={"tactic": "raid_economy", "production_focus": "kirov"}).status_code == 422
        assert client.post("/api/tactic", json={"tactic": "raid_economy", "commentary_zh": "字" * 121}).status_code == 422
        assert client.post("/api/tactic", json={"tactic": "raid_economy", "commentary_en": "x" * 181}).status_code == 422
        assert client.post("/api/tactic", json={"tactic": "raid_economy", "reasoning": "r" * 241}).status_code == 422
        assert client.post("/api/tactic", json={"tactic": "raid_economy", "extra_field": 1}).status_code == 422

        # CSRF / Origin protection
        assert (
            client.post(
                "/api/tactic",
                json={"tactic": "all_out_attack"},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/tactic",
                json={"tactic": "all_out_attack"},
                headers={"Sec-Fetch-Site": "cross-site"},
            ).status_code
            == 403
        )


def test_api_orders_valid_validation_mcv_protection_and_csrf(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    rt: CarryRuntime = app.state.runtime
    with TestClient(app) as client:
        # 1. Valid direct micro orders on sim_ra2
        snap = rt.sim_adapter.snapshot()
        combat_ids = [u.id for u in snap.own_units if u.category == "armor"][:2]
        enemy_id = snap.visible_enemies[0].id

        res_ok = client.post(
            "/api/orders",
            json={
                "orders": [
                    {
                        "kind": "order_units",
                        "unit_ids": combat_ids,
                        "order": "attack",
                        "target_id": enemy_id,
                    },
                    {
                        "kind": "retreat_units",
                        "unit_ids": [combat_ids[0]],
                        "target_x": 50.0,
                        "target_y": 80.0,
                    },
                    {
                        "kind": "queue_production",
                        "item_code": "htnk",
                        "quantity": 2,
                    },
                    {
                        "kind": "focus_camera",
                        "target_x": 50.0,
                        "target_y": 40.0,
                    },
                ]
            },
            headers={"Origin": "http://127.0.0.1:8790"},
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["ok"] is True
        assert res_ok.json()["submitted"] == 4
        assert res_ok.json()["accepted"] >= 4

        # Exact max batch size (32) succeeds; 33 fails with 422
        batch_32 = [{"kind": "focus_camera", "target_x": 50.0, "target_y": 50.0} for _ in range(MAX_DIRECT_ORDERS)]
        assert client.post("/api/orders", json={"orders": batch_32}).status_code == 200
        batch_33 = [{"kind": "focus_camera", "target_x": 50.0, "target_y": 50.0} for _ in range(MAX_DIRECT_ORDERS + 1)]
        assert client.post("/api/orders", json={"orders": batch_33}).status_code == 422

        # Strict Pydantic validation failures
        assert client.post("/api/orders", json={"orders": []}).status_code == 422
        assert client.post("/api/orders", json={"orders": [{"kind": "apply_rules"}]}).status_code == 422
        assert client.post("/api/orders", json={"orders": [{"kind": "set_tactic"}]}).status_code == 422
        assert client.post("/api/orders", json={"orders": [{"kind": "invalid_kind"}]}).status_code == 422
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "order_units", "unit_ids": [], "order": "attack", "target_id": enemy_id}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "order_units", "unit_ids": [True], "order": "stop"}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "order_units", "unit_ids": [0], "order": "stop"}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "order_units", "unit_ids": combat_ids, "order": "deploy", "target_x": 10, "target_y": 10}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "order_units", "unit_ids": combat_ids, "order": "move"}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "focus_camera", "target_x": 10.0}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "queue_production", "item_code": "bad code!", "quantity": 1}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "queue_production", "item_code": "HTNK", "quantity": 9}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "focus_camera", "target_x": 50.0, "target_y": 50.0, "extra": 1}]},
            ).status_code
            == 422
        )

        # 2. Server-side MCV / SMCV / AMCV / support protection (atomic batch rejection!)
        _seed_ra2_protected_units(rt)
        for protected_id in (91, 92, 93, 94):
            for kind in ("order_units", "retreat_units"):
                order: dict[str, Any] = {"kind": kind, "unit_ids": [protected_id], "target_x": 50.0, "target_y": 30.0}
                if kind == "order_units":
                    order["order"] = "attack_move"
                # Include a distinct valid command earlier in the same batch to verify atomic rejection
                res_prot = client.post(
                    "/api/orders",
                    json={
                        "orders": [
                            {"kind": "queue_production", "item_code": "TESLA", "quantity": 1},
                            order,
                        ]
                    },
                )
                assert res_prot.status_code == 400
                assert "protected" in res_prot.json()["detail"].lower()
                # Atomic: the valid queue_production(TESLA) earlier in the rejected batch must NOT be enqueued
                queued_after_reject = rt.ra2_adapter.drain_outbound_commands()
                assert not any(
                    c.get("kind") == "queue_production" and c.get("item_code") == "TESLA"
                    for c in queued_after_reject
                )

        # Normal combat unit (id=10, HTNK) in ra2_web is accepted and queued
        res_tank = client.post(
            "/api/orders",
            json={
                "orders": [
                    {"kind": "order_units", "unit_ids": [10], "order": "attack", "target_id": 201},
                ]
            },
        )
        assert res_tank.status_code == 200
        outbound = rt.ra2_adapter.drain_outbound_commands()
        assert any(
            c.get("kind") == "order_units"
            and c.get("unit_ids") == [10]
            and c.get("order") == "attack"
            and c.get("target_id") == 201
            for c in outbound
        )

        # 3. CSRF / Origin protection
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "focus_camera", "target_x": 50.0, "target_y": 50.0}]},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/orders",
                json={"orders": [{"kind": "focus_camera", "target_x": 50.0, "target_y": 50.0}]},
                headers={"Sec-Fetch-Site": "cross-site"},
            ).status_code
            == 403
        )


# ---------------------------------------------------------------------------
# 3. End-to-End MCP Tool Tests (All 8 Tools via httpx.ASGITransport)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_tool_get_battlefield_state(mcp_asgi_app) -> None:
    full = await mcp_mod.get_battlefield_state(include_units=True, max_units=5)
    assert full["adapter_mode"] == "sim_ra2"
    assert full["engine_connected"] is True
    assert full["fog_safe"] is True
    assert full["economy"]["cash"] > 0
    assert full["forces_summary"]["own_units_total"] >= 10
    assert full["units_included"] is True
    assert len(full["own_units"]) == 5
    assert full["own_units_truncated"] == full["forces_summary"]["own_units_total"] - 5
    assert len(full["visible_enemies"]) == 5
    assert "active_tactic" in full["tactic"]
    assert len(full["votes"]) == 4

    compact = await mcp_mod.get_battlefield_state(include_units=False)
    assert compact["units_included"] is False
    assert compact["own_units"] == []
    assert compact["visible_enemies"] == []
    assert compact["forces_summary"]["own_units_total"] >= 10


@pytest.mark.asyncio
async def test_mcp_tool_set_tactic(mcp_asgi_app) -> None:
    res = await mcp_mod.set_tactic(
        tactic="raid_economy",
        production_focus="rhino",
        commentary_zh="犀牛集群绕后切矿车！",
        commentary_en="Rhino pack flanking enemy Chrono Miners!",
        reasoning="Starve Allied Battle Lab transition.",
    )
    assert res["ok"] is True
    assert res["active_tactic"] == "raid_economy"
    assert res["production_focus"] == "rhino"

    state = await mcp_mod.get_battlefield_state(include_units=False)
    assert state["tactic"]["active_tactic"] == "raid_economy"
    assert state["tactic"]["production_focus"] == "rhino"
    assert state["tactic"]["decision"]["commentary_en"] == "Rhino pack flanking enemy Chrono Miners!"

    with pytest.raises(ValueError, match="Invalid tactic"):
        await mcp_mod.set_tactic(tactic="nuke_everything")

    with pytest.raises(ValueError, match="Invalid production_focus"):
        await mcp_mod.set_tactic(tactic="raid_economy", production_focus="kirov")


@pytest.mark.asyncio
async def test_mcp_tool_send_commander_override_and_cast_vote(mcp_asgi_app) -> None:
    vote_res = await mcp_mod.cast_tactical_vote("1")
    assert vote_res["ok"] is True
    assert vote_res["tactic"] == "focus_turrets"
    assert vote_res["active_tactic"] == "focus_turrets"

    with pytest.raises(ValueError):
        await mcp_mod.cast_tactical_vote("99")

    cmd_res = await mcp_mod.send_commander_override("先拆塔，注意防空！")
    assert cmd_res["ok"] is True
    assert cmd_res["active_tactic"] == "focus_turrets"

    cmd_en = await mcp_mod.send_commander_override("All-out rush their Construction Yard")
    assert cmd_en["ok"] is True
    assert cmd_en["active_tactic"] == "all_out_attack"

    with pytest.raises(ValueError, match="empty"):
        await mcp_mod.send_commander_override("   ")


@pytest.mark.asyncio
async def test_mcp_tool_issue_unit_orders_and_mcv_guard(mcp_asgi_app) -> None:
    rt: CarryRuntime = mcp_asgi_app.state.runtime
    state = await mcp_mod.get_battlefield_state(include_units=True, max_units=20)
    armor_ids = [u["id"] for u in state["own_units"] if u["category"] == "armor"][:2]
    enemy_id = state["visible_enemies"][0]["id"]

    ok_res = await mcp_mod.issue_unit_orders(
        [
            {"kind": "order_units", "unit_ids": armor_ids, "order": "attack", "target_id": enemy_id},
            {"kind": "queue_production", "item_code": "APOC", "quantity": 1},
            {"kind": "focus_camera", "target_x": 50.0, "target_y": 35.0},
        ]
    )
    assert ok_res["ok"] is True
    assert ok_res["submitted"] == 3
    assert ok_res["accepted"] >= 3

    # Client-side strict rejections: invalid kind, empty list, oversized batch (>32)
    with pytest.raises(ValueError, match="non-empty"):
        await mcp_mod.issue_unit_orders([])

    with pytest.raises(ValueError, match="exceeds maximum"):
        await mcp_mod.issue_unit_orders(
            [{"kind": "focus_camera", "target_x": 50.0, "target_y": 50.0} for _ in range(33)]
        )

    with pytest.raises(ValueError, match="Invalid order kind"):
        await mcp_mod.issue_unit_orders([{"kind": "apply_rules", "payload": {"fair_mode": True}}])

    # Server-side MCV / SMCV / AMCV / support protection surfaced clearly through MCP tool
    _seed_ra2_protected_units(rt)
    for bad_uid in (91, 92, 93, 94):
        with pytest.raises(ValueError, match="protected"):
            await mcp_mod.issue_unit_orders(
                [{"kind": "order_units", "unit_ids": [bad_uid], "order": "attack", "target_id": 201}]
            )
        with pytest.raises(ValueError, match="protected"):
            await mcp_mod.issue_unit_orders(
                [{"kind": "retreat_units", "unit_ids": [bad_uid], "target_x": 50.0, "target_y": 85.0}]
            )


@pytest.mark.asyncio
async def test_mcp_tool_configure_match(mcp_asgi_app) -> None:
    before = await mcp_mod.get_battlefield_state(include_units=False)
    start_match = before["match"]["match_number"]

    cfg = await mcp_mod.configure_match(
        adapter_mode="sim_ra2",
        fair_mode=True,
        game_speed=2.0,
        auto_rematch=False,
        reset_match=True,
    )
    assert cfg["ok"] is True
    assert cfg["adapter_mode"] == "sim_ra2"
    assert cfg["rules"]["fair_mode"] is True
    assert cfg["rules"]["game_speed"] == 2.0
    assert cfg["rules"]["auto_rematch"] is False
    assert cfg["reset_performed"] is True

    after = await mcp_mod.get_battlefield_state(include_units=False)
    assert after["match"]["match_number"] == start_match + 1

    # Switch to ra2_web & openra_tcp
    cfg_web = await mcp_mod.configure_match(adapter_mode="ra2_web")
    assert cfg_web["adapter_mode"] == "ra2_web"
    cfg_openra = await mcp_mod.configure_match(adapter_mode="openra_tcp")
    assert cfg_openra["adapter_mode"] == "openra_tcp"

    # Invalid adapter mode / game speed rejected
    with pytest.raises(ValueError, match="Invalid adapter_mode"):
        await mcp_mod.configure_match(adapter_mode="starcraft2")
    with pytest.raises(ValueError, match="game_speed"):
        await mcp_mod.configure_match(game_speed=10.0)


@pytest.mark.asyncio
async def test_mcp_tool_get_post_match_lessons(mcp_asgi_app) -> None:
    empty = await mcp_mod.get_post_match_lessons()
    assert empty["count"] == 0
    assert empty["lessons"] == []
    assert empty["win_rate"] is None

    # Record a match lesson via runtime commander and verify retrieval
    rt: CarryRuntime = mcp_asgi_app.state.runtime
    snap = rt.sim_adapter.snapshot()
    snap.losses_own = 4
    snap.losses_enemy = 20
    for p in snap.players:
        p.alive = p.is_self
    rt.commander.record_match_lesson(snap, TacticId.FOCUS_TURRETS)

    populated = await mcp_mod.get_post_match_lessons()
    assert populated["count"] == 1
    assert populated["wins"] == 1
    assert populated["win_rate"] == 1.0
    assert populated["avg_kd_ratio"] == 5.0
    assert populated["lessons"][0]["closing_tactic"] == "focus_turrets"


@pytest.mark.asyncio
async def test_mcp_tool_get_unit_guide() -> None:
    soviet = await mcp_mod.get_unit_guide("soviet")
    s_guide = soviet["guide"]
    assert s_guide["faction"] == "Soviet"
    unit_codes = {u["code"] for u in s_guide["units"]}
    assert {"HTNK", "FLAK", "V3", "APOC", "HARV"}.issubset(unit_codes)
    counters_text = json.dumps(s_guide["hard_counters"]).lower()
    assert "flak" in counters_text and "rocketeer" in counters_text
    assert "v3" in counters_text and "prism" in counters_text
    assert "rhino" in counters_text and "allied" in counters_text

    allied = await mcp_mod.get_unit_guide("allied")
    assert allied["guide"]["faction"] == "Allied"
    assert any(u["code"] == "ROCK" for u in allied["guide"]["units"])

    openra = await mcp_mod.get_unit_guide("openra")
    assert openra["guide"]["ra2_to_openra_mapping"]["APOC"] == "4tnk"

    all_guides = await mcp_mod.get_unit_guide("all")
    assert set(all_guides["guides"].keys()) == {"soviet", "allied", "openra"}

    with pytest.raises(ValueError, match="Unknown faction"):
        await mcp_mod.get_unit_guide("protoss")


@pytest.mark.asyncio
async def test_apply_tactic_wakes_fast_loop_immediately(tmp_path: Path) -> None:
    import asyncio
    import time

    from ai_carry.server import TacticRequest

    # Slow 2 Hz interval (500ms sleep) makes immediate wakeup unmistakable
    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path, tick_hz=2.0))
    tick_events: list[float] = []
    orig_step = rt.sim_adapter.step

    def _recording_step(dt: float) -> None:
        tick_events.append(time.monotonic())
        orig_step(dt)

    rt.sim_adapter.step = _recording_step  # type: ignore[method-assign]
    await rt.start()
    try:
        # Wait for the first tick to complete and enter the 500ms sleep
        for _ in range(20):
            if tick_events:
                break
            await asyncio.sleep(0.01)
        assert len(tick_events) >= 1
        before_count = len(tick_events)
        t0 = time.monotonic()

        rt.apply_tactic(TacticRequest(tactic=TacticId.ALL_OUT_ATTACK, production_focus="apocalypse"))

        # Must wake well before the 500ms sleep expires
        for _ in range(25):
            if len(tick_events) > before_count:
                break
            await asyncio.sleep(0.01)
        assert len(tick_events) > before_count
        assert (tick_events[-1] - t0) < 0.25
    finally:
        await rt.stop()


@pytest.mark.asyncio
async def test_mcp_connect_error_returns_actionable_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def _failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    monkeypatch.setattr(mcp_mod, "_http_transport", httpx.MockTransport(_failing_handler))
    monkeypatch.setattr(mcp_mod, "_base_url_override", "http://127.0.0.1:8790")

    with pytest.raises(RuntimeError, match="Cannot connect to AI Carry"):
        await mcp_mod.get_post_match_lessons()


@pytest.mark.asyncio
async def test_direct_orders_tagged_and_held_against_fast_loop(tmp_path: Path) -> None:
    from ai_carry.server import OrdersRequest, UnitOrderItem

    rt = CarryRuntime(settings=Settings(llm_enabled=False, data_dir=tmp_path))
    _seed_ra2_protected_units(rt)
    # Ingest at tick 50 with two combat tanks (10, 11)
    rt.ra2_adapter.ingest_engine_state(
        {
            "tick": 50,
            "elapsed_s": 10.0,
            "cash": 4000,
            "own_units": [
                {"id": 10, "code": "HTNK", "name_zh": "犀牛", "name_en": "Rhino", "owner": "self", "category": "armor", "x": 45, "y": 75, "hp": 420, "max_hp": 420, "is_self": True},
                {"id": 11, "code": "HTNK", "name_zh": "犀牛", "name_en": "Rhino", "owner": "self", "category": "armor", "x": 47, "y": 75, "hp": 420, "max_hp": 420, "is_self": True},
            ],
            "visible_enemies": [
                {"id": 201, "code": "MTNK", "name_zh": "灰熊", "name_en": "Grizzly", "owner": "enemy1", "category": "armor", "x": 50, "y": 25, "hp": 340, "max_hp": 340, "is_self": False},
            ],
        }
    )
    res = await rt.apply_direct_orders(
        OrdersRequest(
            orders=[UnitOrderItem(kind="order_units", unit_ids=[10, 11], order="move", target_x=10.0, target_y=90.0)]
        )
    )
    assert res["ok"] is True
    outbound = rt.ra2_adapter.drain_outbound_commands()
    assert outbound[0]["payload"] == {"source": "direct"}

    # Next engine push at tick 60 must NOT overwrite held units 10 & 11
    snap_60 = rt.ra2_adapter.snapshot()
    snap_60.tick = 60
    cmds_60 = rt.ra2_fast_loop.plan_tick(snap_60, TacticId.ALL_OUT_ATTACK)
    assert not any(
        c.kind in ("order_units", "retreat_units") and (10 in c.unit_ids or 11 in c.unit_ids)
        for c in cmds_60
    )

    # Once hold expires (tick >= 50 + 90), autonomous micro resumes normally
    snap_150 = rt.ra2_adapter.snapshot()
    snap_150.tick = 150
    cmds_150 = rt.ra2_fast_loop.plan_tick(snap_150, TacticId.ALL_OUT_ATTACK)
    assert any(c.kind == "order_units" and 10 in c.unit_ids for c in cmds_150)


def test_load_dotenv_file_preserves_existing_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    from ai_carry.config import load_dotenv_file

    env_file = tmp_path / ".env"
    env_file.write_text(
        '# comment\nLLM_MODEL="gpt-4o-mini"\nexport LLM_BASE_URL=https://api.openai.com/v1\nEXISTING_TEST_KEY=from_file\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("EXISTING_TEST_KEY", "from_process")

    assert load_dotenv_file(env_file) is True
    assert os.environ["LLM_MODEL"] == "gpt-4o-mini"
    assert os.environ["LLM_BASE_URL"] == "https://api.openai.com/v1"
    assert os.environ["EXISTING_TEST_KEY"] == "from_process"

