from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import re
import struct
import time
import zlib
from collections import deque
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple

import httpx

from ai_carry.core.models import BroadcastStatus, DanmakuMessage, GameSnapshot

logger = logging.getLogger(__name__)

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_CMD_PREFIX_RE = re.compile(r"^(?:!ai|!cmd|@ai|/ai|指挥|指令)[:：\s]+(.+)$", re.IGNORECASE)
_SPAM_PATTERNS = re.compile(
    r"(?:"
    r"(?:best|buy|cheap|free|real|get)\s+(?:twitch\s+)?(?:viewers?|followers?|primes?|subs?)"
    r"|promote\s+your\s+(?:channel|stream)"
    r"|twitchmax|streamboo|viewbot|nezhna|streambot|cheapviewers"
    r"|https?://\S*(?:viewer|follow|boost|promo|bot)"
    r"|\b[a-z0-9-]+\s*\.\s*(?:com|net|org|ru|xyz|gg|top|shop)\b.*(?:viewer|follow|boost|cheap|best)"
    r"|(?:viewer|follow|boost|cheap|best).*\b[a-z0-9-]+\s*\.\s*(?:com|net|org|ru|xyz|gg|top|shop)\b"
    r")",
    re.IGNORECASE,
)


def is_spam_chat_message(text: str) -> bool:
    """Detect common Twitch/Bilibili viewbot & promo link spam."""
    cleaned = sanitize_chat_text(text, max_len=200)
    if not cleaned:
        return False
    return bool(_SPAM_PATTERNS.search(cleaned))
_VOTE_EXACT_MAP: Dict[str, str] = {
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
    "拆塔": "1",
    "优先拆塔": "1",
    "光棱塔": "1",
    "turret": "1",
    "turrets": "1",
    "断矿": "2",
    "断敌经济": "2",
    "断经济": "2",
    "切矿": "2",
    "矿车": "2",
    "raid": "2",
    "economy": "2",
    "总攻": "3",
    "全军总攻": "3",
    "推平": "3",
    "一波": "3",
    "allout": "3",
    "all-out": "3",
    "rush": "3",
    "集火": "4",
    "前线集火": "4",
    "前线": "4",
    "frontline": "4",
    "focus": "4",
}

_DEMO_VIEWERS_EN = [
    ("twitch", "KirovCommander"),
    ("twitch", "ApocTankEnjoyer"),
    ("twitch", "RedAlertVeteran99"),
    ("twitch", "DeepSeekWatcher"),
    ("twitch", "SovietRushGG"),
    ("youtube", "PrismTowerBait"),
    ("twitch", "BotVsBotGod"),
    ("twitch", "TeslaCoilFan"),
]

_DEMO_VIEWERS = [
    ("bilibili", "红警老兵9527"),
    ("bilibili", "苏俄铁幕控"),
    ("xhs", "熬夜看AI打红警"),
    ("douyin", "基洛夫空艇长"),
    ("bilibili", "天启坦克专业户"),
    ("twitch", "SovietCommander"),
    ("youtube", "PrismRushGG"),
    ("xhs", "电子上帝围观群众"),
    ("douyin", "犀牛海爱好者"),
    ("bilibili", "战情室前排吃瓜"),
]


def sanitize_chat_text(raw: str, max_len: int = 120) -> str:
    cleaned = _CTRL_RE.sub(" ", str(raw or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:max_len]


def parse_chat_intent(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (vote_choice, commander_override_text) parsed from viewer chat text."""
    clean = sanitize_chat_text(text, max_len=140)
    if not clean:
        return None, None

    cmd_match = _CMD_PREFIX_RE.match(clean)
    if cmd_match:
        directive = cmd_match.group(1).strip()[:120]
        if directive:
            return None, directive

    low = clean.lower().strip()
    if low in _VOTE_EXACT_MAP:
        return _VOTE_EXACT_MAP[low], None

    # Allow leading digit with short hype suffix like "3 冲冲冲！" or "1 拆光棱"
    first_tok = low.split(" ", 1)[0]
    if first_tok in {"1", "2", "3", "4"} and len(clean) <= 18:
        return first_tok, None

    for key, choice in _VOTE_EXACT_MAP.items():
        if len(key) >= 2 and key in low and len(clean) <= 16:
            return choice, None

    return None, None


def _pack_bili_packet(op: int, payload: bytes) -> bytes:
    header_len = 16
    total_len = header_len + len(payload)
    return struct.pack(">IHHII", total_len, header_len, 1, op, 1) + payload


def _decode_bili_packets(data: bytes, _depth: int = 0) -> List[Dict[str, Any]]:
    """Decode raw or zlib-compressed Bilibili danmaku binary frames into JSON bodies safely."""
    if _depth > 2:
        return []
    messages: List[Dict[str, Any]] = []
    offset = 0
    total = len(data)
    max_decompressed_bytes = 262144  # 256 KiB cap against decompression bombs
    while offset + 16 <= total:
        pkt_len, hdr_len, proto_ver, op, _seq = struct.unpack(">IHHII", data[offset : offset + 16])
        if hdr_len < 16 or pkt_len < hdr_len or offset + pkt_len > total:
            break
        body = data[offset + hdr_len : offset + pkt_len]
        offset += pkt_len
        if proto_ver == 2:
            try:
                decomp = zlib.decompressobj()
                decompressed = decomp.decompress(body, max_decompressed_bytes)
                if decomp.unconsumed_tail:
                    continue
                messages.extend(_decode_bili_packets(decompressed, _depth=_depth + 1))
            except zlib.error:
                continue
        elif op == 5:
            try:
                parsed = json.loads(body.decode("utf-8", errors="ignore"))
                if isinstance(parsed, dict):
                    messages.append(parsed)
            except json.JSONDecodeError:
                continue
    return messages


class LiveDanmakuHub:
    """Manages real-time live-stream audience chat (Bilibili / Twitch / Webhook / Demo)."""

    def __init__(
        self,
        on_vote: Callable[[str], Dict[str, Any]],
        on_command: Callable[[str], Dict[str, Any]],
        get_snapshot: Callable[[], GameSnapshot],
        on_state_changed: Optional[Callable[[], Awaitable[None]]] = None,
        on_message: Optional[Callable[[DanmakuMessage], None]] = None,
        vote_cooldown_s: float = 1.5,
        cmd_cooldown_s: float = 8.0,
    ) -> None:
        self._on_vote = on_vote
        self._on_command = on_command
        self._get_snapshot = get_snapshot
        self._on_state_changed = on_state_changed
        self._on_message = on_message
        self._vote_cooldown_s = vote_cooldown_s
        self._cmd_cooldown_s = cmd_cooldown_s

        self._messages: Deque[DanmakuMessage] = deque(maxlen=40)
        self._next_id: int = 1
        self._total_count: int = 0
        self._user_last_vote: Dict[str, float] = {}
        self._user_last_cmd: Dict[str, float] = {}

        self.connected_platform: str = ""
        self.room_id: str = ""
        self.connected: bool = False
        self.demo_chat_enabled: bool = False
        self.demo_lang: str = "en"
        self.last_error: str = ""

        self._connector_task: Optional[asyncio.Task[Any]] = None
        self._demo_task: Optional[asyncio.Task[Any]] = None
        self._conn_lock: asyncio.Lock = asyncio.Lock()

    def recent_messages(self, limit: int = 18) -> List[DanmakuMessage]:
        return list(self._messages)[-limit:]

    def export_status(self, vote_round: int, vote_window_s: float, vote_remaining_s: float) -> BroadcastStatus:
        return BroadcastStatus(
            connected_platform=self.connected_platform,
            room_id=self.room_id,
            connected=self.connected,
            demo_chat_enabled=self.demo_chat_enabled,
            vote_round=vote_round,
            vote_window_s=vote_window_s,
            vote_remaining_s=vote_remaining_s,
            total_danmaku=self._total_count,
            last_error=self.last_error,
        )

    def ingest(self, platform: str, user: str, text: str) -> DanmakuMessage:
        plat = re.sub(r"[^a-z0-9_-]", "", str(platform or "local").lower())[:16] or "local"
        uname = sanitize_chat_text(user or "Viewer", max_len=28) or "Viewer"
        clean = sanitize_chat_text(text, max_len=120)
        if not clean:
            raise ValueError("Chat message text cannot be empty")
        if is_spam_chat_message(clean):
            raise ValueError("Blocked spam chat message")

        now = time.monotonic()
        user_key = f"{plat}:{uname.lower()}"
        action = ""

        vote_choice, cmd_text = parse_chat_intent(clean)
        if vote_choice is not None:
            last_v = self._user_last_vote.get(user_key, -999.0)
            if now - last_v >= self._vote_cooldown_s:
                self._user_last_vote[user_key] = now
                with contextlib.suppress(ValueError):
                    self._on_vote(vote_choice)
                    action = f"vote:{vote_choice}"
        elif cmd_text is not None:
            last_c = self._user_last_cmd.get(user_key, -999.0)
            if now - last_c >= self._cmd_cooldown_s:
                res = None
                with contextlib.suppress(ValueError):
                    res = self._on_command(cmd_text)
                if res and res.get("ok"):
                    self._user_last_cmd[user_key] = now
                    action = "cmd"

        # Prune stale rate-limit maps to bound memory on long 24/7 streams
        if len(self._user_last_vote) > 512:
            cutoff = now - max(60.0, self._vote_cooldown_s * 4)
            self._user_last_vote = {k: v for k, v in self._user_last_vote.items() if v >= cutoff}
        if len(self._user_last_cmd) > 512:
            cutoff = now - max(60.0, self._cmd_cooldown_s * 4)
            self._user_last_cmd = {k: v for k, v in self._user_last_cmd.items() if v >= cutoff}

        msg = DanmakuMessage(
            id=self._next_id,
            ts=time.time(),
            platform=plat,
            user=uname,
            text=clean,
            action=action,
        )
        self._next_id += 1
        self._total_count += 1
        self._messages.append(msg)
        if self._on_message is not None:
            with contextlib.suppress(Exception):
                self._on_message(msg)
        return msg

    async def connect(self, platform: str, room_id: str) -> Dict[str, Any]:
        plat = platform.strip().lower()
        clean_room = room_id.strip().lstrip("#")
        if plat not in {"bilibili", "twitch"}:
            raise ValueError("Supported direct connectors are 'bilibili' and 'twitch' (use /api/chat/ingest for others)")
        if not clean_room or len(clean_room) > 64:
            raise ValueError("Invalid room_id or channel name")
        if plat == "bilibili" and not clean_room.isdigit():
            raise ValueError("Bilibili room_id must be numeric")
        if plat == "twitch" and not re.match(r"^[A-Za-z0-9_]{2,32}$", clean_room):
            raise ValueError("Twitch channel must be 2-32 alphanumeric/underscore characters")

        async with self._conn_lock:
            await self._disconnect_locked()
            # Automatically turn off demo simulator once a real live-stream room connects
            if self.demo_chat_enabled:
                self.set_demo_chat(False)
            self.connected_platform = plat
            self.room_id = clean_room
            self.last_error = ""
            if plat == "bilibili":
                self._connector_task = asyncio.create_task(
                    self._run_bilibili_worker(int(clean_room)),
                    name=f"ai-carry-bili-{clean_room}",
                )
            else:
                self._connector_task = asyncio.create_task(
                    self._run_twitch_worker(clean_room.lower()),
                    name=f"ai-carry-twitch-{clean_room.lower()}",
                )
        return {"ok": True, "platform": plat, "room_id": clean_room}

    async def _disconnect_locked(self) -> None:
        task = self._connector_task
        self._connector_task = None
        self.connected = False
        self.connected_platform = ""
        self.room_id = ""
        self.last_error = ""
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def disconnect(self) -> None:
        async with self._conn_lock:
            await self._disconnect_locked()

    def set_demo_chat(self, enabled: bool, lang: Optional[str] = None) -> bool:
        if lang in {"zh", "en"}:
            self.demo_lang = lang
        self.demo_chat_enabled = bool(enabled)
        if self.demo_chat_enabled:
            if self._demo_task is None or self._demo_task.done():
                self._demo_task = asyncio.create_task(self._run_demo_worker(), name="ai-carry-demo-chat")
        else:
            task = self._demo_task
            self._demo_task = None
            if task is not None:
                task.cancel()
        return self.demo_chat_enabled

    async def stop(self) -> None:
        self.set_demo_chat(False)
        await self.disconnect()
        if self._demo_task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._demo_task
            self._demo_task = None

    async def _run_demo_worker(self) -> None:
        rng = random.Random()
        recent_lines: Deque[str] = deque(maxlen=6)
        recent_users: Deque[str] = deque(maxlen=4)
        while self.demo_chat_enabled:
            try:
                await asyncio.sleep(rng.uniform(2.6, 4.8))
                if not self.demo_chat_enabled:
                    break
                snap = self._get_snapshot()
                base_viewers = _DEMO_VIEWERS_EN if self.demo_lang == "en" else _DEMO_VIEWERS
                viewer_pool = [v for v in base_viewers if v[1] not in recent_users] or base_viewers
                plat, user = rng.choice(viewer_pool)
                recent_users.append(user)
                text = self._pick_contextual_demo_line(snap, rng, recent_lines, self.demo_lang)
                recent_lines.append(text)
                self.ingest(plat, user, text)
                if self._on_state_changed is not None:
                    with contextlib.suppress(Exception):
                        await self._on_state_changed()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Demo chat loop tick skipped: %s", exc)

    @staticmethod
    def _pick_contextual_demo_line(
        snap: GameSnapshot,
        rng: random.Random,
        recent_lines: Optional[Deque[str]] = None,
        lang: str = "zh",
    ) -> str:
        if lang == "en":
            pool: List[str] = [
                "3 ALL-OUT ATTACK! Crush their ConYard!",
                "4 Focus frontline tanks first!",
                "1 Snipe those Prism Towers!",
                "2 Raid their miners, starve their eco!",
                "Kirov Reporting! Watching local DeepSeek play RA2 is unreal",
                "Red vs Cyan dashed intention lines look like an esports HUD!",
                "We are literally playing God watching Bot vs Bot at 3x speed",
                "Brutal AI actually fighting back hard this round!",
                "Look at that virtual AI cursor microing tanks live",
                "Type 1-4 in chat to steer the AI commander!",
            ]
            if snap.armor_count >= 10:
                pool.extend([
                    f"3 {snap.armor_count} heavy tanks rolling — send them in!",
                    "Apocalypse + Rhino spearhead incoming, GG!",
                ])
            if snap.engagement.active:
                pool.extend([
                    "4 MASSIVE armor clash right now, focus fire!",
                    "That <30% HP tank kite back to repair depot is clean!",
                ])
            if snap.losses_enemy >= 15:
                pool.append(f"{snap.losses_enemy} hostile units wrecked already, insane K/D!")
            fresh = [line for line in pool if not recent_lines or line not in recent_lines]
            return rng.choice(fresh or pool)

        pool = [
            "3 全军总攻！冲冲冲！",
            "4 前线集火先秒主力！",
            "1 优先拆光棱塔！",
            "2 断敌经济切矿车！",
            "DeepSeek 这波决策链太清晰了🔥",
            "红金虚线vs青蓝虚线，观赛体验拉满！",
            "电子上帝视角看 Bot vs Bot 上头了😂",
            "这波三路包抄不兜圈，比我当年打得好！",
            "胜率条拉满了，对面基地顶不住！",
            "虚拟鼠标点建筑太秀了，像真人在手操！",
        ]
        if snap.armor_count >= 10:
            pool.extend([
                f"3 {snap.armor_count}辆装甲成型了直接推平！",
                "天启犀牛海压境，对面主基地要爆了！",
            ])
        if snap.engagement.active:
            pool.extend([
                "4 前线激战拉满，集火打掉！",
                "残血坦克拉扯风筝微操绝了⚡",
            ])
        if snap.losses_enemy >= 15:
            pool.append(f"已经干掉对面 {snap.losses_enemy} 个单位了，K/D 炸裂！")
        fresh = [line for line in pool if not recent_lines or line not in recent_lines]
        return rng.choice(fresh or pool)

    async def _run_bilibili_worker(self, short_room_id: int) -> None:
        try:
            import websockets
        except ImportError:
            self.last_error = "websockets package unavailable"
            return

        real_room_id = short_room_id
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get(
                    "https://api.live.bilibili.com/room/v1/Room/room_init",
                    params={"id": short_room_id},
                )
                if r.status_code == 200:
                    data = r.json().get("data") or {}
                    if data.get("room_id"):
                        real_room_id = int(data["room_id"])
        except Exception as exc:
            logger.debug("Bilibili room_init lookup fallback for %s: %s", short_room_id, exc)

        ws_url = "wss://broadcastlv.chat.bilibili.com:443/sub"
        me = asyncio.current_task()
        while self._connector_task is me and self.connected_platform == "bilibili" and self.room_id == str(short_room_id):
            hb_task: Optional[asyncio.Task[Any]] = None
            try:
                async with websockets.connect(ws_url, ping_interval=None, open_timeout=10) as ws:
                    if self._connector_task is not me:
                        return
                    auth_payload = json.dumps(
                        {"uid": 0, "roomid": real_room_id, "protover": 2, "platform": "web", "type": 2}
                    ).encode("utf-8")
                    await ws.send(_pack_bili_packet(7, auth_payload))
                    self.connected = True
                    self.last_error = ""

                    async def _heartbeat() -> None:
                        while self._connector_task is me:
                            await asyncio.sleep(28.0)
                            await ws.send(_pack_bili_packet(2, b"[object Object]"))

                    hb_task = asyncio.create_task(_heartbeat())
                    async for raw in ws:
                        if self._connector_task is not me:
                            return
                        if not isinstance(raw, (bytes, bytearray)):
                            continue
                        for pkt in _decode_bili_packets(bytes(raw)):
                            cmd = str(pkt.get("cmd") or "")
                            if cmd.startswith("DANMU_MSG"):
                                info = pkt.get("info")
                                if isinstance(info, list) and len(info) >= 3:
                                    text = str(info[1] or "")
                                    uinfo = info[2] if isinstance(info[2], list) else []
                                    uname = str(uinfo[1]) if len(uinfo) >= 2 else "B站观众"
                                    with contextlib.suppress(ValueError):
                                        self.ingest("bilibili", uname, text)
                                        if self._on_state_changed is not None:
                                            await self._on_state_changed()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._connector_task is not me:
                    return
                self.connected = False
                self.last_error = f"Bilibili reconnect: {str(exc)[:100]}"
                await asyncio.sleep(5.0)
            finally:
                if hb_task is not None:
                    hb_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await hb_task

    async def _run_twitch_worker(self, channel: str) -> None:
        try:
            import websockets
        except ImportError:
            self.last_error = "websockets package unavailable"
            return

        ws_url = "wss://irc-ws.chat.twitch.tv:443"
        nick = f"justinfan{random.randint(10000, 99999)}"
        privmsg_re = re.compile(r"^:([^!]+)![^\s]+\s+PRIVMSG\s+#[^\s]+\s+:(.+)$")
        me = asyncio.current_task()

        while self._connector_task is me and self.connected_platform == "twitch" and self.room_id.lower() == channel:
            try:
                async with websockets.connect(ws_url, open_timeout=10) as ws:
                    if self._connector_task is not me:
                        return
                    await ws.send("CAP REQ :twitch.tv/commands")
                    await ws.send("PASS SCHMOOPIIE")
                    await ws.send(f"NICK {nick}")
                    await ws.send(f"JOIN #{channel}")
                    self.connected = True
                    self.last_error = ""

                    async for raw in ws:
                        if self._connector_task is not me:
                            return
                        text_frame = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw)
                        for line in text_frame.splitlines():
                            line = line.strip()
                            if line.startswith("PING"):
                                await ws.send(line.replace("PING", "PONG", 1))
                                continue
                            m = privmsg_re.match(line)
                            if m:
                                uname, body = m.group(1), m.group(2)
                                with contextlib.suppress(ValueError):
                                    self.ingest("twitch", uname, body)
                                    if self._on_state_changed is not None:
                                        await self._on_state_changed()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._connector_task is not me:
                    return
                self.connected = False
                self.last_error = f"Twitch reconnect: {str(exc)[:100]}"
                await asyncio.sleep(5.0)
