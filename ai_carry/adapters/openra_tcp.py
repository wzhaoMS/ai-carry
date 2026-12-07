from __future__ import annotations

import json
import math
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Set, Tuple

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

API_VERSION = "1.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7445

# Mapping from AI Carry / RA2 fast_loop.py item codes to OpenRA / OpenCodeAlert unit/building codes.
RA2_TO_OPENRA_ITEM: Dict[str, str] = {
    # Core fast_loop.py production codes
    "NAPOWR": "powr",
    "NAREFN": "proc",
    "NAWEAP": "weap",
    "HARV": "harv",
    "FLAK": "ftrk",
    "HTNK": "3tnk",
    "APOC": "4tnk",
    "V3": "v2rl",
    # Extended RA2 <-> OpenRA codes
    "GAPOWR": "powr",
    "GAREFN": "proc",
    "GAWEAP": "weap",
    "NACNST": "fact",
    "GACNST": "fact",
    "NAHAND": "barr",
    "GAPILE": "tent",
    "NATECH": "stek",
    "GATECH": "atek",
    "NARADR": "dome",
    "NADEPT": "fix",
    "TESLA": "tsla",
    "PRISM": "tsla",
    "PATRIOT": "sam",
    "MTNK": "2tnk",
    "CMIN": "harv",
    "MCV": "mcv",
}


@dataclass(frozen=True)
class _ActorSpec:
    canonical_code: str  # lowercase OpenRA internal code
    display_code: str    # uppercase display code for HUD / fast_loop
    name_zh: str
    name_en: str
    is_building: bool
    category: str


_ACTOR_SPECS: Tuple[_ActorSpec, ...] = (
    # Structures
    _ActorSpec("fact", "FACT", "建造厂", "Construction Yard", True, "conyard"),
    _ActorSpec("powr", "POWR", "发电厂", "Power Plant", True, "power"),
    _ActorSpec("apwr", "APWR", "核电站", "Adv. Power Plant", True, "power"),
    _ActorSpec("proc", "PROC", "矿石精炼厂", "Ore Refinery", True, "refinery"),
    _ActorSpec("silo", "SILO", "储矿井", "Ore Silo", True, "tech"),
    _ActorSpec("weap", "WEAP", "战车工厂", "War Factory", True, "factory"),
    _ActorSpec("barr", "BARR", "苏军兵营", "Soviet Barracks", True, "factory"),
    _ActorSpec("tent", "TENT", "盟军兵营", "Allied Barracks", True, "factory"),
    _ActorSpec("kenn", "KENN", "军犬窝", "Kennel", True, "factory"),
    _ActorSpec("kennel", "KENN", "军犬窝", "Kennel", True, "factory"),
    _ActorSpec("afld", "AFLD", "空军基地", "Airfield", True, "factory"),
    _ActorSpec("hpad", "HPAD", "直升机坪", "Helipad", True, "factory"),
    _ActorSpec("spen", "SPEN", "潜艇坞", "Sub Pen", True, "factory"),
    _ActorSpec("syrd", "SYRD", "船厂", "Naval Yard", True, "factory"),
    _ActorSpec("dome", "DOME", "雷达站", "Radar Dome", True, "tech"),
    _ActorSpec("fix", "FIX", "维修厂", "Service Depot", True, "tech"),
    _ActorSpec("stek", "STEK", "苏军科技中心", "Soviet Tech Center", True, "tech"),
    _ActorSpec("atek", "ATEK", "盟军科技中心", "Allied Tech Center", True, "tech"),
    _ActorSpec("oilb", "OILB", "油井", "Oil Derrick", True, "tech"),
    _ActorSpec("ftur", "FTUR", "火焰塔", "Flame Tower", True, "defense"),
    _ActorSpec("tsla", "TSLA", "特斯拉塔", "Tesla Coil", True, "defense"),
    _ActorSpec("sam", "SAM", "防空导弹", "SAM Site", True, "defense"),
    _ActorSpec("pbox", "PBOX", "碉堡", "Pillbox", True, "defense"),
    _ActorSpec("hbox", "HBOX", "伪装碉堡", "Camo Pillbox", True, "defense"),
    _ActorSpec("gun", "GUN", "机枪炮塔", "Turret", True, "defense"),
    _ActorSpec("agun", "AGUN", "防空炮", "AA Gun", True, "defense"),
    _ActorSpec("gap", "GAP", "裂缝产生器", "Gap Generator", True, "defense"),
    _ActorSpec("iron", "IRON", "铁幕装置", "Iron Curtain", True, "superweapon"),
    _ActorSpec("mslo", "MSLO", "核弹发射井", "Missile Silo", True, "superweapon"),
    _ActorSpec("pdox", "PDOX", "超时空传送仪", "Chronosphere", True, "superweapon"),
    # Vehicles / Armor / Harvester
    _ActorSpec("harv", "HARV", "采矿车", "Ore Truck", False, "harvester"),
    _ActorSpec("mcv", "MCV", "基地车", "MCV", False, "armor"),
    _ActorSpec("1tnk", "1TNK", "轻型坦克", "Light Tank", False, "armor"),
    _ActorSpec("2tnk", "2TNK", "中型坦克", "Medium Tank", False, "armor"),
    _ActorSpec("3tnk", "3TNK", "重型坦克", "Heavy Tank", False, "armor"),
    _ActorSpec("4tnk", "4TNK", "猛犸坦克", "Mammoth Tank", False, "armor"),
    _ActorSpec("v2rl", "V2RL", "V2 火箭发射车", "V2 Rocket Launcher", False, "armor"),
    _ActorSpec("ftrk", "FLAK", "防空车", "Flak Truck", False, "armor"),
    _ActorSpec("apc", "APC", "装甲运输车", "APC", False, "armor"),
    _ActorSpec("jeep", "JEEP", "吉普车", "Ranger", False, "armor"),
    _ActorSpec("arty", "ARTY", "榴弹炮", "Artillery", False, "armor"),
    _ActorSpec("ttnk", "TTNK", "特斯拉坦克", "Tesla Tank", False, "armor"),
    _ActorSpec("qtnk", "QTNK", "震荡坦克", "MAD Tank", False, "armor"),
    _ActorSpec("ctnk", "CTNK", "超时空坦克", "Chrono Tank", False, "armor"),
    _ActorSpec("stnk", "STNK", "相位运输车", "Phase Transport", False, "armor"),
    _ActorSpec("dtrk", "DTRK", "自爆卡车", "Demolition Truck", False, "armor"),
    _ActorSpec("mnly", "MNLY", "布雷车", "Minelayer", False, "armor"),
    _ActorSpec("mvly", "MNLY", "布雷车", "Minelayer", False, "armor"),
    _ActorSpec("truk", "TRUK", "补给卡车", "Supply Truck", False, "armor"),
    _ActorSpec("mgg", "MGG", "移动裂缝车", "Mobile Gap Gen", False, "armor"),
    _ActorSpec("mrj", "MRJ", "雷达干扰车", "Radar Jammer", False, "armor"),
    # Infantry
    _ActorSpec("e1", "E1", "步枪兵", "Rifle Infantry", False, "infantry"),
    _ActorSpec("e2", "E2", "掷弹兵", "Grenadier", False, "infantry"),
    _ActorSpec("e3", "E3", "火箭兵", "Rocket Soldier", False, "infantry"),
    _ActorSpec("e4", "E4", "喷火兵", "Flamethrower", False, "infantry"),
    _ActorSpec("e6", "E6", "工程师", "Engineer", False, "infantry"),
    _ActorSpec("e7", "E7", "谭雅", "Tanya", False, "infantry"),
    _ActorSpec("dog", "DOG", "军犬", "Attack Dog", False, "infantry"),
    _ActorSpec("shok", "SHOK", "磁暴步兵", "Shock Trooper", False, "infantry"),
    _ActorSpec("spy", "SPY", "间谍", "Spy", False, "infantry"),
    _ActorSpec("thf", "THF", "间谍", "Thief", False, "infantry"),
    _ActorSpec("medi", "MEDI", "医疗兵", "Medic", False, "infantry"),
    _ActorSpec("mech", "MECH", "机械师", "Mechanic", False, "infantry"),
    # Aircraft
    _ActorSpec("mig", "MIG", "米格战机", "MiG", False, "air"),
    _ActorSpec("yak", "YAK", "雅克战机", "Yak", False, "air"),
    _ActorSpec("heli", "HELI", "长弓直升机", "Longbow", False, "air"),
    _ActorSpec("hind", "HIND", "雌鹿直升机", "Hind", False, "air"),
    _ActorSpec("tran", "TRAN", "运输直升机", "Chinook", False, "air"),
    _ActorSpec("mh60", "MH60", "黑鹰直升机", "Blackhawk", False, "air"),
    _ActorSpec("badr", "BADR", "轰炸机", "Badger", False, "air"),
    _ActorSpec("u2", "U2", "侦察机", "Spy Plane", False, "air"),
    # Naval
    _ActorSpec("ss", "SS", "潜艇", "Submarine", False, "naval"),
    _ActorSpec("msub", "MSUB", "导弹潜艇", "Missile Sub", False, "naval"),
    _ActorSpec("dd", "DD", "驱逐舰", "Destroyer", False, "naval"),
    _ActorSpec("ca", "CA", "巡洋舰", "Cruiser", False, "naval"),
    _ActorSpec("lst", "LST", "登陆艇", "Transport", False, "naval"),
    _ActorSpec("pt", "PT", "炮艇", "Gunboat", False, "naval"),
)

# Chinese & English aliases from OpenCodeAlert Copilot.yaml -> canonical OpenRA internal code
_ACTOR_ALIASES: Dict[str, str] = {
    # Structures
    "建造厂": "fact", "基地": "fact", "主基地": "fact", "主要建筑": "fact",
    "construction yard": "fact", "con yard": "fact", "main base": "fact", "nacnst": "fact", "gacnst": "fact",
    "发电厂": "powr", "电厂": "powr", "小电": "powr", "小电厂": "powr", "基础电厂": "powr",
    "power plant": "powr", "basic power plant": "powr", "napowr": "powr", "gapowr": "powr",
    "核电站": "apwr", "核电厂": "apwr", "大电": "apwr", "大电厂": "apwr", "高级电厂": "apwr",
    "advanced power plant": "apwr", "nuclear reactor": "apwr",
    "矿场": "proc", "采矿场": "proc", "矿": "proc", "精炼厂": "proc", "矿石精炼厂": "proc",
    "ore refinery": "proc", "refinery": "proc", "narefn": "proc", "garefn": "proc",
    "储存罐": "silo", "储矿井": "silo", "储油罐": "silo", "资源储存罐": "silo", "ore silo": "silo",
    "战车工厂": "weap", "车间": "weap", "车间工厂": "weap", "坦克厂": "weap", "坦克工厂": "weap", "载具工厂": "weap",
    "war factory": "weap", "naweap": "weap", "gaweap": "weap",
    "兵营": "barr", "兵工厂": "barr", "苏军兵营": "barr", "红军兵营": "barr", "soviet barracks": "barr", "nahand": "barr",
    "盟军兵营": "tent", "步兵营": "tent", "训练营": "tent", "barracks": "tent", "allied barracks": "tent", "gapile": "tent",
    "军犬窝": "kenn", "狗窝": "kenn", "狗屋": "kenn", "dog kennel": "kenn",
    "雷达站": "dome", "雷达": "dome", "侦察站": "dome", "雷达圆顶": "dome", "radar dome": "dome", "radar station": "dome",
    "维修厂": "fix", "修理中心": "fix", "维修中心": "fix", "修理厂": "fix", "维修站": "fix", "修理站": "fix",
    "service depot": "fix", "repair bay": "fix",
    "空军基地": "afld", "机场": "afld", "飞机场": "afld", "航空站": "afld", "airfield": "afld", "airbase": "afld",
    "科技中心": "stek", "高科技": "stek", "高科技中心": "stek", "研究中心": "stek", "实验室": "stek",
    "tech center": "stek", "research facility": "stek", "natech": "stek",
    "火焰塔": "ftur", "喷火塔": "ftur", "喷火碉堡": "ftur", "防御塔": "ftur", "flame tower": "ftur", "flame turret": "ftur",
    "特斯拉塔": "tsla", "电塔": "tsla", "特斯拉线圈": "tsla", "磁暴线圈": "tsla", "高级防御塔": "tsla",
    "tesla coil": "tsla", "tesla tower": "tsla", "tesla": "tsla",
    "防空导弹": "sam", "防空塔": "sam", "防空炮": "sam", "防空炮塔": "sam", "防空": "sam", "山姆飞弹": "sam",
    "sam site": "sam",
    "碉堡": "pbox", "pillbox": "pbox", "伪装碉堡": "hbox", "机枪炮塔": "gun", "turret": "gun",
    "铁幕装置": "iron", "铁幕": "iron", "iron curtain": "iron",
    "核弹发射井": "mslo", "核弹": "mslo", "导弹发射井": "mslo", "missile silo": "mslo",
    "超时空传送仪": "pdox", "chronosphere": "pdox",
    "油井": "oilb", "油田": "oilb", "oil derrick": "oilb",
    # Units
    "采矿车": "harv", "矿车": "harv", "矿物收集车": "harv", "武装采矿车": "harv",
    "ore collector": "harv", "harvester": "harv", "ore truck": "harv",
    "基地车": "mcv", "建造车": "mcv", "移动建设车": "mcv", "mobile construction vehicle": "mcv",
    "轻坦克": "1tnk", "轻坦": "1tnk", "轻型坦克": "1tnk", "盟军轻坦": "1tnk", "light tank": "1tnk",
    "中型坦克": "2tnk", "中坦": "2tnk", "medium tank": "2tnk", "mtnk": "2tnk",
    "重型坦克": "3tnk", "重坦": "3tnk", "犀牛坦克": "3tnk", "犀牛": "3tnk", "heavy tank": "3tnk", "rhino tank": "3tnk", "htnk": "3tnk",
    "超重型坦克": "4tnk", "猛犸坦克": "4tnk", "猛犸": "4tnk", "天启坦克": "4tnk", "天启": "4tnk",
    "mammoth tank": "4tnk", "super heavy tank": "4tnk", "apoc": "4tnk",
    "v2火箭发射车": "v2rl", "v2 火箭发射车": "v2rl", "火箭炮": "v2rl", "v2": "v2rl", "v2火箭": "v2rl",
    "v2 rocket launcher": "v2rl", "v3": "v2rl",
    "防空车": "ftrk", "防空炮车": "ftrk", "移动防空车": "ftrk", "防空履带车": "ftrk",
    "flak truck": "ftrk", "flak": "ftrk", "mobile anti-air": "ftrk",
    "装甲运输车": "apc", "装甲车": "apc", "运兵车": "apc", "armored personnel carrier": "apc",
    "吉普车": "jeep", "吉普": "jeep", "侦查车": "jeep", "游骑兵": "jeep", "ranger": "jeep",
    "特斯拉坦克": "ttnk", "磁暴坦克": "ttnk", "磁能坦克": "ttnk", "tesla tank": "ttnk",
    "震荡坦克": "qtnk", "地震坦克": "qtnk", "mad tank": "qtnk",
    "运输卡车": "truk", "卡车": "truk", "补给车": "truk", "supply truck": "truk",
    "地雷部署车": "mnly", "布雷车": "mnly", "雷车": "mnly", "mine layer": "mnly",
    "步兵": "e1", "枪兵": "e1", "步枪兵": "e1", "普通步兵": "e1", "rifle infantry": "e1", "rifleman": "e1",
    "掷弹兵": "e2", "手雷兵": "e2", "榴弹兵": "e2", "grenadier": "e2",
    "火箭兵": "e3", "火箭筒兵": "e3", "炮兵": "e3", "导弹兵": "e3", "rocket soldier": "e3", "rocket infantry": "e3",
    "喷火兵": "e4", "火焰兵": "e4", "flamethrower": "e4",
    "工程师": "e6", "维修工程师": "e6", "engineer": "e6",
    "军犬": "dog", "狗": "dog", "小狗": "dog", "攻击犬": "dog", "attack dog": "dog",
    "磁暴步兵": "shok", "电击兵": "shok", "shock trooper": "shok",
    "间谍": "spy", "特工": "spy", "spy": "spy",
    "米格战机": "mig", "米格": "mig", "米格战斗机": "mig", "mig fighter": "mig",
    "雅克战机": "yak", "雅克": "yak", "雅克攻击机": "yak", "yak fighter": "yak",
    "雌鹿直升机": "hind", "雌鹿": "hind", "hind helicopter": "hind",
    "长弓武装直升机": "heli", "长弓": "heli", "长弓直升机": "heli", "apache": "heli", "longbow": "heli",
    "黑鹰直升机": "mh60", "黑鹰": "mh60", "blackhawk": "mh60",
    "运输直升机": "tran", "运输机": "tran", "chinook": "tran",
}

_SPECS_BY_CODE: Dict[str, _ActorSpec] = {s.canonical_code: s for s in _ACTOR_SPECS}


def map_item_code_to_openra(item_code: str) -> str:
    """Translate an AI Carry / RA2 item code (or OpenRA code/alias) into an OpenCodeAlert unit_type."""
    cleaned = item_code.strip()
    if not cleaned:
        return ""
    upper = cleaned.upper()
    if upper in RA2_TO_OPENRA_ITEM:
        return RA2_TO_OPENRA_ITEM[upper]
    lower = cleaned.lower()
    if lower in _SPECS_BY_CODE:
        return lower
    if lower in _ACTOR_ALIASES:
        return _ACTOR_ALIASES[lower]
    return cleaned


def _resolve_actor_spec(raw_type: str) -> _ActorSpec:
    cleaned = (raw_type or "").strip()
    key = cleaned.lower()
    if key in _SPECS_BY_CODE:
        return _SPECS_BY_CODE[key]
    canonical = _ACTOR_ALIASES.get(key) or _ACTOR_ALIASES.get(cleaned)
    if canonical and canonical in _SPECS_BY_CODE:
        return _SPECS_BY_CODE[canonical]
    # Also support RA2 codes directly if emitted by a custom mod/bridge
    mapped = RA2_TO_OPENRA_ITEM.get(cleaned.upper())
    if mapped and mapped in _SPECS_BY_CODE:
        return _SPECS_BY_CODE[mapped]
    fallback_code = (cleaned.upper()[:16] if cleaned.isascii() and cleaned else "UNIT")
    return _ActorSpec(
        canonical_code=key or "unit",
        display_code=fallback_code,
        name_zh=cleaned or "未知单位",
        name_en=cleaned or "Unknown Unit",
        is_building=False,
        category="armor",
    )


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


class OpenRATcpAdapter(GameAdapter):
    """TCP JSON adapter for real OpenRA / OpenCodeAlert (127.0.0.1:7445, protocol v1.0).

    - Strictly fog-safe: queries only visible actors exposed by OpenCodeAlert's `query_actor`.
    - Normalizes map coordinates between `(MapWidth, MapHeight)` and AI Carry's `0..100` space.
    - Tracks own and enemy losses via disappearing actor IDs (with fog-reappearance correction).
    - Resilient to offline / connection-refused states without ever raising unhandled exceptions.
    - Supports both explicit `poll_once()` calls and non-blocking background polling threads.
    """

    game_id: str = "openra_ra"
    adapter_name: str = "openra_tcp"

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        *,
        timeout_s: float = 1.5,
        language: Literal["zh", "en"] = "zh",
        poll_interval_s: float = 0.25,
        offline_backoff_s: float = 1.0,
        auto_deploy_mcv: bool = False,
        start_poller: bool = False,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.timeout_s = max(0.05, float(timeout_s))
        self.language = language
        self.poll_interval_s = max(0.05, float(poll_interval_s))
        self.offline_backoff_s = max(0.0, float(offline_backoff_s))
        self.auto_deploy_mcv = auto_deploy_mcv

        self._lock = threading.RLock()
        self._rules = MatchRules()
        self._connected = False
        self._ever_probed = False
        self._last_rx_ts: float = 0.0
        self._last_fail_ts: float = 0.0
        self._last_error: str = ""

        self._match_number: int = 1
        self._generation: int = 0
        self._tick: int = 0
        self._match_start_ts: Optional[float] = None

        # Cached map dimensions from `map_query` (queried once per match)
        self._raw_map_width: int = 128
        self._raw_map_height: int = 128
        self._map_cached: bool = False
        self._map_name: str = "OpenRA Red Alert"

        # Loss tracking via disappearing actor IDs
        self._seen_own_ids: Set[int] = set()
        self._seen_own_meta: Dict[int, Tuple[str, float, float]] = {}
        self._prev_enemy_ids: Set[int] = set()
        self._missing_enemy_ids: Set[int] = set()
        self._losses_own: int = 0
        self._losses_enemy: int = 0
        self._had_own_forces: bool = False

        # Camera & retreat bookkeeping
        self._director_x: float = 50.0
        self._director_y: float = 50.0
        self._retreating_until: Dict[int, float] = {}

        self._latest: GameSnapshot = self._make_offline_snapshot()

        # Optional background polling thread
        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        if start_poller:
            self.start_polling()

    # ------------------------------------------------------------------
    # Lifecycle & Properties
    # ------------------------------------------------------------------

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    @property
    def raw_map_size(self) -> Tuple[int, int]:
        with self._lock:
            return (self._raw_map_width, self._raw_map_height)

    @property
    def map_cached(self) -> bool:
        with self._lock:
            return self._map_cached

    def poll_backoff_remaining(self) -> float:
        """Seconds remaining before retrying after a failed transport poll (0.0 when ready)."""
        with self._lock:
            if not self._ever_probed or self._connected or self.offline_backoff_s <= 0.0:
                return 0.0
            elapsed = time.monotonic() - self._last_fail_ts
            return max(0.0, self.offline_backoff_s - elapsed)

    def reset_backoff(self) -> None:
        """Allow an immediate poll attempt on mode switch or manual reconnect."""
        with self._lock:
            self._last_fail_ts = 0.0

    def start_polling(self) -> None:
        """Start a lightweight daemon thread that runs `poll_once()` non-blockingly."""
        with self._lock:
            if self._poll_thread is not None and self._poll_thread.is_alive():
                return
            self._stop_event.clear()
            self._poll_thread = threading.Thread(
                target=self._poll_worker,
                name=f"openra-tcp-poller-{self.port}",
                daemon=True,
            )
            self._poll_thread.start()

    def stop_polling(self, join_timeout_s: float = 2.0) -> None:
        """Stop the background polling thread cleanly."""
        self._stop_event.set()
        thread = self._poll_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=join_timeout_s)
        with self._lock:
            self._poll_thread = None

    def close(self) -> None:
        self.stop_polling()

    def __enter__(self) -> "OpenRATcpAdapter":
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def _poll_worker(self) -> None:
        while not self._stop_event.is_set():
            ok = self.poll_once()
            wait_s = self.poll_interval_s if ok else max(self.poll_interval_s, self.offline_backoff_s)
            self._stop_event.wait(timeout=wait_s)

    # ------------------------------------------------------------------
    # Coordinate Normalization
    # ------------------------------------------------------------------

    def to_norm_coords(self, rx: float, ry: float) -> Tuple[float, float]:
        """Convert OpenRA map cell coordinates `(rx, ry)` into normalized `0..100` space."""
        with self._lock:
            w = max(1, self._raw_map_width)
            h = max(1, self._raw_map_height)
        nx = _clamp((float(rx) / float(w)) * 100.0, 0.0, 100.0)
        ny = _clamp((float(ry) / float(h)) * 100.0, 0.0, 100.0)
        return (round(nx, 3), round(ny, 3))

    def to_raw_coords(self, nx: float, ny: float) -> Tuple[int, int]:
        """Convert normalized `0..100` coordinates into in-bounds OpenRA map cell integers."""
        with self._lock:
            w = max(1, self._raw_map_width)
            h = max(1, self._raw_map_height)
        rx = int(round((_clamp(float(nx), 0.0, 100.0) / 100.0) * float(w)))
        ry = int(round((_clamp(float(ny), 0.0, 100.0) / 100.0) * float(h)))
        rx = max(0, min(w - 1, rx))
        ry = max(0, min(h - 1, ry))
        return (rx, ry)

    # ------------------------------------------------------------------
    # Low-Level OpenCodeAlert TCP JSON Protocol
    # ------------------------------------------------------------------

    def _send_request(
        self,
        command: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], bool]:
        """Send one OpenCodeAlert JSON request over TCP.

        Returns `(response_dict_or_none, transport_ok)`.
        Never raises exceptions; transport failures set `transport_ok = False`.
        """
        req_id = str(uuid.uuid4())
        payload = {
            "apiVersion": API_VERSION,
            "requestId": req_id,
            "command": command,
            "params": params if params is not None else {},
            "language": self.language,
        }
        raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout_s)
                sock.connect((self.host, self.port))
                sock.sendall(raw_bytes)
                response_text = self._recv_json_payload(sock)
        except (OSError, socket.timeout, TimeoutError) as exc:
            with self._lock:
                self._connected = False
                self._ever_probed = True
                self._last_fail_ts = time.monotonic()
                self._last_error = f"{type(exc).__name__}: {exc}"
            return (None, False)

        if not response_text:
            with self._lock:
                self._connected = False
                self._ever_probed = True
                self._last_fail_ts = time.monotonic()
                self._last_error = "Empty response from OpenCodeAlert server"
            return (None, False)

        try:
            resp = json.loads(response_text)
        except json.JSONDecodeError as exc:
            with self._lock:
                self._ever_probed = True
                self._last_error = f"Invalid JSON response: {exc}"
            return (None, True)

        if not isinstance(resp, dict):
            with self._lock:
                self._ever_probed = True
                self._last_error = "Non-object JSON response"
            return (None, True)

        resp_req_id = resp.get("requestId")
        if resp_req_id is not None and str(resp_req_id) != req_id:
            with self._lock:
                self._ever_probed = True
                self._last_error = f"Request ID mismatch: expected {req_id}, got {resp_req_id}"
            return (None, True)

        with self._lock:
            self._connected = True
            self._ever_probed = True
            self._last_rx_ts = time.monotonic()

        status = resp.get("status", 0)
        if not isinstance(status, (int, float)) or status <= 0:
            err = resp.get("error")
            if isinstance(err, dict):
                err_msg = f"{err.get('code', 'ERROR')}: {err.get('message', '')}".strip(": ")
            else:
                err_msg = str(resp.get("response") or f"status={status}")
            with self._lock:
                self._last_error = err_msg
            return (None, True)

        with self._lock:
            self._last_error = ""
        return (resp, True)

    @staticmethod
    def _recv_json_payload(sock: socket.socket) -> str:
        """Read a complete UTF-8 JSON object from the socket without stalling."""
        buf = bytearray()
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            buf.extend(chunk)
            trimmed = buf.rstrip()
            if trimmed.endswith(b"}"):
                try:
                    text = trimmed.decode("utf-8")
                    json.loads(text)
                    return text
                except (UnicodeDecodeError, json.JSONDecodeError):
                    # Incomplete multi-packet JSON object; keep reading.
                    continue
        return buf.decode("utf-8", errors="replace").strip()

    # ------------------------------------------------------------------
    # Public Protocol Operations
    # ------------------------------------------------------------------

    def ping(self) -> bool:
        """Send a heartbeat `ping` to OpenCodeAlert. Never raises."""
        resp, transport_ok = self._send_request("ping", {})
        return bool(transport_ok and resp is not None)

    def deploy_mcv(self, actor_ids: Optional[List[int]] = None) -> bool:
        """Deploy MCV into a Construction Yard."""
        targets: Dict[str, Any] = {"actorId": [int(i) for i in actor_ids]} if actor_ids else {"type": ["基地车"]}
        resp, transport_ok = self._send_request("deploy", {"targets": targets})
        return bool(transport_ok and resp is not None)

    def poll_once(self) -> bool:
        """Poll OpenCodeAlert once and refresh the normalized fog-safe GameSnapshot.

        Returns `True` on a successful poll, or `False` if the engine is offline/unreachable.
        Never raises exceptions.
        """
        with self._lock:
            start_gen = self._generation

        # 1. Cache map dimensions once per match via `map_query`
        if not self.map_cached:
            map_resp, ok = self._send_request("map_query", {})
            if not ok:
                self._mark_offline_snapshot()
                return False
            if map_resp is not None:
                with self._lock:
                    if self._generation != start_gen:
                        return False
                self._ingest_map_info(map_resp.get("data"))

        # 2. Query player economy & power
        base_resp, ok = self._send_request("player_baseinfo_query", {})
        if not ok:
            self._mark_offline_snapshot()
            return False

        # 3. Query own actors (strictly fog-safe)
        own_resp, ok = self._send_request("query_actor", {"targets": {"faction": "己方"}})
        if not ok:
            self._mark_offline_snapshot()
            return False

        # 4. Query visible enemy actors (strictly fog-safe; engine filters by visibility)
        enemy_resp, ok = self._send_request("query_actor", {"targets": {"faction": "敌方"}})
        if not ok:
            self._mark_offline_snapshot()
            return False

        if base_resp is None or own_resp is None or enemy_resp is None:
            return False

        base_data = base_resp.get("data")
        own_data = own_resp.get("data")
        enemy_data = enemy_resp.get("data")

        if not self._build_and_store_snapshot(
            base_data=base_data if isinstance(base_data, dict) else {},
            own_raw=own_data.get("actors", []) if isinstance(own_data, dict) else [],
            enemy_raw=enemy_data.get("actors", []) if isinstance(enemy_data, dict) else [],
            expected_generation=start_gen,
        ):
            return False

        # Optional automatic MCV deployment when no Construction Yard exists yet
        if self.auto_deploy_mcv:
            with self._lock:
                has_conyard = any(b.category == "conyard" for b in self._latest.own_buildings)
                mcv_ids = [u.id for u in self._latest.own_units if u.code == "MCV"]
            if not has_conyard and mcv_ids:
                self.deploy_mcv(mcv_ids)

        return True

    # ------------------------------------------------------------------
    # State Ingestion & Loss Tracking
    # ------------------------------------------------------------------

    def _ingest_map_info(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        raw_w = data.get("MapWidth") if data.get("MapWidth") is not None else data.get("mapWidth")
        raw_h = data.get("MapHeight") if data.get("MapHeight") is not None else data.get("mapHeight")
        try:
            w = int(raw_w) if raw_w is not None else 0
            h = int(raw_h) if raw_h is not None else 0
        except (TypeError, ValueError):
            w, h = 0, 0
        with self._lock:
            if w > 0 and h > 0:
                self._raw_map_width = w
                self._raw_map_height = h
                self._map_cached = True
                map_title = data.get("MapName") or data.get("mapName")
                self._map_name = str(map_title) if map_title else f"OpenRA Red Alert ({w}x{h})"

    def _parse_actors(
        self,
        raw_actors: Any,
        *,
        is_self: bool,
        now_mono: float,
    ) -> Tuple[List[UnitState], List[BuildingState], Set[int], Dict[int, Tuple[str, float, float]]]:
        units: List[UnitState] = []
        buildings: List[BuildingState] = []
        alive_ids: Set[int] = set()
        meta: Dict[int, Tuple[str, float, float]] = {}

        if not isinstance(raw_actors, list):
            return units, buildings, alive_ids, meta

        for item in raw_actors:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if raw_id is None:
                continue
            try:
                actor_id = int(raw_id)
            except (TypeError, ValueError):
                continue

            is_dead = bool(item.get("isDead", False))
            try:
                hp = float(item.get("hp", 0))
            except (TypeError, ValueError):
                hp = 0.0
            try:
                max_hp = float(item.get("maxHp", 0))
            except (TypeError, ValueError):
                max_hp = 0.0

            if is_dead or hp <= 0.0:
                continue
            if max_hp <= 0.0:
                max_hp = max(1.0, hp)

            pos = item.get("position")
            if isinstance(pos, dict):
                rx = pos.get("x", pos.get("X", 0))
                ry = pos.get("y", pos.get("Y", 0))
            else:
                rx, ry = 0, 0
            try:
                nx, ny = self.to_norm_coords(float(rx), float(ry))
            except (TypeError, ValueError):
                nx, ny = 50.0, 50.0

            raw_type = str(item.get("type") or "")
            spec = _resolve_actor_spec(raw_type)
            raw_faction = str(item.get("faction") or ("己方" if is_self else "敌方"))

            alive_ids.add(actor_id)
            meta[actor_id] = (spec.canonical_code, nx, ny)

            owner = "self" if is_self else "enemy"
            color = "#ef4444" if is_self else "#3b82f6"

            if spec.is_building:
                buildings.append(
                    BuildingState(
                        id=actor_id,
                        code=spec.display_code,
                        name_zh=spec.name_zh,
                        name_en=spec.name_en,
                        owner=owner,
                        color=color,
                        category=spec.category,  # type: ignore[arg-type]
                        x=nx,
                        y=ny,
                        hp=hp,
                        max_hp=max_hp,
                        is_self=is_self,
                    )
                )
            else:
                retreating = is_self and (self._retreating_until.get(actor_id, 0.0) > now_mono)
                units.append(
                    UnitState(
                        id=actor_id,
                        code=spec.display_code,
                        name_zh=spec.name_zh,
                        name_en=spec.name_en,
                        owner=owner,
                        owner_zh="我方" if is_self else raw_faction,
                        owner_en="Self" if is_self else "Enemy",
                        color=color,
                        category=spec.category,  # type: ignore[arg-type]
                        x=nx,
                        y=ny,
                        hp=hp,
                        max_hp=max_hp,
                        is_self=is_self,
                        retreating=retreating,
                    )
                )

        return units, buildings, alive_ids, meta

    def _build_and_store_snapshot(
        self,
        *,
        base_data: Dict[str, Any],
        own_raw: Any,
        enemy_raw: Any,
        expected_generation: Optional[int] = None,
    ) -> bool:
        now_mono = time.monotonic()

        with self._lock:
            if expected_generation is not None and self._generation != expected_generation:
                return False
            # Prune expired retreat flags
            expired = [uid for uid, until in self._retreating_until.items() if until <= now_mono]
            for uid in expired:
                self._retreating_until.pop(uid, None)

            own_units, own_buildings, current_own_ids, current_own_meta = self._parse_actors(
                own_raw, is_self=True, now_mono=now_mono
            )
            vis_enemies, vis_eb, current_enemy_ids, _ = self._parse_actors(
                enemy_raw, is_self=False, now_mono=now_mono
            )

            # Own losses via disappearing actor IDs (excluding MCV deploying into a brand-new ConYard)
            if self._seen_own_ids:
                disappeared_own = self._seen_own_ids - current_own_ids
                new_conyard_positions = [
                    (nx, ny)
                    for aid, (code, nx, ny) in current_own_meta.items()
                    if aid not in self._seen_own_ids and code == "fact"
                ]
                for gone_id in disappeared_own:
                    prev_info = self._seen_own_meta.get(gone_id)
                    if prev_info and prev_info[0] == "mcv" and new_conyard_positions:
                        _, mx, my = prev_info
                        if any(math.hypot(cx - mx, cy - my) <= 6.0 for cx, cy in new_conyard_positions):
                            continue
                    self._losses_own += 1
            self._seen_own_ids = current_own_ids
            self._seen_own_meta = current_own_meta

            # Enemy losses via disappearing actor IDs (with fog-of-war reappearance self-correction)
            reappeared_enemies = current_enemy_ids & self._missing_enemy_ids
            if reappeared_enemies:
                self._missing_enemy_ids -= reappeared_enemies
                self._losses_enemy = max(0, self._losses_enemy - len(reappeared_enemies))

            if self._prev_enemy_ids:
                disappeared_enemies = self._prev_enemy_ids - current_enemy_ids
                newly_missing = disappeared_enemies - self._missing_enemy_ids
                if newly_missing:
                    self._losses_enemy += len(newly_missing)
                    self._missing_enemy_ids |= newly_missing
            self._prev_enemy_ids = current_enemy_ids

            # Economy & Power (`cash = Cash + Resources`)
            cash_val = self._safe_int(base_data.get("Cash", base_data.get("cash", 0)))
            res_val = self._safe_int(base_data.get("Resources", base_data.get("resources", 0)))
            total_cash = cash_val + res_val
            power_provided = self._safe_int(base_data.get("PowerProvided", base_data.get("powerProvided", 0)))
            power_used = self._safe_int(base_data.get("PowerDrained", base_data.get("powerDrained", 0)))
            if power_provided == 0 and power_used == 0 and "Power" in base_data:
                net_power = self._safe_int(base_data.get("Power", 0))
                if net_power >= 0:
                    power_provided = net_power
                else:
                    power_used = abs(net_power)

            if self._match_start_ts is None:
                self._match_start_ts = now_mono
            self._tick += 1
            elapsed_s = max(0.0, now_mono - self._match_start_ts)

            if own_units or own_buildings:
                self._had_own_forces = True

            match_over = self._had_own_forces and not own_units and not own_buildings
            winner_zh = "敌方胜利" if match_over else ""
            winner_en = "Enemy Victory" if match_over else ""

            refineries = sum(1 for b in own_buildings if b.category == "refinery")
            harvesters = sum(1 for u in own_units if u.category == "harvester")
            armor_count = sum(1 for u in own_units if u.category == "armor")

            engagement = self._infer_engagement(own_units, own_buildings, vis_enemies, vis_eb)
            if engagement.active:
                self._director_x = engagement.focus_x
                self._director_y = engagement.focus_y

            players = [
                PlayerStatus(
                    slot=0,
                    id="self",
                    name_zh="AI 代打 (我方)",
                    name_en="AI Carry (Self)",
                    faction_zh="苏军",
                    faction_en="Soviet",
                    color_name_zh="红",
                    color_name_en="Red",
                    color_hex="#ef4444",
                    alive=not match_over,
                    is_self=True,
                    losses=self._losses_own,
                    kills=self._losses_enemy,
                ),
                PlayerStatus(
                    slot=1,
                    id="enemy",
                    name_zh="敌方指挥官",
                    name_en="Enemy Commander",
                    faction_zh="敌军",
                    faction_en="Enemy",
                    color_name_zh="蓝",
                    color_name_en="Blue",
                    color_hex="#3b82f6",
                    alive=True,
                    is_self=False,
                    losses=self._losses_enemy,
                    kills=self._losses_own,
                ),
            ]

            self._latest = GameSnapshot(
                game=self.game_id,
                adapter=self.adapter_name,
                match_number=self._match_number,
                map_name=self._map_name,
                mode_label_zh="OpenRA 实机对战",
                mode_label_en="OpenRA Live Match",
                tick=self._tick,
                elapsed_s=round(elapsed_s, 2),
                map_width=100.0,
                map_height=100.0,
                fog_safe=True,
                cash=total_cash,
                power_provided=power_provided,
                power_used=power_used,
                refineries=refineries,
                harvesters=harvesters,
                armor_count=armor_count,
                losses_own=self._losses_own,
                losses_enemy=self._losses_enemy,
                match_over=match_over,
                winner_zh=winner_zh,
                winner_en=winner_en,
                director_x=self._director_x,
                director_y=self._director_y,
                players=players,
                own_units=own_units,
                own_buildings=own_buildings,
                visible_enemies=vis_enemies,
                visible_enemy_buildings=vis_eb,
                engagement=engagement,
                rules=self._rules.model_copy(deep=True),
            )
            return True

    @staticmethod
    def _safe_int(val: Any, default: int = 0) -> int:
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _infer_engagement(
        own_units: List[UnitState],
        own_buildings: List[BuildingState],
        vis_enemies: List[UnitState],
        vis_eb: List[BuildingState],
    ) -> EngagementInfo:
        combat_own = [u for u in own_units if u.category != "harvester"] or own_units
        if combat_own and vis_enemies:
            best_pair: Optional[Tuple[float, UnitState, UnitState]] = None
            for u in combat_own:
                for e in vis_enemies:
                    d = math.hypot(u.x - e.x, u.y - e.y)
                    if best_pair is None or d < best_pair[0]:
                        best_pair = (d, u, e)
            assert best_pair is not None
            _, u, e = best_pair
            return EngagementInfo(
                active=True,
                in_camera=True,
                headline_zh="OpenRA · 双方交火",
                headline_en="OpenRA · Combat Engaged",
                matchup_zh=f"我方·{u.name_zh} 对 {e.owner_zh or '敌方'}·{e.name_zh}",
                matchup_en=f"Own {u.name_en} vs {e.owner_en or 'Enemy'} {e.name_en}",
                target_zh=e.name_zh,
                target_en=e.name_en,
                focus_x=round((u.x + e.x) * 0.5, 3),
                focus_y=round((u.y + e.y) * 0.5, 3),
            )
        if combat_own and vis_eb:
            best_b: Optional[Tuple[float, UnitState, BuildingState]] = None
            for u in combat_own:
                for b in vis_eb:
                    d = math.hypot(u.x - b.x, u.y - b.y)
                    if best_b is None or d < best_b[0]:
                        best_b = (d, u, b)
            assert best_b is not None
            _, u, b = best_b
            return EngagementInfo(
                active=True,
                in_camera=True,
                headline_zh="OpenRA · 前线攻城",
                headline_en="OpenRA · Frontline Siege",
                matchup_zh=f"我方·{u.name_zh} 攻击 {b.name_zh}",
                matchup_en=f"Own {u.name_en} attacking {b.name_en}",
                target_zh=b.name_zh,
                target_en=b.name_en,
                focus_x=b.x,
                focus_y=b.y,
            )
        fx, fy = 50.0, 50.0
        if combat_own:
            lead = min(combat_own, key=lambda u: u.y)
            fx, fy = lead.x, lead.y
        elif own_buildings:
            fx = sum(b.x for b in own_buildings) / len(own_buildings)
            fy = sum(b.y for b in own_buildings) / len(own_buildings)
        return EngagementInfo(
            active=False,
            in_camera=False,
            headline_zh="OpenRA 引擎在线 · 运营侦察中",
            headline_en="OpenRA Online · Macro & Scouting",
            matchup_zh="等待接敌",
            matchup_en="Awaiting Contact",
            target_zh="无交火目标",
            target_en="No Active Target",
            focus_x=round(fx, 3),
            focus_y=round(fy, 3),
        )

    def _make_offline_snapshot(self) -> GameSnapshot:
        return GameSnapshot(
            game=self.game_id,
            adapter=self.adapter_name,
            match_number=self._match_number,
            map_name=f"Waiting for OpenRA ({self.host}:{self.port})...",
            mode_label_zh="等待 OpenRA 引擎连接",
            mode_label_en="Awaiting OpenRA Engine",
            map_width=100.0,
            map_height=100.0,
            fog_safe=True,
            cash=0,
            power_provided=0,
            power_used=0,
            refineries=0,
            harvesters=0,
            armor_count=0,
            losses_own=self._losses_own,
            losses_enemy=self._losses_enemy,
            director_x=self._director_x,
            director_y=self._director_y,
            engagement=EngagementInfo(
                active=False,
                in_camera=False,
                headline_zh="等待 OpenRA / OpenCodeAlert 接入",
                headline_en="Waiting for OpenRA / OpenCodeAlert",
                matchup_zh=f"请启动 Copilot.exe 并进入对局（TCP {self.host}:{self.port}）",
                matchup_en=f"Launch Copilot.exe and start a match (TCP {self.host}:{self.port})",
                target_zh="未连接",
                target_en="Disconnected",
                focus_x=50.0,
                focus_y=50.0,
            ),
            rules=self._rules.model_copy(deep=True),
        )

    def _mark_offline_snapshot(self) -> None:
        with self._lock:
            self._connected = False
            if self._tick == 0:
                self._latest = self._make_offline_snapshot()
            else:
                self._latest = self._latest.model_copy(
                    update={
                        "engagement": EngagementInfo(
                            active=False,
                            in_camera=False,
                            headline_zh="OpenRA 引擎连接中断 · 等待重连",
                            headline_en="OpenRA Disconnected · Reconnecting",
                            matchup_zh=f"TCP {self.host}:{self.port} 离线",
                            matchup_en=f"TCP {self.host}:{self.port} offline",
                            target_zh="未连接",
                            target_en="Disconnected",
                            focus_x=self._director_x,
                            focus_y=self._director_y,
                        )
                    }
                )

    # ------------------------------------------------------------------
    # GameAdapter Interface
    # ------------------------------------------------------------------

    def snapshot(self) -> GameSnapshot:
        with self._lock:
            return self._latest.model_copy(deep=True)

    def apply_commands(self, commands: List[GameCommand]) -> int:
        """Translate structured AI Carry commands into OpenCodeAlert TCP JSON commands.

        Never raises on offline / connection-refused engines; returns accepted command count.
        """
        if not commands:
            return 0

        accepted = 0
        now_mono = time.monotonic()

        with self._lock:
            skip_network = (
                self._ever_probed
                and not self._connected
                and self.offline_backoff_s > 0.0
                and (now_mono - self._last_fail_ts) < self.offline_backoff_s
            )

        for cmd in commands:
            if cmd.kind == "apply_rules":
                if isinstance(cmd.payload, dict) and cmd.payload:
                    try:
                        merged = self._rules.model_dump()
                        merged.update(cmd.payload)
                        self.set_rules(MatchRules(**merged))
                    except Exception:
                        continue
                accepted += 1
                continue

            if cmd.kind == "set_tactic":
                accepted += 1
                continue

            if skip_network:
                continue

            translated = self._translate_command(cmd)
            if translated is None:
                continue
            wire_cmd, wire_params = translated

            resp, transport_ok = self._send_request(wire_cmd, wire_params)
            if not transport_ok:
                # Engine unreachable; abort remaining network commands in this batch cleanly.
                skip_network = True
                continue

            if resp is not None:
                accepted += 1
                if cmd.kind == "retreat_units":
                    until = time.monotonic() + 5.0
                    with self._lock:
                        for uid in cmd.unit_ids:
                            self._retreating_until[int(uid)] = until
                elif cmd.kind == "focus_camera" and cmd.target_x is not None and cmd.target_y is not None:
                    with self._lock:
                        self._director_x = _clamp(float(cmd.target_x), 0.0, 100.0)
                        self._director_y = _clamp(float(cmd.target_y), 0.0, 100.0)

        return accepted

    def _translate_command(self, cmd: GameCommand) -> Optional[Tuple[str, Dict[str, Any]]]:
        if cmd.kind == "order_units":
            order = (cmd.order or "").strip().lower()
            ids = [int(i) for i in cmd.unit_ids]

            if order == "deploy":
                targets: Dict[str, Any] = {"actorId": ids} if ids else {"type": ["基地车"]}
                return ("deploy", {"targets": targets})

            if not ids:
                return None

            if order == "stop":
                return ("stop", {"targets": {"actorId": ids}})

            if order == "attack" and cmd.target_id is not None:
                return (
                    "attack",
                    {
                        "attackers": {"actorId": ids},
                        "targets": {"actorId": [int(cmd.target_id)]},
                    },
                )

            if cmd.target_x is not None and cmd.target_y is not None:
                rx, ry = self.to_raw_coords(cmd.target_x, cmd.target_y)
                is_attack_move = 0 if order == "move" else 1
                return (
                    "move_actor",
                    {
                        "targets": {"actorId": ids},
                        "location": {"x": rx, "y": ry},
                        "isAttackMove": is_attack_move,
                    },
                )
            return None

        if cmd.kind == "retreat_units":
            ids = [int(i) for i in cmd.unit_ids]
            if not ids or cmd.target_x is None or cmd.target_y is None:
                return None
            rx, ry = self.to_raw_coords(cmd.target_x, cmd.target_y)
            return (
                "move_actor",
                {
                    "targets": {"actorId": ids},
                    "location": {"x": rx, "y": ry},
                    "isAttackMove": 0,
                },
            )

        if cmd.kind == "queue_production":
            if not cmd.item_code:
                return None
            mapped = map_item_code_to_openra(cmd.item_code)
            if not mapped:
                return None
            qty = max(1, int(cmd.quantity))
            return (
                "start_production",
                {
                    "units": [{"unit_type": mapped, "quantity": qty}],
                    "autoPlaceBuilding": True,
                },
            )

        if cmd.kind == "place_building":
            if cmd.item_code and cmd.item_code.strip().lower() in {"mcv", "基地车"}:
                return ("deploy", {"targets": {"type": ["基地车"]}})
            params: Dict[str, Any] = {
                "queueType": str(cmd.payload.get("queueType", "Building")),
            }
            if cmd.target_x is not None and cmd.target_y is not None:
                rx, ry = self.to_raw_coords(cmd.target_x, cmd.target_y)
                params["location"] = {"x": rx, "y": ry}
            return ("place_building", params)

        if cmd.kind == "focus_camera":
            if cmd.target_x is None or cmd.target_y is None:
                return None
            rx, ry = self.to_raw_coords(cmd.target_x, cmd.target_y)
            return ("camera_move", {"location": {"x": rx, "y": ry}})

        return None

    def step(self, dt: float) -> None:
        """Non-blocking bookkeeping tick (external engine runs asynchronously)."""
        with self._lock:
            if self._connected and self._last_rx_ts > 0.0:
                stale_limit = max(15.0, self.poll_interval_s * 20.0)
                if (time.monotonic() - self._last_rx_ts) >= stale_limit:
                    self._connected = False

    def set_rules(self, rules: MatchRules) -> None:
        with self._lock:
            self._rules = rules.model_copy(deep=True)
            self._latest = self._latest.model_copy(update={"rules": self._rules.model_copy(deep=True)})

    def reset_match(self, increment_match: bool = True) -> None:
        with self._lock:
            self._generation += 1
            if increment_match:
                self._match_number += 1
            self._tick = 0
            self._last_fail_ts = 0.0
            self._match_start_ts = None
            self._map_cached = False
            self._raw_map_width = 128
            self._raw_map_height = 128
            self._map_name = "OpenRA Red Alert"
            self._seen_own_ids.clear()
            self._seen_own_meta.clear()
            self._prev_enemy_ids.clear()
            self._missing_enemy_ids.clear()
            self._losses_own = 0
            self._losses_enemy = 0
            self._had_own_forces = False
            self._retreating_until.clear()
            self._director_x = 50.0
            self._director_y = 50.0
            self._latest = self._make_offline_snapshot()
