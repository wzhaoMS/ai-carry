#Requires -Version 5.1
<#
.SYNOPSIS
    Idempotently download, verify, and extract OpenCodeAlert (OpenRA Red Alert + TCP JSON API)
    into the gitignored engines\opencodealert\ directory.

.DESCRIPTION
    - Downloads OpenCodeAlert-v1.3.2-Windows64.zip into engines\opencodealert\ if missing or invalid.
    - Verifies SHA-256 digest: bd11fc0edb01bb0ed900dd3de6862e30d58bb70f41091b6f97f9b0b16fc513cf.
    - Extracts the archive into engines\opencodealert\ (producing OpenCodeAlert\Copilot.exe).
    - Prints launch instructions for Copilot.exe and AI Carry's openra_tcp adapter (127.0.0.1:7445).

.EXAMPLE
    .\scripts\setup-openra.ps1

.EXAMPLE
    .\scripts\setup-openra.ps1 -ForceExtract
#>
[CmdletBinding()]
param(
    [switch]$ForceDownload,
    [switch]$ForceExtract
)

$ErrorActionPreference = 'Stop'

$Version = 'v1.3.2'
$ArchiveName = 'OpenCodeAlert-v1.3.2-Windows64.zip'
$DownloadUrl = "https://github.com/OpenCodeAlert/Hackathon2025/releases/download/$Version/$ArchiveName"
$ExpectedSha256 = 'bd11fc0edb01bb0ed900dd3de6862e30d58bb70f41091b6f97f9b0b16fc513cf'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$EngineRoot = Join-Path $RepoRoot 'engines\opencodealert'
$ZipPath = Join-Path $EngineRoot $ArchiveName
$InstallDir = Join-Path $EngineRoot 'OpenCodeAlert'
$CopilotExe = Join-Path $InstallDir 'Copilot.exe'

function Write-Step([string]$Message) {
    Write-Host "[setup-openra] $Message" -ForegroundColor Cyan
}

function Get-LowerSha256([string]$Path) {
    return (Get-FileHash -Path $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# 1. Ensure target directory exists (inside gitignored engines/)
if (-not (Test-Path $EngineRoot)) {
    New-Item -ItemType Directory -Force -Path $EngineRoot | Out-Null
}

# 2. Download archive if missing, forced, or hash mismatch
$needsDownload = $ForceDownload -or (-not (Test-Path $ZipPath))
if (-not $needsDownload) {
    Write-Step "Verifying existing archive SHA-256: $ZipPath"
    $actualHash = Get-LowerSha256 $ZipPath
    if ($actualHash -eq $ExpectedSha256) {
        Write-Step "Archive verified (SHA-256 matches $ExpectedSha256) - skipping download."
    } else {
        Write-Warning "[setup-openra] Existing archive hash mismatch (got $actualHash). Re-downloading..."
        $needsDownload = $true
    }
}

if ($needsDownload) {
    $tempZip = "$ZipPath.download"
    if (Test-Path $tempZip) {
        Remove-Item -Path $tempZip -Force -ErrorAction SilentlyContinue
    }

    Write-Step "Downloading $ArchiveName from $DownloadUrl ..."
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $prevProgress = $ProgressPreference
    $ProgressPreference = 'SilentlyContinue'
    try {
        Invoke-WebRequest -Uri $DownloadUrl -OutFile $tempZip -UseBasicParsing
    } finally {
        $ProgressPreference = $prevProgress
    }

    Write-Step "Verifying downloaded archive SHA-256..."
    $downloadedHash = Get-LowerSha256 $tempZip
    if ($downloadedHash -ne $ExpectedSha256) {
        Remove-Item -Path $tempZip -Force -ErrorAction SilentlyContinue
        throw "SHA-256 verification failed for $ArchiveName! Expected: $ExpectedSha256, Actual: $downloadedHash"
    }

    Move-Item -Path $tempZip -Destination $ZipPath -Force
    Write-Step "Download verified and saved to $ZipPath"
}

# 3. Extract archive idempotently
if ($ForceExtract -or (-not (Test-Path $CopilotExe))) {
    if ($ForceExtract -and (Test-Path $InstallDir)) {
        Write-Step "Removing existing installation directory (-ForceExtract)..."
        Remove-Item -Path $InstallDir -Recurse -Force
    }

    Write-Step "Extracting $ArchiveName into $EngineRoot ..."
    Expand-Archive -Path $ZipPath -DestinationPath $EngineRoot -Force

    if (-not (Test-Path $CopilotExe)) {
        # Fallback check if archive layout nests Copilot.exe under build\
        $altExe = Join-Path $InstallDir 'build\Copilot.exe'
        if (-not (Test-Path $altExe)) {
            throw "Extraction finished, but Copilot.exe was not found under $InstallDir"
        }
        $CopilotExe = $altExe
    }
    Write-Step "Extracted OpenCodeAlert cleanly: $CopilotExe"
} else {
    Write-Step "OpenCodeAlert already extracted at $CopilotExe (skipping extract; use -ForceExtract to overwrite)."
}

# 4. Print launch instructions
Write-Host ""
Write-Host "=================================================================" -ForegroundColor Green
Write-Host "  OpenCodeAlert ($Version) is ready for AI Carry (openra_tcp)!" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Green
Write-Host "  1. Launch OpenCodeAlert:" -ForegroundColor White
Write-Host "     & `"$CopilotExe`"" -ForegroundColor Yellow
Write-Host "  2. Start a Skirmish or Mission inside OpenCodeAlert." -ForegroundColor White
Write-Host "     Once in-game, OpenCodeAlert opens its TCP JSON server on:" -ForegroundColor Gray
Write-Host "     127.0.0.1:7445 (UTF-8 JSON, apiVersion 1.0, fog-safe)" -ForegroundColor Cyan
Write-Host "  3. Connect AI Carry using the openra_tcp adapter (127.0.0.1:7445)." -ForegroundColor White
Write-Host "=================================================================" -ForegroundColor Green
