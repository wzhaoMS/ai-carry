import { Bot } from './Bot';
import { BotContext } from './BotContext';
import { GameApi } from '../api/GameApi';
import { ActionsApi } from '../api/ActionsApi';
import { ProductionApi } from '../api/ProductionApi';
import { ApiEventType } from '../api/EventsApi';
import { OrderType } from '../order/OrderType';
import { QueueType, QueueStatus } from '../player/production/ProductionQueue';
import { ObjectType } from '../../engine/type/ObjectType';
import { TheaterType } from '../../engine/TheaterType';
import { FactoryType } from '../rules/TechnoRules';
import { SpeedType } from '../type/SpeedType';
import { BotRegistry } from '../ai/thirdpartbot/BotRegistry';
import type { UnitData } from '../api/interface/UnitData';
import type { PlayerData } from '../api/interface/PlayerData';
import type { ThirdPartyBotInterface } from '../ai/thirdpartbot/ThirdPartyBotInterface';
import type { AiCarryIntent } from './AiCarryOverlay';
import { getAiCarryRound } from './AiCarryDemoHooks';

/**
 * AI Carry (AI 代打) Bridge Bot for huangkaoya/ts-redalert2 (GPL-3.0).
 *
 * Streams fog-safe structured battlefield telemetry over WebSocket to the local
 * AI Carry dual-loop controller (ws://127.0.0.1:8790/ws/engine) and executes
 * returned ActionsApi / ProductionApi orders in real time.
 *
 * If the AI Carry backend is offline, falls back cleanly to MCV deployment,
 * faction build-order progression, auto-placement, and local combat defense
 * without interrupting or crashing the simulation loop.
 */

export const AI_CARRY_BOT_ID = 'ai-carry';
export const AI_CARRY_DISPLAY_NAME = 'AI Carry (AI 代打)';

interface BridgeCommand {
    kind: string;
    unit_ids?: number[];
    order?: string;
    target_id?: number;
    target_x?: number;
    target_y?: number;
    item_code?: string;
    quantity?: number;
    match_number?: number;
    payload?: Record<string, unknown>;
}

interface BridgeEvent {
    type: ApiEventType;
    target?: number | string;
    prevOwnerName?: string;
    newOwnerName?: string;
    attackerInfo?: {
        playerName: string;
        objId?: string | number;
        weaponName?: string;
    };
}

interface NormalizedTile {
    rx: number;
    ry: number;
}

interface HarvesterTracker {
    rx: number;
    ry: number;
    lastMoveTick: number;
    lastOreTotal: number;
    lastOreChangeTick: number;
    lastOrderTick: number;
    retryCount: number;
}

const DEFAULT_WS_URL = 'ws://127.0.0.1:8790/ws/engine';
const STATE_PUSH_INTERVAL_TICKS = 10; // ~0.67s at 15 ticks/sec
const BASE_MAINTENANCE_INTERVAL_TICKS = 10;
const UNIT_PRODUCTION_INTERVAL_TICKS = 10;
const COMBAT_MICRO_INTERVAL_TICKS = 12;
const HARVESTER_CHECK_INTERVAL_TICKS = 30; // Track every ~2s (detects >=120-tick stalls cleanly)
const HARVESTER_STALL_TICKS = 120; // ~8s without >1 tile move or ore delta
const HARVESTER_IDLE_NUDGE_TICKS = 90; // ~6s when explicitly idle
const HARVESTER_ORDER_COOLDOWN_TICKS = 90;
const PLACEMENT_FAILURE_CANCEL_THRESHOLD = 15;
const RECONNECT_COOLDOWN_MS = 4000;
const MAX_PENDING_COMMANDS = 128;
const PHASE1_REQUIRED_TANKS = 4;
const STRIKE_WAVE_MIN_ARMOR = 3;
const KITE_HP_RATIO = 0.30;
const KITE_COOLDOWN_TICKS = 36;
const SPAWN_OWN_EXCLUDE_RADIUS = 22;
const SPAWN_CLEAR_VISIT_RADIUS = 14;
const SPAWN_CLEAR_ENEMY_RADIUS = 18;
const FAST_SCOUT_FALLBACK_TICK = 150;

const ALLIED_COUNTRIES = new Set([
    'americans',
    'british',
    'french',
    'germans',
    'koreans',
    'alliance',
]);

const CORE_BUILD_ORDER_SOVIET = ['NAPOWR', 'NAREFN', 'NAHAND', 'NAWEAP'];
const TECH_BUILD_ORDER_SOVIET = ['NARADR', 'NATECH'];
const CORE_BUILD_ORDER_ALLIED = ['GAPOWR', 'GAREFN', 'GAPILE', 'GAWEAP'];
const TECH_BUILD_ORDER_ALLIED = ['GAAIRC', 'AMRADR', 'GATECH'];
const KITEABLE_ARMOR_CODES = new Set(['HTNK', 'APOC', 'MTNK', 'MGTK', 'SREF', 'TNKD']);

const COUNTRY_ZH: Record<string, string> = {
    Americans: '美国',
    Alliance: '韩国',
    Koreans: '韩国',
    French: '法国',
    Germans: '德国',
    British: '英国',
    Africans: '利比亚',
    Arabs: '伊拉克',
    Confederation: '古巴',
    Russians: '苏俄',
    YuriCountry: '尤里',
};

const COUNTRY_EN: Record<string, string> = {
    Americans: 'USA',
    Alliance: 'Korea',
    Koreans: 'Korea',
    French: 'France',
    Germans: 'Germany',
    British: 'UK',
    Africans: 'Libya',
    Arabs: 'Iraq',
    Confederation: 'Cuba',
    Russians: 'Soviet',
    YuriCountry: 'Yuri',
};

const PLAYER_PALETTE: Array<{ zh: string; en: string; hex: string; rgb: [number, number, number] }> = [
    { zh: '红', en: 'Red', hex: '#ef4444', rgb: [239, 68, 68] },
    { zh: '蓝', en: 'Blue', hex: '#3b82f6', rgb: [59, 130, 246] },
    { zh: '绿', en: 'Green', hex: '#22c55e', rgb: [34, 197, 94] },
    { zh: '黄', en: 'Gold', hex: '#eab308', rgb: [234, 179, 8] },
    { zh: '紫', en: 'Purple', hex: '#a855f7', rgb: [168, 85, 247] },
    { zh: '青', en: 'Cyan', hex: '#06b6d4', rgb: [6, 182, 212] },
    { zh: '橙', en: 'Orange', hex: '#f97316', rgb: [249, 115, 22] },
    { zh: '粉', en: 'Pink', hex: '#ec4899', rgb: [236, 72, 153] },
];

const UNIT_ZH: Record<string, string> = {
    APOC: '天启坦克',
    HTNK: '犀牛坦克',
    HTK: '防空履带车',
    FLAK: '防空履带车',
    V3: 'V3 火箭发射车',
    HARV: '武装采矿车',
    DRON: '恐怖机器人',
    ZEP: '基洛夫空艇',
    DTRUCK: '自爆卡车',
    MTNK: '灰熊坦克',
    MGTK: '幻影坦克',
    MIRG: '幻影坦克',
    SREF: '光棱坦克',
    FV: '多功能步兵车',
    JUMPJET: '火箭飞行兵',
    ROCK: '火箭飞行兵',
    CMIN: '超时空采矿车',
    ORCA: '入侵者战机',
    BEAG: '黑鹰战机',
    SHAD: '夜鹰直升机',
    TNKD: '坦克杀手',
    E1: '美国大兵',
    E2: '动员兵',
    SHK: '磁暴步兵',
    FLAKT: '防空步兵',
    DESO: '辐射工兵',
    TANY: '谭雅',
    DOG: '苏军警犬',
    ADOG: '盟军警犬',
    ENGINEER: '工程师',
    SENGINEER: '苏军工程师',
    SPY: '间谍',
    MCV: '基地车',
    SMCV: '苏军基地车',
    AMCV: '盟军基地车',
};

const BUILDING_ZH: Record<string, string> = {
    NACNST: '苏军建造厂',
    GACNST: '盟军建造厂',
    NAPOWR: '磁能反应炉',
    NANRCT: '核子反应炉',
    GAPOWR: '盟军发电厂',
    NAREFN: '苏军矿石精炼厂',
    GAREFN: '盟军矿石精炼厂',
    NAHAND: '苏军兵营',
    GAPILE: '盟军兵营',
    NAWEAP: '苏军战车工厂',
    GAWEAP: '盟军战车工厂',
    NARADR: '苏军雷达',
    GAAIRC: '空指部',
    AMRADR: '空指部',
    NATECH: '苏军作战实验室',
    GATECH: '盟军作战实验室',
    NADEPT: '苏军维修厂',
    GADEPT: '盟军维修厂',
    TESLA: '磁暴线圈',
    ATESLA: '光棱塔',
    PRISM: '光棱塔',
    NASAM: '爱国者导弹',
    PATRIOT: '爱国者导弹',
    NAFLAK: '防空炮',
    NALASR: '哨戒炮',
    GAPILL: '机枪碉堡',
    NAIRON: '铁幕装置',
    NAMISL: '核弹发射井',
    GACSPH: '超时空传送仪',
    GAWEAT: '闪电风暴',
};

const CODE_EN: Record<string, string> = {
    APOC: 'Apocalypse Tank',
    HTNK: 'Rhino Tank',
    HTK: 'Flak Track',
    FLAK: 'Flak Track',
    V3: 'V3 Launcher',
    HARV: 'War Miner',
    DRON: 'Terror Drone',
    ZEP: 'Kirov Airship',
    MTNK: 'Grizzly Tank',
    MGTK: 'Mirage Tank',
    SREF: 'Prism Tank',
    FV: 'IFV',
    JUMPJET: 'Rocketeer',
    ROCK: 'Rocketeer',
    CMIN: 'Chrono Miner',
    E1: 'GI',
    E2: 'Conscript',
    SHK: 'Tesla Trooper',
    FLAKT: 'Flak Trooper',
    DESO: 'Desolator',
    DOG: 'Attack Dog',
    ADOG: 'Attack Dog',
    SMCV: 'Soviet MCV',
    AMCV: 'Allied MCV',
    MCV: 'MCV',
    NACNST: 'Construction Yard',
    GACNST: 'Construction Yard',
    NAPOWR: 'Tesla Reactor',
    NANRCT: 'Nuclear Reactor',
    GAPOWR: 'Power Plant',
    NAREFN: 'Ore Refinery',
    GAREFN: 'Ore Refinery',
    NAHAND: 'Barracks',
    GAPILE: 'Barracks',
    NAWEAP: 'War Factory',
    GAWEAP: 'War Factory',
    NARADR: 'Radar Tower',
    GAAIRC: 'Airforce Command',
    AMRADR: 'Airforce Command',
    NATECH: 'Battle Lab',
    GATECH: 'Battle Lab',
    TESLA: 'Tesla Coil',
    ATESLA: 'Prism Tower',
    PRISM: 'Prism Tower',
    NALASR: 'Sentry Gun',
    GAPILL: 'Pillbox',
};

const THEATER_NAMES: Record<number, string> = {
    [TheaterType.Temperate]: 'Temperate',
    [TheaterType.Urban]: 'Urban',
    [TheaterType.Snow]: 'Snow',
    [TheaterType.Lunar]: 'Lunar',
    [TheaterType.Desert]: 'Desert',
    [TheaterType.NewUrban]: 'NewUrban',
};

export function resolveAiCarryWsUrl(): string {
    if (typeof window !== 'undefined' && window.location?.search) {
        try {
            const params = new URLSearchParams(window.location.search);
            const custom = params.get('aicarry_ws');
            if (custom && (custom.startsWith('ws://') || custom.startsWith('wss://'))) {
                return custom;
            }
        } catch {
            // Ignore malformed URL query
        }
    }
    return DEFAULT_WS_URL;
}

export function shouldUseAiCarryQuery(): boolean {
    if (typeof window === 'undefined' || !window.location?.search) {
        return false;
    }
    try {
        const flag = (new URLSearchParams(window.location.search).get('aicarry') || '').toLowerCase();
        return flag === '1' || flag === 'true' || flag === 'yes';
    } catch {
        return false;
    }
}

function isObjectType(rawType: unknown, expected: ObjectType): boolean {
    return (rawType as unknown as ObjectType) === expected;
}

export class AiCarryBot extends Bot {
    private ws?: WebSocket;
    private wsUrl: string;
    private lastReconnectAt = 0;
    private pendingCommands: BridgeCommand[] = [];
    private ownLosses = 0;
    private enemyLosses = 0;
    private matchNumber = getAiCarryRound();
    private lastDeployTick = -9999;
    private deployAttempts = 0;
    private ownObjectIds = new Set<number>();
    private knownObjectOwners = new Map<number, string>();
    private knownPlayerNames: string[] = [];
    private knownCombatantMeta = new Map<
        string,
        {
            countryName: string;
            isAi: boolean;
            color: { zh: string; en: string; hex: string };
        }
    >();
    private playerLosses = new Map<string, number>();
    private playerKills = new Map<string, number>();
    private harvesterTrackers = new Map<number, HarvesterTracker>();
    private placementFailures = new Map<string, number>();
    private kiteCooldownByUnit = new Map<number, number>();
    private clearedSpawns = new Set<string>();
    private scoutUnitId?: number;
    private lastScoutOrderTick = -9999;
    private lastScoutTargetKey = '';
    private lastSquadScoutTileKey = '';
    private lastSquadScoutOrderTick = -9999;
    private lastSquadScoutCount = 0;
    private currentSweepTileKey = '';
    private currentSweepTileSinceTick = 0;
    private lastGameApi?: GameApi;
    private finalMatchOverPushed = false;
    private lastPlaceAttemptTick = -9999;
    private lastStructureQueueTick = -9999;
    private lastVehicleQueueTick = -9999;
    private lastInfantryQueueTick = -9999;
    private lastDefenseQueueTick = -9999;
    private lastBackendCombatOrderTick = -9999;
    private tanksQueuedTotal = 0;
    private infantryQueuedTotal = 0;
    private activeTactic = 'frontline_focus';
    private readonly standaloneRival: boolean;

    constructor(
        name: string,
        country: string,
        wsUrl: string = resolveAiCarryWsUrl(),
        standaloneRival: boolean = false,
    ) {
        super(name, country);
        this.wsUrl = wsUrl;
        this.standaloneRival = standaloneRival;
        this.matchNumber = getAiCarryRound();
    }

    private emitIntent(intent: AiCarryIntent): void {
        if (this.standaloneRival) return;
        try {
            if (typeof window !== 'undefined' && typeof (window as any).__aiCarryEmitIntent === 'function') {
                (window as any).__aiCarryEmitIntent(intent);
            }
        } catch {
            // Overlay is strictly optional and must never disrupt ticks
        }
    }

    private labelCodeZh(code: string): string {
        const up = code.toUpperCase();
        return UNIT_ZH[up] ?? BUILDING_ZH[up] ?? up;
    }

    private labelCodeEn(code: string): string {
        const up = code.toUpperCase();
        return CODE_EN[up] ?? up;
    }

    private getTypedActions(): ActionsApi | undefined {
        return this.actionsApi as ActionsApi | undefined;
    }

    private getTypedProduction(): ProductionApi | undefined {
        return this.productionApi as ProductionApi | undefined;
    }

    private isAllied(): boolean {
        return ALLIED_COUNTRIES.has((this.country || '').toLowerCase());
    }

    override onGameInit(gameApi: GameApi): void {
        this.lastGameApi = gameApi;
        this.connectBridge();
    }

    override onGameStart(gameApi: GameApi): void {
        this.lastGameApi = gameApi;
        this.matchNumber = Math.max(this.matchNumber, getAiCarryRound());
        this.finalMatchOverPushed = false;
        this.knownPlayerNames = [];
        this.knownCombatantMeta.clear();
        this.ownLosses = 0;
        this.enemyLosses = 0;
        this.deployAttempts = 0;
        this.lastDeployTick = -9999;
        this.lastPlaceAttemptTick = -9999;
        this.lastStructureQueueTick = -9999;
        this.lastVehicleQueueTick = -9999;
        this.lastInfantryQueueTick = -9999;
        this.lastDefenseQueueTick = -9999;
        this.lastBackendCombatOrderTick = -9999;
        this.lastScoutOrderTick = -9999;
        this.lastScoutTargetKey = '';
        this.scoutUnitId = undefined;
        this.lastSquadScoutTileKey = '';
        this.lastSquadScoutOrderTick = -9999;
        this.lastSquadScoutCount = 0;
        this.currentSweepTileKey = '';
        this.currentSweepTileSinceTick = 0;
        this.tanksQueuedTotal = 0;
        this.infantryQueuedTotal = 0;
        this.pendingCommands.length = 0;
        this.ownObjectIds.clear();
        this.knownObjectOwners.clear();
        this.playerLosses.clear();
        this.playerKills.clear();
        this.harvesterTrackers.clear();
        this.placementFailures.clear();
        this.kiteCooldownByUnit.clear();
        this.clearedSpawns.clear();
        if (!this.standaloneRival && typeof window !== 'undefined') {
            (window as any).__aiCarryActiveBot = this;
        }
        this.syncOwnedIdCache(gameApi);
        if (!this.standaloneRival) {
            this.connectBridge();
            this.pushSnapshot(gameApi);
        }
    }

    override onGameEvent(event: BridgeEvent, gameApi?: GameApi): void {
        if (!event) return;
        const targetId = Number(event.target);
        if (!Number.isFinite(targetId)) return;

        if (event.type === ApiEventType.ObjectSpawn) {
            try {
                const obj = gameApi?.getGameObjectData(targetId);
                if (obj?.owner === this.name) {
                    this.ownObjectIds.add(targetId);
                    this.knownObjectOwners.set(targetId, this.name);
                }
            } catch {
                // Ignore transient spawn lookup errors
            }
            return;
        }

        if (event.type === ApiEventType.ObjectOwnerChange) {
            if (event.newOwnerName === this.name) {
                this.ownObjectIds.add(targetId);
            } else {
                this.ownObjectIds.delete(targetId);
            }
            if (event.newOwnerName) {
                this.knownObjectOwners.set(targetId, event.newOwnerName);
            }
            return;
        }

        if (event.type === ApiEventType.ObjectDestroy) {
            const attacker = event.attackerInfo?.playerName;
            const wasOwn = this.ownObjectIds.has(targetId);
            const prevOwner = this.knownObjectOwners.get(targetId);

            if (wasOwn) {
                this.ownLosses += 1;
                this.ownObjectIds.delete(targetId);
                this.knownObjectOwners.delete(targetId);
                this.playerLosses.set(this.name, (this.playerLosses.get(this.name) ?? 0) + 1);
                if (attacker && attacker !== this.name) {
                    this.playerKills.set(attacker, (this.playerKills.get(attacker) ?? 0) + 1);
                }
            } else if (attacker === this.name || (prevOwner && prevOwner !== this.name)) {
                this.enemyLosses += 1;
                this.knownObjectOwners.delete(targetId);
                if (prevOwner) {
                    this.playerLosses.set(prevOwner, (this.playerLosses.get(prevOwner) ?? 0) + 1);
                }
                if (attacker) {
                    this.playerKills.set(attacker, (this.playerKills.get(attacker) ?? 0) + 1);
                }
            }
        }
    }

    override onGameTick(gameApi: GameApi): void {
        if (!gameApi) return;
        this.lastGameApi = gameApi;
        const actions = this.getTypedActions();
        const production = this.getTypedProduction();
        const tick = gameApi.getCurrentTick();

        // 1. Base maintenance (instant MCV deploy, compact auto-placement, strict tank-first build order)
        if (actions && (tick % BASE_MAINTENANCE_INTERVAL_TICKS === 0 || tick <= 20)) {
            this.ensureMcvDeployed(gameApi, actions, tick);
            if (production) {
                this.placeReadyBuildings(gameApi, actions, production, tick);
                this.ensureBaseProgression(gameApi, actions, production, tick);
            }
        }

        // 2. Non-stop parallel dual-queue production (Vehicles + Infantry + Phase-2 Defense)
        if (actions && production && tick % UNIT_PRODUCTION_INTERVAL_TICKS === 0) {
            this.ensureActiveUnitProduction(gameApi, actions, production, tick);
        }

        // 3. Execute commands received from AI Carry backend (War Room + DeepSeek directives)
        if (actions && this.pendingCommands.length > 0) {
            const batch = this.pendingCommands.splice(0, 24);
            const ownAliveIds = new Set<number>(gameApi.getVisibleUnits(this.name, 'self'));
            for (const cmd of batch) {
                this.executeBridgeCommand(cmd, gameApi, actions, production, ownAliveIds, tick);
            }
        }

        // 4. Pro combat micro: always run <30% HP tank kiting; drive full focus-fire & strike waves when offline or between WS frames
        if (actions && tick > 0 && tick % COMBAT_MICRO_INTERVAL_TICKS === 0) {
            const backendActive =
                !this.standaloneRival &&
                Boolean(this.ws && this.ws.readyState === WebSocket.OPEN) &&
                tick - this.lastBackendCombatOrderTick < 30;
            this.runProCombatMicro(gameApi, actions, tick, backendActive);
        }

        // 5. Harvester anti-stall watchdog (recovers idle/stuck HARV/CMIN so economy never stalls)
        if (actions && tick > 0 && tick % HARVESTER_CHECK_INTERVAL_TICKS === 0) {
            this.maintainHarvesters(gameApi, actions, tick);
        }

        // 6. Push fog-safe state snapshot to War Room (scale interval cleanly at 5x-10x speed)
        if (!this.standaloneRival) {
            const speedVal = Number((gameApi as any)?.game?.speed?.value ?? 1);
            const pushEvery = speedVal >= 7 ? 24 : speedVal >= 4 ? 15 : STATE_PUSH_INTERVAL_TICKS;
            if (tick % pushEvery === 0) {
                this.connectBridge();
                if (this.ws && this.ws.readyState === WebSocket.OPEN) {
                    this.pushSnapshot(gameApi);
                }
            }
        }
    }

    pushMatchOverSnapshot(isVictory?: boolean, roundOverride?: number): void {
        if (!this.lastGameApi) return;
        if (typeof roundOverride === 'number' && Number.isFinite(roundOverride) && roundOverride >= 1) {
            this.matchNumber = Math.floor(roundOverride);
        }
        if (this.finalMatchOverPushed) return;
        this.pushSnapshot(this.lastGameApi, { forceMatchOver: true, forceVictory: isVictory });
    }

    dispose(): void {
        if (typeof window !== 'undefined' && (window as any).__aiCarryActiveBot === this) {
            (window as any).__aiCarryActiveBot = undefined;
        }
        if (this.ws) {
            try {
                this.ws.close();
            } catch {
                // Ignore close errors
            }
            this.ws = undefined;
        }
    }

    private connectBridge(): void {
        if (this.standaloneRival) return;
        if (typeof WebSocket === 'undefined') return;
        if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
            return;
        }
        const now = Date.now();
        if (now - this.lastReconnectAt < RECONNECT_COOLDOWN_MS) return;
        this.lastReconnectAt = now;

        try {
            const sock = new WebSocket(this.wsUrl);
            sock.onopen = () => {
                sock.send(
                    JSON.stringify({
                        type: 'hello',
                        bot: this.name,
                        country: this.country,
                        bot_id: AI_CARRY_BOT_ID,
                    }),
                );
            };
            sock.onmessage = (ev) => {
                try {
                    const msg = JSON.parse(String(ev.data || '{}'));
                    if (typeof msg.tactic === 'string') {
                        this.activeTactic = msg.tactic;
                    }
                    if (msg.type === 'commands' && Array.isArray(msg.commands)) {
                        this.pendingCommands.push(...msg.commands);
                        if (this.pendingCommands.length > MAX_PENDING_COMMANDS) {
                            this.pendingCommands.splice(0, this.pendingCommands.length - MAX_PENDING_COMMANDS);
                        }
                    }
                } catch {
                    // Ignore malformed frames
                }
            };
            sock.onerror = () => {
                // Silent fallback: match continues with local autopilot if backend is offline
            };
            sock.onclose = () => {
                if (this.ws === sock) {
                    this.ws = undefined;
                }
            };
            this.ws = sock;
        } catch {
            // Ignore WebSocket initialization errors in headless runtimes
        }
    }

    private syncOwnedIdCache(gameApi: GameApi): void {
        try {
            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            this.ownObjectIds.clear();
            for (const id of ownIds) {
                this.ownObjectIds.add(id);
                this.knownObjectOwners.set(id, this.name);
            }
        } catch {
            // Safe ignore
        }
    }

    private ensureMcvDeployed(gameApi: GameApi, actions: ActionsApi, tick: number): void {
        try {
            const conYards = gameApi.getVisibleUnits(this.name, 'self', (r: any) => Boolean(r?.constructionYard));
            if (conYards.length > 0) {
                this.deployAttempts = 0;
                return;
            }
            if (tick < this.lastDeployTick + 25) {
                return;
            }
            const baseUnits: string[] = gameApi.getGeneralRules()?.baseUnit ?? ['AMCV', 'SMCV', 'MCV'];
            const mcvs = gameApi.getVisibleUnits(
                this.name,
                'self',
                (r: any) => Boolean(r?.deploysInto) && baseUnits.includes(r.name),
            );
            if (mcvs.length === 0) return;

            const mcvId = mcvs[0];
            this.lastDeployTick = tick;
            this.deployAttempts += 1;

            if (this.deployAttempts <= 4) {
                const mcvData = gameApi.getUnitData(mcvId);
                actions.orderUnits([mcvId], OrderType.DeploySelected);
                this.emitIntent({
                    kind: 'deploy',
                    labelZh: '展开基地车 · 建立主基地',
                    labelEn: 'Deploy MCV · Establish Base',
                    subZh: '苏俄快攻开局',
                    subEn: 'Soviet Fast Blitz Opening',
                    targetTile: mcvData?.tile
                        ? { rx: Number(mcvData.tile.rx), ry: Number(mcvData.tile.ry) }
                        : undefined,
                    priority: 'high',
                });
                return;
            }

            // Deploy blocked at spawn tile: relocate MCV to nearest clear buildable tile
            const mcvData = gameApi.getUnitData(mcvId);
            const deploysInto: string | undefined = mcvData?.rules?.deploysInto;
            if (mcvData?.tile && deploysInto) {
                const cx = Number(mcvData.tile.rx);
                const cy = Number(mcvData.tile.ry);
                for (let radius = 2; radius <= 10; radius++) {
                    for (let dx = -radius; dx <= radius; dx++) {
                        for (let dy = -radius; dy <= radius; dy++) {
                            if (Math.abs(dx) !== radius && Math.abs(dy) !== radius) continue;
                            const tx = cx + dx;
                            const ty = cy + dy;
                            if (!gameApi.mapApi.getTile(tx, ty)) continue;
                            if (gameApi.canPlaceBuilding(this.name, deploysInto, { rx: tx, ry: ty })) {
                                actions.orderUnits([mcvId], OrderType.Move, tx, ty);
                                this.deployAttempts = 0;
                                return;
                            }
                        }
                    }
                }
            }
            actions.orderUnits([mcvId], OrderType.Scatter);
            this.deployAttempts = 0;
        } catch {
            // Never throw inside game tick
        }
    }

    private placeReadyBuildings(
        gameApi: GameApi,
        actions: ActionsApi,
        production: ProductionApi,
        tick: number = gameApi.getCurrentTick(),
    ): boolean {
        if (tick === this.lastPlaceAttemptTick) {
            return false;
        }
        let placedAny = false;
        const buildQueues = [QueueType.Structures, QueueType.Armory];
        for (const qType of buildQueues) {
            try {
                const q = production.getQueueData(qType);
                if (q.status === QueueStatus.OnHold) {
                    actions.resumeProduction(qType);
                }
                if (q.status === QueueStatus.Ready && q.items.length > 0) {
                    const readyName = q.items[0]?.rules?.name;
                    if (typeof readyName === 'string' && readyName.length > 0) {
                        this.lastPlaceAttemptTick = tick;
                        const placed = this.placeBuildingNearAnchor(gameApi, actions, readyName);
                        if (placed) {
                            this.placementFailures.delete(readyName);
                            placedAny = true;
                        } else {
                            const failures = (this.placementFailures.get(readyName) ?? 0) + 1;
                            if (failures >= PLACEMENT_FAILURE_CANCEL_THRESHOLD) {
                                actions.unqueueFromProduction(qType, readyName, ObjectType.Building, 1);
                                this.placementFailures.delete(readyName);
                            } else {
                                this.placementFailures.set(readyName, failures);
                            }
                        }
                    }
                }
            } catch {
                // Skip unavailable queues (e.g. before ConYard exists)
            }
        }
        return placedAny;
    }

    private placeBuildingNearAnchor(
        gameApi: GameApi,
        actions: ActionsApi,
        buildingType: string,
        preferredTile?: NormalizedTile,
    ): boolean {
        try {
            let conYardTile: NormalizedTile | undefined;
            const conYards = gameApi.getVisibleUnits(this.name, 'self', (r: any) => Boolean(r?.constructionYard));
            if (conYards.length > 0) {
                const cyData = gameApi.getUnitData(conYards[0]);
                if (cyData?.tile) {
                    conYardTile = { rx: Number(cyData.tile.rx), ry: Number(cyData.tile.ry) };
                }
            }

            let anchorX: number | undefined = preferredTile?.rx ?? conYardTile?.rx;
            let anchorY: number | undefined = preferredTile?.ry ?? conYardTile?.ry;
            if (anchorX === undefined || anchorY === undefined) return false;

            const emitPlaced = (tx: number, ty: number) => {
                const zh = this.labelCodeZh(buildingType);
                const en = this.labelCodeEn(buildingType);
                this.emitIntent({
                    kind: 'place',
                    labelZh: `放置建筑：${zh}`,
                    labelEn: `Place: ${en}`,
                    subZh: `坐标 (${tx}, ${ty})`,
                    subEn: `Tile (${tx}, ${ty})`,
                    fromTile: conYardTile,
                    targetTile: { rx: tx, ry: ty },
                    itemCode: buildingType.toUpperCase(),
                    priority: 'high',
                });
            };

            if (
                preferredTile &&
                anchorX > 0 &&
                anchorY > 0 &&
                gameApi.mapApi.getTile(anchorX, anchorY) &&
                gameApi.canPlaceBuilding(this.name, buildingType, { rx: anchorX, ry: anchorY })
            ) {
                actions.placeBuilding(buildingType, anchorX, anchorY);
                emitPlaced(anchorX, anchorY);
                return true;
            }

            const upperType = buildingType.toUpperCase();
            const isRefinery = upperType.endsWith('REFN');
            const isDefense =
                upperType === 'TESLA' ||
                upperType === 'ATESLA' ||
                upperType === 'PRISM' ||
                upperType === 'NALASR' ||
                upperType === 'GAPILL' ||
                upperType === 'NAFLAK' ||
                upperType === 'NASAM';

            const ownBuildings: Array<{ rx: number; ry: number; isKeyProducer: boolean }> = [];
            const ownBuildingIds = gameApi.getVisibleUnits(this.name, 'self', (r: any) =>
                isObjectType(r?.type, ObjectType.Building),
            );
            for (const bid of ownBuildingIds) {
                const bd = gameApi.getGameObjectData(bid);
                if (!bd?.tile) continue;
                const bCode = String(bd.name || '').toUpperCase();
                ownBuildings.push({
                    rx: Number(bd.tile.rx),
                    ry: Number(bd.tile.ry),
                    isKeyProducer:
                        bCode.endsWith('REFN') ||
                        bCode.endsWith('WEAP') ||
                        Boolean(bd.rules?.refinery),
                });
            }

            // Bias Refinery toward nearest ore, and Defense toward map center / front line; keep core base compact!
            let idealX = anchorX;
            let idealY = anchorY;
            if (isRefinery && !preferredTile) {
                const nearestOre = this.findNearestOreToPoint(gameApi, anchorX, anchorY);
                if (nearestOre) {
                    idealX = nearestOre.rx;
                    idealY = nearestOre.ry;
                }
            } else if (isDefense && !preferredTile) {
                const mapSize = gameApi.mapApi.getRealMapSize();
                const centerX = Number(mapSize?.width || 100) * 0.5;
                const centerY = Number(mapSize?.height || 100) * 0.5;
                const dx = centerX - anchorX;
                const dy = centerY - anchorY;
                const len = Math.max(1, Math.hypot(dx, dy));
                idealX = Math.round(anchorX + (dx / len) * 9);
                idealY = Math.round(anchorY + (dy / len) * 9);
            }

            let bestTile: NormalizedTile | undefined;
            let bestScore = Number.POSITIVE_INFINITY;

            // Search compact radii 2..10 first so Soviet base stays crisp and tight; expand to 16 only if blocked
            for (let radius = 2; radius <= 16; radius++) {
                for (let dx = -radius; dx <= radius; dx++) {
                    for (let dy = -radius; dy <= radius; dy++) {
                        if (Math.abs(dx) !== radius && Math.abs(dy) !== radius) continue;
                        const tx = anchorX + dx;
                        const ty = anchorY + dy;
                        if (tx <= 0 || ty <= 0 || !gameApi.mapApi.getTile(tx, ty)) continue;
                        try {
                            if (!gameApi.canPlaceBuilding(this.name, buildingType, { rx: tx, ry: ty })) {
                                continue;
                            }
                        } catch {
                            continue;
                        }
                        const distToIdeal = Math.hypot(tx - idealX, ty - idealY);
                        const distToBase = Math.hypot(tx - anchorX, ty - anchorY);
                        let crowding = 0;
                        for (const b of ownBuildings) {
                            const d = Math.hypot(tx - b.rx, ty - b.ry);
                            const threshold = b.isKeyProducer ? 4.5 : 3.2;
                            if (d < threshold) {
                                crowding += (threshold - d) * (b.isKeyProducer ? 1.25 : 0.65);
                            }
                        }
                        const score = distToIdeal + distToBase * (isRefinery || isDefense ? 0.3 : 0.65) + crowding;
                        if (score < bestScore) {
                            bestScore = score;
                            bestTile = { rx: tx, ry: ty };
                        }
                    }
                }
                if (bestTile && (radius >= 9 || (!isRefinery && !isDefense && bestScore <= radius + 2.2))) {
                    break;
                }
            }

            if (bestTile) {
                actions.placeBuilding(buildingType, bestTile.rx, bestTile.ry);
                emitPlaced(bestTile.rx, bestTile.ry);
                return true;
            }

            // If a backend-provided preferredTile was outside build adjacency, fall back to ConYard anchor
            if (preferredTile) {
                return this.placeBuildingNearAnchor(gameApi, actions, buildingType, undefined);
            }
        } catch {
            // Safe ignore
        }
        return false;
    }

    private hasBuilding(gameApi: GameApi, buildingKey: string): boolean {
        try {
            const key = buildingKey.trim().toLowerCase();
            const upperKey = key.toUpperCase();
            const ownBuildings = gameApi.getVisibleUnits(this.name, 'self', (r: any) =>
                isObjectType(r?.type, ObjectType.Building),
            );
            for (const id of ownBuildings) {
                const b = gameApi.getGameObjectData(id);
                if (!b) continue;
                const code = String(b.name || '').toUpperCase();
                if (key === 'factory' || key === 'warfactory') {
                    if (
                        code === 'NAWEAP' ||
                        code === 'GAWEAP' ||
                        (b.rules?.factory === FactoryType.UnitType && !b.rules?.naval)
                    ) {
                        return true;
                    }
                } else if (key === 'barracks') {
                    if (
                        code === 'NAHAND' ||
                        code === 'GAPILE' ||
                        b.rules?.factory === FactoryType.InfantryType
                    ) {
                        return true;
                    }
                } else if (key === 'refinery') {
                    if (code.endsWith('REFN') || Boolean(b.rules?.refinery)) {
                        return true;
                    }
                } else if (key === 'conyard') {
                    if (code.endsWith('CNST') || Boolean(b.rules?.constructionYard)) {
                        return true;
                    }
                } else if (code === upperKey) {
                    return true;
                }
            }
        } catch {
            // Safe ignore
        }
        return false;
    }

    private countOwnCombatUnits(gameApi: GameApi): number {
        let count = 0;
        try {
            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            for (const id of ownIds) {
                const u = gameApi.getUnitData(id);
                if (!u || isObjectType(u.type, ObjectType.Building)) continue;
                const code = String(u.name || '').toUpperCase();
                const cat = this.classifyUnit(code, u, gameApi);
                if (cat === 'harvester' || cat === 'support' || this.isBaseUnitRules(code, u.rules, gameApi)) {
                    continue;
                }
                count += 1;
            }
        } catch {
            // Safe ignore
        }
        return count;
    }

    private countOwnHarvesters(gameApi: GameApi): number {
        try {
            return gameApi.getVisibleUnits(this.name, 'self', (r: any) => {
                const code = String(r?.name || '').toUpperCase();
                return Boolean(r?.harvester) || code === 'HARV' || code === 'CMIN';
            }).length;
        } catch {
            return 0;
        }
    }

    private countQueuedHarvesters(production?: ProductionApi): number {
        if (!production) return 0;
        try {
            const q = production.getQueueData(QueueType.Vehicles);
            let queued = 0;
            for (const item of q?.items ?? []) {
                const code = String(item?.rules?.name || '').toUpperCase();
                if (code === 'HARV' || code === 'CMIN' || Boolean(item?.rules?.harvester)) {
                    queued += Math.max(1, Number(item?.quantity ?? 1));
                }
            }
            return queued;
        } catch {
            return 0;
        }
    }

    private getHarvesterCap(gameApi: GameApi): number {
        const owned = this.countOwnBuildingsByCode(gameApi);
        const refineries = (owned.get('NAREFN') ?? 0) + (owned.get('GAREFN') ?? 0);
        if (refineries <= 0) return 0;
        // Clean Harvester Cap: strictly <= 2 when refineries <= 1, <= 3 when refineries >= 2
        return refineries >= 2 ? 3 : 2;
    }

    private hasOwnScoutDog(gameApi: GameApi): boolean {
        try {
            return (
                gameApi.getVisibleUnits(this.name, 'self', (r: any) => {
                    const code = String(r?.name || '').toUpperCase();
                    return code === 'DOG' || code === 'ADOG';
                }).length > 0
            );
        } catch {
            return false;
        }
    }

    private countOwnBuildingsByCode(gameApi: GameApi): Map<string, number> {
        const counts = new Map<string, number>();
        try {
            const ownBuildings = gameApi.getVisibleUnits(this.name, 'self', (r: any) =>
                isObjectType(r?.type, ObjectType.Building),
            );
            for (const id of ownBuildings) {
                const b = gameApi.getGameObjectData(id);
                if (!b?.name) continue;
                const code = String(b.name).toUpperCase();
                counts.set(code, (counts.get(code) ?? 0) + 1);
            }
        } catch {
            // Safe ignore
        }
        return counts;
    }

    private countOwnForceBreakdown(gameApi: GameApi): {
        armorCount: number;
        infantryCount: number;
        totalCombat: number;
    } {
        let armorCount = 0;
        let infantryCount = 0;
        let totalCombat = 0;
        try {
            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            for (const id of ownIds) {
                const u = gameApi.getUnitData(id);
                if (!u || isObjectType(u.type, ObjectType.Building)) continue;
                const code = String(u.name || '').toUpperCase();
                const cat = this.classifyUnit(code, u, gameApi);
                if (cat === 'harvester' || cat === 'support' || this.isBaseUnitRules(code, u.rules, gameApi)) {
                    continue;
                }
                totalCombat += 1;
                if (cat === 'infantry') {
                    infantryCount += 1;
                } else {
                    armorCount += 1;
                }
            }
        } catch {
            // Safe ignore
        }
        return { armorCount, infantryCount, totalCombat };
    }

    private isPhase2Unlocked(gameApi: GameApi): boolean {
        if (!this.hasBuilding(gameApi, 'factory')) return false;
        const { armorCount } = this.countOwnForceBreakdown(gameApi);
        // Faster Phase 2 ramp: once our first 3-4 Rhino Tanks are rolling out, immediately unlock
        // 2nd Refinery -> 2nd War Factory -> Radar -> Battle Lab -> Apocalypse / V3 / Tesla!
        return (
            armorCount >= PHASE1_REQUIRED_TANKS ||
            (armorCount >= STRIKE_WAVE_MIN_ARMOR && this.tanksQueuedTotal >= PHASE1_REQUIRED_TANKS)
        );
    }

    private ensureBaseProgression(
        gameApi: GameApi,
        actions: ActionsApi,
        production: ProductionApi,
        tick: number,
    ): void {
        try {
            if (tick < this.lastStructureQueueTick + 15) return;
            const conYards = gameApi.getVisibleUnits(this.name, 'self', (r: any) => Boolean(r?.constructionYard));
            if (conYards.length === 0) return;

            const q = production.getQueueData(QueueType.Structures);
            if (q.status !== QueueStatus.Idle || q.items.length > 0) return;

            const playerData = gameApi.getPlayerData(this.name);
            const available = production.getAvailableObjects(QueueType.Structures);
            if (available.length === 0) return;

            const availableByName = new Map<string, any>();
            for (const rule of available) {
                if (rule?.name) {
                    availableByName.set(String(rule.name).toUpperCase(), rule);
                }
            }

            const ownedCounts = this.countOwnBuildingsByCode(gameApi);
            const queueStructure = (rule: any, subZh: string, subEn: string) => {
                actions.queueForProduction(QueueType.Structures, rule.name, ObjectType.Building, 1);
                this.lastStructureQueueTick = tick;
                const code = String(rule.name).toUpperCase();
                this.emitIntent({
                    kind: 'queue',
                    labelZh: `建造：${this.labelCodeZh(code)}`,
                    labelEn: `Build: ${this.labelCodeEn(code)}`,
                    subZh,
                    subEn,
                    itemCode: code,
                    queueHint: 'structures',
                    priority: 'normal',
                });
            };

            const refCode = this.isAllied() ? 'GAREFN' : 'NAREFN';
            const barCode = this.isAllied() ? 'GAPILE' : 'NAHAND';
            const weapCode = this.isAllied() ? 'GAWEAP' : 'NAWEAP';
            const powerCode = this.isAllied() ? 'GAPOWR' : 'NAPOWR';
            const nuclearCode = 'NANRCT';
            const phase2Ready = this.isPhase2Unlocked(gameApi);

            // Priority 1: Strict power guard — ONLY build power when low or below tight margin
            const hasFirstPower = (ownedCounts.get(powerCode) ?? 0) + (ownedCounts.get(nuclearCode) ?? 0) >= 1;
            const powerMargin = phase2Ready ? 50 : 30;
            const powerNeed =
                !hasFirstPower ||
                playerData.power.isLowPower ||
                playerData.power.total < playerData.power.drain + powerMargin;
            const powerCreditGate = playerData.power.isLowPower ? 50 : 200;
            if (powerNeed && playerData.credits >= powerCreditGate) {
                const useNuclear =
                    !this.isAllied() &&
                    availableByName.has(nuclearCode) &&
                    playerData.credits >= 1200 &&
                    hasFirstPower;
                const chosenPower = useNuclear ? availableByName.get(nuclearCode) : availableByName.get(powerCode);
                if (chosenPower) {
                    queueStructure(chosenPower, '维持满电生产速度', 'Keep full power output');
                    return;
                }
            }

            // Priority 2 (Phase 1 Opening): STRICT 1×Power -> 1×Refinery -> 1×Barracks -> 1×War Factory!
            const coreOrder = this.isAllied() ? CORE_BUILD_ORDER_ALLIED : CORE_BUILD_ORDER_SOVIET;
            for (const code of coreOrder) {
                if ((ownedCounts.get(code) ?? 0) === 0 && availableByName.has(code)) {
                    queueStructure(availableByName.get(code), '第一阶段 · 速出战车工厂', 'Phase 1 · Fast War Factory');
                    return;
                }
            }

            // HARD TANK GATE: train initial 4 Rhino Tanks before Phase 2 tech/economy expansion
            if (!phase2Ready) {
                return;
            }

            // Priority 3 (Phase 2 Pro Soviet Blitz): 2nd Refinery -> 2nd War Factory -> Radar -> Battle Lab!
            if ((ownedCounts.get(refCode) ?? 0) < 2 && availableByName.has(refCode) && playerData.credits >= 600) {
                queueStructure(availableByName.get(refCode), '二矿补经济 · 免费矿车', '2nd Refinery + Free Miner');
                return;
            }
            if ((ownedCounts.get(weapCode) ?? 0) < 2 && availableByName.has(weapCode) && playerData.credits >= 600) {
                queueStructure(availableByName.get(weapCode), '双重工 · 坦克产速翻倍！', '2nd War Factory · 2× Tank Speed!');
                return;
            }

            const hasRadar =
                (ownedCounts.get('NARADR') ?? 0) > 0 ||
                (ownedCounts.get('GAAIRC') ?? 0) > 0 ||
                (ownedCounts.get('AMRADR') ?? 0) > 0;
            const techOrder = this.isAllied() ? TECH_BUILD_ORDER_ALLIED : TECH_BUILD_ORDER_SOVIET;
            for (const code of techOrder) {
                if ((ownedCounts.get(code) ?? 0) > 0 || !availableByName.has(code)) continue;
                const isRadar = code === 'NARADR' || code === 'GAAIRC' || code === 'AMRADR';
                if (isRadar && hasRadar) continue;
                if (playerData.credits < 500) continue;
                queueStructure(
                    availableByName.get(code),
                    isRadar ? '解锁雷达与 V3 火箭' : '解锁天启坦克 & 磁暴线圈',
                    isRadar ? 'Unlock Radar & V3 Rocket' : 'Unlock Apocalypse & Tesla Coil',
                );
                return;
            }

            // Optional Repair Depot (so wounded retreating heavy armor heals back to 100%)
            const repairCode = this.isAllied() ? 'GADEPT' : 'NADEPT';
            if (
                hasRadar &&
                (ownedCounts.get(repairCode) ?? 0) === 0 &&
                availableByName.has(repairCode) &&
                playerData.credits >= 1400
            ) {
                queueStructure(availableByName.get(repairCode), '维修厂 · 残血天启自动回血', 'Repair Depot · Auto-Heal Armor');
                return;
            }

            // Optional 3rd Refinery if cash is overflowing on long games
            if (
                (ownedCounts.get(refCode) ?? 0) < 3 &&
                (ownedCounts.get(barCode) ?? 0) >= 1 &&
                availableByName.has(refCode) &&
                playerData.credits >= 4200
            ) {
                queueStructure(availableByName.get(refCode), '三矿暴经济', '3rd Refinery Boom');
                return;
            }

            // Late-game superweapon spectacle (Iron Curtain / Nuclear Silo / Weather Control) when rich & high power
            const hasBattleLab = (ownedCounts.get('NATECH') ?? 0) > 0 || (ownedCounts.get('GATECH') ?? 0) > 0;
            if (hasBattleLab && playerData.credits >= 5500 && playerData.power.total >= playerData.power.drain + 220) {
                const superOrder = this.isAllied() ? ['GAWEAT', 'GACSPH'] : ['NAIRON', 'NAMISL'];
                for (const swCode of superOrder) {
                    if ((ownedCounts.get(swCode) ?? 0) === 0 && availableByName.has(swCode)) {
                        queueStructure(
                            availableByName.get(swCode),
                            '终极超级武器 · 决战时刻！',
                            'Superweapon Online · Endgame Spectacle!',
                        );
                        return;
                    }
                }
            }
        } catch {
            // Safe ignore
        }
    }

    private ensureActiveUnitProduction(
        gameApi: GameApi,
        actions: ActionsApi,
        production: ProductionApi,
        tick: number,
    ): void {
        try {
            const playerData = gameApi.getPlayerData(this.name);
            if (playerData.credits < 150) return;

            const ownedCounts = this.countOwnBuildingsByCode(gameApi);
            const { armorCount, infantryCount } = this.countOwnForceBreakdown(gameApi);
            const warFactoryCount = (ownedCounts.get('NAWEAP') ?? 0) + (ownedCounts.get('GAWEAP') ?? 0);
            const hasRadar =
                (ownedCounts.get('NARADR') ?? 0) > 0 ||
                (ownedCounts.get('GAAIRC') ?? 0) > 0 ||
                (ownedCounts.get('AMRADR') ?? 0) > 0;
            const hasBattleLab = (ownedCounts.get('NATECH') ?? 0) > 0 || (ownedCounts.get('GATECH') ?? 0) > 0;

            // --- Queue 1: War Factory (NON-STOP Rhino -> Apocalypse / V3 / Flak armor production!) ---
            if (this.hasBuilding(gameApi, 'factory') && tick >= this.lastVehicleQueueTick + 10) {
                try {
                    const vehicleQueue = production.getQueueData(QueueType.Vehicles);
                    if (vehicleQueue.status === QueueStatus.OnHold) {
                        actions.resumeProduction(QueueType.Vehicles);
                    } else if (vehicleQueue.status === QueueStatus.Idle && armorCount < 28) {
                        // Clean Harvester Cap: strictly <= 2 when refineries <= 1, <= 3 when refineries >= 2
                        const harvCap = this.getHarvesterCap(gameApi);
                        const harvTotal = this.countOwnHarvesters(gameApi) + this.countQueuedHarvesters(production);
                        const wantHarv =
                            harvCap > 0 &&
                            harvTotal < harvCap &&
                            (harvTotal === 0 || (armorCount >= 2 && playerData.credits >= 900));
                        if (wantHarv) {
                            const harvCandidates = this.isAllied() ? ['CMIN', 'HARV'] : ['HARV', 'CMIN'];
                            this.queueFirstAvailable(gameApi, actions, production, harvCandidates, 1, tick);
                        } else {
                            // Count visible enemy air & enemy turrets to mix counters smartly
                            let enemyAir = 0;
                            let enemyTurrets = 0;
                            for (const eid of gameApi.getVisibleUnits(this.name, 'enemy')) {
                                if (this.isHostileConcealed(eid, gameApi)) continue;
                                const eu = gameApi.getUnitData(eid);
                                if (!eu) continue;
                                const eCode = String(eu.name || '').toUpperCase();
                                if (isObjectType(eu.type, ObjectType.Building)) {
                                    if (this.classifyBuilding(eCode, eu) === 'defense') enemyTurrets += 1;
                                } else if (this.classifyUnit(eCode, eu, gameApi) === 'air') {
                                    enemyAir += 1;
                                }
                            }

                            let desired: string[];
                            if (this.isAllied()) {
                                if (enemyAir >= 3 && this.tanksQueuedTotal % 3 === 0) {
                                    desired = ['FV', 'MTNK'];
                                } else if (hasBattleLab) {
                                    desired = this.tanksQueuedTotal % 2 === 0 ? ['SREF', 'MGTK', 'MTNK'] : ['MGTK', 'SREF', 'MTNK'];
                                } else {
                                    desired = ['MTNK', 'FV'];
                                }
                            } else {
                                if (enemyAir >= 3 && this.tanksQueuedTotal % 3 === 0) {
                                    desired = ['HTK', 'HTNK'];
                                } else if (!hasBattleLab && armorCount < PHASE1_REQUIRED_TANKS) {
                                    // Phase 1: Pure Rhino Tank Blitz!
                                    desired = ['HTNK', 'HTK'];
                                } else if (!hasBattleLab) {
                                    // Transitional Radar phase: mix V3 Rockets with Rhinos as soon as Radar is up!
                                    desired =
                                        hasRadar && this.tanksQueuedTotal % 3 === 2
                                            ? ['V3', 'HTNK']
                                            : ['HTNK', 'V3'];
                                } else if (
                                    this.tanksQueuedTotal % 5 === 4 &&
                                    playerData.credits >= 2200
                                ) {
                                    // Iconic Kirov Airship reporting! Massive mid/late-game Twitch broadcast spectacle
                                    desired = ['ZEP', 'APOC', 'HTNK'];
                                } else if (
                                    this.tanksQueuedTotal % 4 === 3 ||
                                    ((this.activeTactic === 'focus_turrets' || enemyTurrets >= 2) &&
                                        this.tanksQueuedTotal % 3 === 0)
                                ) {
                                    // Phase 2 Siege Spectacle: V3 Rockets alongside Apocalypse Tanks!
                                    desired = ['V3', 'APOC', 'HTNK'];
                                } else if (this.tanksQueuedTotal % 4 === 2) {
                                    desired = ['HTNK', 'APOC'];
                                } else {
                                    // Phase 2: Apocalypse Tank spearhead!
                                    desired = ['APOC', 'HTNK'];
                                }
                            }

                            const batchQty = warFactoryCount >= 2 && playerData.credits >= 2600 ? 2 : 1;
                            this.queueFirstAvailable(gameApi, actions, production, desired, batchQty, tick);
                        }
                    }
                } catch {
                    // Vehicle queue unavailable
                }
            }

            // --- Queue 2: Barracks (Train 1 fast Scout Dog immediately; cap early infantry so tanks never starve) ---
            const hasFactory = this.hasBuilding(gameApi, 'factory');
            const needEarlyScoutDog =
                this.infantryQueuedTotal === 0 && !this.hasOwnScoutDog(gameApi) && playerData.credits >= 200;
            const infCap = armorCount >= PHASE1_REQUIRED_TANKS && playerData.credits >= 2200 ? 10 : hasFactory ? 4 : 5;
            const infCashGate = needEarlyScoutDog ? 200 : hasFactory && infantryCount >= 3 ? 2200 : 250;
            if (
                this.hasBuilding(gameApi, 'barracks') &&
                tick >= this.lastInfantryQueueTick + 18 &&
                (needEarlyScoutDog || infantryCount < infCap) &&
                playerData.credits >= infCashGate
            ) {
                try {
                    const infQueue = production.getQueueData(QueueType.Infantry);
                    if (infQueue.status === QueueStatus.OnHold) {
                        actions.resumeProduction(QueueType.Infantry);
                    } else if (infQueue.status === QueueStatus.Idle) {
                        let infDesired: string[];
                        if (this.isAllied()) {
                            infDesired =
                                needEarlyScoutDog || this.infantryQueuedTotal < 1
                                    ? ['ADOG', 'E1']
                                    : this.infantryQueuedTotal % 3 === 0
                                      ? ['JUMPJET', 'E1']
                                      : ['E1'];
                        } else {
                            if (needEarlyScoutDog) {
                                infDesired = ['DOG', 'E2'];
                            } else if (hasBattleLab && this.infantryQueuedTotal % 2 === 0) {
                                infDesired = ['SHK', 'FLAKT', 'E2'];
                            } else if (this.infantryQueuedTotal % 3 === 0) {
                                infDesired = ['FLAKT', 'E2'];
                            } else {
                                infDesired = ['E2', 'FLAKT'];
                            }
                        }
                        if (this.queueFirstAvailable(gameApi, actions, production, infDesired, 1, tick)) {
                            this.lastInfantryQueueTick = tick;
                        }
                    }
                } catch {
                    // Infantry queue unavailable
                }
            }

            // --- Queue 3: Armory / Base Defense ---
            // Phase 1 anti-rush: 2x zero-power Sentry Guns / Pillboxes
            // Phase 2 spectacle: up to 2x Tesla Coils / Prism Towers once Radar / Battle Lab & power allow
            const sentryCount = (ownedCounts.get('NALASR') ?? 0) + (ownedCounts.get('GAPILL') ?? 0);
            const heavyDefCount = (ownedCounts.get('TESLA') ?? 0) + (ownedCounts.get('ATESLA') ?? 0);
            const wantEarlySentry =
                this.hasBuilding(gameApi, 'barracks') &&
                sentryCount < 2 &&
                playerData.credits >= 500 &&
                tick >= this.lastDefenseQueueTick + 35;
            const wantHeavyDef =
                this.isPhase2Unlocked(gameApi) &&
                (hasRadar || hasBattleLab) &&
                heavyDefCount < 2 &&
                playerData.credits >= 1200 &&
                playerData.power.total >= playerData.power.drain + 70 &&
                tick >= this.lastDefenseQueueTick + 40;
            if (wantEarlySentry || wantHeavyDef) {
                try {
                    const defQueue = production.getQueueData(QueueType.Armory);
                    if (defQueue.status === QueueStatus.Idle && defQueue.items.length === 0) {
                        const defCandidates = wantHeavyDef
                            ? this.isAllied()
                                ? ['ATESLA', 'GAPILL']
                                : ['TESLA', 'NALASR']
                            : this.isAllied()
                              ? ['GAPILL']
                              : ['NALASR'];
                        if (this.queueFirstAvailable(gameApi, actions, production, defCandidates, 1, tick)) {
                            this.lastDefenseQueueTick = tick;
                        }
                    }
                } catch {
                    // Armory queue unavailable
                }
            }
        } catch {
            // Safe ignore
        }
    }

    private maintainHarvesters(gameApi: GameApi, actions: ActionsApi, tick: number): void {
        try {
            const harvIds = gameApi.getVisibleUnits(this.name, 'self', (r: any) => {
                const code = String(r?.name || '').toUpperCase();
                return Boolean(r?.harvester) || code === 'HARV' || code === 'CMIN';
            });

            const aliveHarvSet = new Set<number>(harvIds);
            for (const trackedId of this.harvesterTrackers.keys()) {
                if (!aliveHarvSet.has(trackedId)) {
                    this.harvesterTrackers.delete(trackedId);
                }
            }

            for (const harvId of harvIds) {
                const u = gameApi.getUnitData(harvId);
                if (!u || !u.tile || u.canMove === false || u.isWarpedOut) continue;

                const rx = Number(u.tile.rx);
                const ry = Number(u.tile.ry);
                if (!Number.isFinite(rx) || !Number.isFinite(ry)) continue;

                const oreTotal = Number(u.harvestedOre ?? 0) + Number(u.harvestedGems ?? 0);
                let tracker = this.harvesterTrackers.get(harvId);
                if (!tracker) {
                    tracker = {
                        rx,
                        ry,
                        lastMoveTick: u.isIdle && tick >= 120 ? tick - 60 : tick,
                        lastOreTotal: oreTotal,
                        lastOreChangeTick: tick,
                        lastOrderTick: -9999,
                        retryCount: 0,
                    };
                    this.harvesterTrackers.set(harvId, tracker);
                    continue;
                }

                const movedDist = Math.hypot(rx - tracker.rx, ry - tracker.ry);
                if (movedDist > 1) {
                    tracker.rx = rx;
                    tracker.ry = ry;
                    tracker.lastMoveTick = tick;
                    tracker.retryCount = 0;
                }
                if (oreTotal !== tracker.lastOreTotal) {
                    tracker.lastOreTotal = oreTotal;
                    tracker.lastOreChangeTick = tick;
                    tracker.lastMoveTick = tick;
                    tracker.rx = rx;
                    tracker.ry = ry;
                    tracker.retryCount = 0;
                }

                const rawObj = this.getRawGameObject(gameApi, harvId);
                const harvStatus: number | undefined = rawObj?.harvesterTrait?.status;
                const isFull = Boolean(rawObj?.harvesterTrait?.isFull?.()) || oreTotal >= 20;
                // HarvesterStatus: Harvesting=3, Docking=6, PreparingToUnload=7, Unloading=8
                const isActivelyWorking =
                    !u.isIdle &&
                    (harvStatus === 3 || harvStatus === 6 || harvStatus === 7 || harvStatus === 8) &&
                    tick - tracker.lastOreChangeTick < HARVESTER_STALL_TICKS;

                if (isActivelyWorking) continue;

                const ticksSinceMove = tick - tracker.lastMoveTick;
                const ticksSinceOre = tick - tracker.lastOreChangeTick;
                const isStalled =
                    (ticksSinceMove >= HARVESTER_STALL_TICKS && ticksSinceOre >= HARVESTER_STALL_TICKS) ||
                    (Boolean(u.isIdle) &&
                        ticksSinceMove >= HARVESTER_IDLE_NUDGE_TICKS &&
                        ticksSinceOre >= HARVESTER_IDLE_NUDGE_TICKS);

                if (!isStalled || tick - tracker.lastOrderTick < HARVESTER_ORDER_COOLDOWN_TICKS) {
                    continue;
                }

                // If harvester is full and stuck, direct it back to our closest refinery to unload
                if (isFull && tracker.retryCount % 2 === 0) {
                    const refineryId = this.findNearestOwnRefineryId(gameApi, rx, ry);
                    if (refineryId !== undefined) {
                        const refData = gameApi.getGameObjectData(refineryId);
                        actions.orderUnits([harvId], OrderType.Dock, refineryId);
                        this.emitIntent({
                            kind: 'dock',
                            labelZh: '矿车满载返矿',
                            labelEn: 'Harvester Return to Refinery',
                            fromTile: { rx, ry },
                            targetTile: refData?.tile
                                ? { rx: Number(refData.tile.rx), ry: Number(refData.tile.ry) }
                                : undefined,
                            priority: 'low',
                        });
                        tracker.lastOrderTick = tick;
                        tracker.retryCount += 1;
                        continue;
                    }
                }

                // Otherwise find nearest valid ore/gem tile and explicitly issue OrderType.Gather
                const oreTile = this.findNearestOreTile(gameApi, u, tracker.retryCount);
                if (oreTile) {
                    actions.orderUnits([harvId], OrderType.Gather, oreTile.rx, oreTile.ry);
                    this.emitIntent({
                        kind: 'gather',
                        labelZh: `矿车采矿：(${oreTile.rx}, ${oreTile.ry})`,
                        labelEn: `Harvester Gather (${oreTile.rx}, ${oreTile.ry})`,
                        fromTile: { rx, ry },
                        targetTile: oreTile,
                        priority: 'low',
                    });
                    tracker.lastOrderTick = tick;
                    tracker.retryCount += 1;
                } else if (oreTotal > 0) {
                    const refineryId = this.findNearestOwnRefineryId(gameApi, rx, ry);
                    if (refineryId !== undefined) {
                        actions.orderUnits([harvId], OrderType.Dock, refineryId);
                        tracker.lastOrderTick = tick;
                        tracker.retryCount += 1;
                    }
                }
            }
        } catch {
            // Never throw inside game tick
        }
    }

    private getRawGameObject(gameApi: GameApi, objectId: number): any {
        try {
            const game = (gameApi as any)?.game;
            if (!game || typeof game.getObjectById !== 'function') return undefined;
            const world = game.getWorld?.();
            if (world && typeof world.hasObjectId === 'function' && !world.hasObjectId(objectId)) {
                return undefined;
            }
            return game.getObjectById(objectId);
        } catch {
            return undefined;
        }
    }

    private findNearestOwnRefineryId(gameApi: GameApi, fromRx: number, fromRy: number): number | undefined {
        try {
            const refineryIds = gameApi.getVisibleUnits(this.name, 'self', (r: any) => {
                const code = String(r?.name || '').toUpperCase();
                return Boolean(r?.refinery) || code.endsWith('REFN');
            });
            let bestId: number | undefined;
            let bestDist = Number.POSITIVE_INFINITY;
            for (const id of refineryIds) {
                const data = gameApi.getGameObjectData(id);
                if (!data?.tile) continue;
                const d = Math.hypot(Number(data.tile.rx) - fromRx, Number(data.tile.ry) - fromRy);
                if (d < bestDist) {
                    bestDist = d;
                    bestId = id;
                }
            }
            return bestId;
        } catch {
            return undefined;
        }
    }

    private getRefineryOrBaseAnchor(gameApi: GameApi): NormalizedTile | undefined {
        try {
            const refineries = gameApi.getVisibleUnits(this.name, 'self', (r: any) => {
                const code = String(r?.name || '').toUpperCase();
                return Boolean(r?.refinery) || code.endsWith('REFN');
            });
            for (const id of refineries) {
                const d = gameApi.getGameObjectData(id);
                if (d?.tile && Number(d.tile.rx) > 0 && Number(d.tile.ry) > 0) {
                    return { rx: Number(d.tile.rx), ry: Number(d.tile.ry) };
                }
            }
            const conYards = gameApi.getVisibleUnits(this.name, 'self', (r: any) => Boolean(r?.constructionYard));
            for (const id of conYards) {
                const d = gameApi.getGameObjectData(id);
                if (d?.tile && Number(d.tile.rx) > 0 && Number(d.tile.ry) > 0) {
                    return { rx: Number(d.tile.rx), ry: Number(d.tile.ry) };
                }
            }
        } catch {
            // Safe ignore
        }
        return undefined;
    }

    private findNearestOreToPoint(gameApi: GameApi, fromRx: number, fromRy: number): NormalizedTile | undefined {
        try {
            const resources = gameApi.mapApi.getAllTilesResourceData?.() ?? [];
            let bestTile: NormalizedTile | undefined;
            let bestDist = Number.POSITIVE_INFINITY;
            for (const res of resources) {
                if (!res?.tile) continue;
                if ((res.ore ?? 0) <= 0 && (res.gems ?? 0) <= 0 && !res.spawnsOre) continue;
                const rx = Number(res.tile.rx);
                const ry = Number(res.tile.ry);
                if (!Number.isFinite(rx) || !Number.isFinite(ry) || rx <= 0 || ry <= 0) continue;
                const d = Math.hypot(rx - fromRx, ry - fromRy);
                if (d < bestDist) {
                    bestDist = d;
                    bestTile = { rx, ry };
                }
            }
            return bestTile;
        } catch {
            return undefined;
        }
    }

    private findNearestOreTile(
        gameApi: GameApi,
        harv: UnitData,
        retryCount: number,
    ): NormalizedTile | undefined {
        const harvTile = harv.tile;
        const harvRx = Number(harvTile?.rx ?? 0);
        const harvRy = Number(harvTile?.ry ?? 0);

        let reachability:
            | { isReachable(from: { tile: any; onBridge?: boolean }, to: { tile: any; onBridge?: boolean }): boolean }
            | undefined;
        try {
            if (harvTile && !harv.rules?.teleporter && typeof gameApi.mapApi.getReachabilityMap === 'function') {
                const speedType = harv.rules?.speedType ?? SpeedType.Track;
                reachability = gameApi.mapApi.getReachabilityMap(speedType, false);
            }
        } catch {
            reachability = undefined;
        }

        const canReach = (tile: any): boolean => {
            if (!reachability || !harvTile) return true;
            try {
                return reachability.isReachable(
                    { tile: harvTile, onBridge: Boolean(harv.onBridge) },
                    { tile, onBridge: false },
                );
            } catch {
                return true;
            }
        };

        const isValidCoord = (tile: any): boolean => {
            if (!tile) return false;
            const rx = Number(tile.rx);
            const ry = Number(tile.ry);
            return Number.isFinite(rx) && Number.isFinite(ry) && rx > 0 && ry > 0 && Boolean(gameApi.mapApi.getTile(rx, ry));
        };

        const pickFromPool = (
            pool: Array<{ rx: number; ry: number; score: number }>,
        ): NormalizedTile | undefined => {
            if (pool.length === 0) return undefined;
            pool.sort((a, b) => a.score - b.score);
            const windowSize = Math.min(pool.length, 24);
            const idx = retryCount === 0 ? 0 : (retryCount * 3) % windowSize;
            return { rx: pool[idx].rx, ry: pool[idx].ry };
        };

        // 1. Scan all mineable ore/gem overlay tiles via mapApi (exclude bare spawnsOre drills so target.isOre is true)
        const visibleCandidates: Array<{ rx: number; ry: number; score: number }> = [];
        const reachableFallback: Array<{ rx: number; ry: number; score: number }> = [];
        const anyFallback: Array<{ rx: number; ry: number; score: number }> = [];
        try {
            const allResources = gameApi.mapApi.getAllTilesResourceData?.() ?? [];
            for (const res of allResources) {
                if (!res?.tile) continue;
                if ((res.ore ?? 0) <= 0 && (res.gems ?? 0) <= 0) continue;
                if (!isValidCoord(res.tile)) continue;

                const rx = Number(res.tile.rx);
                const ry = Number(res.tile.ry);
                const dist = Math.hypot(rx - harvRx, ry - harvRy);
                const sameTilePenalty = retryCount > 0 && dist <= 1 ? 8 : 0;
                const gemBonus = (res.gems ?? 0) > 0 ? 3 : 0;
                const entry = { rx, ry, score: dist + sameTilePenalty - gemBonus };

                if (!canReach(res.tile)) {
                    anyFallback.push(entry);
                    continue;
                }

                let visible = false;
                try {
                    visible = gameApi.mapApi.isVisibleTile(res.tile, this.name);
                } catch {
                    visible = true;
                }
                if (visible) {
                    visibleCandidates.push(entry);
                } else {
                    reachableFallback.push(entry);
                }
            }
        } catch {
            // Fall through to spiral scan
        }

        const visiblePick = pickFromPool(visibleCandidates);
        if (visiblePick) return visiblePick;

        // 2. Spiral around own refinery / ConYard / harvester for ore via getTileResourceData()
        const anchor =
            this.getRefineryOrBaseAnchor(gameApi) ??
            (harvRx > 0 && harvRy > 0 ? { rx: harvRx, ry: harvRy } : undefined);
        if (anchor) {
            const spiralHits: Array<{ rx: number; ry: number; score: number }> = [];
            for (let radius = 1; radius <= 28; radius++) {
                for (let dx = -radius; dx <= radius; dx++) {
                    for (let dy = -radius; dy <= radius; dy++) {
                        if (Math.abs(dx) !== radius && Math.abs(dy) !== radius) continue;
                        const tx = anchor.rx + dx;
                        const ty = anchor.ry + dy;
                        if (tx <= 0 || ty <= 0) continue;
                        const tile = gameApi.mapApi.getTile(tx, ty);
                        if (!tile) continue;
                        const res = gameApi.mapApi.getTileResourceData(tile);
                        if (res && ((res.ore ?? 0) > 0 || (res.gems ?? 0) > 0) && canReach(tile)) {
                            const dist = Math.hypot(tx - harvRx, ty - harvRy);
                            spiralHits.push({ rx: tx, ry: ty, score: dist });
                        }
                    }
                }
                if (spiralHits.length >= 6) break;
            }
            const spiralPick = pickFromPool(spiralHits);
            if (spiralPick) return spiralPick;
        }

        // 3. Final fallback: nearest reachable ore/gem tile on the map (or unfiltered if reachability map had edge-case)
        return pickFromPool(reachableFallback) ?? pickFromPool(anyFallback);
    }

    private getOwnBaseOrUnitAnchor(gameApi: GameApi): NormalizedTile | undefined {
        const base = this.getRefineryOrBaseAnchor(gameApi);
        if (base) return base;
        try {
            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            const pts: Array<{ rx: number; ry: number }> = [];
            for (const id of ownIds) {
                const u = gameApi.getUnitData(id);
                if (u?.tile && Number(u.tile.rx) > 0 && Number(u.tile.ry) > 0) {
                    pts.push({ rx: Number(u.tile.rx), ry: Number(u.tile.ry) });
                }
            }
            return this.computeCentroid(pts);
        } catch {
            return undefined;
        }
    }

    private getOrderedEnemySpawnTiles(
        gameApi: GameApi,
        baseAnchor: NormalizedTile | undefined,
    ): NormalizedTile[] {
        try {
            // Public static map starting locations (100% fog-safe: every human player knows map spawns!)
            const starts: any[] = gameApi.mapApi.getStartingLocations?.() ?? [];
            const anchor = baseAnchor ?? this.getOwnBaseOrUnitAnchor(gameApi);
            const seen = new Set<string>();
            const candidates: NormalizedTile[] = [];
            for (const loc of starts) {
                const rx = Math.round(Number(loc?.x ?? loc?.rx ?? 0));
                const ry = Math.round(Number(loc?.y ?? loc?.ry ?? 0));
                if (rx <= 1 || ry <= 1 || !gameApi.mapApi.getTile(rx, ry)) continue;
                if (anchor && Math.hypot(rx - anchor.rx, ry - anchor.ry) < SPAWN_OWN_EXCLUDE_RADIUS) {
                    continue;
                }
                const key = `${rx},${ry}`;
                if (seen.has(key)) continue;
                seen.add(key);
                candidates.push({ rx, ry });
            }
            if (anchor) {
                candidates.sort(
                    (a, b) =>
                        Math.hypot(a.rx - anchor.rx, a.ry - anchor.ry) -
                        Math.hypot(b.rx - anchor.rx, b.ry - anchor.ry),
                );
            }
            return candidates;
        } catch {
            return [];
        }
    }

    private collectOwnCombatPositions(gameApi: GameApi): Array<{ rx: number; ry: number }> {
        const out: Array<{ rx: number; ry: number }> = [];
        try {
            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            for (const id of ownIds) {
                const u = gameApi.getUnitData(id);
                if (!u || !u.tile || isObjectType(u.type, ObjectType.Building)) continue;
                const code = String(u.name || '').toUpperCase();
                const cat = this.classifyUnit(code, u, gameApi);
                if (cat === 'harvester' || cat === 'support' || this.isBaseUnitRules(code, u.rules, gameApi)) {
                    continue;
                }
                out.push({ rx: Number(u.tile.rx), ry: Number(u.tile.ry) });
            }
        } catch {
            // Safe ignore
        }
        return out;
    }

    private collectVisibleEnemyPositions(gameApi: GameApi): Array<{ id: number; rx: number; ry: number; code: string }> {
        const out: Array<{ id: number; rx: number; ry: number; code: string }> = [];
        try {
            const enemyIds = gameApi
                .getVisibleUnits(this.name, 'enemy')
                .filter((id) => !this.isHostileConcealed(id, gameApi));
            for (const eid of enemyIds) {
                const eu = gameApi.getUnitData(eid);
                if (!eu?.tile) continue;
                out.push({
                    id: eid,
                    rx: Number(eu.tile.rx),
                    ry: Number(eu.tile.ry),
                    code: String(eu.name || '').toUpperCase(),
                });
            }
        } catch {
            // Safe ignore
        }
        return out;
    }

    /**
     * Persistent Spawn + Map-Grid Clearing Queue:
     * Sweeps public map starting locations first, then 3x3 playable map sectors so no hidden
     * enemy harvester or corner building ever stalls a match. Also advances after 360 ticks
     * without contact so a narrow road or blocked cliff tile NEVER traps units circling in place.
     */
    private getFullSweepWaypoints(gameApi: GameApi, baseAnchor: NormalizedTile | undefined): NormalizedTile[] {
        const list: NormalizedTile[] = [...this.getOrderedEnemySpawnTiles(gameApi, baseAnchor)];
        try {
            const mapSize = gameApi.mapApi.getRealMapSize();
            const mapW = Math.max(20, Number(mapSize?.width || 100));
            const mapH = Math.max(20, Number(mapSize?.height || 100));
            const gridFracs: Array<[number, number]> = [
                [0.50, 0.50],
                [0.24, 0.24],
                [0.76, 0.24],
                [0.76, 0.76],
                [0.24, 0.76],
                [0.50, 0.22],
                [0.78, 0.50],
                [0.50, 0.78],
                [0.22, 0.50],
            ];
            for (const [fx, fy] of gridFracs) {
                const rx = Math.round(mapW * fx);
                const ry = Math.round(mapH * fy);
                if (!gameApi.mapApi.getTile(rx, ry)) continue;
                if (baseAnchor && Math.hypot(rx - baseAnchor.rx, ry - baseAnchor.ry) < 18) continue;
                if (list.some((p) => Math.hypot(p.rx - rx, p.ry - ry) < 16)) continue;
                list.push({ rx, ry });
            }
        } catch {
            // Safe ignore
        }
        return list;
    }

    private pickNextUnvisitedSpawnTile(
        gameApi: GameApi,
        baseAnchor: NormalizedTile | undefined,
        combatUnits?: Array<{ rx: number; ry: number }>,
        enemyPositions?: Array<{ rx: number; ry: number }>,
        tick: number = gameApi.getCurrentTick(),
    ): NormalizedTile | undefined {
        const waypoints = this.getFullSweepWaypoints(gameApi, baseAnchor);
        if (waypoints.length === 0) return undefined;

        const ownPts = combatUnits ?? this.collectOwnCombatPositions(gameApi);
        const enemyPts = enemyPositions ?? this.collectVisibleEnemyPositions(gameApi);

        for (const sp of waypoints) {
            const key = `${sp.rx},${sp.ry}`;
            if (this.clearedSpawns.has(key)) continue;
            const visitedByOwn = ownPts.some(
                (u) => Math.hypot(u.rx - sp.rx, u.ry - sp.ry) <= 18,
            );
            const enemyNearSpawn = enemyPts.some(
                (ep) => Math.hypot(ep.rx - sp.rx, ep.ry - sp.ry) <= SPAWN_CLEAR_ENEMY_RADIUS,
            );
            const timedOut =
                key === this.currentSweepTileKey &&
                enemyPts.length === 0 &&
                tick >= this.currentSweepTileSinceTick + 360;
            if ((visitedByOwn && !enemyNearSpawn) || timedOut) {
                this.clearedSpawns.add(key);
            }
        }

        let nextUnvisited = waypoints.find((sp) => !this.clearedSpawns.has(`${sp.rx},${sp.ry}`));
        if (!nextUnvisited) {
            this.clearedSpawns.clear();
            nextUnvisited = waypoints[0];
        }
        const nextKey = `${nextUnvisited.rx},${nextUnvisited.ry}`;
        if (nextKey !== this.currentSweepTileKey) {
            this.currentSweepTileKey = nextKey;
            this.currentSweepTileSinceTick = tick;
        }
        return nextUnvisited;
    }

    private runFastScout(
        gameApi: GameApi,
        actions: ActionsApi,
        tick: number,
        baseAnchor: NormalizedTile | undefined,
        combatUnits: Array<{
            id: number;
            code: string;
            category: string;
            rx: number;
            ry: number;
            hpRatio: number;
            isIdle: boolean;
        }>,
        enemyPositions: Array<{ id: number; rx: number; ry: number; code: string }>,
    ): void {
        // Once an enemy is visible, release the dedicated scout back into the main combat force
        if (enemyPositions.length > 0) {
            this.scoutUnitId = undefined;
            this.lastScoutTargetKey = '';
            return;
        }

        const targetSpawn = this.pickNextUnvisitedSpawnTile(gameApi, baseAnchor, combatUnits, enemyPositions);
        if (!targetSpawn) return;

        // Verify current dedicated scout is still alive
        let scout = this.scoutUnitId !== undefined ? combatUnits.find((u) => u.id === this.scoutUnitId) : undefined;
        if (!scout) {
            this.scoutUnitId = undefined;
            // Priority 1: immediately send our first Attack Dog (DOG/ADOG) as soon as it spawns!
            const dogs = combatUnits.filter((u) => u.code === 'DOG' || u.code === 'ADOG');
            if (dogs.length > 0) {
                dogs.sort(
                    (a, b) =>
                        Math.hypot(a.rx - targetSpawn.rx, a.ry - targetSpawn.ry) -
                        Math.hypot(b.rx - targetSpawn.rx, b.ry - targetSpawn.ry),
                );
                scout = dogs[0];
            } else if (tick >= FAST_SCOUT_FALLBACK_TICK || (tick >= 90 && combatUnits.length >= 2)) {
                // Priority 2: Tick-150 fast scout fallback using our earliest infantry (E2/E1)
                const earlyInf = combatUnits.filter((u) => u.code === 'E2' || u.code === 'E1');
                if (earlyInf.length > 0) {
                    earlyInf.sort(
                        (a, b) =>
                            Math.hypot(a.rx - targetSpawn.rx, a.ry - targetSpawn.ry) -
                            Math.hypot(b.rx - targetSpawn.rx, b.ry - targetSpawn.ry),
                    );
                    scout = earlyInf[0];
                }
            }
            if (scout) {
                this.scoutUnitId = scout.id;
                this.lastScoutTargetKey = '';
            }
        }

        if (!scout) return;

        const targetKey = `${targetSpawn.rx},${targetSpawn.ry}`;
        const needOrder =
            targetKey !== this.lastScoutTargetKey ||
            scout.isIdle ||
            tick >= this.lastScoutOrderTick + 60;
        if (needOrder) {
            actions.orderUnits([scout.id], OrderType.Move, targetSpawn.rx, targetSpawn.ry);
            this.lastScoutTargetKey = targetKey;
            this.lastScoutOrderTick = tick;
            this.emitIntent({
                kind: 'scout',
                labelZh: `快速侦察：${this.labelCodeZh(scout.code)} → 探敌基地`,
                labelEn: `Fast Scout: ${this.labelCodeEn(scout.code)} → Enemy Base`,
                subZh: `直奔出生点 (${targetSpawn.rx}, ${targetSpawn.ry})`,
                subEn: `Rush Spawn (${targetSpawn.rx}, ${targetSpawn.ry})`,
                fromTile: { rx: scout.rx, ry: scout.ry },
                targetTile: targetSpawn,
                unitCount: 1,
                priority: 'normal',
            });
        }
    }

    private computeCentroid(units: Array<{ rx: number; ry: number }>): NormalizedTile | undefined {
        if (units.length === 0) return undefined;
        let sx = 0;
        let sy = 0;
        for (const u of units) {
            sx += u.rx;
            sy += u.ry;
        }
        return { rx: Math.round(sx / units.length), ry: Math.round(sy / units.length) };
    }

    private getRallyTile(gameApi: GameApi): NormalizedTile | undefined {
        try {
            const factories = gameApi.getVisibleUnits(this.name, 'self', (r: any) => {
                const c = String(r?.name || '').toUpperCase();
                return c === 'NAWEAP' || c === 'GAWEAP' || (r?.factory === FactoryType.UnitType && !r?.naval);
            });
            let anchor: NormalizedTile | undefined;
            if (factories.length > 0) {
                const fd = gameApi.getGameObjectData(factories[0]);
                if (fd?.tile) anchor = { rx: Number(fd.tile.rx), ry: Number(fd.tile.ry) };
            }
            anchor = anchor ?? this.getRefineryOrBaseAnchor(gameApi);
            if (!anchor) return undefined;

            const mapSize = gameApi.mapApi.getRealMapSize();
            const cx = Number(mapSize?.width || 100) * 0.5;
            const cy = Number(mapSize?.height || 100) * 0.5;
            const dx = cx - anchor.rx;
            const dy = cy - anchor.ry;
            const dist = Math.max(1, Math.hypot(dx, dy));
            const tx = Math.max(2, Math.min(Number(mapSize?.width || 100) - 2, Math.round(anchor.rx + (dx / dist) * 7)));
            const ty = Math.max(2, Math.min(Number(mapSize?.height || 100) - 2, Math.round(anchor.ry + (dy / dist) * 7)));
            if (gameApi.mapApi.getTile(tx, ty)) {
                return { rx: tx, ry: ty };
            }
            return anchor;
        } catch {
            return undefined;
        }
    }

    private selectFocusFireTarget(
        gameApi: GameApi,
        squadCenter: NormalizedTile,
        baseAnchor: NormalizedTile | undefined,
    ): { id: number; rx: number; ry: number; code: string; isBuilding: boolean; hpRatio: number } | undefined {
        try {
            const enemyIds = gameApi
                .getVisibleUnits(this.name, 'enemy')
                .filter((id) => !this.isHostileConcealed(id, gameApi));
            if (enemyIds.length === 0) return undefined;

            let best:
                | { id: number; rx: number; ry: number; code: string; isBuilding: boolean; hpRatio: number; score: number }
                | undefined;

            for (const eid of enemyIds) {
                const eu = gameApi.getUnitData(eid);
                if (!eu || !eu.tile) continue;
                const rx = Number(eu.tile.rx);
                const ry = Number(eu.tile.ry);
                if (!Number.isFinite(rx) || !Number.isFinite(ry)) continue;

                const code = String(eu.name || '').toUpperCase();
                const isBuilding = isObjectType(eu.type, ObjectType.Building);
                const maxHp = Math.max(1, Number(eu.maxHitPoints ?? 100));
                const hp = Math.max(1, Number(eu.hitPoints ?? maxHp));
                const hpRatio = Math.min(1, hp / maxHp);

                const distToSquad = Math.hypot(rx - squadCenter.rx, ry - squadCenter.ry);
                const distToBase = baseAnchor ? Math.hypot(rx - baseAnchor.rx, ry - baseAnchor.ry) : 999;

                // Priority weight by tactic + lowest-HP focus-fire melt bonus!
                let priorityBonus = 0;
                if (distToBase < 24) {
                    // Base threats ALWAYS get top priority
                    priorityBonus += 42;
                }
                if (isBuilding) {
                    const bCat = this.classifyBuilding(code, eu);
                    if (this.activeTactic === 'focus_turrets' && bCat === 'defense') priorityBonus += 34;
                    else if (this.activeTactic === 'raid_economy' && (bCat === 'refinery' || bCat === 'power')) priorityBonus += 26;
                    else if (this.activeTactic === 'all_out_attack' && (bCat === 'conyard' || bCat === 'factory')) priorityBonus += 28;
                    else if (bCat === 'defense') priorityBonus += 14;
                    else if (bCat === 'factory' || bCat === 'conyard') priorityBonus += 18;
                    else priorityBonus += 6;
                } else {
                    const uCat = this.classifyUnit(code, eu, gameApi);
                    if (this.activeTactic === 'raid_economy' && uCat === 'harvester') priorityBonus += 34;
                    else if (uCat === 'armor' || uCat === 'air') priorityBonus += 22;
                    else if (uCat === 'infantry') priorityBonus += 12;
                    else priorityBonus += 8;
                }

                // Single-target melt: strongly favor wounded enemies within combat cluster so they explode in 1 volley!
                const focusMeltBonus = distToSquad < 18 ? (1 - hpRatio) * 26 : (1 - hpRatio) * 10;
                const score = distToSquad - priorityBonus - focusMeltBonus;

                if (!best || score < best.score) {
                    best = { id: eid, rx, ry, code, isBuilding, hpRatio, score };
                }
            }
            return best;
        } catch {
            return undefined;
        }
    }

    private runProCombatMicro(
        gameApi: GameApi,
        actions: ActionsApi,
        tick: number,
        backendActive: boolean,
    ): void {
        try {
            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            const combatUnits: Array<{
                id: number;
                code: string;
                category: string;
                rx: number;
                ry: number;
                hpRatio: number;
                isIdle: boolean;
            }> = [];

            for (const id of ownIds) {
                const u = gameApi.getUnitData(id);
                if (!u || !u.tile || u.canMove === false || isObjectType(u.type, ObjectType.Building)) continue;
                const code = String(u.name || '').toUpperCase();
                const cat = this.classifyUnit(code, u, gameApi);
                if (cat === 'harvester' || cat === 'support' || this.isBaseUnitRules(code, u.rules, gameApi)) {
                    continue;
                }
                const maxHp = Math.max(1, Number(u.maxHitPoints ?? 100));
                const hp = Math.max(0, Number(u.hitPoints ?? maxHp));
                combatUnits.push({
                    id,
                    code,
                    category: cat,
                    rx: Number(u.tile.rx),
                    ry: Number(u.tile.ry),
                    hpRatio: hp / maxHp,
                    isIdle: Boolean(u.isIdle),
                });
            }

            if (combatUnits.length === 0) return;

            const baseAnchor = this.getOwnBaseOrUnitAnchor(gameApi);
            const enemyPositions = this.collectVisibleEnemyPositions(gameApi);

            // 0. Always update Persistent Spawn-Clearing Queue & launch Tick-150 Fast Scout (even when backend online)
            this.runFastScout(gameApi, actions, tick, baseAnchor, combatUnits, enemyPositions);

            // 1. COMBAT KITING (runs ALWAYS, even when War Room backend is connected!):
            // Pull any heavy tank (<30% HP) engaged in close combat back 6–8 tiles so enemy armor loses lock!
            const kitedIds = new Set<number>();
            for (const cu of combatUnits) {
                if (!KITEABLE_ARMOR_CODES.has(cu.code)) continue;
                if (cu.hpRatio >= KITE_HP_RATIO) continue;
                const lastKite = this.kiteCooldownByUnit.get(cu.id) ?? -9999;
                if (tick < lastKite + KITE_COOLDOWN_TICKS) continue;

                let nearestEnemy: { rx: number; ry: number; dist: number } | undefined;
                for (const ep of enemyPositions) {
                    const d = Math.hypot(ep.rx - cu.rx, ep.ry - cu.ry);
                    if (!nearestEnemy || d < nearestEnemy.dist) {
                        nearestEnemy = { rx: ep.rx, ry: ep.ry, dist: d };
                    }
                }
                if (!nearestEnemy || nearestEnemy.dist > 11) continue;

                // Step back 7 tiles away from threat (biased toward own base)
                let vx = cu.rx - nearestEnemy.rx;
                let vy = cu.ry - nearestEnemy.ry;
                if (baseAnchor) {
                    vx = vx * 0.65 + (baseAnchor.rx - cu.rx) * 0.35;
                    vy = vy * 0.65 + (baseAnchor.ry - cu.ry) * 0.35;
                }
                const vLen = Math.max(0.5, Math.hypot(vx, vy));
                const mapSize = gameApi.mapApi.getRealMapSize();
                const mapW = Math.max(2, Number(mapSize?.width || 100));
                const mapH = Math.max(2, Number(mapSize?.height || 100));
                const rx = Math.max(2, Math.min(mapW - 2, Math.round(cu.rx + (vx / vLen) * 7)));
                const ry = Math.max(2, Math.min(mapH - 2, Math.round(cu.ry + (vy / vLen) * 7)));
                if (gameApi.mapApi.getTile(rx, ry)) {
                    actions.orderUnits([cu.id], OrderType.Move, rx, ry);
                    this.kiteCooldownByUnit.set(cu.id, tick);
                    kitedIds.add(cu.id);
                    this.emitIntent({
                        kind: 'kite',
                        labelZh: `残血拉扯微操：${this.labelCodeZh(cu.code)}`,
                        labelEn: `Combat Kite: ${this.labelCodeEn(cu.code)}`,
                        subZh: `血量 ${Math.round(cu.hpRatio * 100)}% 后撤脱锁`,
                        subEn: `${Math.round(cu.hpRatio * 100)}% HP · Pull Back`,
                        fromTile: { rx: cu.rx, ry: cu.ry },
                        targetTile: { rx, ry },
                        priority: 'high',
                    });
                }
            }

            // If backend is actively driving macro/micro orders, let backend handle main squad vectoring
            if (backendActive) return;

            const activeSquad = combatUnits.filter(
                (u) => !kitedIds.has(u.id) && (enemyPositions.length > 0 || u.id !== this.scoutUnitId),
            );
            if (activeSquad.length === 0) return;

            const armorCount = activeSquad.filter((u) => u.category === 'armor').length;
            const squadIds = activeSquad.map((u) => u.id);
            const squadCenter = this.computeCentroid(activeSquad) ?? baseAnchor;
            if (!squadCenter) return;

            const threatsNearBase = baseAnchor
                ? enemyPositions.filter((ep) => Math.hypot(ep.rx - baseAnchor.rx, ep.ry - baseAnchor.ry) < 26)
                : [];

            // 2. STRIKE-WAVE ASSEMBLY: do not trickle-feed 1 tank at a time when base is safe!
            if (
                threatsNearBase.length === 0 &&
                this.hasBuilding(gameApi, 'factory') &&
                armorCount < STRIKE_WAVE_MIN_ARMOR &&
                activeSquad.length < 7
            ) {
                const rallyTile = this.getRallyTile(gameApi);
                if (rallyTile) {
                    const farUnits = activeSquad.filter(
                        (u) => Math.hypot(u.rx - rallyTile.rx, u.ry - rallyTile.ry) > 7,
                    );
                    if (farUnits.length > 0) {
                        actions.orderUnits(
                            farUnits.map((u) => u.id),
                            OrderType.AttackMove,
                            rallyTile.rx,
                            rallyTile.ry,
                        );
                        this.emitIntent({
                            kind: 'move',
                            labelZh: `装甲集结整队 (${activeSquad.length} 单位)`,
                            labelEn: `Rally Strike Wave (${activeSquad.length} units)`,
                            subZh: '编队满编后集群平推',
                            subEn: 'Assembling armored fist',
                            fromTile: squadCenter,
                            targetTile: rallyTile,
                            unitCount: activeSquad.length,
                            priority: 'normal',
                        });
                    }
                }
                return;
            }

            // 3. SINGLE-TARGET FOCUS-FIRE MELT: delete the highest-priority / lowest-HP enemy in 1 volley!
            const target = this.selectFocusFireTarget(gameApi, squadCenter, baseAnchor);
            if (target) {
                const distToTarget = Math.hypot(target.rx - squadCenter.rx, target.ry - squadCenter.ry);
                const useFocusAttack = distToTarget <= 24 || target.hpRatio < 0.85;
                if (useFocusAttack) {
                    actions.orderUnits(squadIds, OrderType.Attack, target.id);
                    this.emitIntent({
                        kind: 'focus_fire',
                        labelZh: `装甲集群集火：${squadIds.length} 单位 → ${this.labelCodeZh(target.code)}`,
                        labelEn: `Focus-Fire (${squadIds.length}) → ${this.labelCodeEn(target.code)}`,
                        subZh: `目标血量 ${Math.round(target.hpRatio * 100)}% · 齐射秒杀`,
                        subEn: `Target HP ${Math.round(target.hpRatio * 100)}% · Melt`,
                        fromTile: squadCenter,
                        targetTile: { rx: target.rx, ry: target.ry },
                        unitCount: squadIds.length,
                        priority: 'high',
                    });
                } else {
                    actions.orderUnits(squadIds, OrderType.AttackMove, target.rx, target.ry);
                    this.emitIntent({
                        kind: 'attack_move',
                        labelZh: `红警装甲总攻：${squadIds.length} 单位 → ${this.labelCodeZh(target.code)}`,
                        labelEn: `Armor Push (${squadIds.length}) → ${this.labelCodeEn(target.code)}`,
                        subZh: `推进坐标 (${target.rx}, ${target.ry})`,
                        subEn: `Advance to (${target.rx}, ${target.ry})`,
                        fromTile: squadCenter,
                        targetTile: { rx: target.rx, ry: target.ry },
                        unitCount: squadIds.length,
                        priority: 'high',
                    });
                }
                return;
            }

            // 4. Persistent Spawn-Clearing Strike Wave: stay locked on first unvisited spawn until cleared!
            const scoutTile = this.pickNextUnvisitedSpawnTile(gameApi, baseAnchor, combatUnits, enemyPositions);
            if (scoutTile) {
                const tileKey = `${scoutTile.rx},${scoutTile.ry}`;
                const shouldIssue =
                    tileKey !== this.lastSquadScoutTileKey ||
                    squadIds.length > this.lastSquadScoutCount ||
                    tick >= this.lastSquadScoutOrderTick + 48;
                if (shouldIssue) {
                    actions.orderUnits(squadIds, OrderType.AttackMove, scoutTile.rx, scoutTile.ry);
                    this.lastSquadScoutTileKey = tileKey;
                    this.lastSquadScoutOrderTick = tick;
                    this.lastSquadScoutCount = squadIds.length;
                    this.emitIntent({
                        kind: 'attack_move',
                        labelZh: `装甲锁点平推：${squadIds.length} 单位 → (${scoutTile.rx}, ${scoutTile.ry})`,
                        labelEn: `Strike Wave (${squadIds.length}) → Spawn (${scoutTile.rx}, ${scoutTile.ry})`,
                        subZh: '持续清剿未探出生点',
                        subEn: 'Persistent Spawn-Clearing Push',
                        fromTile: squadCenter,
                        targetTile: scoutTile,
                        unitCount: squadIds.length,
                        priority: 'normal',
                    });
                }
            }
        } catch {
            // Never throw inside combat micro
        }
    }

    private pushSnapshot(
        gameApi: GameApi,
        override?: { forceMatchOver?: boolean; forceVictory?: boolean },
    ): void {
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
        try {
            const tick = gameApi.getCurrentTick();
            const tickRate = Math.max(1, gameApi.getTickRate());
            const elapsedRaw = gameApi.getCurrentTime();
            const elapsedS = Number((elapsedRaw > 0 ? elapsedRaw : tick / tickRate).toFixed(1));
            const playerData = gameApi.getPlayerData(this.name);
            const mapSize = gameApi.mapApi.getRealMapSize();
            const mapW = Math.max(1, Number(mapSize?.width || 100));
            const mapH = Math.max(1, Number(mapSize?.height || 100));

            const currentPlayers = gameApi.getPlayers();
            for (const pName of currentPlayers) {
                if (pName && !this.knownPlayerNames.includes(pName)) {
                    this.knownPlayerNames.push(pName);
                }
            }
            const playerNames = this.knownPlayerNames.length > 0 ? this.knownPlayerNames : currentPlayers;
            const playerColorMap = new Map<string, string>();
            const playerLabelMap = new Map<string, { zh: string; en: string }>();
            const players = this.buildPlayersStatus(gameApi, playerNames, playerColorMap, playerLabelMap);
            const selfColor = playerColorMap.get(this.name) ?? '#ef4444';

            const ownUnits: Record<string, unknown>[] = [];
            const ownBuildings: Record<string, unknown>[] = [];
            const visEnemies: Record<string, unknown>[] = [];
            const visEnemyBuildings: Record<string, unknown>[] = [];

            const ownIds = gameApi.getVisibleUnits(this.name, 'self');
            this.ownObjectIds.clear();
            for (const id of ownIds) {
                this.ownObjectIds.add(id);
                this.knownObjectOwners.set(id, this.name);
                const u = gameApi.getUnitData(id);
                if (!u) continue;
                this.appendSerializedObject(
                    u,
                    true,
                    selfColor,
                    mapW,
                    mapH,
                    ownUnits,
                    ownBuildings,
                    gameApi,
                    playerLabelMap,
                );
            }

            // Strictly fog-safe: GameApi.getVisibleUnits('enemy') filters shrouded tiles & neutral civilians,
            // and isHostileConcealed() skips cloaked & undetected disguised units (Mirage Tanks, Spies).
            const enemyIds = gameApi.getVisibleUnits(this.name, 'enemy');
            for (const id of enemyIds) {
                if (this.isHostileConcealed(id, gameApi)) continue;
                const u = gameApi.getUnitData(id);
                if (!u) continue;
                this.knownObjectOwners.set(id, u.owner);
                const enemyColor = playerColorMap.get(u.owner) ?? '#3b82f6';
                this.appendSerializedObject(
                    u,
                    false,
                    enemyColor,
                    mapW,
                    mapH,
                    visEnemies,
                    visEnemyBuildings,
                    gameApi,
                    playerLabelMap,
                );
            }

            const combatantEnemies = players.filter((p) => !p.is_self && !this.safeAreAllied(gameApi, p.id));
            const selfDefeated = gameApi.isPlayerDefeated(this.name);
            const allEnemiesDefeated =
                combatantEnemies.length > 0 && combatantEnemies.every((p) => !p.alive);
            const matchOver = Boolean(override?.forceMatchOver || selfDefeated || allEnemiesDefeated);
            const isVictory = override?.forceVictory !== undefined ? override.forceVictory : !selfDefeated;
            const winnerZh = matchOver
                ? isVictory
                    ? this.isAllied()
                        ? `第 ${this.matchNumber} 局盟军大胜！`
                        : `第 ${this.matchNumber} 局苏俄大胜！`
                    : '敌方联军胜利'
                : '';
            const winnerEn = matchOver
                ? isVictory
                    ? `Match #${this.matchNumber} Victory!`
                    : `Match #${this.matchNumber} Defeat`
                : '';
            if (matchOver) {
                this.finalMatchOverPushed = true;
            }

            const payload = {
                match_number: this.matchNumber,
                map_name: this.resolveMapName(gameApi, mapW, mapH),
                mode_label_zh: `1 对 ${Math.max(1, combatantEnemies.length)}`,
                mode_label_en: `1 vs ${Math.max(1, combatantEnemies.length)}`,
                tick,
                elapsed_s: elapsedS,
                map_width: 100,
                map_height: 100,
                fog_safe: true,
                cash: Math.round(Number(playerData.credits ?? 0)),
                power_provided: Math.round(Number(playerData.power?.total ?? 0)),
                power_used: Math.round(Number(playerData.power?.drain ?? 0)),
                losses_own: this.ownLosses,
                losses_enemy: this.enemyLosses,
                match_over: matchOver,
                winner_zh: winnerZh,
                winner_en: winnerEn,
                players,
                own_units: ownUnits,
                own_buildings: ownBuildings,
                visible_enemies: visEnemies,
                visible_enemy_buildings: visEnemyBuildings,
            };

            this.ws.send(JSON.stringify({ type: 'state', payload }));
        } catch {
            // Never throw inside game tick
        }
    }

    private resolvePlayerColor(
        gameApi: GameApi,
        playerName: string,
        slotIndex: number,
    ): { zh: string; en: string; hex: string } {
        const fallback = PLAYER_PALETTE[slotIndex % PLAYER_PALETTE.length];
        try {
            const rawPlayer = (gameApi as any)?.game?.getPlayerByName?.(playerName);
            const rawColor = rawPlayer?.color;
            const hex: string | undefined =
                typeof rawColor?.asHexString === 'function' ? rawColor.asHexString() : undefined;
            if (hex && /^#[0-9a-f]{6}$/i.test(hex)) {
                const r = Number(rawColor.r ?? 0);
                const g = Number(rawColor.g ?? 0);
                const b = Number(rawColor.b ?? 0);
                let nearest = fallback;
                let bestDist = Number.POSITIVE_INFINITY;
                for (const entry of PLAYER_PALETTE) {
                    const d = Math.hypot(r - entry.rgb[0], g - entry.rgb[1], b - entry.rgb[2]);
                    if (d < bestDist) {
                        bestDist = d;
                        nearest = entry;
                    }
                }
                return { zh: nearest.zh, en: nearest.en, hex };
            }
        } catch {
            // Fall through cleanly
        }
        return { zh: fallback.zh, en: fallback.en, hex: fallback.hex };
    }

    private formatBroadcastEnemyName(
        rawName: string,
        enemyIdx: number,
        countryName: string,
        isAi: boolean,
    ): { zh: string; en: string } {
        const isInternalAi = /^@@AI\d+@@$/i.test(rawName) || isAi;
        const countryZh = COUNTRY_ZH[countryName] ?? countryName;
        const countryEn = COUNTRY_EN[countryName] ?? countryName;

        if (!isInternalAi && rawName && !rawName.startsWith('@@')) {
            return { zh: rawName, en: rawName };
        }

        const low = countryName.toLowerCase();
        if (ALLIED_COUNTRIES.has(low)) {
            return {
                zh: `敌${enemyIdx}·盟军(${countryZh})`,
                en: `Enemy ${enemyIdx} · ${countryEn}`,
            };
        }
        if (low === 'yuricountry') {
            return {
                zh: `敌${enemyIdx}·尤里`,
                en: `Enemy ${enemyIdx} · Yuri`,
            };
        }
        if (low === 'russians') {
            return {
                zh: `敌${enemyIdx}·苏俄`,
                en: `Enemy ${enemyIdx} · Soviet`,
            };
        }
        return {
            zh: `敌${enemyIdx}·苏军(${countryZh})`,
            en: `Enemy ${enemyIdx} · ${countryEn}`,
        };
    }

    private buildPlayersStatus(
        gameApi: GameApi,
        playerNames: string[],
        colorMap: Map<string, string>,
        labelMap: Map<string, { zh: string; en: string }>,
    ): Array<{
        slot: number;
        id: string;
        name_zh: string;
        name_en: string;
        faction_zh: string;
        faction_en: string;
        color_name_zh: string;
        color_name_en: string;
        color_hex: string;
        alive: boolean;
        is_self: boolean;
        losses: number;
        kills: number;
    }> {
        const result: Array<{
            slot: number;
            id: string;
            name_zh: string;
            name_en: string;
            faction_zh: string;
            faction_en: string;
            color_name_zh: string;
            color_name_en: string;
            color_hex: string;
            alive: boolean;
            is_self: boolean;
            losses: number;
            kills: number;
        }> = [];
        let slot = 0;
        let enemyIdx = 0;

        for (const pName of playerNames) {
            let pData: PlayerData | undefined;
            try {
                pData = gameApi.getPlayerData(pName);
            } catch {
                pData = undefined;
            }
            const isSelf = pName === this.name;
            const cachedMeta = this.knownCombatantMeta.get(pName);
            const isActiveCombatant = Boolean(pData && !pData.isObserver && pData.isCombatant);
            if (!isActiveCombatant && !cachedMeta && !isSelf) {
                continue;
            }

            let resolvedColor = cachedMeta?.color ?? this.resolvePlayerColor(gameApi, pName, slot);
            if (isActiveCombatant && !cachedMeta) {
                resolvedColor = this.resolvePlayerColor(gameApi, pName, slot);
            }
            colorMap.set(pName, resolvedColor.hex);

            const countryName = String(
                pData?.country?.name ?? cachedMeta?.countryName ?? (isSelf ? this.country : 'Unknown'),
            );
            const isAi = Boolean(pData?.isAi ?? cachedMeta?.isAi ?? !isSelf);
            if ((isActiveCombatant || isSelf) && !cachedMeta) {
                this.knownCombatantMeta.set(pName, {
                    countryName,
                    isAi,
                    color: resolvedColor,
                });
            }

            const countryZh = COUNTRY_ZH[countryName] ?? countryName;
            const countryEn = COUNTRY_EN[countryName] ?? countryName;

            let displayName: { zh: string; en: string };
            if (isSelf) {
                displayName = {
                    zh: `AI 代打·${countryZh}`,
                    en: `AI Carry · ${countryEn}`,
                };
            } else {
                enemyIdx += 1;
                displayName = this.formatBroadcastEnemyName(pName, enemyIdx, countryName, isAi);
            }
            labelMap.set(pName, displayName);

            let defeated = false;
            try {
                defeated = !isActiveCombatant || gameApi.isPlayerDefeated(pName);
            } catch {
                defeated = !isActiveCombatant;
            }

            result.push({
                slot,
                id: pName,
                name_zh: displayName.zh,
                name_en: displayName.en,
                faction_zh: countryZh,
                faction_en: countryEn,
                color_name_zh: resolvedColor.zh,
                color_name_en: resolvedColor.en,
                color_hex: resolvedColor.hex,
                alive: !defeated,
                is_self: isSelf,
                losses: this.playerLosses.get(pName) ?? 0,
                kills: this.playerKills.get(pName) ?? 0,
            });
            slot += 1;
        }
        return result;
    }

    private safeAreAllied(gameApi: GameApi, otherName: string): boolean {
        try {
            return otherName === this.name || gameApi.areAlliedPlayers(this.name, otherName);
        } catch {
            return false;
        }
    }

    private resolveMapName(gameApi: GameApi, mapW: number, mapH: number): string {
        try {
            const theater = gameApi.mapApi.getTheaterType();
            const theaterName = THEATER_NAMES[theater] ?? 'Skirmish';
            return `Red Alert 2 · ${theaterName} (${mapW}x${mapH})`;
        } catch {
            return `Red Alert 2 Live (${mapW}x${mapH})`;
        }
    }

    private appendSerializedObject(
        u: UnitData,
        isSelf: boolean,
        color: string,
        mapW: number,
        mapH: number,
        unitsOut: Record<string, unknown>[],
        buildingsOut: Record<string, unknown>[],
        gameApi: GameApi,
        playerLabelMap: Map<string, { zh: string; en: string }>,
    ): void {
        const id = Number(u.id);
        const code = String(u.name || 'UNIT').toUpperCase();
        const rawRx = Number(u.tile?.rx ?? mapW * 0.5);
        const rawRy = Number(u.tile?.ry ?? mapH * 0.5);
        const x = Number(Math.max(0, Math.min(100, (rawRx / mapW) * 100)).toFixed(2));
        const y = Number(Math.max(0, Math.min(100, (rawRy / mapH) * 100)).toFixed(2));
        const maxHp = Math.max(1, Number(u.maxHitPoints ?? 100));
        const hp = Math.max(0, Number(u.hitPoints ?? maxHp));
        const ownerName = isSelf ? this.name : String(u.owner || 'enemy');
        const ownerLabel = playerLabelMap.get(ownerName);

        if (isObjectType(u.type, ObjectType.Building)) {
            buildingsOut.push({
                id,
                code,
                name_zh: BUILDING_ZH[code] ?? code,
                name_en: code,
                owner: ownerName,
                color,
                category: this.classifyBuilding(code, u),
                x,
                y,
                hp,
                max_hp: maxHp,
                is_self: isSelf,
            });
        } else {
            const ownerZh = isSelf
                ? COUNTRY_ZH[this.country] ?? this.country
                : ownerLabel?.zh ?? ownerName;
            const ownerEn = isSelf
                ? COUNTRY_EN[this.country] ?? this.country
                : ownerLabel?.en ?? ownerName;
            unitsOut.push({
                id,
                code,
                name_zh: UNIT_ZH[code] ?? code,
                name_en: code,
                owner: ownerName,
                owner_zh: ownerZh,
                owner_en: ownerEn,
                color,
                category: this.classifyUnit(code, u, gameApi),
                x,
                y,
                hp,
                max_hp: maxHp,
                is_self: isSelf,
            });
        }
    }

    private executeBridgeCommand(
        cmd: BridgeCommand,
        gameApi: GameApi,
        actions: ActionsApi,
        production: ProductionApi | undefined,
        ownAliveIds: Set<number>,
        tick: number,
    ): void {
        try {
            if (cmd.kind === 'order_units' && Array.isArray(cmd.unit_ids) && cmd.unit_ids.length > 0) {
                const orderType = this.mapOrderType(cmd.order);
                const isDirect = cmd.payload?.source === 'direct';
                const allowsHarvester =
                    orderType === OrderType.Gather ||
                    orderType === OrderType.Dock ||
                    orderType === OrderType.Move ||
                    orderType === OrderType.Scatter;
                const keepDedicatedScoutFree = !isDirect && this.scoutUnitId !== undefined;
                const validIds = cmd.unit_ids.filter(
                    (id) =>
                        ownAliveIds.has(id) &&
                        !this.isBaseUnit(id, gameApi) &&
                        (allowsHarvester || !this.isHarvesterUnit(id, gameApi)) &&
                        (!keepDedicatedScoutFree || id !== this.scoutUnitId),
                );
                if (validIds.length === 0) return;
                this.lastBackendCombatOrderTick = tick;

                // Compute squad centroid for glowing tactical intention arrow
                const squadPts: Array<{ rx: number; ry: number }> = [];
                let armorInSquad = 0;
                for (const id of validIds) {
                    const u = gameApi.getUnitData(id);
                    if (u?.tile) {
                        squadPts.push({ rx: Number(u.tile.rx), ry: Number(u.tile.ry) });
                        const c = String(u.name || '').toUpperCase();
                        if (this.classifyUnit(c, u, gameApi) === 'armor') armorInSquad += 1;
                    }
                }
                const squadCenter = this.computeCentroid(squadPts);
                const baseAnchor = this.getOwnBaseOrUnitAnchor(gameApi);

                if (
                    orderType === OrderType.DeploySelected ||
                    orderType === OrderType.Stop ||
                    orderType === OrderType.Scatter ||
                    orderType === OrderType.Guard
                ) {
                    actions.orderUnits(validIds, orderType);
                    return;
                }

                // Strike-wave rally protection: don't trickle-feed 1-2 tanks across the map when base is safe!
                // Skipped for explicit direct MCP/API micro orders so external agents have exact control.
                if (
                    !isDirect &&
                    (orderType === OrderType.Attack || orderType === OrderType.AttackMove) &&
                    this.hasBuilding(gameApi, 'factory') &&
                    armorInSquad < STRIKE_WAVE_MIN_ARMOR &&
                    validIds.length < 7 &&
                    baseAnchor
                ) {
                    const hasNearBaseThreat = gameApi
                        .getVisibleUnits(this.name, 'enemy')
                        .some((eid) => {
                            if (this.isHostileConcealed(eid, gameApi)) return false;
                            const eu = gameApi.getUnitData(eid);
                            return Boolean(
                                eu?.tile &&
                                    Math.hypot(Number(eu.tile.rx) - baseAnchor.rx, Number(eu.tile.ry) - baseAnchor.ry) < 26,
                            );
                        });
                    if (!hasNearBaseThreat) {
                        const rallyTile = this.getRallyTile(gameApi);
                        if (rallyTile) {
                            actions.orderUnits(validIds, OrderType.AttackMove, rallyTile.rx, rallyTile.ry);
                            this.emitIntent({
                                kind: 'move',
                                labelZh: `装甲集结整队 (${validIds.length} 单位)`,
                                labelEn: `Rally Strike Wave (${validIds.length} units)`,
                                subZh: '凑齐装甲编队一波推平',
                                subEn: 'Assembling armored fist',
                                fromTile: squadCenter,
                                targetTile: rallyTile,
                                unitCount: validIds.length,
                                priority: 'normal',
                            });
                            return;
                        }
                    }
                }

                // Enhance Attack/AttackMove with Pro Single-Target Focus-Fire Melt when enemy cluster is visible!
                // Skipped for explicit direct MCP/API orders so external agents keep exact target_id control.
                if (
                    !isDirect &&
                    (orderType === OrderType.Attack || orderType === OrderType.AttackMove) &&
                    squadCenter
                ) {
                    const focusTarget = this.selectFocusFireTarget(gameApi, squadCenter, baseAnchor);
                    if (focusTarget) {
                        const distToFocus = Math.hypot(
                            focusTarget.rx - squadCenter.rx,
                            focusTarget.ry - squadCenter.ry,
                        );
                        if (distToFocus <= 24 || focusTarget.hpRatio < 0.85) {
                            actions.orderUnits(validIds, OrderType.Attack, focusTarget.id);
                            this.emitIntent({
                                kind: 'focus_fire',
                                labelZh: `装甲集群集火：${validIds.length} 单位 → ${this.labelCodeZh(focusTarget.code)}`,
                                labelEn: `Focus-Fire (${validIds.length}) → ${this.labelCodeEn(focusTarget.code)}`,
                                subZh: `血量 ${Math.round(focusTarget.hpRatio * 100)}% · 优先点杀`,
                                subEn: `HP ${Math.round(focusTarget.hpRatio * 100)}% · Single-Target Melt`,
                                fromTile: squadCenter,
                                targetTile: { rx: focusTarget.rx, ry: focusTarget.ry },
                                unitCount: validIds.length,
                                priority: 'high',
                            });
                            return;
                        }
                    }
                }

                if (cmd.target_id !== undefined && cmd.target_id > 0) {
                    if (orderType === OrderType.Dock) {
                        actions.orderUnits(validIds, OrderType.Dock, cmd.target_id);
                        return;
                    }
                    if (this.isHostileConcealed(cmd.target_id, gameApi)) {
                        return;
                    }
                    const targetData = gameApi.getUnitData(cmd.target_id);
                    if (
                        targetData &&
                        targetData.owner !== this.name &&
                        !this.safeAreAllied(gameApi, targetData.owner)
                    ) {
                        actions.orderUnits(validIds, OrderType.Attack, cmd.target_id);
                        const tCode = String(targetData.name || '').toUpperCase();
                        this.emitIntent({
                            kind: 'attack',
                            labelZh: `集火进攻：${validIds.length} 单位 → ${this.labelCodeZh(tCode)}`,
                            labelEn: `Attack (${validIds.length}) → ${this.labelCodeEn(tCode)}`,
                            fromTile: squadCenter,
                            targetTile: targetData.tile
                                ? { rx: Number(targetData.tile.rx), ry: Number(targetData.tile.ry) }
                                : undefined,
                            unitCount: validIds.length,
                            priority: 'high',
                        });
                        return;
                    }
                }

                if (cmd.target_x !== undefined && cmd.target_y !== undefined) {
                    const coordOrder = orderType === OrderType.Attack ? OrderType.AttackMove : orderType;
                    const isScout = !isDirect && coordOrder === OrderType.AttackMove && !cmd.target_id && cmd.payload?.scout === true;
                    let tile = isScout ? this.pickNextUnvisitedSpawnTile(gameApi, baseAnchor, undefined, undefined, tick) : undefined;
                    if (!tile) {
                        tile = this.resolveValidTile(gameApi, cmd.target_x, cmd.target_y);
                    }
                    if (tile) {
                        const tileKey = `${tile.rx},${tile.ry}`;
                        let idsToOrder = validIds;
                        if (!isDirect) {
                            // Anti-circling guard: never cancel pathfinding on units ALREADY moving toward the same target!
                            if (tileKey === this.lastSquadScoutTileKey && tick < this.lastSquadScoutOrderTick + 240) {
                                idsToOrder = validIds.filter((id) => Boolean(gameApi.getUnitData(id)?.isIdle));
                                if (idsToOrder.length === 0) {
                                    return;
                                }
                            } else {
                                this.lastSquadScoutTileKey = tileKey;
                                this.lastSquadScoutOrderTick = tick;
                                this.lastSquadScoutCount = validIds.length;
                            }
                        }

                        // Multi-squad fan-out: split armies > 10 units across flanking sectors to eliminate 1-tile road jams!
                        if (!isDirect && idsToOrder.length > 10) {
                            const mapSize = gameApi.mapApi.getRealMapSize();
                            const mapW = Math.max(20, Number(mapSize?.width || 100));
                            const mapH = Math.max(20, Number(mapSize?.height || 100));
                            const sweep = isScout
                                ? this.getFullSweepWaypoints(gameApi, baseAnchor).filter(
                                      (p) => !this.clearedSpawns.has(`${p.rx},${p.ry}`),
                                  )
                                : [];
                            const targets: NormalizedTile[] = [tile];
                            if (sweep.length >= 2) {
                                targets.push(sweep[1]);
                                if (sweep.length >= 3) targets.push(sweep[2]);
                            } else {
                                const offsets: Array<[number, number]> = [
                                    [8, -6],
                                    [-8, 6],
                                ];
                                for (const [ox, oy] of offsets) {
                                    const fx = Math.max(2, Math.min(mapW - 2, tile.rx + ox));
                                    const fy = Math.max(2, Math.min(mapH - 2, tile.ry + oy));
                                    if (gameApi.mapApi.getTile(fx, fy)) targets.push({ rx: fx, ry: fy });
                                }
                            }
                            const chunkSize = Math.ceil(idsToOrder.length / targets.length);
                            for (let s = 0; s < targets.length; s++) {
                                const subIds = idsToOrder.slice(s * chunkSize, (s + 1) * chunkSize);
                                if (subIds.length > 0) {
                                    actions.orderUnits(subIds, coordOrder, targets[s].rx, targets[s].ry);
                                }
                            }
                        } else {
                            actions.orderUnits(idsToOrder, coordOrder, tile.rx, tile.ry);
                        }
                        this.emitIntent({
                            kind: isScout ? 'attack_move' : 'move',
                            labelZh: isScout
                                ? `多路装甲推进：${idsToOrder.length} 单位 → (${tile.rx}, ${tile.ry})`
                                : `部队机动：${idsToOrder.length} 单位 → (${tile.rx}, ${tile.ry})`,
                            labelEn: isScout
                                ? `Multi-Prong Push (${idsToOrder.length}) → (${tile.rx}, ${tile.ry})`
                                : `Move (${idsToOrder.length}) → (${tile.rx}, ${tile.ry})`,
                            fromTile: squadCenter,
                            targetTile: tile,
                            unitCount: validIds.length,
                            priority: 'normal',
                        });
                    }
                }
                return;
            }

            if (cmd.kind === 'retreat_units' && Array.isArray(cmd.unit_ids) && cmd.unit_ids.length > 0) {
                const validIds = cmd.unit_ids.filter(
                    (id) =>
                        ownAliveIds.has(id) &&
                        !this.isBaseUnit(id, gameApi) &&
                        !this.isHarvesterUnit(id, gameApi),
                );
                if (validIds.length === 0) return;
                const tile = this.resolveValidTile(gameApi, cmd.target_x ?? 50, cmd.target_y ?? 80);
                if (tile) {
                    const pts: Array<{ rx: number; ry: number }> = [];
                    for (const id of validIds) {
                        const u = gameApi.getUnitData(id);
                        if (u?.tile) pts.push({ rx: Number(u.tile.rx), ry: Number(u.tile.ry) });
                    }
                    actions.orderUnits(validIds, OrderType.Move, tile.rx, tile.ry);
                    this.emitIntent({
                        kind: 'retreat',
                        labelZh: `残血撤退维修 (${validIds.length} 辆)`,
                        labelEn: `Retreat & Repair (${validIds.length} units)`,
                        fromTile: this.computeCentroid(pts),
                        targetTile: tile,
                        unitCount: validIds.length,
                        priority: 'high',
                    });
                }
                return;
            }

            if (cmd.kind === 'queue_production' && cmd.item_code && production) {
                // Immediately auto-place any ready structures before inspecting/queuing production
                this.placeReadyBuildings(gameApi, actions, production, tick);
                const rawUpper = cmd.item_code.trim().toUpperCase();
                const playerData = gameApi.getPlayerData(this.name);
                // Guard against unnecessary power/refinery/harvester spam
                if (
                    (rawUpper === 'NAPOWR' || rawUpper === 'GAPOWR') &&
                    !playerData.power.isLowPower &&
                    playerData.power.total >= playerData.power.drain + 30
                ) {
                    return;
                }
                if ((rawUpper === 'NAREFN' || rawUpper === 'GAREFN') && !this.isPhase2Unlocked(gameApi)) {
                    const owned = this.countOwnBuildingsByCode(gameApi);
                    if ((owned.get('NAREFN') ?? 0) + (owned.get('GAREFN') ?? 0) >= 1) {
                        return;
                    }
                }
                let qty = Math.max(1, Math.min(5, Math.round(cmd.quantity ?? 1)));
                if (rawUpper === 'HARV' || rawUpper === 'CMIN') {
                    const harvCap = this.getHarvesterCap(gameApi);
                    const totalHarvs = this.countOwnHarvesters(gameApi) + this.countQueuedHarvesters(production);
                    const allowed = harvCap - totalHarvs;
                    if (allowed <= 0) {
                        return;
                    }
                    qty = Math.min(qty, allowed);
                }
                const candidates = this.resolveProductionCandidates(cmd.item_code);
                this.queueFirstAvailable(gameApi, actions, production, candidates, qty, tick);
                return;
            }

            if (cmd.kind === 'place_building' && production) {
                const preferred =
                    cmd.target_x !== undefined && cmd.target_y !== undefined
                        ? this.resolveValidTile(gameApi, cmd.target_x, cmd.target_y)
                        : undefined;
                const requestedCode = cmd.item_code?.toUpperCase();
                for (const qType of [QueueType.Structures, QueueType.Armory]) {
                    try {
                        const q = production.getQueueData(qType);
                        if (q.status === QueueStatus.Ready && q.items.length > 0) {
                            const readyName = String(q.items[0]?.rules?.name || '');
                            if (!requestedCode || readyName.toUpperCase() === requestedCode) {
                                this.placeBuildingNearAnchor(gameApi, actions, readyName, preferred);
                                return;
                            }
                        }
                    } catch {
                        // Queue unavailable
                    }
                }
                return;
            }

            if (cmd.kind === 'reset_match' && typeof cmd.match_number === 'number') {
                this.matchNumber = Math.max(1, Math.round(cmd.match_number));
                return;
            }

            if (cmd.kind === 'set_tactic' && typeof cmd.payload?.tactic === 'string') {
                this.activeTactic = cmd.payload.tactic;
            }
        } catch {
            // Never interrupt the engine tick on an invalid command
        }
    }

    private mapOrderType(order?: string): OrderType {
        switch ((order || '').toLowerCase()) {
            case 'move':
                return OrderType.Move;
            case 'attack':
                return OrderType.Attack;
            case 'guard':
            case 'guard_area':
                return OrderType.GuardArea;
            case 'stop':
                return OrderType.Stop;
            case 'deploy':
                return OrderType.DeploySelected;
            case 'scatter':
                return OrderType.Scatter;
            case 'gather':
                return OrderType.Gather;
            case 'dock':
                return OrderType.Dock;
            default:
                return OrderType.AttackMove;
        }
    }

    private resolveValidTile(gameApi: GameApi, normX: number, normY: number): NormalizedTile | undefined {
        const mapSize = gameApi.mapApi.getRealMapSize();
        const mapW = Math.max(2, Number(mapSize?.width || 100));
        const mapH = Math.max(2, Number(mapSize?.height || 100));
        const clampedX = Math.max(1, Math.min(mapW - 1, Math.round((normX / 100) * mapW)));
        const clampedY = Math.max(1, Math.min(mapH - 1, Math.round((normY / 100) * mapH)));

        if (gameApi.mapApi.getTile(clampedX, clampedY)) {
            return { rx: clampedX, ry: clampedY };
        }
        // Isometric maps have clipped corners; spiral outward to find the nearest valid in-bounds tile
        for (let radius = 1; radius <= 12; radius++) {
            for (let dx = -radius; dx <= radius; dx++) {
                for (let dy = -radius; dy <= radius; dy++) {
                    if (Math.abs(dx) !== radius && Math.abs(dy) !== radius) continue;
                    const tx = clampedX + dx;
                    const ty = clampedY + dy;
                    if (tx > 0 && ty > 0 && gameApi.mapApi.getTile(tx, ty)) {
                        return { rx: tx, ry: ty };
                    }
                }
            }
        }
        return undefined;
    }

    private resolveProductionCandidates(rawCode: string): string[] {
        const code = rawCode.trim().toUpperCase();
        const allied = this.isAllied();
        switch (code) {
            case 'NAPOWR':
            case 'GAPOWR':
                return allied ? ['GAPOWR', 'NAPOWR'] : ['NAPOWR', 'NANRCT', 'GAPOWR'];
            case 'NAREFN':
            case 'GAREFN':
                return allied ? ['GAREFN', 'NAREFN'] : ['NAREFN', 'GAREFN'];
            case 'NAWEAP':
            case 'GAWEAP':
                return allied ? ['GAWEAP', 'NAWEAP'] : ['NAWEAP', 'GAWEAP'];
            case 'NAHAND':
            case 'GAPILE':
                return allied ? ['GAPILE', 'NAHAND'] : ['NAHAND', 'GAPILE'];
            case 'NARADR':
            case 'GAAIRC':
            case 'AMRADR':
                return allied ? ['GAAIRC', 'AMRADR', 'NARADR'] : ['NARADR', 'GAAIRC'];
            case 'NATECH':
            case 'GATECH':
                return allied ? ['GATECH', 'NATECH'] : ['NATECH', 'GATECH'];
            case 'HARV':
            case 'CMIN':
                return allied ? ['CMIN', 'HARV'] : ['HARV', 'CMIN'];
            case 'FLAK':
            case 'HTK':
            case 'FV':
                return allied ? ['FV', 'HTK'] : ['HTK', 'FV'];
            case 'APOC':
                return allied ? ['SREF', 'MGTK', 'MTNK'] : ['APOC', 'HTNK'];
            case 'HTNK':
            case 'MTNK':
                return allied ? ['MTNK', 'HTNK'] : ['HTNK', 'MTNK'];
            case 'E1':
            case 'E2':
                return allied ? ['E1', 'E2'] : ['E2', 'E1'];
            case 'V3':
            case 'SREF':
                return allied ? ['SREF', 'MGTK', 'MTNK'] : ['V3', 'APOC', 'HTNK'];
            case 'TESLA':
            case 'ATESLA':
            case 'PRISM':
                return allied ? ['ATESLA', 'GAPILL'] : ['TESLA', 'NALASR'];
            case 'PATRIOT':
            case 'NASAM':
            case 'NAFLAK':
                return allied ? ['NASAM'] : ['NAFLAK'];
            default:
                return [code];
        }
    }

    private queueFirstAvailable(
        gameApi: GameApi,
        actions: ActionsApi,
        production: ProductionApi,
        candidateCodes: string[],
        quantity: number,
        tick: number = gameApi.getCurrentTick(),
    ): boolean {
        try {
            const available = production.getAvailableObjects();
            if (!available || available.length === 0) return false;

            const byCode = new Map<string, any>();
            for (const rule of available) {
                if (rule?.name) {
                    byCode.set(String(rule.name).toUpperCase(), rule);
                }
            }

            for (const rawCode of candidateCodes) {
                const rule = byCode.get(rawCode.toUpperCase());
                if (!rule) continue;
                const queueType: QueueType = production.getQueueTypeForObject(rule);
                const queueData = production.getQueueData(queueType);
                const isStructureQueue =
                    queueType === QueueType.Structures || queueType === QueueType.Armory;

                if (queueData.status === QueueStatus.OnHold) {
                    actions.resumeProduction(queueType);
                }

                if (isStructureQueue) {
                    if (queueData.status === QueueStatus.Ready) {
                        this.placeReadyBuildings(gameApi, actions, production, tick);
                        continue;
                    }
                    if (
                        queueData.status !== QueueStatus.Idle ||
                        queueData.items.length > 0 ||
                        tick < this.lastStructureQueueTick + 10
                    ) {
                        continue;
                    }
                    actions.queueForProduction(queueType, rule.name, ObjectType.Building, 1);
                    this.lastStructureQueueTick = tick;
                    const code = String(rule.name).toUpperCase();
                    this.emitIntent({
                        kind: 'queue',
                        labelZh:
                            queueType === QueueType.Armory
                                ? `建造防线：${this.labelCodeZh(code)}`
                                : `建造队列：${this.labelCodeZh(code)}`,
                        labelEn:
                            queueType === QueueType.Armory
                                ? `Build Defense: ${this.labelCodeEn(code)}`
                                : `Build: ${this.labelCodeEn(code)}`,
                        itemCode: code,
                        queueHint: queueType === QueueType.Armory ? 'defense' : 'structures',
                        priority: 'normal',
                    });
                    return true;
                }

                if (queueData.maxSize <= 0) {
                    continue;
                }

                const emitUnitQueue = (code: string, qty: number) => {
                    const owned = this.countOwnBuildingsByCode(gameApi);
                    const wfCount = (owned.get('NAWEAP') ?? 0) + (owned.get('GAWEAP') ?? 0);
                    const isInf = queueType === QueueType.Infantry;
                    if (isInf) {
                        this.infantryQueuedTotal += qty;
                    } else if (queueType === QueueType.Vehicles && code !== 'HARV' && code !== 'CMIN') {
                        this.tanksQueuedTotal += qty;
                    }
                    const zh = this.labelCodeZh(code);
                    const en = this.labelCodeEn(code);
                    this.emitIntent({
                        kind: 'queue',
                        labelZh: isInf
                            ? `兵营爆兵：${zh} ×${qty}`
                            : wfCount >= 2
                              ? `双重工爆兵：${zh} ×${qty}`
                              : `生产队列：${zh} ×${qty}`,
                        labelEn: isInf
                            ? `Train: ${en} ×${qty}`
                            : wfCount >= 2
                              ? `2× Factory Blitz: ${en} ×${qty}`
                              : `Queue: ${en} ×${qty}`,
                        itemCode: code,
                        queueHint: isInf ? 'infantry' : 'vehicles',
                        unitCount: qty,
                        priority: 'normal',
                    });
                };

                // Unit queues (Vehicles/Infantry/Aircrafts/Ships): queue cleanly when idle without cash-gate stalling
                if (queueData.status === QueueStatus.Idle) {
                    const cap = Math.max(1, Math.min(queueData.maxSize, 4));
                    const qty = Math.max(1, Math.min(quantity, cap));
                    actions.queueForProduction(queueType, rule.name, rule.type as ObjectType, qty);
                    if (queueType === QueueType.Vehicles) {
                        this.lastVehicleQueueTick = tick;
                    }
                    emitUnitQueue(String(rule.name).toUpperCase(), qty);
                    return true;
                }

                const cap = Math.min(queueData.maxSize, 4);
                const room = cap - queueData.size;
                if (room <= 0) continue;
                const qty = Math.max(1, Math.min(quantity, room));
                actions.queueForProduction(queueType, rule.name, rule.type as ObjectType, qty);
                if (queueType === QueueType.Vehicles) {
                    this.lastVehicleQueueTick = tick;
                }
                emitUnitQueue(String(rule.name).toUpperCase(), qty);
                return true;
            }
        } catch {
            // Safe ignore
        }
        return false;
    }

    private isHarvesterUnit(id: number, gameApi: GameApi): boolean {
        try {
            const u = gameApi.getUnitData(id);
            if (!u) return false;
            const code = String(u.name || '').toUpperCase();
            return code === 'HARV' || code === 'CMIN' || Boolean(u.rules?.harvester);
        } catch {
            return false;
        }
    }

    private isBaseUnitRules(code: string, rules: any, gameApi?: GameApi): boolean {
        const upper = code.toUpperCase();
        if (upper === 'MCV' || upper === 'SMCV' || upper === 'AMCV') {
            return true;
        }
        if (Boolean(rules?.deploysInto)) {
            return true;
        }
        try {
            const baseUnits: string[] = gameApi?.getGeneralRules?.()?.baseUnit ?? [];
            const rawName = String(rules?.name ?? code);
            if (baseUnits.some((b) => String(b).toUpperCase() === upper || b === rawName)) {
                return true;
            }
        } catch {
            // Safe ignore
        }
        return false;
    }

    private isBaseUnit(id: number, gameApi: GameApi): boolean {
        try {
            const u = gameApi.getUnitData(id);
            if (!u) return false;
            const code = String(u.name || '').toUpperCase();
            return this.isBaseUnitRules(code, u.rules, gameApi);
        } catch {
            return false;
        }
    }

    /**
     * Fog-of-war fairness guard: returns true if a hostile object is currently
     * cloaked, actively disguised (e.g., Mirage Tank terrain disguise or Spy),
     * or shrouded from this player without being revealed by our own/allied
     * detection traits (player.sharedDetectDisguiseTrait / sensor uncloak).
     */
    private isHostileConcealed(objectId: number, gameApi: GameApi): boolean {
        try {
            const game = (gameApi as any)?.game;
            if (!game || typeof game.getObjectById !== 'function') {
                return false;
            }
            const world = game.getWorld?.();
            if (world && typeof world.hasObjectId === 'function' && !world.hasObjectId(objectId)) {
                return false;
            }
            const rawObj = game.getObjectById(objectId);
            if (!rawObj || rawObj.isDestroyed) {
                return false;
            }

            const selfPlayer = game.getPlayerByName?.(this.name);
            const hasSharedIntel = Boolean(
                selfPlayer &&
                    rawObj.owner &&
                    (rawObj.owner === selfPlayer ||
                        game.alliances?.haveSharedIntel?.(selfPlayer, rawObj.owner)),
            );
            if (hasSharedIntel) {
                return false;
            }

            // Cloaked units: ts-redalert2's SharedDetectCloakTrait calls cloakableTrait.uncloak(game) when sensed.
            if (rawObj.cloakableTrait?.isCloaked?.()) {
                return true;
            }

            // Disguised units (Mirage Tank terrain disguise, Spy infantry disguise):
            // hidden unless our player (or an ally) has detected them in sharedDetectDisguiseTrait.
            const isDisguised = Boolean(
                rawObj.disguiseTrait?.isDisguised?.() || rawObj.disguiseTrait?.getDisguise?.(),
            );
            if (isDisguised) {
                const detectedBySelf = Boolean(selfPlayer?.sharedDetectDisguiseTrait?.has?.(rawObj));
                if (!detectedBySelf) {
                    return true;
                }
            }

            // Shroud guard for Attack-by-ID orders targeting stale enemy IDs
            if (selfPlayer && rawObj.tile) {
                const playerShroud = game.mapShroudTrait?.getPlayerShroud?.(selfPlayer);
                const tiles = game.map?.tileOccupation?.calculateTilesForGameObject?.(
                    rawObj.tile,
                    rawObj,
                );
                if (
                    playerShroud &&
                    Array.isArray(tiles) &&
                    tiles.length > 0 &&
                    tiles.every((tile: any) => playerShroud.isShrouded(tile, rawObj.tileElevation))
                ) {
                    return true;
                }
            }

            return false;
        } catch {
            return false;
        }
    }

    private classifyUnit(
        code: string,
        raw: UnitData,
        gameApi?: GameApi,
    ): 'armor' | 'infantry' | 'air' | 'harvester' | 'naval' | 'support' {
        const upper = code.toUpperCase();
        if (upper === 'HARV' || upper === 'CMIN' || Boolean(raw.rules?.harvester)) return 'harvester';
        if (
            this.isBaseUnitRules(upper, raw.rules, gameApi) ||
            upper === 'ENGINEER' ||
            upper === 'SENGINEER' ||
            upper === 'SPY'
        ) {
            return 'support';
        }
        if (upper === 'JUMPJET' || upper === 'ROCK' || upper === 'ZEP' || isObjectType(raw.type, ObjectType.Aircraft)) {
            return 'air';
        }
        if (Boolean(raw.rules?.naval)) return 'naval';
        if (isObjectType(raw.type, ObjectType.Infantry)) return 'infantry';
        return 'armor';
    }

    private classifyBuilding(
        code: string,
        raw: UnitData,
    ): 'conyard' | 'power' | 'refinery' | 'factory' | 'defense' | 'tech' | 'superweapon' {
        if (Boolean(raw.rules?.constructionYard) || code.endsWith('CNST')) return 'conyard';
        if (code.endsWith('POWR') || code === 'NANRCT') return 'power';
        if (code.endsWith('REFN') || Boolean(raw.rules?.refinery)) return 'refinery';
        if (code === 'NAIRON' || code === 'NAMISL' || code === 'GACSPH' || code === 'GAWEAT') {
            return 'superweapon';
        }
        if (
            code === 'TESLA' ||
            code === 'ATESLA' ||
            code === 'PRISM' ||
            code === 'NASAM' ||
            code === 'PATRIOT' ||
            code === 'NAFLAK' ||
            code === 'NALASR' ||
            code === 'GAPILL' ||
            Boolean(raw.rules?.isBaseDefense)
        ) {
            return 'defense';
        }
        if (code.endsWith('WEAP') || code.endsWith('HAND') || code.endsWith('PILE') || code.endsWith('YARD')) {
            return 'factory';
        }
        return 'tech';
    }

    getActiveTactic(): string {
        return this.activeTactic;
    }
}

/**
 * Register AI Carry (AI 代打) in BotRegistry so it appears in the Skirmish Lobby
 * AI selector dropdown without polluting localStorage uploaded bot persistence.
 */
export function registerAiCarryBot(): void {
    const registry = BotRegistry.getInstance();
    if (registry.has(AI_CARRY_BOT_ID)) {
        return;
    }
    registry.register({
        id: AI_CARRY_BOT_ID,
        displayName: AI_CARRY_DISPLAY_NAME,
        version: '0.1.0',
        author: 'AI Carry',
        description: 'Local-LLM dual-loop AI Carry bridge bot (ws://127.0.0.1:8790/ws/engine).',
        builtIn: false,
        factory: (name: string, country: string): ThirdPartyBotInterface => {
            const inner = new AiCarryBot(name, country);
            const bindContext = (ctx: any): GameApi => {
                if (ctx && ctx.gameApi) {
                    inner.setContext(
                        new BotContext(
                            ctx.gameApi,
                            { name, actions: ctx.actionsApi, production: ctx.productionApi },
                            ctx.logger ?? { setDebugLevel() {} },
                        ),
                    );
                    return ctx.gameApi as GameApi;
                }
                return ctx as GameApi;
            };
            return {
                id: AI_CARRY_BOT_ID,
                displayName: AI_CARRY_DISPLAY_NAME,
                version: '0.1.0',
                author: 'AI Carry',
                description: 'AI Carry WebSocket Bridge Bot',
                onGameStart(ctx: any): void {
                    const gameApi = bindContext(ctx);
                    inner.onGameStart(gameApi);
                },
                onGameTick(ctx: any): void {
                    const gameApi = bindContext(ctx);
                    inner.onGameTick(gameApi);
                },
                onGameEvent(event: any, gameApi: any): void {
                    inner.onGameEvent(event, gameApi);
                },
                dispose(): void {
                    inner.dispose();
                },
            };
        },
    });
}

