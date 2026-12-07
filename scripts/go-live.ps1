<#
.SYNOPSIS
    One-command 24/7 Twitch / YouTube / Bilibili RTMP live streamer for AI Carry.
.DESCRIPTION
    1. Verifies local AI Carry War Room (:8790) is reachable.
    2. Optionally connects live audience chat (Twitch / Bilibili) so viewers typing 1-4 steer DeepSeek.
    3. Opens a clean borderless 1280x720 Chrome app window on /?broadcast=1 (no desktop capture needed)
       OR uses an existing window title, and streams 24/7 via FFmpeg (NVIDIA NVENC hardware H.264
       when available, automatic libx264 fallback) with automatic reconnect and stream-key redaction.
.EXAMPLE
    $env:AI_CARRY_RTMP_KEY = "live_xxxxxxxx_xxxxxxxx"
    .\scripts\go-live.ps1 -Platform twitch -Channel "aicarry_live" -Lang zh
#>
param(
    [ValidateSet("twitch", "youtube", "bilibili", "custom")]
    [string]$Platform = "twitch",
    [string]$Channel = "",
    [string]$RtmpUrl = "",
    [string]$WarRoomUrl = "http://127.0.0.1:8790",
    [ValidateSet("zh", "en")]
    [string]$Lang = "zh",
    [int]$Fps = 30,
    [string]$VideoBitrate = "4500k",
    [string]$FfmpegPath = "",
    [switch]$NoWindowLaunch,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$DefaultRtmpUrls = @{
    twitch   = "rtmp://live.twitch.tv/app"
    youtube  = "rtmp://a.rtmp.youtube.com/live2"
    bilibili = "rtmp://live-push.bilivideo.com/live-bvc"
    custom   = ""
}

$ResolvedUrl = if ($RtmpUrl) { $RtmpUrl } elseif ($env:AI_CARRY_RTMP_URL) { $env:AI_CARRY_RTMP_URL } else { $DefaultRtmpUrls[$Platform] }
$ResolvedUrl = ($ResolvedUrl | Out-String).Trim().TrimEnd("/")
$RtmpKey = ($env:AI_CARRY_RTMP_KEY | Out-String).Trim().TrimStart("/")

if (-not $ResolvedUrl) {
    throw "Missing RTMP ingest URL. Pass -RtmpUrl or set AI_CARRY_RTMP_URL."
}
if (-not $RtmpKey -and -not $DryRun) {
    throw "Set `$env:AI_CARRY_RTMP_KEY before going live (never hardcode stream keys in scripts)."
}
if ($DryRun -and -not $RtmpKey) {
    $RtmpKey = "DRY_RUN_PLACEHOLDER_KEY"
}

# Locate ffmpeg automatically if not explicitly provided
if (-not $FfmpegPath) {
    $candidates = @(
        (Get-Command ffmpeg -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
        "C:\Program Files\Lian-Li\L-Connect 3\x64\ffmpeg.exe",
        "C:\Program Files (x86)\ASUS\ASUS InfoHub\ffmpeg.exe"
    ) | Where-Object { $_ -and (Test-Path $_) }
    $FfmpegPath = $candidates | Select-Object -First 1
}
if (-not $FfmpegPath) {
    throw "ffmpeg not found. Install FFmpeg or pass -FfmpegPath."
}

# Detect NVIDIA NVENC hardware encoder support
$encodersOut = (& $FfmpegPath -hide_banner -encoders 2>$null | Out-String)
$UseNvenc = $encodersOut -match "h264_nvenc"
$VideoCodecArgs = if ($UseNvenc) {
    @("-c:v", "h264_nvenc", "-preset", "p4", "-tune", "ll", "-rc", "cbr")
} else {
    @("-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency")
}

$CleanWarRoom = $WarRoomUrl.TrimEnd("/")
$BroadcastPageUrl = "${CleanWarRoom}/?broadcast=1&lang=${Lang}"
$WindowTitle = "AI Carry"

$TargetUri = "${ResolvedUrl}/${RtmpKey}"
$FfmpegArgs = @(
    "-hide_banner",
    "-loglevel", "warning",
    "-f", "gdigrab",
    "-framerate", "$Fps",
    "-i", "title=$WindowTitle",
    "-f", "lavfi",
    "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
    "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
) + $VideoCodecArgs + @(
    "-b:v", $VideoBitrate,
    "-maxrate", $VideoBitrate,
    "-bufsize", "9000k",
    "-g", "$([int]($Fps * 2))",
    "-c:a", "aac",
    "-b:a", "128k",
    "-ar", "44100",
    "-f", "flv",
    $TargetUri
)

$ChannelLabel = if ($Channel) { $Channel } else { "none" }
$EncoderLabel = if ($UseNvenc) { "NVIDIA h264_nvenc (GPU)" } else { "libx264 (CPU)" }

if ($DryRun) {
    $SafeArgs = ($FfmpegArgs[0..($FfmpegArgs.Count - 2)] + "${ResolvedUrl}/***REDACTED***") -join " "
    Write-Host "[DryRun] Platform : $Platform (Channel: $ChannelLabel)"
    Write-Host "[DryRun] Encoder  : $EncoderLabel"
    Write-Host "[DryRun] Page URL : $BroadcastPageUrl"
    Write-Host "[DryRun] Command  : $FfmpegPath $SafeArgs"
    exit 0
}

# 1. Verify War Room is running
$health = Invoke-RestMethod "${CleanWarRoom}/api/health" -TimeoutSec 4
if (-not $health.ok) {
    throw "AI Carry War Room at $CleanWarRoom is not healthy."
}

# 2. Connect live Twitch / Bilibili chat automatically if Channel is supplied
if ($Channel -and ($Platform -eq "twitch" -or $Platform -eq "bilibili")) {
    try {
        Invoke-RestMethod -Method Post -Uri "${CleanWarRoom}/api/broadcast/connect" `
            -ContentType "application/json" `
            -Body (@{ platform = $Platform; room_id = $Channel } | ConvertTo-Json -Compress) | Out-Null
        Write-Host "Connected live $Platform chat for channel '$Channel' (viewers can type 1-4 to steer AI)."
    } catch {
        Write-Warning "Live chat connection skipped: $($_.Exception.Message)"
    }
}

# 3. Launch dedicated clean 1280x720 Chrome app window for Broadcast Studio
if (-not $NoWindowLaunch) {
    $chrome = @(
        "C:\Program Files\Google\Chrome\Application\chrome.exe",
        "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($chrome) {
        Start-Process -FilePath $chrome -ArgumentList "--app=$BroadcastPageUrl", "--window-size=1296,759"
        Start-Sleep -Seconds 4
    }
}

# 4. 24/7 auto-reconnecting RTMP push loop (never prints stream key)
Write-Host "Going LIVE on $Platform -> ${ResolvedUrl}/***REDACTED*** ($EncoderLabel 720p@${Fps}fps)..."
Write-Host "Press Ctrl+C to stop streaming."
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    while ($true) {
        & $FfmpegPath @FfmpegArgs 2>&1 | ForEach-Object {
            $line = "$_"
            if ($RtmpKey) { $line = $line.Replace($RtmpKey, "***REDACTED***") }
            Write-Host $line
        }
        Write-Host "RTMP stream interrupted - reconnecting in 5s..."
        Start-Sleep -Seconds 5
    }
} finally {
    $ErrorActionPreference = $prevEap
}
