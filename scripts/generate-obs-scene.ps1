<#
.SYNOPSIS
    Generates an importable OBS Studio Scene Collection JSON for AI Carry (AI 代打).
.DESCRIPTION
    Creates a ready-to-import OBS Studio Scene Collection containing two 1920x1080 60fps scenes:
      1. "AI Carry Full Broadcast" — Full-screen Esports Broadcast Studio (?broadcast=1)
      2. "AI Carry Alpha Overlay"  — Frameless transparent HUD + AI Brain Cabin (?overlay=1)
.PARAMETER HostUrl
    Base URL of your running AI Carry server (default: http://127.0.0.1:8790).
.PARAMETER Lang
    Broadcast HUD language: "zh" or "en" (default: "zh").
.PARAMETER OutPath
    Output JSON path (default: .\data\AI-Carry-OBS-Scene.json).
#>
param(
    [string]$HostUrl = "http://127.0.0.1:8790",
    [ValidateSet("zh", "en")]
    [string]$Lang = "zh",
    [string]$OutPath = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
if (-not $OutPath) {
    $OutPath = Join-Path $RepoRoot "data\AI-Carry-OBS-Scene.json"
}

$CleanHost = $HostUrl.TrimEnd("/")
$BroadcastUrl = "${CleanHost}/?broadcast=1&lang=${Lang}&speed=3"
$OverlayUrl = "${CleanHost}/?overlay=1&lang=${Lang}"

$SceneCollection = [ordered]@{
    name = "AI Carry Broadcast Studio"
    current_scene = "AI Carry Full Broadcast"
    current_program_scene = "AI Carry Full Broadcast"
    scene_order = @(
        @{ name = "AI Carry Full Broadcast" },
        @{ name = "AI Carry Alpha Overlay" }
    )
    sources = @(
        @{
            name = "AI Carry Full Broadcast"
            id = "scene"
            versioned_id = "scene"
            settings = @{
                id_counter = 2
                items = @(
                    @{
                        name = "AI Carry Broadcast Studio (?broadcast=1)"
                        source_uuid = "a1c4a001-0001-4000-8000-000000000001"
                        visible = $true
                        locked = $false
                        pos = @{ x = 0.0; y = 0.0 }
                        scale = @{ x = 1.0; y = 1.0 }
                        bounds_type = 2
                        bounds = @{ x = 1920.0; y = 1080.0 }
                    }
                )
            }
        },
        @{
            name = "AI Carry Alpha Overlay"
            id = "scene"
            versioned_id = "scene"
            settings = @{
                id_counter = 2
                items = @(
                    @{
                        name = "AI Carry Transparent Overlay (?overlay=1)"
                        source_uuid = "a1c4a001-0002-4000-8000-000000000002"
                        visible = $true
                        locked = $false
                        pos = @{ x = 0.0; y = 0.0 }
                        scale = @{ x = 1.0; y = 1.0 }
                        bounds_type = 2
                        bounds = @{ x = 1920.0; y = 1080.0 }
                    }
                )
            }
        },
        @{
            name = "AI Carry Broadcast Studio (?broadcast=1)"
            uuid = "a1c4a001-0001-4000-8000-000000000001"
            id = "browser_source"
            versioned_id = "browser_source"
            settings = @{
                url = $BroadcastUrl
                width = 1920
                height = 1080
                fps = 60
                fps_custom = $true
                reroute_audio = $true
                shutdown = $false
                restart_when_active = $false
            }
        },
        @{
            name = "AI Carry Transparent Overlay (?overlay=1)"
            uuid = "a1c4a001-0002-4000-8000-000000000002"
            id = "browser_source"
            versioned_id = "browser_source"
            settings = @{
                url = $OverlayUrl
                width = 1920
                height = 1080
                fps = 60
                fps_custom = $true
                css = "body { background-color: rgba(0, 0, 0, 0); margin: 0px auto; overflow: hidden; }"
                shutdown = $false
                restart_when_active = $false
            }
        }
    )
}

$ParentDir = Split-Path -Parent $OutPath
if ($ParentDir -and -not (Test-Path $ParentDir)) {
    New-Item -ItemType Directory -Force -Path $ParentDir | Out-Null
}

$SceneCollection | ConvertTo-Json -Depth 12 | Set-Content -Path $OutPath -Encoding UTF8
Write-Host "Generated OBS Scene Collection: $OutPath"
Write-Host "  Full Broadcast URL : $BroadcastUrl"
Write-Host "  Alpha Overlay URL  : $OverlayUrl"
Write-Host "Import in OBS Studio -> Scene Collection -> Import -> select the JSON file."
