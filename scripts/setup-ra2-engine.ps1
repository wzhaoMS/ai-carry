#Requires -Version 5.1
<#
.SYNOPSIS
    Idempotently bootstrap and build the GPL-3.0 open-source Web Red Alert 2 engine
    (huangkaoya/ts-redalert2) wired with AI Carry's AiCarryBot.ts bridge.

.DESCRIPTION
    - Clones https://github.com/huangkaoya/ts-redalert2.git (--depth 1) into engines/ts-redalert2 if missing.
    - Copies bridges/ts_redalert2/AiCarryBot.ts into engines/ts-redalert2/src/game/bot/AiCarryBot.ts.
    - Idempotently patches BotFactory.ts, main.tsx, and vite.config.ts (all inside gitignored engines/).
    - Installs JS dependencies, verifies TypeScript types, and runs Vite production build.
    - Downloads/commits ZERO EA .MIX game artwork in ai-carry; upstream ts-redalert2 ships its own
      config/string tables, while core RA2 ra2.mix / language.mix / multi.mix must come from your
      own legally obtained RA2 copy (imported in the browser UI or linked via scripts/link-steam-ra2.ps1).
#>
[CmdletBinding()]
param(
    [switch]$SkipInstall,
    [switch]$SkipBuild,
    [switch]$ForceInstall
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$EngineDir = Join-Path $RepoRoot 'engines\ts-redalert2'
$BridgeDir = Join-Path $RepoRoot 'bridges\ts_redalert2'
$BotDir = Join-Path $EngineDir 'src\game\bot'
$BridgeSrc = Join-Path $BridgeDir 'AiCarryBot.ts'
$OverlaySrc = Join-Path $BridgeDir 'AiCarryOverlay.ts'
$HooksSrc = Join-Path $BridgeDir 'AiCarryDemoHooks.ts'
$BotFactoryPath = Join-Path $EngineDir 'src\game\bot\BotFactory.ts'
$BotManagerPath = Join-Path $EngineDir 'src\game\BotManager.ts'
$HomeScreenPath = Join-Path $EngineDir 'src\gui\screen\mainMenu\main\HomeScreen.ts'
$SkirmishScreenPath = Join-Path $EngineDir 'src\gui\screen\mainMenu\lobby\SkirmishScreen.ts'
$MinimapPath = Join-Path $EngineDir 'src\gui\screen\game\component\Minimap.tsx'
$WorldViewPath = Join-Path $EngineDir 'src\gui\screen\game\WorldView.ts'
$AnimLoopPath = Join-Path $EngineDir 'src\engine\GameAnimationLoop.ts'
$GameScreenPath = Join-Path $EngineDir 'src\gui\screen\game\GameScreen.ts'
$MainTsxPath = Join-Path $EngineDir 'src\main.tsx'
$ViteConfigPath = Join-Path $EngineDir 'vite.config.ts'
$UpstreamRepo = 'https://github.com/huangkaoya/ts-redalert2.git'

function Write-Step([string]$Message) {
    Write-Host "[setup-ra2] $Message" -ForegroundColor Cyan
}

function Write-Utf8NoBom([string]$Path, [string]$Content) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

foreach ($requiredSrc in @($BridgeSrc, $OverlaySrc, $HooksSrc)) {
    if (-not (Test-Path $requiredSrc)) {
        throw "Missing AI Carry bridge source: $requiredSrc"
    }
}

# 1. Clone ts-redalert2 if not already present
if (-not (Test-Path (Join-Path $EngineDir '.git'))) {
    Write-Step "Cloning $UpstreamRepo into $EngineDir ..."
    $enginesParent = Split-Path $EngineDir -Parent
    if (-not (Test-Path $enginesParent)) {
        New-Item -ItemType Directory -Force -Path $enginesParent | Out-Null
    }
    git clone --depth 1 $UpstreamRepo $EngineDir
    if ($LASTEXITCODE -ne 0) {
        throw "git clone failed with exit code $LASTEXITCODE"
    }
} else {
    Write-Step "Engine checkout already exists at $EngineDir (skipping clone)."
}

# 2. Sync AI Carry bridge modules into engine bot directory
Write-Step "Syncing AiCarryBot.ts, AiCarryOverlay.ts, AiCarryDemoHooks.ts -> $BotDir"
Copy-Item -Path $BridgeSrc -Destination (Join-Path $BotDir 'AiCarryBot.ts') -Force
Copy-Item -Path $OverlaySrc -Destination (Join-Path $BotDir 'AiCarryOverlay.ts') -Force
Copy-Item -Path $HooksSrc -Destination (Join-Path $BotDir 'AiCarryDemoHooks.ts') -Force

# 3. Idempotently patch BotFactory.ts
Write-Step "Patching BotFactory.ts (idempotent)..."
$bfContent = [System.IO.File]::ReadAllText($BotFactoryPath)
if ($bfContent -notmatch 'AI_CARRY_BOT_ID') {
    $bfImportAnchor = "import { ThirdPartyBotAdapter } from '../ai/thirdpartbot/ThirdPartyBotAdapter';"
    if ($bfContent -notmatch [regex]::Escape($bfImportAnchor)) {
        throw "Unexpected BotFactory.ts structure: missing ThirdPartyBotAdapter import"
    }
    $bfContent = $bfContent.Replace(
        $bfImportAnchor,
        "$bfImportAnchor`nimport { AiCarryBot, AI_CARRY_BOT_ID, shouldUseAiCarryQuery } from './AiCarryBot';"
    )

    $bfFieldAnchor = "    private botsLib: any;"
    if ($bfContent -notmatch [regex]::Escape($bfFieldAnchor)) {
        throw "Unexpected BotFactory.ts structure: missing botsLib field"
    }
    $bfContent = $bfContent.Replace(
        $bfFieldAnchor,
        "$bfFieldAnchor`n    private aiCarryAssigned = false;"
    )

    $bfCustomAnchor = "            const registry = BotRegistry.getInstance();"
    if ($bfContent -notmatch [regex]::Escape($bfCustomAnchor)) {
        throw "Unexpected BotFactory.ts structure: missing BotRegistry lookup"
    }
    $bfCustomPatch = @"
            if (player.customBotId === AI_CARRY_BOT_ID) {
                console.info(``[BotFactory] Using AI Carry bridge bot for "`${player.name}"``);
                this.aiCarryAssigned = true;
                return new AiCarryBot(player.name, player.country.name);
            }
            const registry = BotRegistry.getInstance();
"@.TrimEnd("`r", "`n")
    $bfContent = $bfContent.Replace($bfCustomAnchor, $bfCustomPatch)

    $bfUploadedAnchor = @"
            if (uploadedBots.length > 0) {
                const meta = uploadedBots[0];
                console.info(``[BotFactory] Using uploaded bot "`${meta.displayName}" for "`${player.name}"``);
                return new ThirdPartyBotAdapter(player.name, player.country.name, meta);
            }
"@.TrimEnd("`r", "`n")
    $bfUploadedPatch = @"
            if (uploadedBots.length > 0) {
                const meta = uploadedBots[0];
                if (meta.id === AI_CARRY_BOT_ID) {
                    console.info(``[BotFactory] Using AI Carry bridge bot for "`${player.name}"``);
                    this.aiCarryAssigned = true;
                    return new AiCarryBot(player.name, player.country.name);
                }
                console.info(``[BotFactory] Using uploaded bot "`${meta.displayName}" for "`${player.name}"``);
                return new ThirdPartyBotAdapter(player.name, player.country.name, meta);
            }
"@.TrimEnd("`r", "`n")
    $bfNorm = $bfContent.Replace("`r`n", "`n")
    $bfAnchorNorm = $bfUploadedAnchor.Replace("`r`n", "`n")
    $bfPatchNorm = $bfUploadedPatch.Replace("`r`n", "`n")
    if ($bfNorm.Contains($bfAnchorNorm)) {
        $bfContent = $bfNorm.Replace($bfAnchorNorm, $bfPatchNorm)
    }

    $bfNormalAnchor = "            return new BuiltInBotAdapter(player.name, player.country.name);"
    if ($bfContent -notmatch [regex]::Escape($bfNormalAnchor)) {
        throw "Unexpected BotFactory.ts structure: missing BuiltInBotAdapter return"
    }
    $bfNormalPatch = @"
            if (!this.aiCarryAssigned && shouldUseAiCarryQuery()) {
                console.info(``[BotFactory] ?aicarry=1 active - assigning AI Carry bridge bot to "`${player.name}"``);
                this.aiCarryAssigned = true;
                return new AiCarryBot(player.name, player.country.name);
            }
            if (typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('aicarry_demo') === '1') {
                console.info(``[BotFactory] Upgrading enemy "`${player.name}" (`${player.country.name}) to Grandmaster AI Carry rival``);
                return new AiCarryBot(player.name, player.country.name, '', true);
            }
            return new BuiltInBotAdapter(player.name, player.country.name);
"@.TrimEnd("`r", "`n")
    $bfContent = $bfContent.Replace($bfNormalAnchor, $bfNormalPatch).Replace("`r`n", "`n")

    Write-Utf8NoBom $BotFactoryPath $bfContent
    Write-Step "BotFactory.ts patched."
} else {
    $bfNorm = ([System.IO.File]::ReadAllText($BotFactoryPath)).Replace("`r`n", "`n")
    if ($bfNorm -notmatch 'Grandmaster AI Carry rival') {
        $bfNorm = $bfNorm.Replace(
            "            return new BuiltInBotAdapter(player.name, player.country.name);",
            "            if (typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('aicarry_demo') === '1') {`n                console.info(``[BotFactory] Upgrading enemy `"`${player.name}`" (`${player.country.name}) to Grandmaster AI Carry rival``);`n                return new AiCarryBot(player.name, player.country.name, '', true);`n            }`n            return new BuiltInBotAdapter(player.name, player.country.name);"
        )
        Write-Utf8NoBom $BotFactoryPath $bfNorm
        Write-Step "BotFactory.ts upgraded with Grandmaster AI Carry rivals."
    } else {
        Write-Step "BotFactory.ts already wired for AI Carry."
    }
}

# 4. Idempotently patch main.tsx to register AI Carry in Skirmish Lobby dropdown
Write-Step "Patching main.tsx (idempotent)..."
$mainContent = [System.IO.File]::ReadAllText($MainTsxPath)
if ($mainContent -notmatch 'registerAiCarryBot') {
    $mainAnchor = "registerBuiltInBot();"
    if ($mainContent -notmatch [regex]::Escape($mainAnchor)) {
        throw "Unexpected main.tsx structure: missing registerBuiltInBot()"
    }
    $mainPatch = @"
import { registerAiCarryBot } from './game/bot/AiCarryBot';
registerBuiltInBot();
registerAiCarryBot();
"@.TrimEnd("`r", "`n")
    $mainContent = $mainContent.Replace($mainAnchor, $mainPatch)
    Write-Utf8NoBom $MainTsxPath $mainContent
    Write-Step "main.tsx patched."
} else {
    Write-Step "main.tsx already registers AI Carry."
}

# 5. Idempotently patch vite.config.ts for local HTTP mode (AI_CARRY_HTTP=1) & strict 127.0.0.1 bind
Write-Step "Patching vite.config.ts for AI_CARRY_HTTP=1 and 127.0.0.1 bind (idempotent)..."
$viteContent = [System.IO.File]::ReadAllText($ViteConfigPath)
$viteNorm = $viteContent.Replace("`r`n", "`n")
$viteChanged = $false
if ($viteNorm -notmatch 'AI_CARRY_HTTP') {
    $viteNorm = $viteNorm.Replace(
        "const devPort = 4000;",
        "const devPort = Number(process.env.AI_CARRY_ENGINE_PORT || 4000);`nconst usePlainHttp = process.env.AI_CARRY_HTTP === '1';"
    )
    $viteNorm = $viteNorm.Replace(
        "plugins: [react(), ...(manualHttpsConfig ? [] : [basicSsl()])],",
        "plugins: [react(), ...(usePlainHttp || manualHttpsConfig ? [] : [basicSsl()])],"
    )
    $viteNorm = $viteNorm.Replace(
        "        https: manualHttpsConfig ?? {},",
        "        ...(usePlainHttp ? {} : { https: manualHttpsConfig ?? {} }),"
    )
    $viteNorm = $viteNorm.Replace(
        "    preview: {`n        host: '0.0.0.0',`n        port: devPort,`n        strictPort: true,`n    },",
        "    preview: {`n        host: '127.0.0.1',`n        port: devPort,`n        strictPort: true,`n        headers: {`n            'Cross-Origin-Embedder-Policy': 'require-corp',`n            'Cross-Origin-Opener-Policy': 'same-origin',`n        },`n    },"
    )
    $viteChanged = $true
}
if ($viteNorm -match "host:\s*['""]0\.0\.0\.0['""]") {
    $viteNorm = [regex]::Replace($viteNorm, "host:\s*['""]0\.0\.0\.0['""]", "host: '127.0.0.1'")
    $viteChanged = $true
}
if ($viteChanged) {
    Write-Utf8NoBom $ViteConfigPath $viteNorm
    Write-Step "vite.config.ts patched (AI_CARRY_HTTP + 127.0.0.1 bind)."
} else {
    Write-Step "vite.config.ts already patched (AI_CARRY_HTTP + 127.0.0.1 bind)."
}

# 5b. Idempotently patch BotManager.ts (co-pilot local human seat in demo/pilot mode)
Write-Step "Patching BotManager.ts (idempotent)..."
$bmNorm = ([System.IO.File]::ReadAllText($BotManagerPath)).Replace("`r`n", "`n")
$bmChanged = $false
if ($bmNorm -notmatch 'shouldPilotHumanSeat') {
    if ($bmNorm -notmatch "import \{ AiCarryBot \} from '\./bot/AiCarryBot';") {
        $bmImportAnchor = "import { BotContext } from './bot/BotContext';"
        if (-not $bmNorm.Contains($bmImportAnchor)) {
            throw "Unexpected BotManager.ts structure: missing BotContext import"
        }
        $bmNorm = $bmNorm.Replace($bmImportAnchor, "$bmImportAnchor`nimport { AiCarryBot } from './bot/AiCarryBot';`nimport { shouldPilotHumanSeat } from './bot/AiCarryDemoHooks';")
    } else {
        $bmNorm = $bmNorm.Replace("import { AiCarryBot } from './bot/AiCarryBot';", "import { AiCarryBot } from './bot/AiCarryBot';`nimport { shouldPilotHumanSeat } from './bot/AiCarryDemoHooks';")
    }

    $bmOldBlock = @"
        const pilotHuman =
            typeof window !== 'undefined' &&
            (new URLSearchParams(window.location.search).get('aicarry_demo') === '1' ||
                new URLSearchParams(window.location.search).get('aicarry_pilot') === '1');
        if (pilotHuman) {
            const human = game.getCombatants().find((c: any) => !c.isAi && !c.isObserver);
            if (human && !this.bots.has(human)) {
                console.info(``[AI Carry] Co-piloting local player seat "`${human.name}" (`${human.country?.name})``);
                this.bots.set(human, new AiCarryBot(human.name, human.country?.name ?? 'Russians'));
            }
        }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $bmNewBlock = @"
        if (shouldPilotHumanSeat()) {
            const human = game.getCombatants().find((c: any) => !c.isAi && !c.isObserver);
            if (human && !this.bots.has(human)) {
                console.info(``[AI Carry] Co-piloting local player seat "`${human.name}" (`${human.country?.name})``);
                this.bots.set(human, new AiCarryBot(human.name, human.country?.name ?? 'Russians'));
            }
        }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    if ($bmNorm.Contains($bmOldBlock)) {
        $bmNorm = $bmNorm.Replace($bmOldBlock, $bmNewBlock)
    } else {
        $bmLoopAnchor = "        for (const combatant of game.getCombatants().filter((c: any) => c.isAi)) {`n            this.bots.set(combatant, this.botFactory.create(combatant));`n        }"
        if (-not $bmNorm.Contains($bmLoopAnchor)) {
            throw "Unexpected BotManager.ts structure: missing AI combatant init loop"
        }
        $bmNorm = $bmNorm.Replace($bmLoopAnchor, "$bmLoopAnchor`n$bmNewBlock")
    }
    $bmChanged = $true
}
if ($bmChanged) {
    Write-Utf8NoBom $BotManagerPath $bmNorm
    Write-Step "BotManager.ts patched."
} else {
    Write-Step "BotManager.ts already wired for AI Carry."
}

# 5c. Idempotently patch HomeScreen.ts (auto-enter Skirmish on ?aicarry_demo=1)
Write-Step "Patching HomeScreen.ts (idempotent)..."
$hsNorm = ([System.IO.File]::ReadAllText($HomeScreenPath)).Replace("`r`n", "`n")
if ($hsNorm -notmatch '__aiCarryDemoEntered') {
    $hsAnchor = "            this.controller.showVersion(this.appVersion);"
    if (-not $hsNorm.Contains($hsAnchor)) {
        throw "Unexpected HomeScreen.ts structure: missing showVersion anchor"
    }
    $hsPatch = @"
            this.controller.showVersion(this.appVersion);
            if (typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('aicarry_demo') === '1' && !(window as any).__aiCarryDemoEntered) {
                (window as any).__aiCarryDemoEntered = true;
                setTimeout(() => this.controller?.goToScreen(MainMenuScreenType.Skirmish), 250);
            }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $hsNorm = $hsNorm.Replace($hsAnchor, $hsPatch)
    Write-Utf8NoBom $HomeScreenPath $hsNorm
    Write-Step "HomeScreen.ts patched."
} else {
    Write-Step "HomeScreen.ts already patched."
}

# 5d. Idempotently patch SkirmishScreen.ts (rotating smallest land map + Soviet Red + 1-2 AI-Normal + 30k + 10 units)
Write-Step "Patching SkirmishScreen.ts (idempotent)..."
$skNorm = ([System.IO.File]::ReadAllText($SkirmishScreenPath)).Replace("`r`n", "`n")
$skChanged = $false
if ($skNorm -notmatch 'selectSmallDemoLandMap') {
    if ($skNorm -notmatch 'SlotOccupation') {
        $skNorm = $skNorm.Replace(
            "import { LobbyType } from '@/gui/screen/mainMenu/lobby/component/viewmodel/lobby';",
            "import { LobbyType, SlotOccupation } from '@/gui/screen/mainMenu/lobby/component/viewmodel/lobby';"
        )
    }
    if ($skNorm -notmatch "from '@/game/gameopts/GameOpts'") {
        $skNorm = $skNorm.Replace(
            "import { MapFile } from '@/data/MapFile';",
            "import { AiDifficulty } from '@/game/gameopts/GameOpts';`nimport { MapFile } from '@/data/MapFile';"
        )
    }
    $skImportAnchor = "import { BotRegistry } from '@/game/ai/thirdpartbot/BotRegistry';"
    if (-not $skNorm.Contains($skImportAnchor)) {
        throw "Unexpected SkirmishScreen.ts structure: missing BotRegistry import"
    }
    $skNorm = $skNorm.Replace(
        $skImportAnchor,
        "$skImportAnchor`nimport { getAiCarryRound, isAiCarryDemoMode, pickSovietRedColor, selectSmallDemoLandMap } from '@/game/bot/AiCarryDemoHooks';"
    )

    $skNewDemoBlock = @"
        if (isAiCarryDemoMode() && !(window as any).__aiCarryDemoLaunched) {
            (window as any).__aiCarryDemoLaunched = true;
            try {
                const mode = this.gameModes.getById(controller.getGameOpts().gameMode) ?? this.gameModes.getAll()[0];
                const pickedMap = await selectSmallDemoLandMap(this.mapList, this.mapFileLoader, (mode as any)?.mapFilter, getAiCarryRound());
                if (pickedMap) {
                    controller.applyMapSelection({ gameMode: mode, mapName: pickedMap.entry.fileName, changedMapFile: pickedMap.loaded });
                }
                const maxSlots = Number(controller.getGameOpts().maxSlots ?? 2);
                // Clear existing AI slots first so Slot 0 can claim iconic Soviet Red cleanly
                for (let slotIdx = 1; slotIdx < maxSlots; slotIdx += 1) {
                    try {
                        this.buildFormProps().onSlotChange(SlotOccupation.Closed, slotIdx);
                    } catch { }
                }
                const p0 = this.buildFormProps();
                const countries: string[] = p0.availablePlayerCountries ?? [];
                const soviet = countries.find((c: string) => /russian|soviet/i.test(c));
                if (soviet) {
                    p0.onCountrySelect(soviet, 0);
                }
                const pColor = this.buildFormProps();
                const redColor = pickSovietRedColor(pColor.availablePlayerColors);
                if (redColor) {
                    pColor.onColorSelect(redColor, 0);
                }
                // Populate ALL remaining slots (up to 7 enemies = TRUE 1v7 GAUNTLET!)
                const opponentCount = Math.min(7, Math.max(1, maxSlots - 1));
                for (let slotIdx = 1; slotIdx <= opponentCount; slotIdx += 1) {
                    this.buildFormProps().onSlotChange(SlotOccupation.Occupied, slotIdx, AiDifficulty.Normal);
                }
                const p2 = this.buildFormProps();
                const maxCred = Number(p2.mpDialogSettings?.maxMoney ?? 10000);
                p2.onChangeCredits(Math.min(Math.max(10000, maxCred), 30000));
                p2.onChangeUnitCount(Math.min(Number(p2.mpDialogSettings?.maxUnitCount ?? 10), 10));
                p2.onChangeGameSpeed(4);
                this.updateMapPreview();
                this.initView();
                setTimeout(() => this.handleStartGame(), 350);
                return;
            } catch (err) {
                console.warn('[AI Carry Demo] Auto-launch failed, falling back to manual lobby:', err);
            }
        }
"@.Replace("`r`n", "`n").TrimEnd("`n")

    $oldDemoPattern = [regex]"        const qs = typeof window !== 'undefined' \? new URLSearchParams\(window\.location\.search\) : null;[\s\S]*?            \}\n        \}"
    if ($oldDemoPattern.IsMatch($skNorm)) {
        $skNorm = $oldDemoPattern.Replace($skNorm, $skNewDemoBlock, 1)
    } else {
        $skAnchor = "        // Bail out if the screen was left or re-entered during initialization`n        if (this.pregameController !== controller) {`n            return;`n        }"
        if (-not $skNorm.Contains($skAnchor)) {
            throw "Unexpected SkirmishScreen.ts structure: missing createGame anchor"
        }
        $skNorm = $skNorm.Replace($skAnchor, "$skAnchor`n`n$skNewDemoBlock")
    }
    $skChanged = $true
} elseif ($skNorm -notmatch 'getAiCarryRound') {
    $skNorm = $skNorm.Replace(
        "import { isAiCarryDemoMode, pickSovietRedColor, selectSmallDemoLandMap } from '@/game/bot/AiCarryDemoHooks';",
        "import { getAiCarryRound, isAiCarryDemoMode, pickSovietRedColor, selectSmallDemoLandMap } from '@/game/bot/AiCarryDemoHooks';"
    )
    $skNorm = $skNorm.Replace(
        "await selectSmallDemoLandMap(this.mapList, this.mapFileLoader, (mode as any)?.mapFilter);",
        "await selectSmallDemoLandMap(this.mapList, this.mapFileLoader, (mode as any)?.mapFilter, getAiCarryRound());"
    )
    $skChanged = $true
}
if ($skNorm -match 'Math\.min\(3, Math\.max\(1, maxSlots - 1\)\)') {
    $skNorm = $skNorm.Replace('Math.min(3, Math.max(1, maxSlots - 1))', 'Math.min(7, Math.max(1, maxSlots - 1))')
    $skChanged = $true
}
if ($skNorm -match 'AiDifficulty\.Brutal') {
    $skNorm = $skNorm.Replace('AiDifficulty.Brutal', 'AiDifficulty.Normal')
    $skChanged = $true
}
if ($skNorm -match 'p2\.onChangeGameSpeed\(5\);') {
    $skNorm = $skNorm.Replace('p2.onChangeGameSpeed(5);', 'p2.onChangeGameSpeed(4);')
    $skChanged = $true
}
if ($skChanged) {
    Write-Utf8NoBom $SkirmishScreenPath $skNorm
    Write-Step "SkirmishScreen.ts patched (rotating compact land map + Soviet Red + 1-3 AI-Brutal + 30k + 10 units)."
} else {
    Write-Step "SkirmishScreen.ts already patched."
}

# 5e. Idempotently patch Minimap.tsx (viewer no-fog shroud override)
Write-Step "Patching Minimap.tsx (idempotent)..."
$mmNorm = ([System.IO.File]::ReadAllText($MinimapPath)).Replace("`r`n", "`n")
if ($mmNorm -notmatch 'setShroudOverride') {
    $mmImportAnchor = "import { GameSpeed } from `"../../../../game/GameSpeed`";"
    if (-not $mmNorm.Contains($mmImportAnchor)) {
        throw "Unexpected Minimap.tsx structure: missing GameSpeed import"
    }
    $mmNorm = $mmNorm.Replace($mmImportAnchor, "$mmImportAnchor`nimport { getInitialViewerNoFog } from `"../../../../game/bot/AiCarryDemoHooks`";")

    $mmFieldAnchor = "    private shroud: any;"
    if (-not $mmNorm.Contains($mmFieldAnchor)) {
        throw "Unexpected Minimap.tsx structure: missing shroud field"
    }
    $mmNorm = $mmNorm.Replace($mmFieldAnchor, "$mmFieldAnchor`n    private shroudOverrideNoFog: boolean = false;")

    $mmCtorAnchor = "        this.shroud = this.localPlayer &&`n            game.mapShroudTrait.getPlayerShroud(this.localPlayer);"
    if (-not $mmNorm.Contains($mmCtorAnchor)) {
        throw "Unexpected Minimap.tsx structure: missing shroud ctor init"
    }
    $mmNorm = $mmNorm.Replace(
        $mmCtorAnchor,
        "        this.shroudOverrideNoFog = getInitialViewerNoFog();`n        this.shroud = (!this.shroudOverrideNoFog && this.localPlayer)`n            ? game.mapShroudTrait.getPlayerShroud(this.localPlayer)`n            : undefined;"
    )

    $mmMethodAnchor = "    changeLocalPlayer(localPlayer: any): void {"
    if (-not $mmNorm.Contains($mmMethodAnchor)) {
        throw "Unexpected Minimap.tsx structure: missing changeLocalPlayer method"
    }
    $mmMethodPatch = @"
    setShroudOverride(noFog: boolean): void {
        const next = Boolean(noFog);
        if (this.shroudOverrideNoFog === next) {
            return;
        }
        this.shroudOverrideNoFog = next;
        this.shroud?.onChange.unsubscribe(this.handleShroudUpdate);
        this.shroud = (!this.shroudOverrideNoFog && this.localPlayer)
            ? this.game.mapShroudTrait.getPlayerShroud(this.localPlayer)
            : undefined;
        this.shroud?.onChange.subscribe(this.handleShroudUpdate);
        this.minimapModel = new MinimapModel(this.game.map.tiles, this.game.map.tileOccupation, this.shroud, this.localPlayer, this.game.alliances, this.game.rules.general.paradrop);
        this.forceRerender();
    }
    changeLocalPlayer(localPlayer: any): void {
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $mmNorm = $mmNorm.Replace($mmMethodAnchor, $mmMethodPatch)
    $mmNorm = $mmNorm.Replace(
        "        this.shroud = this.localPlayer &&`n            this.game.mapShroudTrait.getPlayerShroud(this.localPlayer);",
        "        this.shroud = (!this.shroudOverrideNoFog && this.localPlayer)`n            ? this.game.mapShroudTrait.getPlayerShroud(this.localPlayer)`n            : undefined;"
    )
    Write-Utf8NoBom $MinimapPath $mmNorm
    Write-Step "Minimap.tsx patched."
} else {
    Write-Step "Minimap.tsx already patched."
}

# 5f. Idempotently patch WorldView.ts (viewer no-fog shroud toggle)
Write-Step "Patching WorldView.ts (idempotent)..."
$wvNorm = ([System.IO.File]::ReadAllText($WorldViewPath)).Replace("`r`n", "`n")
if ($wvNorm -notmatch 'setViewerNoFog') {
    $wvImportAnchor = "import { Coords } from '@/game/Coords';"
    if (-not $wvNorm.Contains($wvImportAnchor)) {
        throw "Unexpected WorldView.ts structure: missing Coords import"
    }
    $wvNorm = $wvNorm.Replace($wvImportAnchor, "$wvImportAnchor`nimport { getInitialViewerNoFog } from '@/game/bot/AiCarryDemoHooks';")

    $wvFieldAnchor = "    private renderableManager?: RenderableManager;"
    if (-not $wvNorm.Contains($wvFieldAnchor)) {
        throw "Unexpected WorldView.ts structure: missing renderableManager field"
    }
    $wvNorm = $wvNorm.Replace($wvFieldAnchor, "$wvFieldAnchor`n    private currentLocalPlayer?: any;`n    private viewerNoFog = false;")

    $wvShroudAnchor = "        const playerShroud = localPlayer ? this.game.mapShroudTrait.getPlayerShroud(localPlayer) : undefined;"
    if (-not $wvNorm.Contains($wvShroudAnchor)) {
        throw "Unexpected WorldView.ts structure: missing playerShroud init"
    }
    $wvNorm = $wvNorm.Replace(
        $wvShroudAnchor,
        "        this.currentLocalPlayer = localPlayer;`n        this.viewerNoFog = getInitialViewerNoFog();`n        const playerShroud = (!this.viewerNoFog && localPlayer) ? this.game.mapShroudTrait.getPlayerShroud(localPlayer) : undefined;"
    )

    $wvChangeAnchor = @"
    changeLocalPlayer(player: any): void {
        const shroud = player ? this.game.mapShroudTrait.getPlayerShroud(player) : undefined;
        this.worldSound?.changeLocalPlayer(player, shroud);
        this.mapRenderable?.setShroud(shroud);
    }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $wvChangePatch = @"
    changeLocalPlayer(player: any): void {
        this.currentLocalPlayer = player;
        const shroud = (!this.viewerNoFog && player) ? this.game.mapShroudTrait.getPlayerShroud(player) : undefined;
        this.worldSound?.changeLocalPlayer(player, shroud);
        this.mapRenderable?.setShroud(shroud);
    }
    setViewerNoFog(noFog: boolean): void {
        this.viewerNoFog = Boolean(noFog);
        const player = this.currentLocalPlayer;
        const shroud = (!this.viewerNoFog && player) ? this.game.mapShroudTrait.getPlayerShroud(player) : undefined;
        this.worldSound?.changeLocalPlayer(player, shroud);
        this.mapRenderable?.setShroud(shroud);
        this.minimap?.setShroudOverride?.(this.viewerNoFog);
    }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    if (-not $wvNorm.Contains($wvChangeAnchor)) {
        throw "Unexpected WorldView.ts structure: missing changeLocalPlayer method"
    }
    $wvNorm = $wvNorm.Replace($wvChangeAnchor, $wvChangePatch)
    Write-Utf8NoBom $WorldViewPath $wvNorm
    Write-Step "WorldView.ts patched."
} else {
    Write-Step "WorldView.ts already patched."
}

# 5g. Idempotently patch GameAnimationLoop.ts (smooth 5x-6x catchup cap so rendering never freezes)
Write-Step "Patching GameAnimationLoop.ts (idempotent)..."
$alNorm = ([System.IO.File]::ReadAllText($AnimLoopPath)).Replace("`r`n", "`n")
if ($alNorm -notmatch 'maxTicksPerFrame') {
    $alAnchor = "            if (this.turnMgrIsWaiting || (!this.options.skipFrames && deltaFrames > 1)) {`n                deltaFrames = 1;`n            }"
    if (-not $alNorm.Contains($alAnchor)) {
        throw "Unexpected GameAnimationLoop.ts structure: missing deltaFrames guard"
    }
    $alPatch = @"
            const maxTicksPerFrame = 16;
            if (this.turnMgrIsWaiting || (!this.options.skipFrames && deltaFrames > 1)) {
                deltaFrames = 1;
            }
            else if (deltaFrames > maxTicksPerFrame) {
                deltaFrames = maxTicksPerFrame;
            }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $alNorm = $alNorm.Replace($alAnchor, $alPatch)
    Write-Utf8NoBom $AnimLoopPath $alNorm
    Write-Step "GameAnimationLoop.ts patched."
} else {
    Write-Step "GameAnimationLoop.ts already patched."
}

# 5h. Idempotently patch GameScreen.ts (attach AiCarryDemoHooks: 5x speed, viewer no-fog, virtual cursor overlay, auto-rematch guard, strict postMessage)
Write-Step "Patching GameScreen.ts (idempotent)..."
$gsNorm = ([System.IO.File]::ReadAllText($GameScreenPath)).Replace("`r`n", "`n")
$gsChanged = $false
if ($gsNorm -notmatch 'attachAiCarryGameSession') {
    $gsImportAnchor = "import { Coords } from '@/game/Coords';"
    if (-not $gsNorm.Contains($gsImportAnchor)) {
        throw "Unexpected GameScreen.ts structure: missing Coords import"
    }
    $gsNorm = $gsNorm.Replace(
        $gsImportAnchor,
        "$gsImportAnchor`nimport { attachAiCarryGameSession, getInitialSpeedMultiplier, isAiCarryRematchPending } from '@/game/bot/AiCarryDemoHooks';"
    )

    $gsTurnAnchor = "        this.gameTurnMgr.init();"
    if (-not $gsNorm.Contains($gsTurnAnchor)) {
        throw "Unexpected GameScreen.ts structure: missing gameTurnMgr.init()"
    }
    $gsTurnPatch = @"
        const aiCarryInitSpeed = isSinglePlayer ? getInitialSpeedMultiplier() : undefined;
        if (aiCarryInitSpeed !== undefined) {
            game.desiredSpeed.value = aiCarryInitSpeed;
            game.speed.value = aiCarryInitSpeed;
        }
        this.gameTurnMgr.init();
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $gsNorm = $gsNorm.Replace($gsTurnAnchor, $gsTurnPatch)

    $gsStartAnchor = "        game.start?.();"
    if (-not $gsNorm.Contains($gsStartAnchor)) {
        throw "Unexpected GameScreen.ts structure: missing game.start()"
    }
    $gsStartPatch = @"
        const aiCarrySession = attachAiCarryGameSession({
            game,
            localPlayer,
            worldView: this.worldView,
            worldScene,
            minimap: this.minimap,
            renderer: this.renderer,
            hud: this.hud,
            uiScene: this.uiScene,
            sidebarModel: this.sidebarModel,
            playerUi: this.playerUi,
            isSinglePlayer: this.isSinglePlayer,
        });
        this.disposables.add(aiCarrySession);
        game.start?.();
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $gsNorm = $gsNorm.Replace($gsStartAnchor, $gsStartPatch)

    $gsBudgetAnchor = "            skipBudgetMillis: 8,"
    if ($gsNorm.Contains($gsBudgetAnchor)) {
        $gsNorm = $gsNorm.Replace($gsBudgetAnchor, "            skipBudgetMillis: (getInitialSpeedMultiplier() ?? 0) > 3 ? 20 : 8,")
    }
    $gsChanged = $true
}
if ($gsNorm -notmatch 'if \(isAiCarryRematchPending\(\)\)') {
    if ($gsNorm -notmatch 'isAiCarryRematchPending') {
        $gsNorm = $gsNorm.Replace(
            "import { attachAiCarryGameSession, getInitialSpeedMultiplier } from '@/game/bot/AiCarryDemoHooks';",
            "import { attachAiCarryGameSession, getInitialSpeedMultiplier, isAiCarryRematchPending } from '@/game/bot/AiCarryDemoHooks';"
        )
    }
    $gsSleepAnchor = "            await sleep(5000);"
    if (-not $gsNorm.Contains($gsSleepAnchor)) {
        throw "Unexpected GameScreen.ts structure: missing onGameEnd sleep(5000)"
    }
    $gsSleepPatch = @"
            await sleep(5000);
            if (isAiCarryRematchPending()) {
                return;
            }
"@.Replace("`r`n", "`n").TrimEnd("`n")
    $gsNorm = $gsNorm.Replace($gsSleepAnchor, $gsSleepPatch)
    $gsChanged = $true
}
if ($gsChanged) {
    Write-Utf8NoBom $GameScreenPath $gsNorm
    Write-Step "GameScreen.ts patched."
} else {
    Write-Step "GameScreen.ts already patched."
}

# 5n. Fix Three.js r183 double-gamma overexposure on bright Urban/Snow maps (idempotent)
$GameResPath = Join-Path $EngineDir 'src\engine\gameRes\GameRes.ts'
if (Test-Path $GameResPath) {
    $grNorm = ([System.IO.File]::ReadAllText($GameResPath)).Replace("`r`n", "`n")
    if ($grNorm -notmatch 'autoLocalArchive') {
        $grOld = "        let archiveUrlFallback = this.appConfig.gameResArchiveUrl;`n        while (!resourcesLoadedSuccessfully) {"
        $grNew = "        let archiveUrlFallback = this.appConfig.gameResArchiveUrl;`n        let autoArchiveTried = false;`n        while (!resourcesLoadedSuccessfully) {"
        $grPromptOld = "            const userSelection = await gameResBoxApi.promptForGameRes(archiveUrlFallback, !!this.appConfig.gameresBaseUrl && !this.modName);"
        $grPromptNew = @"
            const autoLocalArchive =
                !autoArchiveTried &&
                typeof window !== 'undefined' &&
                new URLSearchParams(window.location.search).get('aicarry_demo') === '1' &&
                typeof archiveUrlFallback === 'string' &&
                /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?\//i.test(archiveUrlFallback);
            if (autoLocalArchive) {
                autoArchiveTried = true;
            }
            const userSelection = autoLocalArchive
                ? new URL(archiveUrlFallback!)
                : await gameResBoxApi.promptForGameRes(archiveUrlFallback, !!this.appConfig.gameresBaseUrl && !this.modName);
"@.Replace("`r`n", "`n").TrimEnd("`n")
        if ($grNorm.Contains($grOld) -and $grNorm.Contains($grPromptOld)) {
            $grNorm = $grNorm.Replace($grOld, $grNew).Replace($grPromptOld, $grPromptNew)
            Write-Utf8NoBom $GameResPath $grNorm
            Write-Step "GameRes.ts patched (zero-click local loopback auto-import in demo/OBS mode)."
        }
    }
}

$RendererPath = Join-Path $EngineDir 'src\engine\gfx\Renderer.ts'
$TextureUtilsPath = Join-Path $EngineDir 'src\engine\gfx\TextureUtils.ts'
$LightingPath = Join-Path $EngineDir 'src\engine\Lighting.ts'
if (Test-Path $RendererPath) {
    $rn = ([System.IO.File]::ReadAllText($RendererPath)).Replace("`r`n", "`n")
    $rnOld = "renderer.outputColorSpace = (THREE as any).SRGBColorSpace ?? THREE.LinearSRGBColorSpace;"
    if ($rn.Contains($rnOld)) {
        Write-Utf8NoBom $RendererPath ($rn.Replace($rnOld, "renderer.outputColorSpace = THREE.LinearSRGBColorSpace;"))
        Write-Step "Renderer.ts patched (LinearSRGBColorSpace, fixes overexposure)."
    }
}
if (Test-Path $TextureUtilsPath) {
    $tu = ([System.IO.File]::ReadAllText($TextureUtilsPath)).Replace("`r`n", "`n")
    $tuOld = "texture.colorSpace = (THREE as any).SRGBColorSpace ?? THREE.LinearSRGBColorSpace;"
    if ($tu.Contains($tuOld)) {
        Write-Utf8NoBom $TextureUtilsPath ($tu.Replace($tuOld, "texture.colorSpace = THREE.NoColorSpace;"))
        Write-Step "TextureUtils.ts patched (NoColorSpace for 1:1 Westwood RA2 palettes)."
    }
}
if (Test-Path $LightingPath) {
    $lt = ([System.IO.File]::ReadAllText($LightingPath)).Replace("`r`n", "`n")
    $ltOld = "            .multiplyScalar(this.mapLighting.ambient +`n            this.mapLighting.ground +`n            this.computeLevel(type, tile.z + height) +`n            this.computeTileLightIntensity(tile));"
    $ltNew = "            .multiplyScalar(Math.min(1.15, this.mapLighting.ambient +`n            this.mapLighting.ground +`n            this.computeLevel(type, tile.z + height) +`n            this.computeTileLightIntensity(tile)));"
    if ($lt.Contains($ltOld)) {
        Write-Utf8NoBom $LightingPath ($lt.Replace($ltOld, $ltNew))
        Write-Step "Lighting.ts patched (highlight clamp 1.15, prevents Urban/Snow blowout)."
    }
}

# 6. Install dependencies
$nodeModulesDir = Join-Path $EngineDir 'node_modules'
$hasBun = $null -ne (Get-Command bun -ErrorAction SilentlyContinue)
if (-not $SkipInstall) {
    if ($ForceInstall -or -not (Test-Path (Join-Path $nodeModulesDir 'vite\package.json'))) {
        Push-Location $EngineDir
        try {
            if ($hasBun) {
                Write-Step "Installing dependencies via bun install..."
                bun install
            } else {
                Write-Step "Installing dependencies via npm install --legacy-peer-deps..."
                npm install --legacy-peer-deps --no-audit --no-fund
            }
            if ($LASTEXITCODE -ne 0) {
                throw "Dependency install failed with exit code $LASTEXITCODE"
            }
        } finally {
            Pop-Location
        }
    } else {
        Write-Step "node_modules already installed (use -ForceInstall to reinstall)."
    }
}

# 7. Type-check and Vite production build
if (-not $SkipBuild) {
    Push-Location $EngineDir
    try {
        Write-Step "Type-checking engine entry & AiCarryBot.ts..."
        if ($hasBun) {
            bun --bun tsc -p tsconfig.build.json --noEmit
        } else {
            & node .\node_modules\typescript\bin\tsc -p tsconfig.build.json --noEmit
        }
        if ($LASTEXITCODE -ne 0) {
            throw "TypeScript check failed with exit code $LASTEXITCODE"
        }

        Write-Step "Running Vite production build (AI_CARRY_HTTP=1)..."
        $prevBuildHttp = $env:AI_CARRY_HTTP
        $env:AI_CARRY_HTTP = '1'
        try {
            if ($hasBun) {
                bun --bun vite build
            } else {
                & node .\node_modules\vite\bin\vite.js build
            }
        } finally {
            if ($null -eq $prevBuildHttp) { Remove-Item Env:AI_CARRY_HTTP -ErrorAction SilentlyContinue } else { $env:AI_CARRY_HTTP = $prevBuildHttp }
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Vite build failed with exit code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }

    $distIndex = Join-Path $EngineDir 'dist\index.html'
    if (-not (Test-Path $distIndex)) {
        throw "Build completed without producing $distIndex"
    }
    Write-Step "Verified build output: $distIndex"
}

Write-Host ""
Write-Host "AI Carry + ts-redalert2 engine bootstrap complete!" -ForegroundColor Green
Write-Host "  Start War Room + RA2 Engine : .\scripts\start-ai-carry.ps1 -WithRA2Engine" -ForegroundColor Gray
Write-Host "  Zero EA .MIX game artwork was downloaded or committed by ai-carry." -ForegroundColor Yellow
Write-Host "  Upstream ts-redalert2 ships its own config/string tables; supply core ra2.mix / language.mix / multi.mix from your own legal RA2 copy (browser import or scripts/link-steam-ra2.ps1)." -ForegroundColor Yellow
