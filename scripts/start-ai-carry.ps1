#Requires -Version 5.1
<#
.SYNOPSIS
    Launch AI Carry (AI 代打) War Room & Fast/LLM Controller, and optionally the
    local open-source Web Red Alert 2 engine (ts-redalert2) on http://127.0.0.1:4000.

.EXAMPLE
    .\scripts\start-ai-carry.ps1
    Starts AI Carry backend + War Room HUD on http://127.0.0.1:8790.

.EXAMPLE
    .\scripts\start-ai-carry.ps1 -WithRA2Engine
    Starts AI Carry on http://127.0.0.1:8790 AND ts-redalert2 on http://127.0.0.1:4000.
#>
[CmdletBinding()]
param(
    [switch]$WithRA2Engine,
    [switch]$DevEngine,
    [switch]$NoLlm,
    [string]$BindHost = '127.0.0.1',
    [int]$Port = 8790,
    [int]$EnginePort = 4000,
    [string]$LlmUrl = '',
    [string]$Model = ''
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$EngineDir = Join-Path $RepoRoot 'engines\ts-redalert2'
$engineProc = $null

try {
    if ($WithRA2Engine) {
        $viteJs = Join-Path $EngineDir 'node_modules\vite\bin\vite.js'
        if (-not (Test-Path $viteJs)) {
            Write-Host "[ai-carry] ts-redalert2 is not bootstrapped yet. Running setup-ra2-engine.ps1..." -ForegroundColor Yellow
            & (Join-Path $PSScriptRoot 'setup-ra2-engine.ps1')
            if ($LASTEXITCODE -ne 0) {
                throw "setup-ra2-engine.ps1 failed with exit code $LASTEXITCODE"
            }
        }

        $distIndex = Join-Path $EngineDir 'dist\index.html'
        $usePreview = (-not $DevEngine) -and (Test-Path $distIndex)
        $viteRel = '.\node_modules\vite\bin\vite.js'
        $viteArgs = if ($usePreview) {
            @($viteRel, 'preview', '--host', $BindHost, '--port', "$EnginePort", '--strictPort')
        } else {
            @($viteRel, '--host', $BindHost, '--port', "$EnginePort", '--strictPort')
        }

        $prevHttp = $env:AI_CARRY_HTTP
        $prevPort = $env:AI_CARRY_ENGINE_PORT
        $env:AI_CARRY_HTTP = '1'
        $env:AI_CARRY_ENGINE_PORT = "$EnginePort"
        try {
            $modeLabel = if ($usePreview) { 'preview (dist/)' } else { 'dev (HMR)' }
            Write-Host "[ai-carry] Starting ts-redalert2 ($modeLabel) on http://${BindHost}:${EnginePort} ..." -ForegroundColor Cyan
            $engineProc = Start-Process -FilePath 'node' -ArgumentList $viteArgs -WorkingDirectory $EngineDir -PassThru -NoNewWindow
        } finally {
            if ($null -eq $prevHttp) { Remove-Item Env:AI_CARRY_HTTP -ErrorAction SilentlyContinue } else { $env:AI_CARRY_HTTP = $prevHttp }
            if ($null -eq $prevPort) { Remove-Item Env:AI_CARRY_ENGINE_PORT -ErrorAction SilentlyContinue } else { $env:AI_CARRY_ENGINE_PORT = $prevPort }
        }
    }

    $env:RA2_ENGINE_URL = "http://${BindHost}:${EnginePort}"

    Write-Host ""
    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host "  AI Carry · AI 代打  (Local LLM Dual-Loop Game Pilot)" -ForegroundColor Cyan
    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host "  战情室 / War Room HUD  : http://${BindHost}:${Port}" -ForegroundColor Green
    Write-Host "  OBS 叠加层 / Overlay   : http://${BindHost}:${Port}/?overlay=1" -ForegroundColor Green
    Write-Host "  引擎桥接 / Engine WS   : ws://${BindHost}:${Port}/ws/engine" -ForegroundColor Gray
    if ($WithRA2Engine) {
        $wsHost = if ($BindHost -eq '0.0.0.0') { '127.0.0.1' } else { $BindHost }
        $needsCustomWs = ($Port -ne 8790) -or ($wsHost -ne '127.0.0.1')
        $autoAssignUrl = if ($needsCustomWs) {
            "http://${BindHost}:${EnginePort}/?aicarry=1&aicarry_ws=ws://${wsHost}:${Port}/ws/engine"
        } else {
            "http://${BindHost}:${EnginePort}/?aicarry=1"
        }
        Write-Host "  红警 2 引擎 / RA2 Web  : http://${BindHost}:${EnginePort}" -ForegroundColor Yellow
        Write-Host "  一键代打 / Auto-Assign : $autoAssignUrl" -ForegroundColor Yellow
        if ($needsCustomWs) {
            Write-Host "  (自定义后端端口/地址已附带 aicarry_ws，请使用上方链接打开 RA2)" -ForegroundColor DarkGray
            Write-Host "  (Custom backend WS endpoint appended via aicarry_ws — open the URL above)" -ForegroundColor DarkGray
        } else {
            Write-Host "  (请在遭遇战大厅选择 AI Carry (AI 代打)，或直接打开 ?aicarry=1)" -ForegroundColor DarkGray
            Write-Host "  (Select 'AI Carry (AI 代打)' in Skirmish Lobby or open ?aicarry=1)" -ForegroundColor DarkGray
        }
    } else {
        Write-Host "  提示 / Tip: Add -WithRA2Engine to also launch Web RA2 on :${EnginePort}" -ForegroundColor DarkGray
    }
    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host ""

    $pyArgs = @('-m', 'ai_carry', '--host', $BindHost, '--port', "$Port")
    if ($LlmUrl) { $pyArgs += @('--llm-url', $LlmUrl) }
    if ($Model) { $pyArgs += @('--model', $Model) }
    if ($NoLlm) { $pyArgs += '--no-llm' }

    Push-Location $RepoRoot
    try {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            & uv run python @pyArgs
        } elseif (Test-Path (Join-Path $RepoRoot '.venv\Scripts\python.exe')) {
            & (Join-Path $RepoRoot '.venv\Scripts\python.exe') @pyArgs
        } else {
            & python @pyArgs
        }
    } finally {
        Pop-Location
    }
} finally {
    if ($engineProc -and -not $engineProc.HasExited) {
        Write-Host "[ai-carry] Stopping ts-redalert2 server (PID $($engineProc.Id))..." -ForegroundColor Yellow
        Stop-Process -Id $engineProc.Id -Force -ErrorAction SilentlyContinue
    }
}
