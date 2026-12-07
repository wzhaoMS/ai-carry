<#
.SYNOPSIS
    Optional FFmpeg RTMP live-stream helper for AI Carry (AI 代打).
.DESCRIPTION
    Pushes a Windows desktop region or window capture (e.g. your 1920x1080 Broadcast Studio window)
    to any RTMP live-streaming platform (Bilibili, Douyin, Xiaohongshu, YouTube, Twitch).
    For safety, always pass your RTMP stream key via environment variables so keys are never logged.
.EXAMPLE
    $env:AI_CARRY_RTMP_URL = "rtmp://live-push.bilivideo.com/live-bvc/"
    $env:AI_CARRY_RTMP_KEY = "your-secret-stream-key"
    .\scripts\stream-rtmp.ps1 -Fps 30 -VideoBitrate "4500k"
#>
param(
    [string]$WindowTitle = "",
    [int]$Fps = 30,
    [string]$VideoBitrate = "4500k",
    [string]$Preset = "veryfast",
    [string]$FfmpegPath = "ffmpeg",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$RtmpUrl = ($env:AI_CARRY_RTMP_URL | Out-String).Trim().TrimEnd("/")
$RtmpKey = ($env:AI_CARRY_RTMP_KEY | Out-String).Trim().TrimStart("/")

if (-not $RtmpUrl -or -not $RtmpKey) {
    throw "Set AI_CARRY_RTMP_URL and AI_CARRY_RTMP_KEY environment variables before running stream-rtmp.ps1."
}

$InputArg = if ($WindowTitle) { "title=$WindowTitle" } else { "desktop" }
$TargetUri = "$RtmpUrl/$RtmpKey"

$ArgsList = @(
    "-hide_banner",
    "-loglevel", "warning",
    "-f", "gdigrab",
    "-framerate", "$Fps",
    "-i", $InputArg,
    "-f", "lavfi",
    "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
    "-c:v", "libx264",
    "-preset", $Preset,
    "-tune", "zerolatency",
    "-pix_fmt", "yuv420p",
    "-b:v", $VideoBitrate,
    "-maxrate", $VideoBitrate,
    "-bufsize", "9000k",
    "-g", "$([int]($Fps * 2))",
    "-c:a", "aac",
    "-b:a", "128k",
    "-f", "flv",
    $TargetUri
)

if ($DryRun) {
    $SafeDisplay = ($ArgsList[0..($ArgsList.Count - 2)] + "$RtmpUrl/***REDACTED***") -join " "
    Write-Host "[DryRun] $FfmpegPath $SafeDisplay"
    exit 0
}

Write-Host "Starting AI Carry RTMP stream to $RtmpUrl/*** (Press Ctrl+C to stop)..."
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & $FfmpegPath @ArgsList 2>&1 | ForEach-Object {
        $line = "$_"
        if ($RtmpKey) { $line = $line.Replace($RtmpKey, "***REDACTED***") }
        Write-Host $line
    }
} finally {
    $ErrorActionPreference = $prevEap
}
