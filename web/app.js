"use strict";

(function () {
  /* ==========================================================================
     1. Configuration, Bilingual Dictionary & Security Helpers
     ========================================================================== */

  const urlParams = new URLSearchParams(window.location.search);
  const OVERLAY_MODE =
    urlParams.get("overlay") === "1" || urlParams.get("overlay") === "true";
  const OVERLAY_PANELS =
    OVERLAY_MODE && (urlParams.get("panels") === "1" || urlParams.get("panels") === "true");
  const BROADCAST_CLEAN_URL =
    !OVERLAY_MODE &&
    (urlParams.get("broadcast") === "1" || urlParams.get("broadcast") === "true");

  if (OVERLAY_MODE) {
    document.documentElement.classList.add("overlay-mode");
    if (OVERLAY_PANELS) document.documentElement.classList.add("overlay-panels");
  } else if (BROADCAST_CLEAN_URL) {
    document.documentElement.classList.add("broadcast-mode", "broadcast-clean");
  }

  function detectInitialLang() {
    const q = (urlParams.get("lang") || "").toLowerCase();
    if (q === "en" || q === "zh") return q;
    try {
      const saved = window.localStorage.getItem("ai_carry_lang");
      if (saved === "en" || saved === "zh") return saved;
    } catch (_) {
      // Ignore storage access errors in restricted OBS/iframe contexts
    }
    return "zh";
  }

  let currentLang = detectInitialLang();
  let appState = null;
  let ws = null;
  let wsReconnectAttempt = 0;
  let wsReconnectTimer = null;
  let wsPingTimer = null;
  let thinkingRequestInFlight = false;
  let ra2GuideOpen = false;
  let lastIframeBaseUrl = "";
  let lastRenderedMode = "";
  let lessonsDrawerOpen = false;
  let lastSyncedAutoRematch = null;
  let lastCinemaCommentary = "";
  let lastRa2Intent = null;
  let intentFlashTimer = null;
  let subtitleFlashTimer = null;

  const VALID_SOURCES = new Set(["deepseek", "vote", "user", "fallback"]);
  const VALID_LOG_KINDS = new Set(["llm", "user", "vote", "event", "engine"]);
  const VALID_RA2_SPEEDS = new Set([1, 2, 3, 5, 10]);
  const VALID_INTENT_KINDS = new Set([
    "deploy",
    "place",
    "queue",
    "attack",
    "attack_move",
    "focus_fire",
    "retreat",
    "kite",
    "gather",
    "dock",
    "scout",
    "move",
  ]);
  const RA2_PREFS_STORAGE_KEY = "ai_carry_ra2_prefs";
  const CINEMA_MODE_STORAGE_KEY = "ai_carry_cinema_mode";
  const BROADCAST_MODE_STORAGE_KEY = "ai_carry_broadcast_mode";
  const TTS_STORAGE_KEY = "ai_carry_tts_enabled";

  function loadCinemaMode() {
    if (OVERLAY_MODE || BROADCAST_CLEAN_URL) return false;
    try {
      return window.localStorage.getItem(CINEMA_MODE_STORAGE_KEY) === "1";
    } catch (_) {
      return false;
    }
  }

  function loadBroadcastMode() {
    if (OVERLAY_MODE) return false;
    if (BROADCAST_CLEAN_URL) return true;
    try {
      return window.localStorage.getItem(BROADCAST_MODE_STORAGE_KEY) === "1";
    } catch (_) {
      return false;
    }
  }

  function loadTtsEnabled() {
    if (OVERLAY_MODE) return false;
    try {
      return window.localStorage.getItem(TTS_STORAGE_KEY) === "1";
    } catch (_) {
      return false;
    }
  }

  let cinemaMode = loadCinemaMode();
  let broadcastMode = loadBroadcastMode();
  let ttsEnabled = loadTtsEnabled();
  let broadcastModalOpen = false;
  let lastHighlightId = 0;
  let highlightHideTimer = null;
  let lastSpokenKey = "";
  let lastSpokenAtMs = 0;

  function saveCinemaMode() {
    try {
      window.localStorage.setItem(CINEMA_MODE_STORAGE_KEY, cinemaMode ? "1" : "0");
    } catch (_) {
      // Ignore storage access errors in restricted OBS/iframe contexts
    }
  }

  function saveBroadcastMode() {
    try {
      window.localStorage.setItem(BROADCAST_MODE_STORAGE_KEY, broadcastMode ? "1" : "0");
    } catch (_) {
      // Ignore storage access errors
    }
  }

  function saveTtsEnabled() {
    try {
      window.localStorage.setItem(TTS_STORAGE_KEY, ttsEnabled ? "1" : "0");
    } catch (_) {
      // Ignore storage access errors
    }
  }

  function loadRa2Prefs() {
    const defaults = { speed: 3, noFog: true, cursor: true, autoCam: true };
    const qSpeed = Number(urlParams.get("speed"));
    if (VALID_RA2_SPEEDS.has(qSpeed)) {
      defaults.speed = qSpeed;
    }
    try {
      const raw = window.localStorage.getItem(RA2_PREFS_STORAGE_KEY);
      if (!raw) return defaults;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return defaults;
      const spd = Number(parsed.speed);
      return {
        speed: VALID_RA2_SPEEDS.has(qSpeed)
          ? qSpeed
          : VALID_RA2_SPEEDS.has(spd)
            ? spd
            : defaults.speed,
        noFog: typeof parsed.noFog === "boolean" ? parsed.noFog : defaults.noFog,
        cursor: typeof parsed.cursor === "boolean" ? parsed.cursor : defaults.cursor,
        autoCam: typeof parsed.autoCam === "boolean" ? parsed.autoCam : defaults.autoCam,
      };
    } catch (_) {
      return defaults;
    }
  }

  const ra2Prefs = loadRa2Prefs();

  function saveRa2Prefs() {
    try {
      window.localStorage.setItem(RA2_PREFS_STORAGE_KEY, JSON.stringify(ra2Prefs));
    } catch (_) {
      // Ignore storage access errors in restricted OBS/iframe contexts
    }
  }

  const I18N = {
    zh: {
      pageTitle: "AI Carry · AI 代打 | 战情室 War Room",
      brandTitle: "AI Carry · AI 代打",
      brandSub: "红警 2 战情室与大模型指挥台",
      modeSim: "1v4 沙盘",
      modeRa2: "RA2 网页 :4000",
      broadcastMode: "直播模式",
      broadcastModeTitle: "演播室直播模式 — 胜率条 + AI 决策舱 + 实时弹幕 (快捷键 B)",
      ttsVoice: "语音解说",
      ttsVoiceTitle: "实时中文/英文 AI 语音播报 (快捷键 V)",
      streamSetup: "弹幕/OBS",
      liveBadge: "LIVE",
      danmakuTitle: "实时弹幕 · 扣 1-4 改战术",
      bcModalTitle: "📡 直播演播室 · 弹幕与 OBS 配置",
      bcConnectTitle: "直连直播间弹幕（观众扣 1-4 自动改战术，!ai 下指挥）",
      bcConnectBtn: "连接",
      bcDisconnectBtn: "断开",
      bcDemoTitle: "直播效果预览（自动模拟观众弹幕 + 投票联动）",
      bcDemoOff: "开启模拟弹幕",
      bcDemoOn: "模拟弹幕运行中",
      bcSendTest: "发弹幕",
      bcObsTitle: "OBS Studio 浏览器源地址（1920×1080 · 60fps 一键复制）",
      copyBtn: "复制",
      threatLabels: { low: "稳态推进", medium: "激烈交火", high: "高压警戒", critical: "危急警报" },
      toastBroadcastOn: "已进入演播室直播模式 (按 B 退出)",
      toastBroadcastOff: "已退出直播模式",
      toastTtsOn: "AI 实时语音解说已开启",
      toastTtsOff: "AI 语音解说已静音",
      toastCopied: "已复制到剪贴板",
      cinemaMode: "影院模式",
      cinemaModeTitle: "影院模式 — 折叠右侧栏全屏观战 (快捷键 C)",
      obsOverlay: "OBS 透明层",
      wsLive: "实时同步",
      wsConnecting: "连接中",
      wsOffline: "已断开",
      hudTitle: "AI 打红警 · 战情室",
      fogSafe: "战争迷雾",
      combatActive: "已交火",
      combatStandby: "推进中",
      lastAiClick: "实时微操",
      cinemaStandby: "战情室就绪，DeepSeek 正在观察战场态势。",
      directiveTag: "指挥官插话",
      voteHint: "按键盘 1-4 或点击投票切换战术",
      voteUnit: "票",
      radarTitle: "战术雷达",
      ra2Online: "RA2 引擎在线",
      ra2Waiting: "等待 :4000 连接",
      ra2NoFog: "无迷雾",
      ra2Cursor: "模拟鼠标",
      ra2AutoCam: "自动导播",
      ra2SpeedTitle: "游戏速度",
      ra2ReloadTitle: "重新加载 RA2 引擎",
      ra2GuideToggleTitle: "接入指南",
      openRa2Tab: "打开完整页签",
      ra2GuideTitle: "红警 2 网页引擎接入指南",
      ra2Step1: "确认本地 RA2 网页引擎运行在 :4000，或点击上方「打开完整页签」。",
      ra2Step2: "因 :4000 与 :8790 属于不同源，通过文件选择器导入 RA2.MIX / LANGUAGE.MIX / MULTI.MIX 建议点击「打开完整页签」操作（也支持拖入文件夹）；本地 Steam 版可直接运行 scripts/link-steam-ra2.ps1。",
      ra2Step3: "遭遇战选择 AI Carry (AI 代打) 机器人开局，战情室将自动接管并同步实时战况。",
      backToSandbox: "切回 1v4 沙盘",
      commanderEngine: "战略大脑",
      llmOnline: "在线",
      llmThinking: "思考中...",
      llmStandby: "待命 / 兜底",
      latencyLabel: "延迟",
      powerLabel: "电力",
      lessonsLabel: "复盘",
      lessonsDrawerTitle: "战后复盘经验库",
      lessonsEmpty: "暂无复盘记录，完成一局后自动沉淀。",
      latestDecision: "最新战略决策",
      tacticLabel: "当前战术",
      prodFocusLabel: "生产重心",
      overrideTitle: "指挥官自然语言插话",
      cmdPlaceholder: "输入指令，如：先守住第一波 / 优先拆光棱塔...",
      sendBtn: "发送",
      controlsTitle: "对局控制与规则",
      thinkNow: "立即思考",
      thinkingNow: "思考中...",
      nextMatch: "下一局",
      ruleFair: "公平模式",
      ruleProd2x: "生产 ×2",
      ruleAutoRematch: "自动重开",
      feedTitle: "战情实时动态",
      tickerBrand: "AI Carry · AI 代打",
      fairModeLabel: "公平模式",
      liveEngineRulesLabel: "实机引擎规则",
      koStamp: "灭",
      refSuffix: "矿",
      armorSuffix: "装甲",
      matchComplete: "对局结束",
      directorTag: "自动导播",
      quickChips: [
        "先守住第一波",
        "优先拆光棱塔",
        "断敌采矿经济",
        "暴天启全军总攻",
      ],
      prodNames: {
        apocalypse: "天启坦克",
        rhino: "犀牛坦克",
        flak: "防空履带车",
        v3: "V3 火箭车",
      },
      sourceLabels: {
        deepseek: "DEEPSEEK",
        vote: "投票接管",
        user: "人工插话",
        fallback: "规则兜底",
      },
      logKinds: {
        llm: "大脑",
        user: "指挥官",
        vote: "投票",
        event: "战报",
        engine: "引擎",
      },
      toastVoted: (label) => `已投票：${label}`,
      toastCmdSent: (text) => `已下达指令：${text}`,
      toastReset: "已开启新对局",
      toastThinkDone: "DeepSeek 已更新战略决策",
      toastCinemaOn: "已进入影院模式 (按 C 退出)",
      toastCinemaOff: "已恢复指挥台视图",
      toastError: "操作失败，请检查后端服务",
    },
    en: {
      pageTitle: "AI Carry · War Room & Commander Dashboard",
      brandTitle: "AI Carry · AI 代打",
      brandSub: "Red Alert 2 War Room & LLM Commander",
      modeSim: "1v4 Sandbox",
      modeRa2: "RA2 Web :4000",
      broadcastMode: "Live Studio",
      broadcastModeTitle: "Esports Broadcast Mode — Win-Prob Bar + AI Brain Cabin + Danmaku (Hotkey B)",
      ttsVoice: "AI Voice",
      ttsVoiceTitle: "Live Web Speech AI Caster Voice (Hotkey V)",
      streamSetup: "Chat / OBS",
      liveBadge: "LIVE",
      danmakuTitle: "Live Chat · Type 1-4 to Vote",
      bcModalTitle: "📡 Live Broadcast Studio · Chat & OBS Setup",
      bcConnectTitle: "Connect Live Chat (Viewers type 1-4 to steer AI, !ai <order> to command)",
      bcConnectBtn: "Connect",
      bcDisconnectBtn: "Disconnect",
      bcDemoTitle: "Broadcast Preview (Simulated live viewer chat & tactical votes)",
      bcDemoOff: "Enable Demo Chat",
      bcDemoOn: "Demo Chat Active",
      bcSendTest: "Send Chat",
      bcObsTitle: "OBS Studio Browser Source URLs (1920×1080 · 60fps)",
      copyBtn: "Copy",
      threatLabels: { low: "Steady", medium: "Skirmish", high: "High Alert", critical: "CRITICAL" },
      toastBroadcastOn: "Live Broadcast Studio enabled (Press B to exit)",
      toastBroadcastOff: "Live Broadcast Studio exited",
      toastTtsOn: "AI Voice Caster enabled",
      toastTtsOff: "AI Voice Caster muted",
      toastCopied: "Copied to clipboard",
      cinemaMode: "Cinema",
      cinemaModeTitle: "Cinema Mode — Full-width battlefield view (Hotkey C)",
      obsOverlay: "OBS Overlay",
      wsLive: "LIVE",
      wsConnecting: "SYNCING",
      wsOffline: "OFFLINE",
      hudTitle: "AI Carry · War Room",
      fogSafe: "FOG-SAFE",
      combatActive: "Active",
      combatStandby: "Standby",
      lastAiClick: "Last AI Click",
      cinemaStandby: "War Room ready — DeepSeek is analyzing the battlefield.",
      directiveTag: "Override",
      voteHint: "Press 1-4 or click to vote tactics",
      voteUnit: " votes",
      radarTitle: "RADAR",
      ra2Online: "RA2 Engine Online",
      ra2Waiting: "Waiting for :4000",
      ra2NoFog: "No Fog",
      ra2Cursor: "AI Cursor",
      ra2AutoCam: "Auto Cam",
      ra2SpeedTitle: "Game Speed",
      ra2ReloadTitle: "Reload RA2 Engine",
      ra2GuideToggleTitle: "Quick Guide",
      openRa2Tab: "Open Full Tab",
      ra2GuideTitle: "RA2 Web Engine Quick Guide",
      ra2Step1: "Ensure the local RA2 Web engine is running on :4000, or click 'Open Full Tab'.",
      ra2Step2: "Because :4000 is a different origin from :8790, importing RA2.MIX / LANGUAGE.MIX / MULTI.MIX via the file picker works best in the Open Full Tab view (folder drag-and-drop also works), or run scripts/link-steam-ra2.ps1 for local Steam installs.",
      ra2Step3: "Pick the AI Carry bot in Skirmish — this War Room will sync telemetry & commands automatically.",
      backToSandbox: "Back to 1v4 Sandbox",
      commanderEngine: "Strategic Brain",
      llmOnline: "Online",
      llmThinking: "Thinking...",
      llmStandby: "Standby",
      latencyLabel: "Latency",
      powerLabel: "Power",
      lessonsLabel: "Lessons",
      lessonsDrawerTitle: "Post-Match Lessons Learned",
      lessonsEmpty: "No saved lessons yet — recorded automatically after each match.",
      latestDecision: "Latest Strategic Decision",
      tacticLabel: "Active Tactic",
      prodFocusLabel: "Production Focus",
      overrideTitle: "Commander Natural-Language Override",
      cmdPlaceholder: "e.g. Hold the first wave / Focus Prism Towers...",
      sendBtn: "Send",
      controlsTitle: "Match Controls & Rules",
      thinkNow: "Think Now",
      thinkingNow: "Thinking...",
      nextMatch: "Next Match",
      ruleFair: "Fair Mode",
      ruleProd2x: "Prod ×2",
      ruleAutoRematch: "Auto-Rematch",
      feedTitle: "Live War Room Feed",
      tickerBrand: "AI Carry · AI 代打",
      fairModeLabel: "Fair Mode",
      liveEngineRulesLabel: "Live Engine Rules",
      koStamp: "KO",
      refSuffix: " Ref",
      armorSuffix: " Armor",
      matchComplete: "MATCH COMPLETE",
      directorTag: "AUTO-DIRECTOR",
      quickChips: [
        "Hold the first wave",
        "Focus Prism Towers",
        "Raid enemy economy",
        "Mass Apoc all-out push",
      ],
      prodNames: {
        apocalypse: "Apocalypse Tank",
        rhino: "Rhino Tank",
        flak: "Flak Track",
        v3: "V3 Launcher",
      },
      sourceLabels: {
        deepseek: "DEEPSEEK",
        vote: "VOTE",
        user: "USER",
        fallback: "FALLBACK",
      },
      logKinds: {
        llm: "LLM",
        user: "CMD",
        vote: "VOTE",
        event: "EVENT",
        engine: "RA2",
      },
      toastVoted: (label) => `Vote cast: ${label}`,
      toastCmdSent: (text) => `Directive sent: ${text}`,
      toastReset: "Started a new match",
      toastThinkDone: "DeepSeek strategic decision updated",
      toastCinemaOn: "Cinema Mode enabled (Press C to exit)",
      toastCinemaOff: "Dashboard view restored",
      toastError: "Request failed — check local backend",
    },
  };

  function dict() {
    return I18N[currentLang] || I18N.zh;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeHexColor(hex, fallback) {
    if (typeof hex === "string" && /^#[0-9a-fA-F]{3,8}$/.test(hex.trim())) {
      return hex.trim();
    }
    return fallback || "#94a3b8";
  }

  function sanitizeHttpUrl(url, fallback) {
    try {
      const parsed = new URL(String(url || ""), window.location.origin);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch (_) {
      // Fall through to fallback
    }
    return fallback;
  }

  function getRa2BaseUrl(rawBaseUrl) {
    const candidate =
      rawBaseUrl !== undefined
        ? rawBaseUrl
        : appState && appState.ra2_engine_url;
    const safeHref = sanitizeHttpUrl(candidate, "http://127.0.0.1:4000");
    try {
      const parsed = new URL(safeHref);
      const cleanPath = parsed.pathname.replace(/\/+$/, "");
      return `${parsed.origin}${cleanPath}`;
    } catch (_) {
      return "http://127.0.0.1:4000";
    }
  }

  function getRa2Origin(rawBaseUrl) {
    const base = getRa2BaseUrl(rawBaseUrl);
    try {
      const parsed = new URL(base);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.origin;
      }
    } catch (_) {
      // Fall through to safe localhost default
    }
    return "http://127.0.0.1:4000";
  }

  function getAutoRematchEnabled(overrideVal) {
    if (typeof overrideVal === "boolean") return overrideVal;
    const rules = appState && appState.snapshot && appState.snapshot.rules;
    if (rules && typeof rules.auto_rematch === "boolean") {
      return rules.auto_rematch;
    }
    return true;
  }

  function getCurrentRound(roundOverride) {
    if (typeof roundOverride === "number" && Number.isFinite(roundOverride) && roundOverride >= 1) {
      return Math.floor(roundOverride);
    }
    const raw = Number(appState && appState.snapshot && appState.snapshot.match_number);
    return Number.isFinite(raw) && raw >= 1 ? Math.floor(raw) : 1;
  }

  function buildRa2BridgeUrl(forceBust, rawBaseUrl, autoRematchOverride, roundOverride) {
    const base = getRa2BaseUrl(rawBaseUrl);
    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsEngineUrl = `${wsProto}//${window.location.host}/ws/engine`;
    const autoRematch = getAutoRematchEnabled(autoRematchOverride);
    const round = getCurrentRound(roundOverride);
    const bustParam = forceBust ? `&t=${Date.now()}` : "";
    return (
      `${base}/?aicarry_demo=1` +
      `&aicarry_speed=${ra2Prefs.speed}` +
      `&aicarry_nofog=${ra2Prefs.noFog ? 1 : 0}` +
      `&aicarry_cursor=${ra2Prefs.cursor ? 1 : 0}` +
      `&aicarry_autocam=${ra2Prefs.autoCam ? 1 : 0}` +
      `&aicarry_rematch=${autoRematch ? 1 : 0}` +
      `&aicarry_round=${round}` +
      `&lang=${currentLang}` +
      `&aicarry_ws=${encodeURIComponent(wsEngineUrl)}` +
      bustParam
    );
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const mm = String(Math.floor(total / 60)).padStart(2, "0");
    const ss = String(total % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function formatClock(unixTs) {
    if (!unixTs) return "--:--:--";
    const d = new Date(unixTs * 1000);
    if (Number.isNaN(d.getTime())) return "--:--:--";
    return d.toTimeString().slice(0, 8);
  }

  function formatCash(amount) {
    const n = Math.max(0, Math.round(Number(amount) || 0));
    return `$${n.toLocaleString("en-US")}`;
  }

  function pickBi(obj, zhKey, enKey, fallback) {
    if (!obj) return fallback || "";
    const primary = currentLang === "en" ? obj[enKey] : obj[zhKey];
    const secondary = currentLang === "en" ? obj[zhKey] : obj[enKey];
    return String(primary || secondary || fallback || "");
  }

  /* ==========================================================================
     2. DOM References
     ========================================================================== */

  const el = {
    wsPill: document.getElementById("ws-pill"),
    wsPillText: document.getElementById("ws-pill-text"),
    btnTopModeSim: document.getElementById("btn-top-mode-sim"),
    btnTopModeRa2: document.getElementById("btn-top-mode-ra2"),
    btnBroadcastMode: document.getElementById("btn-broadcast-mode"),
    btnTtsToggle: document.getElementById("btn-tts-toggle"),
    btnBroadcastDrawer: document.getElementById("btn-broadcast-drawer"),
    btnCinemaMode: document.getElementById("btn-cinema-mode"),
    btnObsLink: document.getElementById("btn-obs-link"),
    btnLangToggle: document.getElementById("btn-lang-toggle"),

    simViewport: document.getElementById("sim-viewport"),
    ra2Viewport: document.getElementById("ra2-viewport"),
    canvas: document.getElementById("battlefield-canvas"),
    minimapCanvas: document.getElementById("minimap-canvas"),
    minimapUnitsSummary: document.getElementById("minimap-units-summary"),
    matchBanner: document.getElementById("match-banner"),
    matchBannerKicker: document.getElementById("match-banner-kicker"),
    matchBannerWinner: document.getElementById("match-banner-winner"),
    matchBannerStats: document.getElementById("match-banner-stats"),

    ra2Iframe: document.getElementById("ra2-iframe"),
    ra2ControlBar: document.getElementById("ra2-control-bar"),
    ra2SpeedGroup: document.getElementById("ra2-speed-group"),
    ra2ToggleGroup: document.getElementById("ra2-toggle-group"),
    ra2ToggleNoFog: document.getElementById("ra2-toggle-nofog"),
    ra2ToggleCursor: document.getElementById("ra2-toggle-cursor"),
    ra2ToggleAutoCam: document.getElementById("ra2-toggle-autocam"),
    ra2ConnBadge: document.getElementById("ra2-conn-badge"),
    ra2ConnText: document.getElementById("ra2-conn-text"),
    ra2ReloadBtn: document.getElementById("ra2-reload-btn"),
    ra2OpenTab: document.getElementById("ra2-open-tab"),
    ra2GuideToggle: document.getElementById("ra2-guide-toggle"),
    ra2GuideCard: document.getElementById("ra2-guide-card"),
    ra2GuideClose: document.getElementById("ra2-guide-close"),
    ra2UrlDisplay: document.getElementById("ra2-url-display"),
    ra2BackSim: document.getElementById("ra2-back-sim"),

    hudTitle: document.getElementById("hud-title"),
    hudSubtitle: document.getElementById("hud-subtitle"),
    hudRoundBadge: document.getElementById("hud-round-badge"),
    hudFogBadge: document.getElementById("hud-fog-badge"),
    hudCamDot: document.getElementById("hud-cam-dot"),
    hudHeadline: document.getElementById("hud-headline"),
    hudMatchup: document.getElementById("hud-matchup"),
    hudTacticDot: document.getElementById("hud-tactic-dot"),
    hudTacticName: document.getElementById("hud-tactic-name"),
    hudCombatState: document.getElementById("hud-combat-state"),
    hudTarget: document.getElementById("hud-target"),
    hudIntentRow: document.getElementById("hud-intent-row"),
    hudIntentText: document.getElementById("hud-intent-text"),
    hudDirectiveRow: document.getElementById("hud-directive-row"),
    hudDirectiveText: document.getElementById("hud-directive-text"),
    voteGrid: document.getElementById("vote-grid"),
    hudVoteRound: document.getElementById("hud-vote-round"),
    hudVoteTimerFill: document.getElementById("hud-vote-timer-fill"),

    broadcastTopBar: document.getElementById("broadcast-top-bar"),
    gauntletModeBadge: document.getElementById("gauntlet-mode-badge"),
    winprobOwnLabel: document.getElementById("winprob-own-label"),
    winprobThreatPill: document.getElementById("winprob-threat-pill"),
    winprobEnemyLabel: document.getElementById("winprob-enemy-label"),
    winprobOwnFill: document.getElementById("winprob-own-fill"),
    sessionRecordText: document.getElementById("session-record-text"),

    highlightBanner: document.getElementById("highlight-banner"),
    highlightTitle: document.getElementById("highlight-title"),
    highlightDetail: document.getElementById("highlight-detail"),

    danmakuRail: document.getElementById("danmaku-rail"),
    danmakuSourceBadge: document.getElementById("danmaku-source-badge"),
    danmakuList: document.getElementById("danmaku-list"),

    aiBrainCabin: document.getElementById("ai-brain-cabin"),
    brainPulseDot: document.getElementById("brain-pulse-dot"),
    brainModelLabel: document.getElementById("brain-model-label"),
    brainWinprobChip: document.getElementById("brain-winprob-chip"),
    brainLatencyChip: document.getElementById("brain-latency-chip"),
    brainCallout: document.getElementById("brain-callout"),
    brainReasoning: document.getElementById("brain-reasoning"),
    brainTargetPill: document.getElementById("brain-target-pill"),
    brainSparkline: document.getElementById("brain-sparkline"),
    brainHistoryStrip: document.getElementById("brain-history-strip"),

    cinemaSubtitle: document.getElementById("cinema-subtitle"),
    cinemaSubBadge: document.getElementById("cinema-sub-badge"),
    cinemaSubModel: document.getElementById("cinema-sub-model"),
    cinemaSubText: document.getElementById("cinema-sub-text"),
    cinemaSubLatency: document.getElementById("cinema-sub-latency"),

    tickerBrand: document.getElementById("ticker-brand"),
    tickerRules: document.getElementById("ticker-rules"),
    tickerVs: document.getElementById("ticker-vs"),
    tickerMatch: document.getElementById("ticker-match"),
    tickerEnemies: document.getElementById("ticker-enemies"),
    telTime: document.getElementById("tel-time"),
    telCash: document.getElementById("tel-cash"),
    telRef: document.getElementById("tel-ref"),
    telArmor: document.getElementById("tel-armor"),
    telLosses: document.getElementById("tel-losses"),

    llmModelName: document.getElementById("llm-model-name"),
    llmStatusBadge: document.getElementById("llm-status-badge"),
    llmStatusText: document.getElementById("llm-status-text"),
    llmLatency: document.getElementById("llm-latency"),
    llmPower: document.getElementById("llm-power"),
    llmLessonsCount: document.getElementById("llm-lessons-count"),
    btnLessons: document.getElementById("btn-lessons"),
    lessonsDrawer: document.getElementById("lessons-drawer"),
    btnLessonsClose: document.getElementById("btn-lessons-close"),
    lessonsList: document.getElementById("lessons-list"),

    decWinprob: document.getElementById("dec-winprob"),
    decSource: document.getElementById("dec-source"),
    decTime: document.getElementById("dec-time"),
    decCommentary: document.getElementById("dec-commentary"),
    decTactic: document.getElementById("dec-tactic"),
    decProd: document.getElementById("dec-prod"),
    decTarget: document.getElementById("dec-target"),
    sidebarSparkline: document.getElementById("sidebar-sparkline"),
    decIntentBadge: document.getElementById("dec-intent-badge"),
    decIntentText: document.getElementById("dec-intent-text"),
    decIntentTime: document.getElementById("dec-intent-time"),
    decReasoning: document.getElementById("dec-reasoning"),

    broadcastModal: document.getElementById("broadcast-modal"),
    bcModalClose: document.getElementById("bc-modal-close"),
    bcConnectForm: document.getElementById("bc-connect-form"),
    bcPlatform: document.getElementById("bc-platform"),
    bcRoomInput: document.getElementById("bc-room-input"),
    bcConnectBtn: document.getElementById("bc-connect-btn"),
    bcDisconnectBtn: document.getElementById("bc-disconnect-btn"),
    bcConnStatus: document.getElementById("bc-conn-status"),
    bcDemoToggle: document.getElementById("bc-demo-toggle"),
    bcDemoLabel: document.getElementById("bc-demo-label"),
    bcTestChatForm: document.getElementById("bc-test-chat-form"),
    bcTestUser: document.getElementById("bc-test-user"),
    bcTestText: document.getElementById("bc-test-text"),
    bcUrlBroadcast: document.getElementById("bc-url-broadcast"),
    bcUrlOverlay: document.getElementById("bc-url-overlay"),
    bcUrlWebhook: document.getElementById("bc-url-webhook"),

    cmdForm: document.getElementById("cmd-form"),
    cmdInput: document.getElementById("cmd-input"),
    cmdSubmit: document.getElementById("cmd-submit"),
    cmdActiveDirective: document.getElementById("cmd-active-directive"),
    quickChips: document.getElementById("quick-chips"),

    btnThinkNow: document.getElementById("btn-think-now"),
    btnNextMatch: document.getElementById("btn-next-match"),
    btnModeSim: document.getElementById("btn-mode-sim"),
    btnModeRa2: document.getElementById("btn-mode-ra2"),
    toggleFairMode: document.getElementById("toggle-fair-mode"),
    toggleProd2x: document.getElementById("toggle-prod-2x"),
    toggleAutoRematch: document.getElementById("toggle-auto-rematch"),

    feedCount: document.getElementById("feed-count"),
    logFeed: document.getElementById("log-feed"),
    toastContainer: document.getElementById("toast-container"),
  };

  /* ==========================================================================
     3. Toast & REST API Helpers
     ========================================================================== */

  function showToast(message, isError) {
    if (OVERLAY_MODE || !el.toastContainer) return;
    const node = document.createElement("div");
    node.className = isError ? "toast toast-error" : "toast";
    node.textContent = String(message || "");
    el.toastContainer.appendChild(node);
    window.setTimeout(() => {
      node.remove();
    }, 2400);
  }

  async function apiPost(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body !== undefined ? JSON.stringify(body) : "{}",
    });
    if (!res.ok) {
      let detail = `${res.status}`;
      try {
        const err = await res.json();
        if (err && err.detail) detail = String(err.detail);
      } catch (_) {
        // Ignore parse failure
      }
      throw new Error(detail);
    }
    return res.json();
  }

  /* ==========================================================================
     4. Bilingual Localization Engine
     ========================================================================== */

  function applyStaticI18n() {
    const t = dict();
    document.documentElement.lang = currentLang === "en" ? "en" : "zh-CN";
    document.title = t.pageTitle;

    document.querySelectorAll("[data-i18n]").forEach((node) => {
      const key = node.getAttribute("data-i18n");
      if (key && typeof t[key] === "string") {
        node.textContent = t[key];
      }
    });

    if (el.hudTitle) el.hudTitle.textContent = t.hudTitle;
    if (el.tickerBrand) el.tickerBrand.textContent = t.tickerBrand;
    if (el.cmdInput) el.cmdInput.placeholder = t.cmdPlaceholder;
    if (el.btnObsLink) {
      el.btnObsLink.href = `/?overlay=1&lang=${currentLang}`;
    }
    if (el.btnCinemaMode) {
      el.btnCinemaMode.title = t.cinemaModeTitle;
    }
    if (el.btnBroadcastMode) {
      el.btnBroadcastMode.title = t.broadcastModeTitle;
    }
    if (el.btnTtsToggle) {
      el.btnTtsToggle.title = t.ttsVoiceTitle;
    }
    const origin = window.location.origin || "http://127.0.0.1:8790";
    if (el.bcUrlBroadcast) {
      el.bcUrlBroadcast.textContent = `${origin}/?broadcast=1&lang=${currentLang}`;
    }
    if (el.bcUrlOverlay) {
      el.bcUrlOverlay.textContent = `${origin}/?overlay=1&lang=${currentLang}`;
    }
    if (el.bcUrlWebhook) {
      el.bcUrlWebhook.textContent = `POST ${origin}/api/chat/ingest`;
    }
    if (el.ra2SpeedGroup) {
      el.ra2SpeedGroup.title = t.ra2SpeedTitle;
    }
    if (el.ra2ReloadBtn) {
      el.ra2ReloadBtn.title = t.ra2ReloadTitle;
    }
    if (el.ra2GuideToggle) {
      el.ra2GuideToggle.title = t.ra2GuideToggleTitle;
    }
    renderRa2Controls();
    renderLastRa2Intent(false);

    document.querySelectorAll("[data-lang-opt]").forEach((opt) => {
      opt.classList.toggle("active", opt.getAttribute("data-lang-opt") === currentLang);
    });

    renderQuickChips();
    updateWsStatusLabel(wsStatusState);

    if (appState) {
      renderWarRoomState(appState);
    }
  }

  function renderQuickChips() {
    if (!el.quickChips) return;
    const chips = dict().quickChips;
    el.quickChips.textContent = "";
    chips.forEach((phrase) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quick-chip";
      btn.textContent = phrase;
      btn.addEventListener("click", () => {
        submitCommanderOverride(phrase);
      });
      el.quickChips.appendChild(btn);
    });
  }

  function setLanguage(lang) {
    currentLang = lang === "en" ? "en" : "zh";
    try {
      window.localStorage.setItem("ai_carry_lang", currentLang);
    } catch (_) {
      // Ignore storage error
    }
    applyStaticI18n();
    postRa2Config();
  }

  function applyCinemaMode(enabled, announce) {
    if (OVERLAY_MODE) {
      cinemaMode = false;
      document.documentElement.classList.remove("cinema-mode");
      return;
    }
    cinemaMode = Boolean(enabled);
    if (cinemaMode && broadcastMode) {
      broadcastMode = false;
      document.documentElement.classList.remove("broadcast-mode", "broadcast-clean");
      saveBroadcastMode();
      if (el.btnBroadcastMode) {
        el.btnBroadcastMode.classList.remove("active");
        el.btnBroadcastMode.setAttribute("aria-pressed", "false");
      }
    }
    document.documentElement.classList.toggle("cinema-mode", cinemaMode);
    saveCinemaMode();
    if (el.btnCinemaMode) {
      el.btnCinemaMode.classList.toggle("active", cinemaMode);
      el.btnCinemaMode.setAttribute("aria-pressed", String(cinemaMode));
    }
    window.requestAnimationFrame(resizeCanvases);
    if (announce) {
      const t = dict();
      showToast(cinemaMode ? t.toastCinemaOn : t.toastCinemaOff, false);
    }
  }

  function toggleCinemaMode() {
    applyCinemaMode(!cinemaMode, true);
  }

  function applyBroadcastMode(enabled, announce) {
    if (OVERLAY_MODE) {
      broadcastMode = false;
      document.documentElement.classList.remove("broadcast-mode", "broadcast-clean");
      return;
    }
    broadcastMode = Boolean(enabled);
    if (broadcastMode && cinemaMode) {
      cinemaMode = false;
      document.documentElement.classList.remove("cinema-mode");
      saveCinemaMode();
      if (el.btnCinemaMode) {
        el.btnCinemaMode.classList.remove("active");
        el.btnCinemaMode.setAttribute("aria-pressed", "false");
      }
    }
    document.documentElement.classList.toggle("broadcast-mode", broadcastMode);
    if (!broadcastMode) {
      document.documentElement.classList.remove("broadcast-clean");
    }
    saveBroadcastMode();
    if (el.btnBroadcastMode) {
      el.btnBroadcastMode.classList.toggle("active", broadcastMode);
      el.btnBroadcastMode.setAttribute("aria-pressed", String(broadcastMode));
    }
    window.requestAnimationFrame(resizeCanvases);
    if (announce) {
      const t = dict();
      showToast(broadcastMode ? t.toastBroadcastOn : t.toastBroadcastOff, false);
    }
  }

  function toggleBroadcastMode() {
    applyBroadcastMode(!broadcastMode, true);
  }

  function applyTtsState(enabled, announce) {
    ttsEnabled = Boolean(enabled);
    saveTtsEnabled();
    if (el.btnTtsToggle) {
      el.btnTtsToggle.classList.toggle("active", ttsEnabled);
      el.btnTtsToggle.setAttribute("aria-pressed", String(ttsEnabled));
    }
    if (!ttsEnabled && window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
    if (announce) {
      const t = dict();
      showToast(ttsEnabled ? t.toastTtsOn : t.toastTtsOff, false);
      if (ttsEnabled) {
        speakBroadcastLine(
          currentLang === "en" ? "AI Carry live caster online." : "AI 代打实时解说已上线。",
          true
        );
      }
    }
  }

  function speakBroadcastLine(text, force) {
    if (!ttsEnabled || OVERLAY_MODE || !window.speechSynthesis) return;
    const clean = String(text || "").replace(/[🔥⚔️🛡️🚨🏆💥🧠📣🎯🖱️]/g, "").trim();
    if (!clean) return;
    const now = Date.now();
    if (!force && (clean === lastSpokenKey || now - lastSpokenAtMs < 4800)) return;
    lastSpokenKey = clean;
    lastSpokenAtMs = now;
    try {
      if (window.speechSynthesis.speaking || window.speechSynthesis.pending) {
        window.speechSynthesis.cancel();
      }
      const utter = new SpeechSynthesisUtterance(clean);
      utter.lang = currentLang === "en" ? "en-US" : "zh-CN";
      utter.rate = currentLang === "en" ? 1.08 : 1.12;
      utter.pitch = 1.0;
      utter.volume = 0.92;
      window.speechSynthesis.speak(utter);
    } catch (_) {
      // Ignore restricted autoplay speech errors
    }
  }

  function syncRa2Links(autoRematchOverride) {
    const safeRa2BaseUrl = getRa2BaseUrl();
    const ra2BridgeUrl = buildRa2BridgeUrl(false, safeRa2BaseUrl, autoRematchOverride);
    if (el.ra2OpenTab) el.ra2OpenTab.href = ra2BridgeUrl;
    if (el.ra2UrlDisplay) {
      el.ra2UrlDisplay.textContent = safeRa2BaseUrl;
      el.ra2UrlDisplay.title = ra2BridgeUrl;
    }
    return { safeRa2BaseUrl, ra2BridgeUrl };
  }

  function renderRa2Controls() {
    if (el.ra2SpeedGroup) {
      const pills = el.ra2SpeedGroup.querySelectorAll(".ra2-speed-pill");
      for (let i = 0; i < pills.length; i += 1) {
        const btn = pills[i];
        const spd = Number(btn.getAttribute("data-speed"));
        const isActive = spd === ra2Prefs.speed;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-pressed", String(isActive));
      }
    }
    const toggles = [
      [el.ra2ToggleNoFog, ra2Prefs.noFog],
      [el.ra2ToggleCursor, ra2Prefs.cursor],
      [el.ra2ToggleAutoCam, ra2Prefs.autoCam],
    ];
    for (let i = 0; i < toggles.length; i += 1) {
      const btn = toggles[i][0];
      const active = Boolean(toggles[i][1]);
      if (!btn) continue;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    }
    syncRa2Links();
  }

  function postRa2Config(overrides) {
    if (OVERLAY_MODE || !el.ra2Iframe || !el.ra2Iframe.contentWindow) return;
    if (!lastIframeBaseUrl) return;
    const ra2Origin = getRa2Origin(lastIframeBaseUrl);
    if (!ra2Origin || ra2Origin === "null" || ra2Origin === "*") return;
    const autoRematch =
      overrides && typeof overrides.autoRematch === "boolean"
        ? overrides.autoRematch
        : getAutoRematchEnabled();
    try {
      el.ra2Iframe.contentWindow.postMessage(
        {
          type: "aicarry:config",
          speed: ra2Prefs.speed,
          noFog: ra2Prefs.noFog,
          cursor: ra2Prefs.cursor,
          autoCam: ra2Prefs.autoCam,
          autoRematch,
          lang: currentLang,
        },
        ra2Origin
      );
    } catch (_) {
      // Ignore cross-origin frame not ready yet
    }
  }

  function getIntentKindClass(kind) {
    if (kind === "attack" || kind === "attack_move" || kind === "focus_fire") {
      return "intent-kind-combat";
    }
    if (kind === "deploy" || kind === "place" || kind === "queue") {
      return "intent-kind-build";
    }
    return "intent-kind-tactical";
  }

  function handleRa2IntentMessage(data) {
    const raw =
      data && typeof data.intent === "object" && data.intent !== null ? data.intent : data;
    if (!raw || typeof raw !== "object") return;
    const rawKind = String(raw.kind || "").trim().toLowerCase();
    const kind = VALID_INTENT_KINDS.has(rawKind) ? rawKind : "action";
    const labelZh = String(raw.labelZh || raw.label_zh || "").trim().slice(0, 80);
    const labelEn = String(raw.labelEn || raw.label_en || "").trim().slice(0, 80);
    const subZh = String(raw.subZh || raw.sub_zh || "").trim().slice(0, 80);
    const subEn = String(raw.subEn || raw.sub_en || "").trim().slice(0, 80);
    const itemCode = String(raw.itemCode || raw.item_code || "").trim().slice(0, 24);
    if (!labelZh && !labelEn && !subZh && !subEn && !itemCode) return;

    lastRa2Intent = {
      kind,
      labelZh,
      labelEn,
      subZh,
      subEn,
      itemCode,
      receivedAt: Date.now(),
    };
    renderLastRa2Intent(true);
  }

  function renderLastRa2Intent(shouldFlash) {
    const isRa2Mode = !appState || appState.adapter_mode === "ra2_web";
    const visible = !OVERLAY_MODE && isRa2Mode && Boolean(lastRa2Intent);
    if (!visible) {
      if (el.hudIntentRow) el.hudIntentRow.classList.add("hidden");
      if (el.decIntentBadge) el.decIntentBadge.classList.add("hidden");
      return;
    }

    const mainLbl =
      currentLang === "en"
        ? lastRa2Intent.labelEn || lastRa2Intent.labelZh
        : lastRa2Intent.labelZh || lastRa2Intent.labelEn;
    const subLbl =
      currentLang === "en"
        ? lastRa2Intent.subEn || lastRa2Intent.subZh
        : lastRa2Intent.subZh || lastRa2Intent.subEn;
    const fallbackLbl = lastRa2Intent.itemCode || lastRa2Intent.kind;
    const text = mainLbl ? (subLbl ? `${mainLbl} · ${subLbl}` : mainLbl) : fallbackLbl;
    const kindClass = getIntentKindClass(lastRa2Intent.kind);
    const timeStr = formatClock(Math.floor(lastRa2Intent.receivedAt / 1000));

    if (el.hudIntentText) el.hudIntentText.textContent = text;
    if (el.decIntentText) el.decIntentText.textContent = text;
    if (el.decIntentTime) el.decIntentTime.textContent = timeStr;

    const nodes = [el.hudIntentRow, el.decIntentBadge];
    for (let i = 0; i < nodes.length; i += 1) {
      const node = nodes[i];
      if (!node) continue;
      node.classList.remove("hidden", "intent-kind-combat", "intent-kind-build", "intent-kind-tactical");
      node.classList.add(kindClass);
      if (shouldFlash) {
        node.classList.remove("intent-flash");
        void node.offsetWidth;
        node.classList.add("intent-flash");
      }
    }

    if (shouldFlash) {
      if (intentFlashTimer) window.clearTimeout(intentFlashTimer);
      intentFlashTimer = window.setTimeout(() => {
        if (el.hudIntentRow) el.hudIntentRow.classList.remove("intent-flash");
        if (el.decIntentBadge) el.decIntentBadge.classList.remove("intent-flash");
        intentFlashTimer = null;
      }, 460);
    }
  }

  function applyRa2PrefsChange() {
    saveRa2Prefs();
    renderRa2Controls();
    postRa2Config();
  }

  /* ==========================================================================
     5. WebSocket & Initial State Bootstrap
     ========================================================================== */

  let wsStatusState = "connecting";

  function updateWsStatusLabel(status) {
    wsStatusState = status;
    if (!el.wsPill || !el.wsPillText) return;
    const t = dict();
    el.wsPill.className = "status-pill";
    if (status === "live") {
      el.wsPill.classList.add("status-live");
      el.wsPillText.textContent = t.wsLive;
    } else if (status === "offline") {
      el.wsPill.classList.add("status-offline");
      el.wsPillText.textContent = t.wsOffline;
    } else {
      el.wsPill.classList.add("status-connecting");
      el.wsPillText.textContent = t.wsConnecting;
    }
  }

  function connectWebSocket() {
    if (wsReconnectTimer) {
      window.clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }
    if (ws) {
      try {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onclose = null;
        ws.onerror = null;
        ws.close();
      } catch (_) {
        // Ignore close error
      }
    }

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/warroom`;
    updateWsStatusLabel("connecting");

    try {
      ws = new WebSocket(wsUrl);
    } catch (_) {
      scheduleReconnect();
      return;
    }

    ws.onopen = () => {
      wsReconnectAttempt = 0;
      updateWsStatusLabel("live");
      if (wsPingTimer) window.clearInterval(wsPingTimer);
      wsPingTimer = window.setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: "ping" }));
          } catch (_) {
            // Ignore send error
          }
        }
      }, 25000);
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg && msg.type === "state" && msg.data) {
          ingestState(msg.data);
        }
      } catch (_) {
        // Ignore malformed frame
      }
    };

    ws.onerror = () => {
      updateWsStatusLabel("offline");
    };

    ws.onclose = () => {
      if (wsPingTimer) {
        window.clearInterval(wsPingTimer);
        wsPingTimer = null;
      }
      updateWsStatusLabel("offline");
      scheduleReconnect();
    };
  }

  function scheduleReconnect() {
    if (wsReconnectTimer) return;
    const delay = Math.min(15000, Math.round(700 * Math.pow(1.65, wsReconnectAttempt)));
    wsReconnectAttempt += 1;
    wsReconnectTimer = window.setTimeout(() => {
      wsReconnectTimer = null;
      connectWebSocket();
    }, delay);
  }

  async function bootstrapState() {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (res.ok) {
        const data = await res.json();
        ingestState(data);
      }
    } catch (_) {
      // WebSocket reconnect will recover
    }
  }

  function ingestState(state) {
    appState = state;
    if (!OVERLAY_MODE && state && state.snapshot) {
      updateCanvasSimulationModel(state.snapshot);
    }
    renderWarRoomState(state);
  }

  /* ==========================================================================
     6. UI State Rendering (Strict Text Escaping / textContent Only)
     ========================================================================== */

  function renderWarRoomState(state) {
    if (!state) return;
    const t = dict();
    const snap = state.snapshot || {};
    const eng = snap.engagement || {};
    const rules = snap.rules || {};
    const players = Array.isArray(snap.players) ? snap.players : [];
    const selfPlayer = players.find((p) => p.is_self);
    const enemies = players.filter((p) => !p.is_self);

    // 1. Mode visibility
    const mode = state.adapter_mode === "ra2_web" ? "ra2_web" : "sim_ra2";
    const modeChanged = mode !== lastRenderedMode;
    lastRenderedMode = mode;
    document.body.setAttribute("data-mode", mode);
    if (!OVERLAY_MODE) {
      el.simViewport.classList.toggle("hidden", mode !== "sim_ra2");
      el.ra2Viewport.classList.toggle("hidden", mode !== "ra2_web");
      if (modeChanged && mode === "sim_ra2") {
        window.requestAnimationFrame(resizeCanvases);
      }
    }

    [el.btnTopModeSim, el.btnModeSim].forEach((b) => {
      if (b) b.classList.toggle("active", mode === "sim_ra2");
    });
    [el.btnTopModeRa2, el.btnModeRa2].forEach((b) => {
      if (b) b.classList.toggle("active", mode === "ra2_web");
    });

    // RA2 Web iframe & status badge
    if (!OVERLAY_MODE) {
      const { safeRa2BaseUrl, ra2BridgeUrl } = syncRa2Links();
      if (mode === "ra2_web" && el.ra2Iframe && lastIframeBaseUrl !== safeRa2BaseUrl) {
        lastIframeBaseUrl = safeRa2BaseUrl;
        el.ra2Iframe.src = ra2BridgeUrl;
      }
      const nextAutoRematch = getAutoRematchEnabled();
      if (
        mode === "ra2_web" &&
        lastSyncedAutoRematch !== null &&
        lastSyncedAutoRematch !== nextAutoRematch
      ) {
        postRa2Config({ autoRematch: nextAutoRematch });
      }
      lastSyncedAutoRematch = nextAutoRematch;
      if (modeChanged) {
        renderLastRa2Intent(false);
      }
      if (el.ra2ConnBadge && el.ra2ConnText) {
        el.ra2ConnBadge.className = state.ra2_engine_connected
          ? "ra2-badge ra2-badge-online"
          : "ra2-badge ra2-badge-wait";
        el.ra2ConnText.textContent = state.ra2_engine_connected ? t.ra2Online : t.ra2Waiting;
      }
      if (el.ra2GuideCard) {
        el.ra2GuideCard.classList.toggle("hidden", !ra2GuideOpen);
      }
      if (el.ra2GuideToggle) {
        el.ra2GuideToggle.classList.toggle("active", ra2GuideOpen);
        el.ra2GuideToggle.setAttribute("aria-expanded", String(ra2GuideOpen));
      }
    }

    // 2. Top-Left War Room HUD Overlay
    const modeLabel = pickBi(snap, "mode_label_zh", "mode_label_en", "1 vs 4");
    if (el.hudSubtitle) {
      if (selfPlayer) {
        if (currentLang === "en") {
          el.hudSubtitle.textContent = `${selfPlayer.faction_en} ${selfPlayer.color_name_en} · ${modeLabel}`;
        } else {
          el.hudSubtitle.textContent = `我方 ${selfPlayer.faction_zh}·${selfPlayer.color_name_zh} ${modeLabel}`;
        }
      } else {
        el.hudSubtitle.textContent =
          currentLang === "en" ? `Soviet Red · ${modeLabel}` : `我方 苏俄·红 ${modeLabel}`;
      }
    }

    if (el.hudRoundBadge) {
      const mNum = Number(snap.match_number || 1);
      el.hudRoundBadge.textContent = currentLang === "en" ? `R${mNum}` : `第${mNum}局`;
    }

    if (el.hudFogBadge) {
      el.hudFogBadge.classList.toggle("hidden", snap.fog_safe === false);
    }

    if (el.hudCamDot) {
      el.hudCamDot.classList.toggle("idle", !eng.in_camera);
    }
    if (el.hudHeadline) {
      el.hudHeadline.textContent = pickBi(eng, "headline_zh", "headline_en", "");
    }
    if (el.hudMatchup) {
      el.hudMatchup.textContent = pickBi(eng, "matchup_zh", "matchup_en", "");
    }

    const engaged = Boolean(eng.active);
    if (el.hudTacticDot) {
      el.hudTacticDot.classList.toggle("engaged", engaged);
    }
    if (el.hudTacticName) {
      el.hudTacticName.textContent = pickBi(state, "active_tactic_zh", "active_tactic_en", "");
    }
    if (el.hudCombatState) {
      el.hudCombatState.classList.toggle("engaged", engaged);
      el.hudCombatState.textContent = engaged ? t.combatActive : t.combatStandby;
    }
    if (el.hudTarget) {
      el.hudTarget.textContent = pickBi(eng, "target_zh", "target_en", "");
    }

    const directive = String(state.user_directive || "").trim();
    if (el.hudDirectiveRow && el.hudDirectiveText) {
      el.hudDirectiveRow.classList.toggle("hidden", !directive);
      el.hudDirectiveText.textContent = directive;
    }

    // 2x2 Tactical Voting Grid + Vote Round Countdown
    renderVotes(Array.isArray(state.votes) ? state.votes : []);
    renderBroadcastStage(state);

    // 3. Bottom Broadcast Ticker Bar
    if (el.tickerRules) {
      if (broadcastMode) {
        el.tickerRules.textContent = "Open Source MCP · github.com/wzhaoMS/ai-carry";
      } else if (mode === "ra2_web") {
        el.tickerRules.textContent = t.liveEngineRulesLabel;
      } else if (rules.fair_mode) {
        el.tickerRules.textContent = t.fairModeLabel;
      } else {
        const mult = Number(rules.prod_multiplier || 1);
        const multStr = Number.isInteger(mult) ? String(mult) : mult.toFixed(1);
        const cashFloor = Number(rules.cash_floor || 0);
        if (currentLang === "en") {
          el.tickerRules.textContent =
            cashFloor > 0
              ? `Cash Floor ${formatCash(cashFloor)} · Prod ×${multStr}`
              : `Production ×${multStr}`;
        } else {
          el.tickerRules.textContent =
            cashFloor > 0
              ? `资金保底 ${formatCash(cashFloor)} · 我方生产倍率 ×${multStr}`
              : `我方生产倍率 ×${multStr}`;
        }
      }
    }

    if (el.tickerVs) {
      const enemyCount = enemies.length || 4;
      if (currentLang === "en") {
        const sf = selfPlayer ? `${selfPlayer.faction_en} ${selfPlayer.color_name_en}` : "Soviet Red";
        el.tickerVs.textContent = `${sf} VS ${enemyCount}`;
      } else {
        const sf = selfPlayer ? `我方·${selfPlayer.faction_zh}·${selfPlayer.color_name_zh}` : "我方·苏俄·红";
        el.tickerVs.textContent = `${sf} VS ${enemyCount}家`;
      }
    }

    if (el.tickerMatch) {
      const mNum = Number(snap.match_number || 1);
      const mapName = String(snap.map_name || "Rekoool fast (2-6)");
      if (currentLang === "en") {
        el.tickerMatch.textContent = `Match #${mNum} · ${mapName} · ${modeLabel}`;
      } else {
        el.tickerMatch.textContent = `第 ${mNum} 局 · ${mapName} · ${modeLabel}`;
      }
    }

    renderEnemyPills(enemies);

    // Live Telemetry
    if (el.telTime) el.telTime.textContent = formatDuration(snap.elapsed_s);
    if (el.telCash) el.telCash.textContent = formatCash(snap.cash);
    if (el.telRef) {
      el.telRef.textContent = `${Number(snap.refineries || 0)}${t.refSuffix}`;
      el.telRef.title =
        currentLang === "en"
          ? `Refineries: ${snap.refineries || 0} | Harvesters: ${snap.harvesters || 0} | Power: ${snap.power_provided || 0}/${snap.power_used || 0}`
          : `矿场: ${snap.refineries || 0} | 矿车: ${snap.harvesters || 0} | 电力: ${snap.power_provided || 0}/${snap.power_used || 0}`;
    }
    if (el.telArmor) {
      el.telArmor.textContent = `${Number(snap.armor_count || 0)}${t.armorSuffix}`;
    }
    if (el.telLosses) {
      const lo = Number(snap.losses_own || 0);
      const le = Number(snap.losses_enemy || 0);
      el.telLosses.textContent =
        currentLang === "en" ? `Own -${lo} · Enemy -${le}` : `我损 ${lo} · 敌损 ${le}`;
    }

    // Match Over Banner (sandbox viewport)
    if (!OVERLAY_MODE && el.matchBanner) {
      const over = Boolean(snap.match_over);
      el.matchBanner.classList.toggle("hidden", !over);
      if (over) {
        el.matchBannerKicker.textContent = t.matchComplete;
        el.matchBannerWinner.textContent = pickBi(snap, "winner_zh", "winner_en", t.matchComplete);
        el.matchBannerStats.textContent =
          currentLang === "en"
            ? `Time ${formatDuration(snap.elapsed_s)} · Own -${snap.losses_own || 0} · Enemy -${snap.losses_enemy || 0}`
            : `耗时 ${formatDuration(snap.elapsed_s)} · 我损 ${snap.losses_own || 0} · 敌损 ${snap.losses_enemy || 0}`;
      }
    }

    if (OVERLAY_MODE) return;

    // 4. Right Commander Sidebar
    renderCommanderSidebar(state, snap, rules);
  }

  let lastDanmakuSignature = "";
  let lastSpokenDecisionTs = 0;

  function drawWinProbSparkline(canvasEl, points) {
    if (!canvasEl) return;
    const ctx = canvasEl.getContext("2d");
    if (!ctx) return;
    const w = canvasEl.width;
    const h = canvasEl.height;
    ctx.clearRect(0, 0, w, h);

    // Midline (50%)
    ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
    ctx.setLineDash([3, 3]);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, h * 0.5);
    ctx.lineTo(w, h * 0.5);
    ctx.stroke();
    ctx.setLineDash([]);

    const pts = Array.isArray(points) ? points : [];
    if (pts.length < 2) return;

    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, "rgba(239, 68, 68, 0.35)");
    grad.addColorStop(1, "rgba(56, 189, 248, 0.05)");

    ctx.beginPath();
    pts.forEach((pt, idx) => {
      const x = (idx / (pts.length - 1)) * (w - 4) + 2;
      const prob = Math.max(0, Math.min(100, Number(pt.win_prob ?? 50)));
      const y = h - 3 - (prob / 100) * (h - 6);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#f87171";
    ctx.lineWidth = 1.8;
    ctx.stroke();

    // Soft area fill
    ctx.lineTo(w - 2, h);
    ctx.lineTo(2, h);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // Latest point dot
    const last = pts[pts.length - 1];
    const ly = h - 3 - (Math.max(0, Math.min(100, Number(last.win_prob ?? 50))) / 100) * (h - 6);
    ctx.fillStyle = "#fde047";
    ctx.beginPath();
    ctx.arc(w - 3, ly, 2.5, 0, Math.PI * 2);
    ctx.fill();
  }

  function renderBroadcastStage(state) {
    const t = dict();
    const dec = state.decision || {};
    const bc = state.broadcast || {};
    const stats = state.session_stats || {};
    const analytics = state.analytics || {};
    const timeline = Array.isArray(state.power_timeline) ? state.power_timeline : [];
    const highlights = Array.isArray(state.highlights) ? state.highlights : [];
    const danmaku = Array.isArray(state.danmaku) ? state.danmaku : [];
    const history = Array.isArray(state.decision_history) ? state.decision_history : [];

    // 1. Vote Round Countdown Bar inside War Room HUD
    const winS = Math.max(1, Number(bc.vote_window_s || 45));
    const remS = Math.max(0, Math.min(winS, Number(bc.vote_remaining_s ?? winS)));
    const vRound = Number(bc.vote_round || 1);
    if (el.hudVoteRound) {
      el.hudVoteRound.textContent =
        currentLang === "en" ? `R${vRound} · ${Math.ceil(remS)}s` : `第${vRound}轮 · ${Math.ceil(remS)}s`;
    }
    if (el.hudVoteTimerFill) {
      el.hudVoteTimerFill.style.width = `${Math.round((remS / winS) * 100)}%`;
    }

    // 2. Top-Center 1v7 Gauntlet + Win-Probability Tug-of-War & Live Scoreboard Bar
    const snapPlayers = Array.isArray(state.snapshot && state.snapshot.players) ? state.snapshot.players : [];
    const snapEnemies = snapPlayers.filter((p) => !p.is_self);
    const totalEn = snapEnemies.length || Number(analytics.total_enemies || 7);
    const koNow = snapEnemies.filter((p) => p.alive === false).length;
    const bestKo = Math.max(koNow, Number(analytics.best_ko || 0));
    const attempts = Number(analytics.attempts || 1);
    if (el.gauntletModeBadge) {
      const gMode = totalEn >= 2 ? `1v${totalEn}` : String(analytics.gauntlet_mode || "1v7");
      el.gauntletModeBadge.textContent =
        currentLang === "en" ? `${gMode} GAUNTLET` : `${gMode} 极限挑战`;
    }

    const latestProb =
      timeline.length > 0
        ? Number(timeline[timeline.length - 1].win_prob ?? dec.win_prob ?? 50)
        : Number(dec.win_prob ?? 50);
    const ownPct = Math.max(0, Math.min(100, Math.round(latestProb)));
    const enemyPct = 100 - ownPct;
    if (el.winprobOwnLabel) {
      el.winprobOwnLabel.textContent =
        currentLang === "en" ? `DeepSeek ${ownPct}%` : `我方苏俄 ${ownPct}%`;
    }
    if (el.winprobEnemyLabel) {
      el.winprobEnemyLabel.textContent =
        currentLang === "en" ? `${totalEn} Bots ${enemyPct}%` : `${totalEn}家敌军 ${enemyPct}%`;
    }
    if (el.winprobOwnFill) {
      el.winprobOwnFill.style.width = `${ownPct}%`;
    }
    const rawThreat = String(dec.threat_level || "low").toLowerCase();
    const threat =
      rawThreat === "medium" || rawThreat === "high" || rawThreat === "critical" ? rawThreat : "low";
    if (el.winprobThreatPill) {
      el.winprobThreatPill.className = `winprob-threat threat-${threat}`;
      el.winprobThreatPill.textContent = (t.threatLabels && t.threatLabels[threat]) || threat.toUpperCase();
    }
    if (el.sessionRecordText) {
      const viewers = Number(analytics.current_viewers || 0);
      const vTag = analytics.live && viewers > 0 ? ` · 👁 ${viewers}` : "";
      if (totalEn >= 4) {
        el.sessionRecordText.textContent =
          currentLang === "en"
            ? `${koNow}/${totalEn} KO · Best ${bestKo}/${totalEn} · #${attempts}${vTag}`
            : `击溃 ${koNow}/${totalEn} · 纪录 ${bestKo}/${totalEn} · 第${attempts}轮${vTag}`;
      } else {
        const wins = Number(stats.wins || 0);
        const losses = Number(stats.losses || 0);
        const streak = Number(stats.win_streak || 0);
        if (currentLang === "en") {
          el.sessionRecordText.textContent =
            streak >= 2 ? `${wins}W-${losses}L · ${streak} Streak${vTag}` : `${wins}W-${losses}L${vTag}`;
        } else {
          el.sessionRecordText.textContent =
            streak >= 2 ? `${wins}胜${losses}负 · ${streak}连胜${vTag}` : `战绩 ${wins}胜 ${losses}负${vTag}`;
        }
      }
    }

    // 3. Highlight Kill-Feed Banner + Optional AI Voice Callout
    if (highlights.length > 0 && el.highlightBanner) {
      const newest = highlights[highlights.length - 1];
      const newestId = Number((newest && newest.id) || 0);
      if (newestId > 0 && newestId < lastHighlightId) {
        lastHighlightId = 0;
      }
      if (newest && newestId > lastHighlightId) {
        const hadBaseline = lastHighlightId > 0;
        lastHighlightId = newestId;
        const ageSec = Date.now() / 1000 - Number(newest.ts || 0);
        if (ageSec < 12) {
          const title = pickBi(newest, "title_zh", "title_en", "");
          const detail = pickBi(newest, "detail_zh", "detail_en", "");
          el.highlightBanner.style.setProperty("--hl-accent", sanitizeHexColor(newest.accent, "#ef4444"));
          if (el.highlightTitle) el.highlightTitle.textContent = title;
          if (el.highlightDetail) el.highlightDetail.textContent = detail;
          el.highlightBanner.classList.remove("hidden");
          if (highlightHideTimer) window.clearTimeout(highlightHideTimer);
          highlightHideTimer = window.setTimeout(() => {
            if (el.highlightBanner) el.highlightBanner.classList.add("hidden");
            highlightHideTimer = null;
          }, 4800);
          if (hadBaseline && ttsEnabled && (newest.kind === "ko" || newest.kind === "victory" || newest.kind === "vote_win")) {
            speakBroadcastLine(title, true);
          }
        }
      }
    }

    // 4. Bottom-Right Live AI Brain Cabin
    const thinking = Boolean(state.llm_thinking || thinkingRequestInFlight);
    const commentary = pickBi(dec, "commentary_zh", "commentary_en", t.cinemaStandby);
    const reasoning =
      currentLang === "en"
        ? String(dec.reasoning_en || dec.reasoning || "").trim()
        : String(dec.reasoning_zh || dec.reasoning || "").trim();
    const targetText = pickBi(dec, "priority_target_zh", "priority_target_en", "");

    if (el.brainPulseDot) {
      el.brainPulseDot.classList.toggle("is-thinking", thinking);
    }
    if (el.brainModelLabel) {
      const shortModel = String(state.llm_model || "DEEPSEEK").split("/").pop().toUpperCase().replace("-FLASH", "");
      el.brainModelLabel.textContent =
        currentLang === "en" ? `${shortModel} · BRAIN` : `${shortModel} · 实时决策舱`;
    }
    if (el.brainWinprobChip) {
      el.brainWinprobChip.textContent = currentLang === "en" ? `WIN ${ownPct}%` : `胜率 ${ownPct}%`;
    }
    if (el.brainLatencyChip) {
      el.brainLatencyChip.textContent = `${Number(dec.latency_ms || 0)}ms`;
    }
    if (el.brainCallout) {
      el.brainCallout.textContent = commentary;
    }
    if (el.brainReasoning) {
      el.brainReasoning.textContent = reasoning ? `💡 ${reasoning}` : "";
    }
    if (el.brainTargetPill) {
      el.brainTargetPill.textContent = targetText
        ? `🎯 ${targetText}`
        : currentLang === "en"
          ? "🎯 Scanning frontline..."
          : "🎯 锁定前线态势中";
    }
    drawWinProbSparkline(el.brainSparkline, timeline);
    drawWinProbSparkline(el.sidebarSparkline, timeline);

    if (el.brainHistoryStrip) {
      const tacticNamesZh = {
        focus_turrets: "优先拆塔",
        raid_economy: "断敌经济",
        all_out_attack: "全军总攻",
        frontline_focus: "前线集火",
        defend_base: "稳守基地",
        boom_economy: "暴矿发育",
      };
      const tacticNamesEn = {
        focus_turrets: "Turrets",
        raid_economy: "Raid Econ",
        all_out_attack: "All-Out",
        frontline_focus: "Frontline",
        defend_base: "Defend",
        boom_economy: "Boom",
      };
      el.brainHistoryStrip.textContent = "";
      const recentHist = history.slice(-3).reverse();
      recentHist.forEach((h) => {
        const chip = document.createElement("span");
        chip.className = "brain-hist-chip";
        const hhmm = formatClock(h.timestamp).slice(3);
        const rawTac = String(h.tactic || "");
        const tac =
          currentLang === "en"
            ? tacticNamesEn[rawTac] || rawTac.replace(/_/g, " ")
            : tacticNamesZh[rawTac] || rawTac;
        const hp = Number(h.win_prob ?? 50);
        chip.textContent = `${hhmm} ${tac} ${hp}%`;
        el.brainHistoryStrip.appendChild(chip);
      });
    }

    // Trigger AI Voice Caster when a fresh DeepSeek callout arrives
    const decTs = Number(dec.timestamp || 0);
    if (decTs > lastSpokenDecisionTs && dec.source === "deepseek") {
      const hadPrevTs = lastSpokenDecisionTs > 0;
      lastSpokenDecisionTs = decTs;
      if (hadPrevTs && ttsEnabled) {
        speakBroadcastLine(commentary, false);
      }
    }

    // 5. Right-Edge Live Danmaku Rail
    if (el.danmakuSourceBadge) {
      if (bc.connected && bc.connected_platform) {
        el.danmakuSourceBadge.textContent = `${String(bc.connected_platform).toUpperCase()} LIVE`;
      } else if (bc.demo_chat_enabled) {
        el.danmakuSourceBadge.textContent = currentLang === "en" ? "DEMO LIVE" : "弹幕预览";
      } else {
        el.danmakuSourceBadge.textContent = `${Number(bc.total_danmaku || 0)} MSG`;
      }
    }
    renderDanmakuList(danmaku);

    // 6. Broadcast Config Modal live status sync
    if (el.bcConnStatus) {
      if (bc.connected && bc.connected_platform) {
        el.bcConnStatus.className = "bc-conn-status is-connected";
        el.bcConnStatus.textContent =
          currentLang === "en"
            ? `Connected: ${bc.connected_platform} #${bc.room_id} (${bc.total_danmaku || 0} messages)`
            : `已直连：${bc.connected_platform} 房间 #${bc.room_id}（已收 ${bc.total_danmaku || 0} 条弹幕）`;
      } else if (bc.last_error) {
        el.bcConnStatus.className = "bc-conn-status";
        el.bcConnStatus.textContent = `${bc.last_error}`;
      } else {
        el.bcConnStatus.className = "bc-conn-status";
        el.bcConnStatus.textContent =
          currentLang === "en"
            ? "Not connected to Bilibili/Twitch yet (or send chat via POST /api/chat/ingest)."
            : "未连接外部直播间（可直接用 Webhook POST /api/chat/ingest 接入抖音/小红书/YouTube）";
      }
    }
    if (el.bcDisconnectBtn) {
      el.bcDisconnectBtn.classList.toggle("hidden", !bc.connected_platform);
    }
    if (el.bcDemoToggle && el.bcDemoLabel) {
      const demoOn = Boolean(bc.demo_chat_enabled);
      el.bcDemoToggle.classList.toggle("active", demoOn);
      el.bcDemoToggle.setAttribute("aria-pressed", String(demoOn));
      el.bcDemoLabel.textContent = demoOn ? t.bcDemoOn : t.bcDemoOff;
    }
  }

  function renderDanmakuList(items) {
    if (!el.danmakuList) return;
    const recent = items.slice(-6);
    const last = recent.length ? recent[recent.length - 1] : null;
    const sig = `${currentLang}|${recent.length}|${last ? last.id : 0}`;
    if (sig === lastDanmakuSignature) return;
    lastDanmakuSignature = sig;

    const frag = document.createDocumentFragment();
    // Always show crisp interactive viewer CTA when chat has <= 2 messages so new viewers immediately know how to play!
    if (recent.length <= 2) {
      const cta = document.createElement("div");
      cta.className = "dm-cta-hint";
      const title = document.createElement("div");
      title.className = "dm-cta-title";
      title.textContent =
        currentLang === "en" ? "🎮 YOU COMMAND DEEPSEEK LIVE!" : "🎮 弹幕直接指挥 DeepSeek 作战！";
      const l1 = document.createElement("div");
      l1.className = "dm-cta-cmd";
      l1.textContent = currentLang === "en" ? "Type 1: Snipe Turrets  |  2: Raid Eco" : "扣 1: 优先拆塔  |  扣 2: 断敌经济";
      const l2 = document.createElement("div");
      l2.className = "dm-cta-cmd";
      l2.textContent = currentLang === "en" ? "Type 3: All-Out Push  |  4: Focus Fire" : "扣 3: 全军总攻  |  扣 4: 前线集火";
      const l3 = document.createElement("div");
      l3.className = "dm-cta-cmd";
      l3.textContent = currentLang === "en" ? "Type !ai rush / defend -> Instant Pivot" : "发 !ai 总攻 / 防守 -> 立即变阵";
      cta.append(title, l1, l2, l3);
      frag.appendChild(cta);
    }

    const platNames = {
      bilibili: "B站",
      xhs: "小红书",
      douyin: "抖音",
      twitch: "TW",
      youtube: "YT",
      local: "弹幕",
    };

    recent.forEach((m) => {
      const row = document.createElement("div");
      const act = String(m.action || "");
      row.className = act ? "danmaku-row has-action" : "danmaku-row";

      const pKey = String(m.platform || "local").toLowerCase();
      const plat = document.createElement("span");
      plat.className = `dm-plat plat-${pKey.replace(/[^a-z0-9]/g, "")}`;
      plat.textContent =
        currentLang === "en" ? pKey.toUpperCase().slice(0, 4) : platNames[pKey] || pKey.toUpperCase().slice(0, 4);

      const user = document.createElement("span");
      user.className = "dm-user";
      user.textContent = String(m.user || "Viewer");

      const text = document.createElement("span");
      text.className = "dm-text";
      text.textContent = String(m.text || "");

      row.append(plat, user, text);

      if (act) {
        const badge = document.createElement("span");
        badge.className = "dm-act";
        if (act.startsWith("vote:")) {
          badge.textContent = currentLang === "en" ? `✓#${act.slice(5)}` : `✓票${act.slice(5)}`;
        } else {
          badge.textContent = currentLang === "en" ? "⚡CMD" : "⚡指令";
        }
        row.appendChild(badge);
      }

      frag.appendChild(row);
    });
    el.danmakuList.textContent = "";
    el.danmakuList.appendChild(frag);
  }

  function renderVotes(votes) {
    if (!el.voteGrid || !votes.length) return;
    const t = dict();
    const total = votes.reduce((acc, v) => acc + Math.max(0, Number(v.votes) || 0), 0);
    const existing = el.voteGrid.querySelectorAll(".vote-btn");

    if (existing.length === votes.length) {
      votes.forEach((v, idx) => {
        const btn = existing[idx];
        btn.setAttribute("data-key", String(v.key || ""));
        btn.setAttribute("data-tactic", String(v.tactic || ""));
        btn.classList.toggle("active", Boolean(v.active));

        const keyEl = btn.querySelector(".vote-key");
        const labelEl = btn.querySelector(".vote-label");
        const countEl = btn.querySelector(".vote-count");
        const fillEl = btn.querySelector(".vote-fill");

        if (keyEl) keyEl.textContent = String(v.key || "");
        if (labelEl) labelEl.textContent = pickBi(v, "label_zh", "label_en", v.tactic);
        if (countEl) countEl.textContent = `${Number(v.votes || 0)}${t.voteUnit}`;
        if (fillEl) {
          const pct = total > 0 ? Math.round((Number(v.votes || 0) / total) * 100) : v.active ? 100 : 0;
          fillEl.style.width = `${pct}%`;
        }
      });
      return;
    }

    el.voteGrid.textContent = "";
    votes.forEach((v) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = v.active ? "vote-btn active" : "vote-btn";
      btn.setAttribute("data-key", String(v.key || ""));
      btn.setAttribute("data-tactic", String(v.tactic || ""));

      const fill = document.createElement("span");
      fill.className = "vote-fill";
      const pct = total > 0 ? Math.round((Number(v.votes || 0) / total) * 100) : v.active ? 100 : 0;
      fill.style.width = `${pct}%`;

      const k = document.createElement("span");
      k.className = "vote-key";
      k.textContent = String(v.key || "");

      const lbl = document.createElement("span");
      lbl.className = "vote-label";
      lbl.textContent = pickBi(v, "label_zh", "label_en", v.tactic);

      const cnt = document.createElement("span");
      cnt.className = "vote-count";
      cnt.textContent = `${Number(v.votes || 0)}${t.voteUnit}`;

      btn.append(fill, k, lbl, cnt);
      el.voteGrid.appendChild(btn);
    });
  }

  function renderEnemyPills(enemies) {
    if (!el.tickerEnemies) return;
    const t = dict();
    el.tickerEnemies.textContent = "";
    enemies.forEach((p) => {
      const pill = document.createElement("div");
      const alive = p.alive !== false;
      pill.className = alive ? "enemy-pill" : "enemy-pill eliminated";
      pill.style.setProperty("--pill-color", sanitizeHexColor(p.color_hex, "#94a3b8"));

      const dot = document.createElement("span");
      dot.className = "enemy-pill-dot";

      const label = document.createElement("span");
      label.className = "enemy-pill-label";
      if (currentLang === "en") {
        const slotTag = p.slot ? `E${p.slot}` : "Enemy";
        label.textContent = `${slotTag}·${p.faction_en || p.name_en}·${p.color_name_en || ""}`.replace(/·$/, "");
      } else {
        const baseName = p.name_zh || `敌${p.slot || ""}·${p.faction_zh || ""}`;
        label.textContent = p.color_name_zh ? `${baseName}·${p.color_name_zh}` : baseName;
      }

      pill.append(dot, label);

      if (!alive) {
        const ko = document.createElement("span");
        ko.className = "enemy-ko-stamp";
        ko.textContent = t.koStamp;
        pill.appendChild(ko);
      }

      el.tickerEnemies.appendChild(pill);
    });
  }

  function renderCommanderSidebar(state, snap, rules) {
    const t = dict();
    const dec = state.decision || {};

    // Model header
    if (el.llmModelName) {
      el.llmModelName.textContent = String(state.llm_model || "deepseek-v4.1-flash");
    }
    if (el.llmStatusBadge && el.llmStatusText) {
      el.llmStatusBadge.className = "llm-badge";
      if (state.llm_thinking || thinkingRequestInFlight) {
        el.llmStatusBadge.classList.add("llm-badge-thinking");
        el.llmStatusText.textContent = t.llmThinking;
      } else if (state.llm_ok) {
        el.llmStatusBadge.classList.add("llm-badge-online");
        el.llmStatusText.textContent = t.llmOnline;
      } else {
        el.llmStatusBadge.classList.add("llm-badge-standby");
        el.llmStatusText.textContent = t.llmStandby;
      }
    }

    if (el.llmLatency) {
      el.llmLatency.textContent = `${Number(dec.latency_ms || 0)}ms`;
    }
    if (el.llmPower) {
      const prov = Number(snap.power_provided || 0);
      const used = Number(snap.power_used || 0);
      el.llmPower.textContent = `${prov}/${used}`;
      el.llmPower.style.color = prov < used ? "#f87171" : "#f8fafc";
    }
    if (el.llmLessonsCount) {
      const cnt = Number(state.lessons_count || 0);
      el.llmLessonsCount.textContent = currentLang === "en" ? `${cnt}` : `${cnt} 课`;
    }

    // Decision Card
    const rawSrc = String(dec.source || "fallback").toLowerCase();
    const src = VALID_SOURCES.has(rawSrc) ? rawSrc : "fallback";
    if (el.decSource) {
      el.decSource.className = `source-pill src-${src}`;
      el.decSource.textContent = (t.sourceLabels && t.sourceLabels[src]) || src.toUpperCase();
    }
    if (el.decTime) {
      el.decTime.textContent = formatClock(dec.timestamp);
    }
    if (el.decCommentary) {
      el.decCommentary.textContent = pickBi(dec, "commentary_zh", "commentary_en", "");
    }
    if (el.decTactic) {
      el.decTactic.textContent = pickBi(state, "active_tactic_zh", "active_tactic_en", dec.tactic || "");
    }
    if (el.decProd) {
      const pf = String(dec.production_focus || "apocalypse").toLowerCase();
      el.decProd.textContent = (t.prodNames && t.prodNames[pf]) || pf;
    }
    if (el.decWinprob) {
      const wp = Math.max(0, Math.min(100, Number(dec.win_prob ?? 50)));
      el.decWinprob.textContent = currentLang === "en" ? `WIN ${wp}%` : `胜率 ${wp}%`;
    }
    if (el.decTarget) {
      const tgt = pickBi(dec, "priority_target_zh", "priority_target_en", "");
      el.decTarget.textContent = tgt
        ? `🎯 ${tgt}`
        : currentLang === "en"
          ? "🎯 Scanning frontline..."
          : "🎯 锁定前线态势中";
    }
    if (el.decReasoning) {
      const reasonText =
        currentLang === "en"
          ? String(dec.reasoning_en || dec.reasoning || "").trim()
          : String(dec.reasoning_zh || dec.reasoning || "").trim();
      el.decReasoning.textContent = reasonText;
    }

    renderCinemaSubtitle(state, dec, src);

    // Pending directive pill
    const directive = String(state.user_directive || "").trim();
    if (el.cmdActiveDirective) {
      el.cmdActiveDirective.classList.toggle("hidden", !directive);
      el.cmdActiveDirective.textContent = directive;
      el.cmdActiveDirective.title = directive;
    }

    // Think button state
    if (el.btnThinkNow) {
      const busy = Boolean(state.llm_thinking || thinkingRequestInFlight);
      el.btnThinkNow.disabled = busy;
      const span = el.btnThinkNow.querySelector("[data-i18n]");
      if (span) span.textContent = busy ? t.thinkingNow : t.thinkNow;
    }

    // Rules toggles
    const fairOn = Boolean(rules.fair_mode);
    const prod2xEffective = !fairOn && Number(rules.prod_multiplier || 1) >= 1.5;
    const autoRematchOn = Boolean(rules.auto_rematch);

    if (el.toggleFairMode) {
      el.toggleFairMode.classList.toggle("active", fairOn);
      el.toggleFairMode.setAttribute("aria-pressed", String(fairOn));
    }
    if (el.toggleProd2x) {
      el.toggleProd2x.classList.toggle("active", prod2xEffective);
      el.toggleProd2x.setAttribute("aria-pressed", String(prod2xEffective));
    }
    if (el.toggleAutoRematch) {
      el.toggleAutoRematch.classList.toggle("active", autoRematchOn);
      el.toggleAutoRematch.setAttribute("aria-pressed", String(autoRematchOn));
    }

    // Live event & thought feed (newest first, strictly escaped via textContent)
    renderLogFeed(Array.isArray(state.logs) ? state.logs : []);
  }

  function renderCinemaSubtitle(state, dec, src) {
    if (!el.cinemaSubtitle) return;
    const t = dict();
    const thinking = Boolean(state.llm_thinking || thinkingRequestInFlight);
    const commentary = pickBi(dec, "commentary_zh", "commentary_en", t.cinemaStandby);
    const latency = Number(dec.latency_ms || 0);

    if (el.cinemaSubBadge) {
      el.cinemaSubBadge.className = `cinema-sub-badge src-${src}${thinking ? " is-thinking" : ""}`;
    }
    if (el.cinemaSubModel) {
      el.cinemaSubModel.textContent = "DEEPSEEK";
    }
    if (el.cinemaSubText) {
      el.cinemaSubText.textContent = commentary;
    }
    if (el.cinemaSubLatency) {
      el.cinemaSubLatency.textContent = `${latency}ms`;
    }

    if (commentary && commentary !== lastCinemaCommentary) {
      const hadPrev = Boolean(lastCinemaCommentary);
      lastCinemaCommentary = commentary;
      if (hadPrev && cinemaMode) {
        el.cinemaSubtitle.classList.remove("cinema-sub-flash");
        void el.cinemaSubtitle.offsetWidth;
        el.cinemaSubtitle.classList.add("cinema-sub-flash");
        if (subtitleFlashTimer) window.clearTimeout(subtitleFlashTimer);
        subtitleFlashTimer = window.setTimeout(() => {
          if (el.cinemaSubtitle) el.cinemaSubtitle.classList.remove("cinema-sub-flash");
          subtitleFlashTimer = null;
        }, 500);
      }
    }
  }

  let lastLogsSignature = "";

  function renderLogFeed(logs) {
    if (!el.logFeed) return;
    const t = dict();
    if (el.feedCount) el.feedCount.textContent = String(logs.length);

    const last = logs.length ? logs[logs.length - 1] : null;
    const sig = `${currentLang}|${logs.length}|${last ? `${last.ts}:${last.text_zh}` : ""}`;
    if (sig === lastLogsSignature) return;
    lastLogsSignature = sig;

    const frag = document.createDocumentFragment();
    for (let i = logs.length - 1; i >= 0; i -= 1) {
      const item = logs[i];
      const rawKind = String(item.kind || "event").toLowerCase();
      const kind = VALID_LOG_KINDS.has(rawKind) ? rawKind : "event";
      const row = document.createElement("div");
      row.className = `log-item kind-${kind}`;

      const meta = document.createElement("div");
      meta.className = "log-meta";

      const badge = document.createElement("span");
      badge.className = "log-kind";
      badge.textContent = (t.logKinds && t.logKinds[kind]) || kind.toUpperCase();

      const ts = document.createElement("span");
      ts.className = "log-ts";
      ts.textContent = formatClock(item.ts);

      meta.append(badge, ts);

      const text = document.createElement("div");
      text.className = "log-text";
      text.textContent = pickBi(item, "text_zh", "text_en", "");

      row.append(meta, text);

      if (item.detail) {
        const detail = document.createElement("div");
        detail.className = "log-detail";
        detail.textContent = String(item.detail);
        row.appendChild(detail);
      }

      frag.appendChild(row);
    }

    el.logFeed.textContent = "";
    el.logFeed.appendChild(frag);
  }

  /* ==========================================================================
     7. User Interactions (Votes, Hotkeys 1-4, Overrides, Controls, Lessons)
     ========================================================================== */

  async function castVote(choice) {
    const keyStr = String(choice || "").trim();
    if (!keyStr) return;

    // Immediate visual pulse on the matching vote button
    if (el.voteGrid) {
      const buttons = el.voteGrid.querySelectorAll(".vote-btn");
      for (let i = 0; i < buttons.length; i += 1) {
        const btn = buttons[i];
        if (btn.getAttribute("data-key") === keyStr || btn.getAttribute("data-tactic") === keyStr) {
          btn.classList.remove("flash-click");
          void btn.offsetWidth;
          btn.classList.add("flash-click");
          window.setTimeout(() => btn.classList.remove("flash-click"), 220);
          break;
        }
      }
    }

    try {
      const res = await apiPost("/api/vote", { choice: keyStr });
      if (res && res.ok) {
        const voteOpt =
          appState && Array.isArray(appState.votes)
            ? appState.votes.find((v) => v.key === keyStr || v.tactic === res.tactic)
            : null;
        const lbl = voteOpt ? pickBi(voteOpt, "label_zh", "label_en", res.tactic) : res.tactic;
        showToast(dict().toastVoted(lbl), false);
        if (!ws || ws.readyState !== WebSocket.OPEN) {
          bootstrapState();
        }
      }
    } catch (_) {
      // Fallback to WS if REST momentarily failed
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: "vote", choice: keyStr }));
          return;
        } catch (_) {
          // Fall through
        }
      }
      showToast(dict().toastError, true);
    }
  }

  function syncIfWsClosed() {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      bootstrapState();
    }
  }

  async function submitCommanderOverride(rawText) {
    const text = String(rawText || "").trim();
    if (!text) return;
    try {
      await apiPost("/api/command", { text });
      if (el.cmdInput && el.cmdInput.value.trim() === text) {
        el.cmdInput.value = "";
      }
      showToast(dict().toastCmdSent(text), false);
      syncIfWsClosed();
    } catch (_) {
      showToast(dict().toastError, true);
    }
  }

  async function switchMode(mode) {
    if (mode !== "sim_ra2" && mode !== "ra2_web") return;
    try {
      await apiPost("/api/mode", { mode });
      if (mode === "ra2_web") {
        ra2GuideOpen = false;
      }
      syncIfWsClosed();
    } catch (_) {
      showToast(dict().toastError, true);
    }
  }

  async function patchRules(patch) {
    try {
      await apiPost("/api/rules", patch);
      syncIfWsClosed();
    } catch (_) {
      showToast(dict().toastError, true);
    }
  }

  async function triggerThinkNow() {
    if (thinkingRequestInFlight) return;
    thinkingRequestInFlight = true;
    if (appState) renderWarRoomState(appState);
    try {
      const res = await apiPost("/api/llm/think");
      if (res && res.decision && appState) {
        appState.decision = res.decision;
      }
      showToast(dict().toastThinkDone, false);
      syncIfWsClosed();
    } catch (_) {
      showToast(dict().toastError, true);
    } finally {
      thinkingRequestInFlight = false;
      if (appState) renderWarRoomState(appState);
    }
  }

  async function triggerNextMatch() {
    const prevRound = getCurrentRound();
    try {
      await apiPost("/api/match/reset");
      resetCanvasEffects();
      lastRa2Intent = null;
      renderLastRa2Intent(false);
      if (!OVERLAY_MODE && appState && appState.adapter_mode === "ra2_web" && el.ra2Iframe) {
        const nextRound = Math.max(prevRound + 1, getCurrentRound());
        lastIframeBaseUrl = getRa2BaseUrl();
        el.ra2Iframe.src = buildRa2BridgeUrl(true, lastIframeBaseUrl, undefined, nextRound);
      }
      showToast(dict().toastReset, false);
      syncIfWsClosed();
    } catch (_) {
      showToast(dict().toastError, true);
    }
  }

  async function toggleLessonsDrawer() {
    lessonsDrawerOpen = !lessonsDrawerOpen;
    if (!el.lessonsDrawer || !el.btnLessons) return;
    el.lessonsDrawer.classList.toggle("hidden", !lessonsDrawerOpen);
    el.btnLessons.setAttribute("aria-expanded", String(lessonsDrawerOpen));
    if (!lessonsDrawerOpen) return;

    try {
      const res = await fetch("/api/lessons", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      const list = Array.isArray(data.lessons) ? data.lessons : [];
      el.lessonsList.textContent = "";
      if (!list.length) {
        const li = document.createElement("li");
        li.textContent = dict().lessonsEmpty;
        el.lessonsList.appendChild(li);
        return;
      }
      for (let i = list.length - 1; i >= 0; i -= 1) {
        const entry = list[i];
        const li = document.createElement("li");
        li.textContent = String(entry.note || `Match #${entry.match || i + 1}`);
        el.lessonsList.appendChild(li);
      }
    } catch (_) {
      // Ignore fetch failure
    }
  }

  function wireEvents() {
    // Language toggle
    if (el.btnLangToggle) {
      el.btnLangToggle.addEventListener("click", () => {
        setLanguage(currentLang === "zh" ? "en" : "zh");
      });
    }

    // 1-click Cinema Mode, Broadcast Studio Mode, AI Voice Caster & Config Modal
    if (el.btnCinemaMode) {
      el.btnCinemaMode.addEventListener("click", toggleCinemaMode);
    }
    if (el.btnBroadcastMode) {
      el.btnBroadcastMode.addEventListener("click", toggleBroadcastMode);
    }
    if (el.btnTtsToggle) {
      el.btnTtsToggle.addEventListener("click", () => applyTtsState(!ttsEnabled, true));
    }
    if (el.btnBroadcastDrawer && el.broadcastModal) {
      el.btnBroadcastDrawer.addEventListener("click", () => {
        broadcastModalOpen = !broadcastModalOpen;
        el.broadcastModal.classList.toggle("hidden", !broadcastModalOpen);
        el.btnBroadcastDrawer.setAttribute("aria-expanded", String(broadcastModalOpen));
      });
    }
    if (el.bcModalClose && el.broadcastModal) {
      el.bcModalClose.addEventListener("click", () => {
        broadcastModalOpen = false;
        el.broadcastModal.classList.add("hidden");
        if (el.btnBroadcastDrawer) el.btnBroadcastDrawer.setAttribute("aria-expanded", "false");
      });
    }
    if (el.broadcastModal) {
      el.broadcastModal.addEventListener("click", (ev) => {
        if (ev.target === el.broadcastModal) {
          broadcastModalOpen = false;
          el.broadcastModal.classList.add("hidden");
          if (el.btnBroadcastDrawer) el.btnBroadcastDrawer.setAttribute("aria-expanded", "false");
        }
      });
    }
    if (el.bcConnectForm) {
      el.bcConnectForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const platform = el.bcPlatform ? el.bcPlatform.value : "bilibili";
        const room_id = el.bcRoomInput ? el.bcRoomInput.value.trim() : "";
        if (!room_id) return;
        try {
          await apiPost("/api/broadcast/connect", { platform, room_id });
          showToast(
            currentLang === "en" ? `Connected ${platform} #${room_id}` : `已连接 ${platform} #${room_id}`,
            false
          );
          syncIfWsClosed();
        } catch (err) {
          showToast(String(err.message || dict().toastError), true);
        }
      });
    }
    if (el.bcDisconnectBtn) {
      el.bcDisconnectBtn.addEventListener("click", async () => {
        try {
          await apiPost("/api/broadcast/disconnect");
          showToast(currentLang === "en" ? "Live chat disconnected" : "已断开直播间连接", false);
          syncIfWsClosed();
        } catch (_) {
          showToast(dict().toastError, true);
        }
      });
    }
    if (el.bcDemoToggle) {
      el.bcDemoToggle.addEventListener("click", async () => {
        const cur = Boolean(appState && appState.broadcast && appState.broadcast.demo_chat_enabled);
        try {
          await apiPost("/api/broadcast/demo-chat", { enabled: !cur });
          syncIfWsClosed();
        } catch (_) {
          showToast(dict().toastError, true);
        }
      });
    }
    if (el.bcTestChatForm) {
      el.bcTestChatForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const user = (el.bcTestUser && el.bcTestUser.value.trim()) || "Viewer";
        const text = (el.bcTestText && el.bcTestText.value.trim()) || "";
        if (!text) return;
        try {
          await apiPost("/api/chat/ingest", { platform: "bilibili", user, text });
          if (el.bcTestText) el.bcTestText.value = "";
          syncIfWsClosed();
        } catch (_) {
          showToast(dict().toastError, true);
        }
      });
    }
    document.querySelectorAll(".bc-copy-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const targetId = btn.getAttribute("data-copy-target");
        const targetEl = targetId ? document.getElementById(targetId) : null;
        if (!targetEl) return;
        try {
          await navigator.clipboard.writeText(targetEl.textContent.trim());
          showToast(dict().toastCopied, false);
        } catch (_) {
          showToast(dict().toastError, true);
        }
      });
    });

    // Strict-origin live AI Cursor intent listener from RA2 :4000 iframe
    window.addEventListener("message", (event) => {
      if (OVERLAY_MODE) return;
      const ra2Origin = getRa2Origin(lastIframeBaseUrl || (appState && appState.ra2_engine_url));
      if (!ra2Origin || ra2Origin === "null" || ra2Origin === "*" || event.origin !== ra2Origin) {
        return;
      }
      const data = event.data;
      if (!data || typeof data !== "object") return;
      if (data.type === "aicarry:intent") {
        handleRa2IntentMessage(data);
      }
    });

    // Vote grid delegation
    if (el.voteGrid) {
      el.voteGrid.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".vote-btn");
        if (!btn) return;
        const key = btn.getAttribute("data-key") || btn.getAttribute("data-tactic");
        if (key) castVote(key);
      });
    }

    // Global keyboard shortcuts 1-4 & C (ignored while typing in form inputs)
    window.addEventListener("keydown", (ev) => {
      if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
      const active = document.activeElement;
      if (active) {
        const tag = active.tagName;
        if (
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          active.isContentEditable
        ) {
          return;
        }
      }
      if (ev.key === "1" || ev.key === "2" || ev.key === "3" || ev.key === "4") {
        ev.preventDefault();
        castVote(ev.key);
        return;
      }
      if (!OVERLAY_MODE && (ev.key === "c" || ev.key === "C")) {
        ev.preventDefault();
        toggleCinemaMode();
        return;
      }
      if (!OVERLAY_MODE && (ev.key === "b" || ev.key === "B")) {
        ev.preventDefault();
        toggleBroadcastMode();
        return;
      }
      if (!OVERLAY_MODE && (ev.key === "v" || ev.key === "V")) {
        ev.preventDefault();
        applyTtsState(!ttsEnabled, true);
        return;
      }
      if (ev.key === "Escape" && broadcastModalOpen && el.broadcastModal) {
        broadcastModalOpen = false;
        el.broadcastModal.classList.add("hidden");
        if (el.btnBroadcastDrawer) el.btnBroadcastDrawer.setAttribute("aria-expanded", "false");
      }
    });

    // Commander override form
    if (el.cmdForm) {
      el.cmdForm.addEventListener("submit", (ev) => {
        ev.preventDefault();
        if (el.cmdInput) submitCommanderOverride(el.cmdInput.value);
      });
    }

    // Mode switchers
    [el.btnTopModeSim, el.btnModeSim].forEach((b) => {
      if (b) b.addEventListener("click", () => switchMode("sim_ra2"));
    });
    [el.btnTopModeRa2, el.btnModeRa2].forEach((b) => {
      if (b) b.addEventListener("click", () => switchMode("ra2_web"));
    });
    if (el.ra2BackSim) {
      el.ra2BackSim.addEventListener("click", () => switchMode("sim_ra2"));
    }

    // RA2 live control bar (speed & visual toggles)
    if (el.ra2SpeedGroup) {
      el.ra2SpeedGroup.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".ra2-speed-pill");
        if (!btn) return;
        const spd = Number(btn.getAttribute("data-speed"));
        if (!VALID_RA2_SPEEDS.has(spd)) return;
        ra2Prefs.speed = spd;
        applyRa2PrefsChange();
      });
    }
    if (el.ra2ToggleGroup) {
      el.ra2ToggleGroup.addEventListener("click", (ev) => {
        const btn = ev.target.closest(".ra2-toggle-pill");
        if (!btn) return;
        const pref = btn.getAttribute("data-pref");
        if (pref !== "noFog" && pref !== "cursor" && pref !== "autoCam") return;
        ra2Prefs[pref] = !ra2Prefs[pref];
        applyRa2PrefsChange();
      });
    }

    // RA2 iframe load sync, guide toggle & reload button
    if (el.ra2Iframe) {
      el.ra2Iframe.addEventListener("load", () => {
        if (appState && appState.adapter_mode === "ra2_web") {
          postRa2Config();
        }
      });
    }
    if (el.ra2ReloadBtn && el.ra2Iframe) {
      el.ra2ReloadBtn.addEventListener("click", () => {
        lastIframeBaseUrl = getRa2BaseUrl();
        el.ra2Iframe.src = buildRa2BridgeUrl(true);
      });
    }
    if (el.ra2GuideToggle && el.ra2GuideCard) {
      el.ra2GuideToggle.addEventListener("click", () => {
        ra2GuideOpen = !ra2GuideOpen;
        el.ra2GuideCard.classList.toggle("hidden", !ra2GuideOpen);
        el.ra2GuideToggle.classList.toggle("active", ra2GuideOpen);
        el.ra2GuideToggle.setAttribute("aria-expanded", String(ra2GuideOpen));
      });
    }
    if (el.ra2GuideClose && el.ra2GuideCard) {
      el.ra2GuideClose.addEventListener("click", () => {
        ra2GuideOpen = false;
        el.ra2GuideCard.classList.add("hidden");
        if (el.ra2GuideToggle) {
          el.ra2GuideToggle.classList.remove("active");
          el.ra2GuideToggle.setAttribute("aria-expanded", "false");
        }
      });
    }

    // Think Now & Next Match
    if (el.btnThinkNow) {
      el.btnThinkNow.addEventListener("click", triggerThinkNow);
    }
    if (el.btnNextMatch) {
      el.btnNextMatch.addEventListener("click", triggerNextMatch);
    }

    // Rules toggles
    if (el.toggleFairMode) {
      el.toggleFairMode.addEventListener("click", () => {
        const cur = Boolean(appState && appState.snapshot && appState.snapshot.rules && appState.snapshot.rules.fair_mode);
        patchRules({ fair_mode: !cur });
      });
    }
    if (el.toggleProd2x) {
      el.toggleProd2x.addEventListener("click", () => {
        const rules = (appState && appState.snapshot && appState.snapshot.rules) || {};
        const fairOn = Boolean(rules.fair_mode);
        const curMult = Number(rules.prod_multiplier || 1);
        if (fairOn || curMult < 1.5) {
          patchRules({ fair_mode: false, prod_multiplier: 2.0 });
        } else {
          patchRules({ prod_multiplier: 1.0 });
        }
      });
    }
    if (el.toggleAutoRematch) {
      el.toggleAutoRematch.addEventListener("click", () => {
        const nextVal = !getAutoRematchEnabled();
        lastSyncedAutoRematch = nextVal;
        syncRa2Links(nextVal);
        postRa2Config({ autoRematch: nextVal });
        patchRules({ auto_rematch: nextVal });
      });
    }

    // Lessons drawer
    if (el.btnLessons) {
      el.btnLessons.addEventListener("click", toggleLessonsDrawer);
    }
    if (el.btnLessonsClose) {
      el.btnLessonsClose.addEventListener("click", () => {
        lessonsDrawerOpen = false;
        if (el.lessonsDrawer) el.lessonsDrawer.classList.add("hidden");
        if (el.btnLessons) el.btnLessons.setAttribute("aria-expanded", "false");
      });
    }
  }

  /* ==========================================================================
     8. 60fps HTML5 Canvas Battlefield Renderer & RA2 Radar Minimap (sim_ra2)
     ========================================================================== */

  const simModel = {
    mapW: 100,
    mapH: 100,
    units: new Map(), // id -> interpolated state
    buildings: new Map(), // id -> state
    projectiles: [], // animated transient projectiles
    particles: [], // explosions, smoke, sparks
    directorX: 50,
    directorY: 56,
    targetDirectorX: 50,
    targetDirectorY: 56,
    engagementActive: false,
    lastMatchNum: 0,
    lastTick: -1,
  };

  let terrainCanvas = null;
  let terrainKey = "";
  let viewWidth = 0;
  let viewHeight = 0;
  let viewDpr = 1;
  let mapRect = { x: 0, y: 0, w: 600, h: 600 };

  function resetCanvasEffects() {
    simModel.units.clear();
    simModel.buildings.clear();
    simModel.projectiles.length = 0;
    simModel.particles.length = 0;
    simModel.lastTick = -1;
  }

  function spawnExplosion(wx, wy, color, scale) {
    const count = Math.round(8 * scale);
    simModel.particles.push({
      kind: "ring",
      x: wx,
      y: wy,
      r: 0.4 * scale,
      maxR: 3.0 * scale,
      color: color || "#fb923c",
      life: 0.36,
      maxLife: 0.36,
    });
    for (let i = 0; i < count; i += 1) {
      const ang = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.5;
      const spd = (2.2 + Math.random() * 5.2) * scale;
      simModel.particles.push({
        kind: i % 3 === 0 ? "smoke" : "spark",
        x: wx,
        y: wy,
        vx: Math.cos(ang) * spd,
        vy: Math.sin(ang) * spd,
        r: (i % 3 === 0 ? 0.85 : 0.42) * scale,
        color: i % 3 === 0 ? "#475569" : i % 2 === 0 ? "#fde047" : color || "#fb923c",
        life: 0.28 + Math.random() * 0.34,
        maxLife: 0.62,
      });
    }
    if (simModel.particles.length > 260) {
      simModel.particles.splice(0, simModel.particles.length - 260);
    }
  }

  function updateCanvasSimulationModel(snap) {
    if (!snap) return;
    if (snap.match_number && snap.match_number !== simModel.lastMatchNum) {
      simModel.lastMatchNum = snap.match_number;
      resetCanvasEffects();
    }

    simModel.mapW = Math.max(10, Number(snap.map_width || 100));
    simModel.mapH = Math.max(10, Number(snap.map_height || 100));
    simModel.engagementActive = Boolean(snap.engagement && snap.engagement.active);

    const dx =
      snap.engagement && snap.engagement.active && typeof snap.engagement.focus_x === "number"
        ? snap.engagement.focus_x
        : Number(snap.director_x ?? 50);
    const dy =
      snap.engagement && snap.engagement.active && typeof snap.engagement.focus_y === "number"
        ? snap.engagement.focus_y
        : Number(snap.director_y ?? 50);
    simModel.targetDirectorX = dx;
    simModel.targetDirectorY = dy;

    const allUnits = []
      .concat(Array.isArray(snap.own_units) ? snap.own_units : [])
      .concat(Array.isArray(snap.visible_enemies) ? snap.visible_enemies : []);
    const allBuildings = []
      .concat(Array.isArray(snap.own_buildings) ? snap.own_buildings : [])
      .concat(Array.isArray(snap.visible_enemy_buildings) ? snap.visible_enemy_buildings : []);

    // Update minimap counts
    if (el.minimapUnitsSummary) {
      const ownCount = Array.isArray(snap.own_units) ? snap.own_units.length : 0;
      const enCount = Array.isArray(snap.visible_enemies) ? snap.visible_enemies.length : 0;
      el.minimapUnitsSummary.textContent = `${ownCount} vs ${enCount}`;
    }

    // Track units with smooth interpolation
    const seenUnitIds = new Set();
    for (let i = 0; i < allUnits.length; i += 1) {
      const u = allUnits[i];
      seenUnitIds.add(u.id);
      const prev = simModel.units.get(u.id);
      if (prev) {
        const vx = u.x - prev.tx;
        const vy = u.y - prev.ty;
        if (vx * vx + vy * vy > 0.002) {
          prev.targetAngle = Math.atan2(vy, vx);
        }
        prev.tx = u.x;
        prev.ty = u.y;
        prev.hp = u.hp;
        prev.max_hp = u.max_hp || prev.max_hp;
        prev.target_id = u.target_id;
        prev.retreating = Boolean(u.retreating);
        prev.color = sanitizeHexColor(u.color, u.is_self ? "#ef4444" : "#3b82f6");
      } else {
        simModel.units.set(u.id, {
          id: u.id,
          code: String(u.code || "HTNK").toUpperCase(),
          category: u.category || "armor",
          is_self: Boolean(u.is_self),
          color: sanitizeHexColor(u.color, u.is_self ? "#ef4444" : "#3b82f6"),
          x: u.x,
          y: u.y,
          tx: u.x,
          ty: u.y,
          angle: u.is_self ? -Math.PI / 2 : Math.PI / 2,
          targetAngle: u.is_self ? -Math.PI / 2 : Math.PI / 2,
          hp: u.hp,
          max_hp: Math.max(1, u.max_hp || 100),
          target_id: u.target_id,
          retreating: Boolean(u.retreating),
        });
      }
    }

    for (const [id, oldU] of simModel.units.entries()) {
      if (!seenUnitIds.has(id)) {
        spawnExplosion(oldU.x, oldU.y, oldU.color, oldU.code === "APOC" ? 1.35 : 0.95);
        simModel.units.delete(id);
      }
    }

    // Track buildings
    const seenBuildingIds = new Set();
    for (let i = 0; i < allBuildings.length; i += 1) {
      const b = allBuildings[i];
      seenBuildingIds.add(b.id);
      simModel.buildings.set(b.id, {
        id: b.id,
        code: String(b.code || "NAWEAP").toUpperCase(),
        category: b.category || "factory",
        is_self: Boolean(b.is_self),
        color: sanitizeHexColor(b.color, b.is_self ? "#ef4444" : "#3b82f6"),
        x: b.x,
        y: b.y,
        hp: b.hp,
        max_hp: Math.max(1, b.max_hp || 500),
      });
    }

    for (const [id, oldB] of simModel.buildings.entries()) {
      if (!seenBuildingIds.has(id)) {
        spawnExplosion(oldB.x, oldB.y, "#f97316", 1.85);
        simModel.buildings.delete(id);
      }
    }

    // Aim stationary attacking units toward their active combat target
    for (const u of simModel.units.values()) {
      if (u.target_id !== null && u.target_id !== undefined) {
        const tgt = simModel.units.get(u.target_id) || simModel.buildings.get(u.target_id);
        if (tgt) {
          const dx = tgt.x - u.tx;
          const dy = tgt.y - u.ty;
          if (dx * dx + dy * dy > 0.01) {
            u.targetAngle = Math.atan2(dy, dx);
          }
        }
      }
    }

    // Ingest new projectiles when tick advances
    if (snap.tick !== simModel.lastTick) {
      simModel.lastTick = snap.tick;
      const projs = Array.isArray(snap.projectiles) ? snap.projectiles : [];
      for (let i = 0; i < projs.length; i += 1) {
        const p = projs[i];
        simModel.projectiles.push({
          x1: p.x1,
          y1: p.y1,
          x2: p.x2,
          y2: p.y2,
          color: sanitizeHexColor(p.color, "#fde047"),
          kind: p.kind || "shell",
          age: 0,
          ttl: Math.max(0.18, Math.min(0.45, Number(p.ttl || 0.26))),
        });
      }
      if (simModel.projectiles.length > 140) {
        simModel.projectiles.splice(0, simModel.projectiles.length - 140);
      }
    }
  }

  function resizeCanvases() {
    if (OVERLAY_MODE || !el.canvas || !el.simViewport) return;
    const rect = el.simViewport.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;

    viewDpr = Math.min(window.devicePixelRatio || 1, 2);
    viewWidth = Math.floor(rect.width);
    viewHeight = Math.floor(rect.height);

    el.canvas.width = Math.floor(viewWidth * viewDpr);
    el.canvas.height = Math.floor(viewHeight * viewDpr);

    // Frame the 100x100 theater cleanly between the top-left HUD, bottom ticker, and bottom-right minimap
    const topPad = 18;
    const bottomPad = 70;
    const availH = Math.max(220, viewHeight - topPad - bottomPad);
    const hudOffset = viewWidth > 960 ? (cinemaMode ? 196 : 210) : 20;
    const rightPad = viewWidth > 960 ? 150 : 20;
    const availW = Math.max(240, viewWidth - hudOffset - rightPad);
    const side = Math.min(availW, availH * 1.12);
    const mw = Math.min(availW, side * 1.08);
    const mh = Math.min(availH, side);

    mapRect = {
      x: Math.round(hudOffset + (availW - mw) * 0.5),
      y: Math.round(topPad + (availH - mh) * 0.5),
      w: Math.round(mw),
      h: Math.round(mh),
    };

    buildTerrainBuffer();
  }

  function worldToScreen(wx, wy) {
    return {
      x: mapRect.x + (wx / simModel.mapW) * mapRect.w,
      y: mapRect.y + (wy / simModel.mapH) * mapRect.h,
    };
  }

  function buildTerrainBuffer() {
    const key = `${viewWidth}x${viewHeight}@${mapRect.x},${mapRect.y},${mapRect.w},${mapRect.h}`;
    if (terrainCanvas && terrainKey === key) return;
    terrainKey = key;

    terrainCanvas = document.createElement("canvas");
    terrainCanvas.width = Math.max(1, viewWidth);
    terrainCanvas.height = Math.max(1, viewHeight);
    const g = terrainCanvas.getContext("2d");

    // 1. Base temperate RA2 ground gradient
    const bgGrad = g.createRadialGradient(
      mapRect.x + mapRect.w * 0.5,
      mapRect.y + mapRect.h * 0.52,
      40,
      mapRect.x + mapRect.w * 0.5,
      mapRect.y + mapRect.h * 0.52,
      Math.max(viewWidth, viewHeight) * 0.85
    );
    bgGrad.addColorStop(0, "#1f2e22");
    bgGrad.addColorStop(0.58, "#16221a");
    bgGrad.addColorStop(1, "#0b1113");
    g.fillStyle = bgGrad;
    g.fillRect(0, 0, viewWidth, viewHeight);

    // 2. Deterministic tactical terrain elevation patches
    let seed = 42197;
    function rand() {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    }

    for (let i = 0; i < 65; i += 1) {
      const rx = rand() * viewWidth;
      const ry = rand() * viewHeight;
      const rad = 28 + rand() * 88;
      g.fillStyle = i % 2 === 0 ? "rgba(42, 66, 40, 0.22)" : "rgba(12, 20, 18, 0.26)";
      g.beginPath();
      g.ellipse(rx, ry, rad, rad * (0.55 + rand() * 0.45), rand() * Math.PI, 0, Math.PI * 2);
      g.fill();
    }

    // 3. Tactical theater border & grid lines
    g.strokeStyle = "rgba(148, 163, 184, 0.08)";
    g.lineWidth = 1;
    const step = 10;
    for (let gx = 0; gx <= 100; gx += step) {
      const p1 = worldToScreen(gx, 0);
      const p2 = worldToScreen(gx, 100);
      g.beginPath();
      g.moveTo(p1.x, p1.y);
      g.lineTo(p2.x, p2.y);
      g.stroke();
    }
    for (let gy = 0; gy <= 100; gy += step) {
      const p1 = worldToScreen(0, gy);
      const p2 = worldToScreen(100, gy);
      g.beginPath();
      g.moveTo(p1.x, p1.y);
      g.lineTo(p2.x, p2.y);
      g.stroke();
    }

    // Outer theater boundary
    g.strokeStyle = "rgba(56, 189, 248, 0.22)";
    g.lineWidth = 1.5;
    g.strokeRect(mapRect.x, mapRect.y, mapRect.w, mapRect.h);

    // 4. Rekoool fast dirt roads connecting Soviet base to center crossroads & 4 Allied bases
    const hub = worldToScreen(50, 48);
    const sovBase = worldToScreen(50, 78);
    const enemyHubs = [
      worldToScreen(18, 22),
      worldToScreen(42, 18),
      worldToScreen(66, 19),
      worldToScreen(84, 26),
    ];

    g.save();
    g.lineCap = "round";
    g.lineJoin = "round";
    g.strokeStyle = "rgba(92, 82, 60, 0.28)";
    g.lineWidth = Math.max(8, mapRect.w * 0.022);
    g.beginPath();
    g.moveTo(sovBase.x, sovBase.y);
    g.lineTo(hub.x, hub.y);
    enemyHubs.forEach((pt) => {
      g.moveTo(hub.x, hub.y);
      g.lineTo(pt.x, pt.y);
    });
    g.stroke();

    // Inner road track highlight
    g.strokeStyle = "rgba(148, 134, 96, 0.14)";
    g.lineWidth = Math.max(2, mapRect.w * 0.006);
    g.setLineDash([6, 8]);
    g.stroke();
    g.restore();

    // 5. Golden Ore & Blue Gem Fields
    const oreFields = [
      { wx: 31, wy: 77, r: 5.5, gem: false },
      { wx: 69, wy: 77, r: 5.5, gem: false },
      { wx: 50, wy: 47, r: 6.2, gem: true },
      { wx: 25, wy: 24, r: 4.2, gem: false },
      { wx: 49, wy: 18, r: 4.0, gem: false },
      { wx: 73, wy: 19, r: 4.0, gem: false },
      { wx: 90, wy: 27, r: 4.0, gem: false },
    ];

    oreFields.forEach((f) => {
      const center = worldToScreen(f.wx, f.wy);
      const pxR = (f.r / 100) * mapRect.w;
      const oreGrad = g.createRadialGradient(center.x, center.y, 2, center.x, center.y, pxR);
      if (f.gem) {
        oreGrad.addColorStop(0, "rgba(56, 189, 248, 0.34)");
        oreGrad.addColorStop(0.55, "rgba(250, 204, 21, 0.24)");
        oreGrad.addColorStop(1, "rgba(250, 204, 21, 0)");
      } else {
        oreGrad.addColorStop(0, "rgba(245, 158, 11, 0.32)");
        oreGrad.addColorStop(0.65, "rgba(217, 119, 6, 0.14)");
        oreGrad.addColorStop(1, "rgba(217, 119, 6, 0)");
      }
      g.fillStyle = oreGrad;
      g.beginPath();
      g.arc(center.x, center.y, pxR, 0, Math.PI * 2);
      g.fill();

      // Sparkling ore nuggets
      for (let k = 0; k < 22; k += 1) {
        const a = rand() * Math.PI * 2;
        const dist = Math.sqrt(rand()) * pxR * 0.82;
        const nx = center.x + Math.cos(a) * dist;
        const ny = center.y + Math.sin(a) * dist;
        g.fillStyle =
          f.gem && k % 3 === 0 ? "rgba(125, 211, 252, 0.72)" : "rgba(251, 191, 36, 0.65)";
        g.fillRect(nx, ny, 2.2, 2.2);
      }
    });

    // 6. Subtle faction base pads
    const pads = [
      { wx: 50, wy: 80, rx: 14, ry: 10, color: "rgba(239, 68, 68, 0.08)" },
      { wx: 18, wy: 20, rx: 8.5, ry: 7.5, color: "rgba(234, 179, 8, 0.08)" },
      { wx: 42, wy: 16, rx: 8.5, ry: 7.5, color: "rgba(249, 115, 22, 0.08)" },
      { wx: 66, wy: 17, rx: 8.5, ry: 7.5, color: "rgba(59, 130, 246, 0.08)" },
      { wx: 84, wy: 24, rx: 8.5, ry: 7.5, color: "rgba(34, 197, 94, 0.08)" },
    ];
    pads.forEach((pad) => {
      const c = worldToScreen(pad.wx, pad.wy);
      g.fillStyle = pad.color;
      g.beginPath();
      g.ellipse(
        c.x,
        c.y,
        (pad.rx / 100) * mapRect.w,
        (pad.ry / 100) * mapRect.h,
        0,
        0,
        Math.PI * 2
      );
      g.fill();
    });
  }

  function drawHpBar(ctx, x, y, width, hp, maxHp, isSelf) {
    const ratio = Math.max(0, Math.min(1, hp / Math.max(1, maxHp)));
    const h = 3;
    ctx.fillStyle = "rgba(5, 8, 14, 0.85)";
    ctx.fillRect(x - width * 0.5, y, width, h);
    ctx.fillStyle =
      ratio > 0.55 ? (isSelf ? "#4ade80" : "#86efac") : ratio > 0.25 ? "#facc15" : "#ef4444";
    ctx.fillRect(x - width * 0.5, y, width * ratio, h);
  }

  function drawBuilding(ctx, b, nowSec) {
    const pos = worldToScreen(b.x, b.y);
    const scale = Math.max(0.7, Math.min(1.25, mapRect.w / 760));
    const cat = b.category;
    let w = 22 * scale;
    let h = 18 * scale;

    if (cat === "conyard") {
      w = 28 * scale;
      h = 24 * scale;
    } else if (cat === "factory" || cat === "refinery") {
      w = 25 * scale;
      h = 20 * scale;
    } else if (cat === "defense") {
      w = 16 * scale;
      h = 16 * scale;
    } else if (cat === "power") {
      w = 19 * scale;
      h = 16 * scale;
    }

    ctx.save();
    ctx.translate(pos.x, pos.y);

    // Ground shadow
    ctx.fillStyle = "rgba(0, 0, 0, 0.42)";
    ctx.fillRect(-w * 0.5 + 3, -h * 0.5 + 4, w, h);

    if (cat === "defense") {
      // Octagonal turret base
      const r = w * 0.54;
      ctx.fillStyle = "#1e293b";
      ctx.strokeStyle = b.color;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      for (let i = 0; i < 8; i += 1) {
        const a = (Math.PI / 4) * i + Math.PI / 8;
        const px = Math.cos(a) * r;
        const py = Math.sin(a) * r;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.fill();
      ctx.stroke();

      // Tower specialty core
      const pulse = 0.65 + 0.35 * Math.sin(nowSec * 6 + b.id);
      if (b.code === "TESLA") {
        ctx.fillStyle = `rgba(56, 189, 248, ${pulse})`;
        ctx.beginPath();
        ctx.arc(0, 0, r * 0.44, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#e0f2fe";
        ctx.lineWidth = 1.2;
        ctx.stroke();
      } else if (b.code === "PRISM") {
        ctx.fillStyle = `rgba(224, 242, 254, ${pulse})`;
        ctx.beginPath();
        ctx.moveTo(0, -r * 0.55);
        ctx.lineTo(r * 0.45, 0);
        ctx.lineTo(0, r * 0.55);
        ctx.lineTo(-r * 0.45, 0);
        ctx.closePath();
        ctx.fill();
      } else {
        // Patriot missile tubes
        ctx.fillStyle = "#e2e8f0";
        ctx.fillRect(-r * 0.4, -r * 0.28, r * 0.8, r * 0.22);
        ctx.fillRect(-r * 0.4, r * 0.06, r * 0.8, r * 0.22);
      }
    } else {
      // Metallic building chassis
      ctx.fillStyle = "#1e293b";
      ctx.strokeStyle = b.color;
      ctx.lineWidth = 1.6;
      ctx.fillRect(-w * 0.5, -h * 0.5, w, h);
      ctx.strokeRect(-w * 0.5, -h * 0.5, w, h);

      // Top bevel stripe in faction color
      ctx.fillStyle = b.color;
      ctx.fillRect(-w * 0.5, -h * 0.5, w, 3.2 * scale);

      if (cat === "conyard") {
        // Construction Yard crane arm & core pad
        ctx.fillStyle = "#334155";
        ctx.fillRect(-w * 0.32, -h * 0.2, w * 0.64, h * 0.52);
        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 1.8 * scale;
        const swing = Math.sin(nowSec * 1.4 + b.id) * 0.35;
        ctx.beginPath();
        ctx.moveTo(-w * 0.2, h * 0.1);
        ctx.lineTo(Math.cos(swing - 0.8) * w * 0.44, Math.sin(swing - 0.8) * h * 0.44);
        ctx.stroke();
      } else if (cat === "power") {
        // Glowing reactor cylinders
        const glow = 0.55 + 0.45 * Math.sin(nowSec * 4 + b.id);
        ctx.fillStyle = b.is_self
          ? `rgba(56, 189, 248, ${glow})`
          : `rgba(96, 165, 250, ${glow})`;
        ctx.beginPath();
        ctx.arc(-w * 0.2, 1, 3.3 * scale, 0, Math.PI * 2);
        ctx.arc(w * 0.2, 1, 3.3 * scale, 0, Math.PI * 2);
        ctx.fill();
      } else if (cat === "refinery") {
        // Golden ore unloading bay
        ctx.fillStyle = "#d97706";
        ctx.fillRect(-w * 0.32, -h * 0.14, w * 0.36, h * 0.46);
        ctx.fillStyle = "#fbbf24";
        ctx.fillRect(-w * 0.26, -h * 0.06, w * 0.24, h * 0.28);
        ctx.fillStyle = "#475569";
        ctx.fillRect(w * 0.1, -h * 0.16, w * 0.26, h * 0.48);
      } else if (cat === "factory") {
        // War Factory bay door stripes
        ctx.fillStyle = "#0f172a";
        ctx.fillRect(-w * 0.34, -h * 0.1, w * 0.68, h * 0.44);
        ctx.strokeStyle = "#94a3b8";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(-w * 0.34, h * 0.12);
        ctx.lineTo(w * 0.34, h * 0.12);
        ctx.stroke();
      } else if (cat === "tech") {
        // Battle Lab dome
        ctx.fillStyle = "#38bdf8";
        ctx.beginPath();
        ctx.arc(0, 1, 4.5 * scale, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    ctx.restore();
    drawHpBar(ctx, pos.x, pos.y - h * 0.5 - 6, Math.max(16, w * 0.9), b.hp, b.max_hp, b.is_self);
  }

  function drawUnit(ctx, u, nowSec) {
    const pos = worldToScreen(u.x, u.y);
    const scale = Math.max(0.75, Math.min(1.25, mapRect.w / 760));
    const isAir = u.category === "air" || u.code === "ROCK";

    ctx.save();
    ctx.translate(pos.x, pos.y);

    if (isAir) {
      // Airborne Rocketeer with offset ground shadow + jetpack thrust
      const bob = Math.sin(nowSec * 9 + u.id) * 1.8;
      ctx.fillStyle = "rgba(0, 0, 0, 0.35)";
      ctx.beginPath();
      ctx.ellipse(5, 9, 4.5 * scale, 2.5 * scale, 0, 0, Math.PI * 2);
      ctx.fill();

      ctx.translate(0, bob);
      ctx.rotate(u.angle);

      // Jetpack flame
      ctx.fillStyle = "#38bdf8";
      ctx.beginPath();
      ctx.moveTo(-4 * scale, -2.5 * scale);
      ctx.lineTo((-8.5 - (nowSec * 20 % 3)) * scale, 0);
      ctx.lineTo(-4 * scale, 2.5 * scale);
      ctx.closePath();
      ctx.fill();

      // Wing/pack silhouette
      ctx.fillStyle = u.color;
      ctx.strokeStyle = "#e0f2fe";
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.moveTo(5.5 * scale, 0);
      ctx.lineTo(-3.5 * scale, -4.5 * scale);
      ctx.lineTo(-1.5 * scale, 0);
      ctx.lineTo(-3.5 * scale, 4.5 * scale);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();

      ctx.restore();
      drawHpBar(ctx, pos.x, pos.y - 10 * scale, 12 * scale, u.hp, u.max_hp, u.is_self);
      return;
    }

    // Ground vehicle shadow
    ctx.fillStyle = "rgba(0, 0, 0, 0.38)";
    ctx.beginPath();
    ctx.ellipse(2, 3, 7 * scale, 5.5 * scale, 0, 0, Math.PI * 2);
    ctx.fill();

    ctx.rotate(u.angle);

    if (u.code === "APOC") {
      // Apocalypse Tank: heavy hull + quad treads + iconic twin barrels
      const lw = 14.5 * scale;
      const lh = 11 * scale;
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(-lw * 0.5, -lh * 0.55, lw, lh * 1.1);
      ctx.fillStyle = u.color;
      ctx.strokeStyle = "#fecaca";
      ctx.lineWidth = 1;
      ctx.fillRect(-lw * 0.44, -lh * 0.42, lw * 0.88, lh * 0.84);
      ctx.strokeRect(-lw * 0.44, -lh * 0.42, lw * 0.88, lh * 0.84);
      // Turret
      ctx.fillStyle = "#7f1d1d";
      ctx.fillRect(-3.2 * scale, -3.4 * scale, 6.8 * scale, 6.8 * scale);
      // Twin cannons
      ctx.strokeStyle = "#f8fafc";
      ctx.lineWidth = 1.7 * scale;
      ctx.beginPath();
      ctx.moveTo(2 * scale, -2 * scale);
      ctx.lineTo(10.5 * scale, -2 * scale);
      ctx.moveTo(2 * scale, 2 * scale);
      ctx.lineTo(10.5 * scale, 2 * scale);
      ctx.stroke();
    } else if (u.code === "V3") {
      // V3 Rocket Launcher: chassis + bright angled missile
      ctx.fillStyle = "#1e293b";
      ctx.fillRect(-6.5 * scale, -4.5 * scale, 13 * scale, 9 * scale);
      ctx.fillStyle = u.color;
      ctx.fillRect(-5.5 * scale, -3.5 * scale, 11 * scale, 7 * scale);
      // Giant rocket body
      ctx.fillStyle = "#f8fafc";
      ctx.fillRect(-4.5 * scale, -1.5 * scale, 11 * scale, 3 * scale);
      ctx.fillStyle = "#ef4444";
      ctx.beginPath();
      ctx.moveTo(6.5 * scale, -1.8 * scale);
      ctx.lineTo(10.5 * scale, 0);
      ctx.lineTo(6.5 * scale, 1.8 * scale);
      ctx.closePath();
      ctx.fill();
    } else if (u.category === "harvester" || u.code === "HARV" || u.code === "CMIN") {
      // War Miner / Chrono Miner with golden ore hopper
      ctx.fillStyle = "#1e293b";
      ctx.fillRect(-6.5 * scale, -5 * scale, 13 * scale, 10 * scale);
      ctx.fillStyle = u.color;
      ctx.fillRect(0.5 * scale, -4 * scale, 5.2 * scale, 8 * scale);
      ctx.fillStyle = "#fbbf24";
      ctx.fillRect(-5.5 * scale, -3.6 * scale, 5.6 * scale, 7.2 * scale);
    } else if (u.code === "MIRG") {
      // Mirage Tank with subtle stealth shimmer ring
      ctx.strokeStyle = "rgba(56, 189, 248, 0.55)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(0, 0, 7.2 * scale, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = u.color;
      ctx.fillRect(-5.5 * scale, -4 * scale, 11 * scale, 8 * scale);
      ctx.strokeStyle = "#bae6fd";
      ctx.lineWidth = 1.6 * scale;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(8.5 * scale, 0);
      ctx.stroke();
    } else if (u.code === "FLAK") {
      // Flak Track
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(-5.5 * scale, -3.8 * scale, 11 * scale, 7.6 * scale);
      ctx.fillStyle = u.color;
      ctx.fillRect(-4.5 * scale, -3 * scale, 9 * scale, 6 * scale);
      ctx.strokeStyle = "#fde047";
      ctx.lineWidth = 1.4 * scale;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(7 * scale, 0);
      ctx.stroke();
    } else {
      // Rhino / Grizzly standard battle tank
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(-6 * scale, -4.5 * scale, 12 * scale, 9 * scale);
      ctx.fillStyle = u.color;
      ctx.fillRect(-5 * scale, -3.5 * scale, 10 * scale, 7 * scale);
      ctx.fillStyle = "rgba(15, 23, 42, 0.55)";
      ctx.beginPath();
      ctx.arc(0, 0, 2.7 * scale, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "#e2e8f0";
      ctx.lineWidth = 1.6 * scale;
      ctx.beginPath();
      ctx.moveTo(1 * scale, 0);
      ctx.lineTo(8.5 * scale, 0);
      ctx.stroke();
    }

    ctx.restore();

    if (u.retreating) {
      ctx.strokeStyle = "#fbbf24";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(pos.x, pos.y, 9.5 * scale, 0, Math.PI * 2);
      ctx.stroke();
    }

    const barW = u.code === "APOC" ? 16 * scale : 12 * scale;
    drawHpBar(ctx, pos.x, pos.y - (u.code === "APOC" ? 11 : 9) * scale, barW, u.hp, u.max_hp, u.is_self);
  }

  function drawProjectile(ctx, p) {
    const a = worldToScreen(p.x1, p.y1);
    const b = worldToScreen(p.x2, p.y2);
    const progress = Math.min(1, p.age / p.ttl);
    const alpha = Math.max(0, 1 - progress * 0.9);

    ctx.save();
    ctx.globalAlpha = alpha;

    if (p.kind === "tesla") {
      // Jagged electric Tesla lightning arc
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 4.2;
      ctx.shadowColor = "#38bdf8";
      ctx.shadowBlur = 12;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      const segs = 6;
      for (let i = 1; i < segs; i += 1) {
        const f = i / segs;
        const jitter = (Math.random() - 0.5) * 14;
        const mx = a.x + (b.x - a.x) * f + jitter;
        const my = a.y + (b.y - a.y) * f + jitter;
        ctx.lineTo(mx, my);
      }
      ctx.lineTo(b.x, b.y);
      ctx.stroke();

      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.4;
      ctx.stroke();
    } else if (p.kind === "laser") {
      // Prism Tower / Mirage radiant beam
      ctx.strokeStyle = p.color || "#38bdf8";
      ctx.lineWidth = 4.5 * (1 - progress * 0.5);
      ctx.shadowColor = "#7dd3fc";
      ctx.shadowBlur = 14;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();

      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    } else if (p.kind === "missile") {
      // Arcing smoke trail + bright rocket warhead
      const cx = (a.x + b.x) * 0.5;
      const cy = (a.y + b.y) * 0.5 - 24;
      const t = Math.min(1, progress * 1.15);
      const qx = (1 - t) * (1 - t) * a.x + 2 * (1 - t) * t * cx + t * t * b.x;
      const qy = (1 - t) * (1 - t) * a.y + 2 * (1 - t) * t * cy + t * t * b.y;

      ctx.strokeStyle = "rgba(226, 232, 240, 0.45)";
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.quadraticCurveTo(cx, cy, qx, qy);
      ctx.stroke();

      ctx.fillStyle = p.color || "#f43f5e";
      ctx.shadowColor = "#fb7185";
      ctx.shadowBlur = 8;
      ctx.beginPath();
      ctx.arc(qx, qy, 3.2, 0, Math.PI * 2);
      ctx.fill();
    } else {
      // High-velocity artillery shell tracer
      const headT = Math.min(1, progress * 1.35);
      const tailT = Math.max(0, headT - 0.35);
      const tx = a.x + (b.x - a.x) * tailT;
      const ty = a.y + (b.y - a.y) * tailT;
      const hx = a.x + (b.x - a.x) * headT;
      const hy = a.y + (b.y - a.y) * headT;

      ctx.strokeStyle = p.color || "#fde047";
      ctx.lineWidth = 2.4;
      ctx.shadowColor = p.color || "#fde047";
      ctx.shadowBlur = 6;
      ctx.beginPath();
      ctx.moveTo(tx, ty);
      ctx.lineTo(hx, hy);
      ctx.stroke();
    }

    ctx.restore();
  }

  function drawDirectorReticle(ctx, nowSec) {
    const pos = worldToScreen(simModel.directorX, simModel.directorY);
    const active = simModel.engagementActive;
    const pulse = Math.sin(nowSec * 4.5) * 4;
    const halfW = (active ? 54 : 44) + pulse;
    const halfH = (active ? 38 : 32) + pulse * 0.7;
    const corner = 11;

    ctx.save();
    ctx.strokeStyle = active ? "rgba(251, 191, 36, 0.62)" : "rgba(56, 189, 248, 0.35)";
    ctx.lineWidth = 1.6;

    // 4 viewfinder corner brackets
    const x1 = pos.x - halfW;
    const y1 = pos.y - halfH;
    const x2 = pos.x + halfW;
    const y2 = pos.y + halfH;

    ctx.beginPath();
    // Top-left
    ctx.moveTo(x1, y1 + corner);
    ctx.lineTo(x1, y1);
    ctx.lineTo(x1 + corner, y1);
    // Top-right
    ctx.moveTo(x2 - corner, y1);
    ctx.lineTo(x2, y1);
    ctx.lineTo(x2, y1 + corner);
    // Bottom-right
    ctx.moveTo(x2, y2 - corner);
    ctx.lineTo(x2, y2);
    ctx.lineTo(x2 - corner, y2);
    // Bottom-left
    ctx.moveTo(x1 + corner, y2);
    ctx.lineTo(x1, y2);
    ctx.lineTo(x1, y2 - corner);
    ctx.stroke();

    // Subtle center crosshair
    ctx.strokeStyle = active ? "rgba(239, 68, 68, 0.55)" : "rgba(56, 189, 248, 0.28)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(pos.x - 6, pos.y);
    ctx.lineTo(pos.x + 6, pos.y);
    ctx.moveTo(pos.x, pos.y - 6);
    ctx.lineTo(pos.x, pos.y + 6);
    ctx.stroke();

    // Small Auto-Director label
    ctx.font = '700 10px "JetBrains Mono", Consolas, monospace';
    ctx.fillStyle = active ? "rgba(253, 224, 71, 0.78)" : "rgba(125, 211, 252, 0.55)";
    ctx.fillText(dict().directorTag, x1 + 4, y1 - 5);
    ctx.restore();
  }

  function drawMinimap(nowSec) {
    if (!el.minimapCanvas) return;
    const mctx = el.minimapCanvas.getContext("2d");
    const mw = el.minimapCanvas.width;
    const mh = el.minimapCanvas.height;

    mctx.fillStyle = "#071014";
    mctx.fillRect(0, 0, mw, mh);

    // Subtle grid
    mctx.strokeStyle = "rgba(56, 189, 248, 0.1)";
    mctx.lineWidth = 1;
    for (let i = 1; i < 4; i += 1) {
      mctx.beginPath();
      mctx.moveTo((mw * i) / 4, 0);
      mctx.lineTo((mw * i) / 4, mh);
      mctx.moveTo(0, (mh * i) / 4);
      mctx.lineTo(mw, (mh * i) / 4);
      mctx.stroke();
    }

    // Ore blotches
    mctx.fillStyle = "rgba(250, 204, 21, 0.25)";
    [
      [31, 77],
      [69, 77],
      [50, 47],
      [25, 24],
      [49, 18],
      [73, 19],
      [90, 27],
    ].forEach(([ox, oy]) => {
      mctx.beginPath();
      mctx.arc((ox / 100) * mw, (oy / 100) * mh, 4.5, 0, Math.PI * 2);
      mctx.fill();
    });

    // Buildings
    for (const b of simModel.buildings.values()) {
      const bx = (b.x / simModel.mapW) * mw;
      const by = (b.y / simModel.mapH) * mh;
      mctx.fillStyle = b.color;
      const s = b.category === "conyard" ? 5 : 3.5;
      mctx.fillRect(bx - s * 0.5, by - s * 0.5, s, s);
    }

    // Units
    for (const u of simModel.units.values()) {
      const ux = (u.x / simModel.mapW) * mw;
      const uy = (u.y / simModel.mapH) * mh;
      mctx.fillStyle = u.is_self ? "#f87171" : u.color;
      mctx.fillRect(ux - 1.5, uy - 1.5, 3, 3);
    }

    // Active combat ping & Director viewport box
    const dx = (simModel.directorX / simModel.mapW) * mw;
    const dy = (simModel.directorY / simModel.mapH) * mh;

    if (simModel.engagementActive) {
      const pingR = 4 + ((nowSec * 18) % 16);
      mctx.strokeStyle = `rgba(239, 68, 68, ${Math.max(0, 1 - pingR / 20)})`;
      mctx.lineWidth = 1.4;
      mctx.beginPath();
      mctx.arc(dx, dy, pingR, 0, Math.PI * 2);
      mctx.stroke();
    }

    mctx.strokeStyle = "rgba(255, 255, 255, 0.85)";
    mctx.lineWidth = 1.2;
    mctx.strokeRect(dx - 16, dy - 12, 32, 24);

    // Subtle radar scanline
    const scanY = (nowSec * 28) % mh;
    const scanGrad = mctx.createLinearGradient(0, scanY - 12, 0, scanY + 2);
    scanGrad.addColorStop(0, "rgba(56, 189, 248, 0)");
    scanGrad.addColorStop(1, "rgba(56, 189, 248, 0.16)");
    mctx.fillStyle = scanGrad;
    mctx.fillRect(0, scanY - 12, mw, 14);
  }

  let lastFrameTs = performance.now();

  function renderFrame(nowMs) {
    window.requestAnimationFrame(renderFrame);
    if (OVERLAY_MODE) return;
    if (appState && appState.adapter_mode === "ra2_web") return;
    if (!el.canvas) return;

    const dt = Math.min(0.05, Math.max(0.001, (nowMs - lastFrameTs) / 1000));
    lastFrameTs = nowMs;
    const nowSec = nowMs / 1000;

    if (!viewWidth || !viewHeight) {
      resizeCanvases();
    }
    if (!viewWidth || !viewHeight) return;

    // Smoothly interpolate unit positions & angles at 60fps
    const lerpFactor = Math.min(1, dt * 11);
    for (const u of simModel.units.values()) {
      u.x += (u.tx - u.x) * lerpFactor;
      u.y += (u.ty - u.y) * lerpFactor;
      let diff = u.targetAngle - u.angle;
      while (diff > Math.PI) diff -= Math.PI * 2;
      while (diff < -Math.PI) diff += Math.PI * 2;
      u.angle += diff * Math.min(1, dt * 10);
    }

    // Smooth Auto-Director reticle motion
    simModel.directorX += (simModel.targetDirectorX - simModel.directorX) * Math.min(1, dt * 4.5);
    simModel.directorY += (simModel.targetDirectorY - simModel.directorY) * Math.min(1, dt * 4.5);

    const ctx = el.canvas.getContext("2d");
    ctx.save();
    ctx.scale(viewDpr, viewDpr);

    // 1. Draw pre-rendered terrain
    if (terrainCanvas) {
      ctx.drawImage(terrainCanvas, 0, 0, viewWidth, viewHeight);
    } else {
      ctx.fillStyle = "#111b15";
      ctx.fillRect(0, 0, viewWidth, viewHeight);
    }

    // 2. Buildings
    for (const b of simModel.buildings.values()) {
      drawBuilding(ctx, b, nowSec);
    }

    // 3. Ground units first, then airborne units on top
    const airUnits = [];
    for (const u of simModel.units.values()) {
      if (u.category === "air" || u.code === "ROCK") {
        airUnits.push(u);
      } else {
        drawUnit(ctx, u, nowSec);
      }
    }

    // 4. Projectiles
    for (let i = simModel.projectiles.length - 1; i >= 0; i -= 1) {
      const p = simModel.projectiles[i];
      p.age += dt;
      if (p.age >= p.ttl) {
        simModel.projectiles.splice(i, 1);
      } else {
        drawProjectile(ctx, p);
      }
    }

    // 5. Airborne units above ground combat
    for (let i = 0; i < airUnits.length; i += 1) {
      drawUnit(ctx, airUnits[i], nowSec);
    }

    // 6. Explosion rings, sparks & smoke particles
    for (let i = simModel.particles.length - 1; i >= 0; i -= 1) {
      const pt = simModel.particles[i];
      pt.life -= dt;
      if (pt.life <= 0) {
        simModel.particles.splice(i, 1);
        continue;
      }
      const ratio = pt.life / pt.maxLife;
      const sp = worldToScreen(pt.x, pt.y);
      ctx.save();
      if (pt.kind === "ring") {
        const curR = ((1 - ratio) * pt.maxR * mapRect.w) / 100;
        ctx.strokeStyle = pt.color;
        ctx.globalAlpha = ratio * 0.85;
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, curR, 0, Math.PI * 2);
        ctx.stroke();
      } else {
        pt.x += pt.vx * dt;
        pt.y += pt.vy * dt;
        pt.vx *= 0.94;
        pt.vy *= 0.94;
        ctx.fillStyle = pt.color;
        ctx.globalAlpha = ratio * (pt.kind === "smoke" ? 0.45 : 0.9);
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, Math.max(1.2, (pt.r * mapRect.w) / 100), 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    // 7. Auto-Director focus reticle
    drawDirectorReticle(ctx, nowSec);

    ctx.restore();

    // 8. Tactical Radar Minimap
    drawMinimap(nowSec);
  }

  /* ==========================================================================
     9. Boot Sequence
     ========================================================================== */

  function boot() {
    applyBroadcastMode(broadcastMode, false);
    applyCinemaMode(cinemaMode, false);
    applyTtsState(ttsEnabled, false);
    applyStaticI18n();
    wireEvents();

    if (!OVERLAY_MODE) {
      resizeCanvases();
      window.addEventListener("resize", resizeCanvases);
      window.requestAnimationFrame(renderFrame);
    }

    bootstrapState();
    connectWebSocket();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }

  // Expose minimal read-only helper for diagnostics if needed
  window.__aiCarryEscapeHtml = escapeHtml;
})();
