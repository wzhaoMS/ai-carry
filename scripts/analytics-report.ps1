<#
.SYNOPSIS
    Prints a live Growth & Analytics report for AI Carry (Twitch viewers, A/B title performance,
    1v7 Gauntlet records, chat engagement, and GitHub traffic/stars).
#>
param(
    [string]$WarRoomUrl = "http://127.0.0.1:8790",
    [string]$GitHubRepo = "wzhaoMS/ai-carry"
)

$ErrorActionPreference = "Stop"
$cleanUrl = $WarRoomUrl.TrimEnd("/")

# Trigger a fresh live poll first
$a = Invoke-RestMethod -Method Post -Uri "$cleanUrl/api/analytics/poll" -TimeoutSec 12

Write-Host ""
Write-Host "================ AI CARRY LIVE GROWTH & ANALYTICS ================" -ForegroundColor Cyan
Write-Host ("  Stream Status   : {0} ({1} / {2})" -f $(if ($a.live) { "LIVE" } else { "OFFLINE" }), $a.platform, $a.channel)
Write-Host ("  Viewers         : {0} live  |  Peak: {1}  |  Followers: {2}" -f $a.current_viewers, $a.peak_viewers, $a.followers)
Write-Host ("  Uptime          : {0}" -f $(if ($a.uptime) { $a.uptime } else { "n/a" }))
Write-Host ("  Active Title    : {0}" -f $a.stream_title)
Write-Host ("  Chat Engagement : {0} unique chatters | {1} msg/min | {2} votes/min ({3}%)" -f $a.unique_chatters, $a.chat_per_min, $a.votes_per_min, $a.engagement_pct)
Write-Host ("  Gauntlet Record : {0} | Attempt #{1} | Now {2}/{3} KO | Best {4}/{3} KO | 1v7 Wins: {5} | Best Survival: {6}s" -f $a.gauntlet_mode, $a.attempts, $a.current_ko, $a.total_enemies, $a.best_ko, $a.gauntlet_wins, $a.longest_survival_s)

if ($a.experiments -and @($a.experiments).Count -gt 0) {
    Write-Host ""
    Write-Host "--- Title / Hook A/B Experiments ---" -ForegroundColor Yellow
    $a.experiments | Select-Object variant, avg_viewers, peak_viewers, chat_messages, votes, follows_gained, title | Format-Table -AutoSize
}

if (Get-Command gh -ErrorAction SilentlyContinue) {
    try {
        $repo = gh api "repos/$GitHubRepo" --jq '{stars: .stargazers_count, forks: .forks_count}' | ConvertFrom-Json
        $views = gh api "repos/$GitHubRepo/traffic/views" --jq '{views_14d: .count, uniques_14d: .uniques}' | ConvertFrom-Json
        $clones = gh api "repos/$GitHubRepo/traffic/clones" --jq '{clones_14d: .count, uniques_14d: .uniques}' | ConvertFrom-Json
        Write-Host "--- GitHub Funnel ($GitHubRepo) ---" -ForegroundColor Green
        Write-Host ("  Stars: {0} | Forks: {1} | 14d Views: {2} ({3} unique) | 14d Clones: {4} ({5} unique)" -f $repo.stars, $repo.forks, $views.views_14d, $views.uniques_14d, $clones.clones_14d, $clones.uniques_14d)
    } catch {
        Write-Host "  (GitHub traffic lookup skipped)" -ForegroundColor DarkGray
    }
}
Write-Host "==================================================================" -ForegroundColor Cyan
