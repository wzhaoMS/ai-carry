# AI Carry Broadcast Studio Guide | 直播演播室接入指南

Turn **AI Carry (`AI 代打`)** into a 24/7 interactive AI Esports live stream on **Bilibili, Xiaohongshu (小红书), Douyin (抖音), YouTube Live, or Twitch** — complete with real-time DeepSeek strategic reasoning, live Win-Probability Tug-of-War bar, Highlight Kill-Feed banners, scrolling audience danmaku, 1–4 viewer tactical voting, and Web Speech AI Voice Commentary.

---

## 1. Broadcast Studio Modes | 三种直播视图

| Mode | URL | Best For |
| --- | --- | --- |
| **Full Broadcast Studio (全屏演播室)** | `http://127.0.0.1:8790/?broadcast=1&lang=zh` | 1-source 1920×1080 OBS capture — clean TV frame with **Win-Probability Tug-of-War Bar**, **Live AI Brain Cabin** (DeepSeek callout + Chinese thought chain + sparkline), **Highlight Kill-Feed**, **Live Danmaku Rail**, **War Room 1–4 Votes**, and **Bottom Ticker**. |
| **Alpha Transparent Overlay (OBS 透明层)** | `http://127.0.0.1:8790/?overlay=1&lang=zh` | Minimal transparent War Room HUD + Bottom Ticker (preserves RA2 sidebar space). Append `&panels=1` to also show the Top Win-Prob Bar, Live Danmaku Rail, and AI Brain Cabin on the overlay. |
| **Interactive War Room (完整指挥台)** | `http://127.0.0.1:8790/?lang=zh` | Interactive control room with Hotkeys: **`B`** (Live Broadcast Studio), **`V`** (AI Voice Caster TTS), **`C`** (Cinema Mode), **`1–4`** (Tactical Votes). |

Switch `lang=zh` to `lang=en` for English broadcasts.

---

## 2. One-Click OBS Studio Scene Collection | 一键生成 OBS 场景

Run:

```powershell
.\scripts\generate-obs-scene.ps1 -HostUrl http://127.0.0.1:8790 -Lang zh
```

Then in **OBS Studio**:
1. Click **Scene Collection -> Import** and choose `data\AI-Carry-OBS-Scene.json`.
2. Switch to **AI Carry Full Broadcast** (1920×1080, 60fps).
3. Optional: enable **Control audio via OBS** on the Browser Source to capture Web Speech AI Voice commentary (`🔊 语音解说`) cleanly into your stream audio mixer.
4. Click **Start Streaming** to Bilibili / Douyin / Xiaohongshu / YouTube / Twitch!

---

## 3. Connect Live Audience Chat & Danmaku | 接入真实直播间弹幕

Viewers in your live stream can steer the AI directly from chat:
- Type **`1` / `2` / `3` / `4`** (or `拆塔` / `断矿` / `总攻` / `集火` / `turret` / `raid` / `rush` / `focus`) → casts a live tactical vote in the current 45s vote round!
- Type **`!ai 优先拆光棱塔`** or **`指挥 暴天启总攻`** → triggers a natural-language commander override for DeepSeek!

### Option A: Direct Bilibili / Twitch Connector (Built-in)
Open the **`📡 弹幕/OBS`** modal in the War Room top bar, pick **Bilibili** (numeric room ID) or **Twitch** (channel name), and click **Connect** — or call the API:

```bash
curl -X POST http://127.0.0.1:8790/api/broadcast/connect \
  -H "Content-Type: application/json" \
  -d '{"platform":"bilibili","room_id":"21452505"}'
```

### Option B: Universal Webhook for Xiaohongshu / Douyin / YouTube
Forward viewer messages from any platform relay or chat bot with a single HTTP `POST`:

```bash
curl -X POST http://127.0.0.1:8790/api/chat/ingest \
  -H "Content-Type: application/json" \
  -d '{"platform":"xhs","user":"红警老兵","text":"3 全军总攻冲冲冲！"}'
```

Built-in per-user anti-spam cooldowns (`1.5s` for votes, `8s` for `!ai` commands) and strict text sanitization (`textContent`-only rendering) protect your broadcast automatically.

### Option C: Preview Mode Before Going Live
Toggle **Simulated Live Danmaku** in the `📡 弹幕/OBS` modal (or `POST /api/broadcast/demo-chat {"enabled": true}`) to test your full broadcast HUD and vote loop offline before starting your stream.

---

## 4. Optional Headless FFmpeg RTMP Push | 命令行直推 RTMP

```powershell
$env:AI_CARRY_RTMP_URL = "rtmp://your-platform-ingest-url/live"
$env:AI_CARRY_RTMP_KEY = "your-stream-key"
.\scripts\stream-rtmp.ps1 -Fps 30 -VideoBitrate "4500k"
```

> **Security tip:** Pass `-WindowTitle` (or prefer OBS Studio) rather than full-desktop capture so terminal windows or sensitive tabs are never broadcast. Stream keys are read from environment variables and redacted from console output.
