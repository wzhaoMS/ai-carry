#Requires -Version 5.1
<#
.SYNOPSIS
    Auto-discover the user's legally purchased local Steam Red Alert 2 installation
    and wire it into the local gitignored ts-redalert2 engine for zero-drag import.

.DESCRIPTION
    100% local and copyright-compliant:
      - Makes ZERO network requests and downloads NOTHING from the internet.
      - Reads ONLY the user's own local Steam Red Alert 2 installation (AppID 2229850)
        by scanning Steam's libraryfolders.vdf across all local Steam libraries (or -SourceDir).
      - Verifies required RA2 .mix files (case-insensitive) and validates IEEE CRC-32
        checksums against ts-redalert2's GameRes.checkMixesIntegrity() allowlist:
          * ra2.mix      (expected CRC-32: E7BA3BE / 5DC70844 / D48F0E34)
          * multi.mix    (expected CRC-32: 984EFDB6 / 3CDB648F)
          * language.mix (required)
          * Taunts/      (optional, included by default; ~2.2 MB)
          * theme.mix    (optional, omitted by default because ts-redalert2's upstream
                          importMusic() spawns one FFmpeg worker per track; pass -IncludeMusic
                          to opt in)
      - Packages ONLY those verified local files into a store-mode (uncompressed) ZIP inside
        gitignored engines/ts-redalert2/public/local-steam-ra2/steam-ra2-local.zip and
        hardlinks (or copies) it into gitignored engines/ts-redalert2/dist/local-steam-ra2/.
      - Updates gitignored engines/ts-redalert2/public/config.ini and dist/config.ini so
        gameResArchiveUrl points to the absolute same-origin URL
        (default: http://127.0.0.1:4000/local-steam-ra2/steam-ra2-local.zip) required by
        GameResForm.tsx's `new URL(...)` validation, and disables the missing local
        `/cdn/game-res/v2/` fallback.

.EXAMPLE
    .\scripts\link-steam-ra2.ps1
    Auto-discovers Steam Red Alert 2, packages verified local .mix files, and updates config.ini.

.EXAMPLE
    .\scripts\link-steam-ra2.ps1 -CheckOnly
    Inspects Steam libraries and download/install status without writing any files.

.EXAMPLE
    .\scripts\link-steam-ra2.ps1 -SourceDir "D:\Games\Command & Conquer Red Alert II" -Force
    Uses a custom local RA2 folder and rebuilds the local archive even if unchanged.
#>
[CmdletBinding()]
param(
    [string]$SourceDir = '',
    [string]$EngineUrl = 'http://127.0.0.1:4000',
    [string]$ArchiveFileName = 'steam-ra2-local.zip',
    [switch]$IncludeMusic,
    [switch]$NoTaunts,
    [switch]$SkipChecksumVerify,
    [switch]$Force,
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'

$SteamAppId = '2229850'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$EngineDir = Join-Path $RepoRoot 'engines\ts-redalert2'
$PublicDir = Join-Path $EngineDir 'public'
$DistDir = Join-Path $EngineDir 'dist'
$ArchiveRelSubDir = 'local-steam-ra2'

# Exact CRC-32 allowlist from engines/ts-redalert2/src/engine/gameRes/GameRes.ts::checkMixesIntegrity
# Note: GameRes.ts compares `calculatedCrc.toString(16).toUpperCase()` (no leading-zero pad).
$KnownCrc32 = @{
    'ra2.mix'   = @('E7BA3BE', '5DC70844', 'D48F0E34')
    'multi.mix' = @('984EFDB6', '3CDB648F')
}

function Write-Step([string]$Message) {
    Write-Host "[link-steam-ra2] $Message" -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host "[link-steam-ra2] $Message" -ForegroundColor Green
}

function Write-Warn([string]$Message) {
    Write-Host "[link-steam-ra2] $Message" -ForegroundColor Yellow
}

function Write-Utf8NoBom([string]$Path, [string]$Content) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

function Ensure-Crc32Helper {
    if (-not ('AiCarry.SteamRa2Crc32' -as [type])) {
        Add-Type -Language CSharp -TypeDefinition @'
using System;
using System.IO;

namespace AiCarry {
    public static class SteamRa2Crc32 {
        private static readonly uint[] Table = BuildTable();

        private static uint[] BuildTable() {
            uint[] table = new uint[256];
            for (uint i = 0; i < 256; i++) {
                uint c = i;
                for (int k = 0; k < 8; k++) {
                    c = ((c & 1) != 0) ? (0xEDB88320u ^ (c >> 1)) : (c >> 1);
                }
                table[i] = c;
            }
            return table;
        }

        public static uint ComputeFile(string path) {
            uint crc = 0xFFFFFFFFu;
            byte[] buffer = new byte[4 * 1024 * 1024];
            using (FileStream fs = File.OpenRead(path)) {
                int read;
                while ((read = fs.Read(buffer, 0, buffer.Length)) > 0) {
                    for (int i = 0; i < read; i++) {
                        crc = (crc >> 8) ^ Table[(crc ^ buffer[i]) & 0xFF];
                    }
                }
            }
            return crc ^ 0xFFFFFFFFu;
        }
    }
}
'@
    }
}

function Get-FileCrc32HexUnpadded([string]$FilePath) {
    Ensure-Crc32Helper
    [uint32]$crc = [AiCarry.SteamRa2Crc32]::ComputeFile($FilePath)
    return ('{0:X}' -f $crc)
}

function Get-SteamRootCandidates {
    $roots = New-Object System.Collections.Generic.List[string]
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $addRoot = {
        param([string]$Candidate)
        if ([string]::IsNullOrWhiteSpace($Candidate)) { return }
        $norm = $Candidate.Trim().Replace('/', '\').TrimEnd('\')
        if ((Test-Path -LiteralPath $norm) -and $seen.Add($norm)) {
            $roots.Add($norm)
        }
    }

    & $addRoot 'C:\Program Files (x86)\Steam'
    & $addRoot 'C:\Program Files\Steam'

    foreach ($regInfo in @(
        @{ Path = 'HKCU:\Software\Valve\Steam'; Name = 'SteamPath' },
        @{ Path = 'HKLM:\SOFTWARE\WOW6432Node\Valve\Steam'; Name = 'InstallPath' },
        @{ Path = 'HKLM:\SOFTWARE\Valve\Steam'; Name = 'InstallPath' }
    )) {
        try {
            $val = (Get-ItemProperty -Path $regInfo.Path -Name $regInfo.Name -ErrorAction Stop).($regInfo.Name)
            & $addRoot $val
        } catch {
            # Ignore missing registry keys
        }
    }

    return @($roots)
}

function Get-SteamLibraryPaths {
    $libs = New-Object System.Collections.Generic.List[string]
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $addLib = {
        param([string]$Candidate)
        if ([string]::IsNullOrWhiteSpace($Candidate)) { return }
        $norm = $Candidate.Trim().Replace('\\', '\').Replace('/', '\').TrimEnd('\')
        if ((Test-Path -LiteralPath $norm) -and $seen.Add($norm)) {
            $libs.Add($norm)
        }
    }

    foreach ($steamRoot in (Get-SteamRootCandidates)) {
        & $addLib $steamRoot
        $vdfPath = Join-Path $steamRoot 'steamapps\libraryfolders.vdf'
        if (Test-Path -LiteralPath $vdfPath) {
            $vdfText = [System.IO.File]::ReadAllText($vdfPath)
            $matches = [regex]::Matches($vdfText, '"path"\s+"([^"]+)"')
            foreach ($m in $matches) {
                $rawPath = $m.Groups[1].Value -replace '\\\\', '\'
                & $addLib $rawPath
            }
        }
    }

    return @($libs)
}

function Parse-AcfManifest([string]$AcfPath) {
    if (-not (Test-Path -LiteralPath $AcfPath)) { return $null }
    $text = [System.IO.File]::ReadAllText($AcfPath)
    $getField = {
        param([string]$Key)
        $m = [regex]::Match($text, ('"{0}"\s+"([^"]*)"' -f [regex]::Escape($Key)))
        if ($m.Success) { return $m.Groups[1].Value }
        return $null
    }
    return [pscustomobject]@{
        Path            = $AcfPath
        AppId           = & $getField 'appid'
        Name            = & $getField 'name'
        InstallDir      = & $getField 'installdir'
        StateFlags      = & $getField 'StateFlags'
        SizeOnDisk      = & $getField 'SizeOnDisk'
        BytesDownloaded = & $getField 'BytesDownloaded'
        BytesToDownload = & $getField 'BytesToDownload'
    }
}

function Find-CaseInsensitiveFile([string]$Directory, [string]$TargetName) {
    if (-not (Test-Path -LiteralPath $Directory)) { return $null }
    $files = Get-ChildItem -LiteralPath $Directory -File -ErrorAction SilentlyContinue
    foreach ($f in $files) {
        if ($f.Name.Equals($TargetName, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $f
        }
    }
    return $null
}

function Find-CaseInsensitiveSubDir([string]$Directory, [string]$TargetName) {
    if (-not (Test-Path -LiteralPath $Directory)) { return $null }
    $dirs = Get-ChildItem -LiteralPath $Directory -Directory -ErrorAction SilentlyContinue
    foreach ($d in $dirs) {
        if ($d.Name.Equals($TargetName, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $d
        }
    }
    return $null
}

function Test-Ra2Folder([string]$CandidateDir) {
    if (-not (Test-Path -LiteralPath $CandidateDir -PathType Container)) { return $null }
    $ra2 = Find-CaseInsensitiveFile $CandidateDir 'ra2.mix'
    $lang = Find-CaseInsensitiveFile $CandidateDir 'language.mix'
    $multi = Find-CaseInsensitiveFile $CandidateDir 'multi.mix'
    if ($ra2 -and $lang -and $multi) {
        return [pscustomobject]@{
            Directory   = (Resolve-Path -LiteralPath $CandidateDir).Path
            Ra2Mix      = $ra2
            LanguageMix = $lang
            MultiMix    = $multi
            ThemeMix    = Find-CaseInsensitiveFile $CandidateDir 'theme.mix'
            TauntsDir   = Find-CaseInsensitiveSubDir $CandidateDir 'Taunts'
        }
    }
    return $null
}

function Resolve-SteamRa2Install([string]$ExplicitSourceDir) {
    $discoveredManifests = New-Object System.Collections.Generic.List[object]

    if (-not [string]::IsNullOrWhiteSpace($ExplicitSourceDir)) {
        if (-not (Test-Path -LiteralPath $ExplicitSourceDir -PathType Container)) {
            throw "Specified -SourceDir does not exist: $ExplicitSourceDir"
        }
        $checked = Test-Ra2Folder $ExplicitSourceDir
        if (-not $checked) {
            throw "Directory '$ExplicitSourceDir' is missing one or more required files: ra2.mix, language.mix, multi.mix (case-insensitive)."
        }
        return [pscustomobject]@{
            Install   = $checked
            Manifest  = $null
            Libraries = @()
        }
    }

    $libraries = Get-SteamLibraryPaths
    Write-Step ("Discovered {0} Steam library path(s): {1}" -f $libraries.Count, ($libraries -join ', '))

    $candidateDirs = New-Object System.Collections.Generic.List[string]
    $seenCandidates = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $addCandidate = {
        param([string]$DirPath)
        if ([string]::IsNullOrWhiteSpace($DirPath)) { return }
        if ($seenCandidates.Add($DirPath)) {
            $candidateDirs.Add($DirPath)
        }
    }

    foreach ($lib in $libraries) {
        $steamApps = Join-Path $lib 'steamapps'
        $commonDir = Join-Path $steamApps 'common'
        $acfPath = Join-Path $steamApps ("appmanifest_{0}.acf" -f $SteamAppId)
        $manifest = Parse-AcfManifest $acfPath
        if ($manifest) {
            $discoveredManifests.Add($manifest)
            if (-not [string]::IsNullOrWhiteSpace($manifest.InstallDir)) {
                & $addCandidate (Join-Path $commonDir $manifest.InstallDir)
            }
        }

        foreach ($knownName in @(
            'Command & Conquer Red Alert II',
            'Command and Conquer Red Alert II',
            'Command & Conquer Red Alert 2',
            'Red Alert 2'
        )) {
            & $addCandidate (Join-Path $commonDir $knownName)
        }

        if (Test-Path -LiteralPath $commonDir -PathType Container) {
            $fuzzyDirs = Get-ChildItem -LiteralPath $commonDir -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match 'Red\s*Alert\s*(2|II)' }
            foreach ($fd in $fuzzyDirs) {
                & $addCandidate $fd.FullName
            }
        }
    }

    foreach ($cand in $candidateDirs) {
        $checked = Test-Ra2Folder $cand
        if ($checked) {
            $matchedManifest = $discoveredManifests | Select-Object -First 1
            return [pscustomobject]@{
                Install   = $checked
                Manifest  = $matchedManifest
                Libraries = $libraries
            }
        }
    }

    # Not yet ready: print detailed Steam status diagnostics
    $downloadingReport = @()
    foreach ($lib in $libraries) {
        $dlDir = Join-Path $lib ("steamapps\downloading\{0}" -f $SteamAppId)
        if (Test-Path -LiteralPath $dlDir -PathType Container) {
            $dlFiles = Get-ChildItem -LiteralPath $dlDir -Recurse -File -ErrorAction SilentlyContinue
            $dlMb = [math]::Round((($dlFiles | Measure-Object Length -Sum).Sum / 1MB), 1)
            $downloadingReport += "$dlDir ($($dlFiles.Count) files, $dlMb MB)"
        }
    }

    if ($discoveredManifests.Count -gt 0) {
        $m = $discoveredManifests[0]
        Write-Warn ("Found Steam AppID {0} manifest ({1}) at: {2}" -f $SteamAppId, $m.Name, $m.Path)
        Write-Warn ("  StateFlags={0} (4 = Fully Installed), BytesDownloaded={1} / {2}" -f $m.StateFlags, $m.BytesDownloaded, $m.BytesToDownload)
    } else {
        Write-Warn "Steam AppID $SteamAppId (Command & Conquer: Red Alert 2) manifest not found in Steam libraries."
    }
    if ($downloadingReport.Count -gt 0) {
        Write-Warn ("Active Steam download staging found: {0}" -f ($downloadingReport -join '; '))
    }

    return [pscustomobject]@{
        Install   = $null
        Manifest  = ($discoveredManifests | Select-Object -First 1)
        Libraries = $libraries
    }
}

function Update-ConfigIni([string]$ConfigPath, [string]$AbsoluteArchiveUrl) {
    if (-not (Test-Path -LiteralPath $ConfigPath)) {
        Write-Warn "config.ini not found (skipping): $ConfigPath"
        return $false
    }

    $raw = [System.IO.File]::ReadAllText($ConfigPath)
    $newline = if ($raw.Contains("`r`n")) { "`r`n" } else { "`n" }
    $lines = $raw -split "\r?\n"

    $outLines = New-Object System.Collections.Generic.List[string]
    $updatedArchive = $false
    $updatedBase = $false

    foreach ($line in $lines) {
        if ($line -match '^\s*gameResArchiveUrl\s*=') {
            $outLines.Add("gameResArchiveUrl=$AbsoluteArchiveUrl")
            $updatedArchive = $true
        } elseif ($line -match '^\s*gameresBaseUrl\s*=') {
            # Empty gameresBaseUrl disables the broken remote/missing /cdn/game-res/v2/ close button
            # so GameResForm cleanly offers local Steam archive import.
            $outLines.Add('gameresBaseUrl=')
            $updatedBase = $true
        } else {
            $outLines.Add($line)
        }
    }

    if (-not $updatedArchive) {
        $outLines.Add("gameResArchiveUrl=$AbsoluteArchiveUrl")
    }
    if (-not $updatedBase) {
        $outLines.Add('gameresBaseUrl=')
    }

    $finalText = ($outLines -join $newline)
    if ($raw.EndsWith("`n") -and -not $finalText.EndsWith("`n")) {
        $finalText += $newline
    }
    Write-Utf8NoBom $ConfigPath $finalText
    return $true
}

function Ensure-EngineGitExclude([string]$EngineRoot, [string]$Entry) {
    $excludePath = Join-Path $EngineRoot '.git\info\exclude'
    if (-not (Test-Path -LiteralPath $excludePath)) { return }
    $existing = [System.IO.File]::ReadAllText($excludePath)
    $lines = $existing -split "\r?\n"
    if ($lines -notcontains $Entry) {
        $sep = if ($existing.Length -gt 0 -and -not $existing.EndsWith("`n")) { "`n" } else { '' }
        Write-Utf8NoBom $excludePath ($existing + $sep + $Entry + "`n")
    }
}

function Sync-FileToDist([string]$SourceFile, [string]$DestFile) {
    $destParent = Split-Path -Path $DestFile -Parent
    if (-not (Test-Path -LiteralPath $destParent)) {
        New-Item -ItemType Directory -Force -Path $destParent | Out-Null
    }
    if (Test-Path -LiteralPath $DestFile) {
        Remove-Item -LiteralPath $DestFile -Force
    }
    try {
        New-Item -ItemType HardLink -Path $DestFile -Value $SourceFile -ErrorAction Stop | Out-Null
        return 'hardlink'
    } catch {
        Copy-Item -LiteralPath $SourceFile -Destination $DestFile -Force
        return 'copy'
    }
}

# ---- Main ----

# Validate EngineUrl is absolute http(s):// (required by GameResForm.tsx's `new URL(...)` & <input type="url">)
$normalizedEngineUrl = $EngineUrl.Trim().TrimEnd('/')
if ($normalizedEngineUrl -notmatch '^https?://') {
    throw "EngineUrl must be an absolute http:// or https:// URL (required by ts-redalert2 GameResForm.tsx), got: '$EngineUrl'"
}
$archiveUrl = "$normalizedEngineUrl/$ArchiveRelSubDir/$ArchiveFileName"

Write-Step "Scanning local Steam libraries for Red Alert 2 (AppID $SteamAppId)..."
$discovery = Resolve-SteamRa2Install -ExplicitSourceDir $SourceDir

if (-not $discovery.Install) {
    Write-Host ""
    Write-Warn "Steam Red Alert 2 installation is not ready on disk yet."
    Write-Host "  1. Finish downloading 'Command & Conquer: Red Alert 2 and Yuri's Revenge' (AppID 2229850) in Steam." -ForegroundColor Gray
    Write-Host "  2. Re-run: .\scripts\link-steam-ra2.ps1" -ForegroundColor Gray
    Write-Host "     (Or pass a custom folder: .\scripts\link-steam-ra2.ps1 -SourceDir 'D:\Path\To\Red Alert II')" -ForegroundColor Gray
    exit 2
}

$install = $discovery.Install
Write-Ok "Found local Red Alert 2 installation: $($install.Directory)"
if ($discovery.Manifest) {
    Write-Step ("Steam manifest: StateFlags={0} ({1}), SizeOnDisk={2:N1} MB" -f `
        $discovery.Manifest.StateFlags, `
        $(if ($discovery.Manifest.StateFlags -eq '4') { 'Installed' } else { 'Updating/Pending' }), `
        ([double]$discovery.Manifest.SizeOnDisk / 1MB))
}

# Verify required files & CRC-32 checksums
$filesToPackage = @(
    @{ EntryName = 'ra2.mix';      File = $install.Ra2Mix;      Required = $true },
    @{ EntryName = 'language.mix'; File = $install.LanguageMix; Required = $true },
    @{ EntryName = 'multi.mix';    File = $install.MultiMix;    Required = $true }
)

if ($IncludeMusic) {
    if ($install.ThemeMix) {
        $filesToPackage += @{ EntryName = 'theme.mix'; File = $install.ThemeMix; Required = $false }
        Write-Warn "Including theme.mix (-IncludeMusic). Note: upstream ts-redalert2 transcodes every WAV track via FFmpeg in the browser, which takes several minutes."
    } else {
        Write-Warn "-IncludeMusic specified, but theme.mix was not found in $($install.Directory)."
    }
} elseif ($install.ThemeMix) {
    Write-Step "Found optional THEME.MIX ($([math]::Round($install.ThemeMix.Length / 1MB, 1)) MB) - omitted by default for fast browser import (pass -IncludeMusic to opt in)."
}

Write-Step "Verifying required .mix files and CRC-32 checksums..."
$fingerprintParts = New-Object System.Collections.Generic.List[string]
foreach ($item in $filesToPackage) {
    $f = $item.File
    $entryName = $item.EntryName
    $sizeMb = [math]::Round($f.Length / 1MB, 2)
    $crcHex = Get-FileCrc32HexUnpadded $f.FullName
    $fingerprintParts.Add("$entryName=$($f.Length):$crcHex")

    if ($KnownCrc32.ContainsKey($entryName)) {
        $allowed = $KnownCrc32[$entryName]
        if ($allowed -contains $crcHex) {
            Write-Ok ("  [OK] {0,-14} ({1,7:N2} MB)  CRC32={2}  [matches ts-redalert2 allowlist]" -f $f.Name, $sizeMb, $crcHex)
        } elseif ($SkipChecksumVerify) {
            Write-Warn ("  [WARN] {0,-14} ({1,7:N2} MB)  CRC32={2}  [not in allowlist: {3}; continuing due to -SkipChecksumVerify]" -f $f.Name, $sizeMb, $crcHex, ($allowed -join ', '))
        } else {
            throw "CRC-32 mismatch for '$($f.FullName)': got $crcHex, expected one of [$($allowed -join ', ')]. Ensure RA2 is updated to v1.006 (or pass -SkipChecksumVerify)."
        }
    } else {
        Write-Ok ("  [OK] {0,-14} ({1,7:N2} MB)  CRC32={2}" -f $f.Name, $sizeMb, $crcHex)
    }
}

$tauntFiles = @()
if (-not $NoTaunts -and $install.TauntsDir) {
    $tauntFiles = @(Get-ChildItem -LiteralPath $install.TauntsDir.FullName -File -ErrorAction SilentlyContinue | Sort-Object Name)
    $tauntsMb = [math]::Round((($tauntFiles | Measure-Object Length -Sum).Sum / 1MB), 2)
    Write-Ok ("  [OK] {0,-14} ({1,7:N2} MB, {2} files)" -f 'Taunts/', $tauntsMb, $tauntFiles.Count)
    $fingerprintParts.Add("taunts=$($tauntFiles.Count):$(($tauntFiles | Measure-Object Length -Sum).Sum)")
}

if ($CheckOnly) {
    Write-Host ""
    Write-Ok "CheckOnly complete. Steam Red Alert 2 assets are verified and ready to link."
    exit 0
}

if (-not (Test-Path -LiteralPath $PublicDir -PathType Container)) {
    throw "ts-redalert2 engine not bootstrapped yet (missing $PublicDir). Run .\scripts\setup-ra2-engine.ps1 first."
}

# Keep local archive invisible inside nested engines/ts-redalert2 git status as well
Ensure-EngineGitExclude -EngineRoot $EngineDir -Entry "public/$ArchiveRelSubDir/"

$publicArchiveDir = Join-Path $PublicDir $ArchiveRelSubDir
if (-not (Test-Path -LiteralPath $publicArchiveDir)) {
    New-Item -ItemType Directory -Force -Path $publicArchiveDir | Out-Null
}
$publicArchivePath = Join-Path $publicArchiveDir $ArchiveFileName
$metaPath = Join-Path $publicArchiveDir 'manifest.local.json'
$fingerprint = ($fingerprintParts -join '|')

$needsRebuild = $Force.IsPresent -or (-not (Test-Path -LiteralPath $publicArchivePath)) -or (-not (Test-Path -LiteralPath $metaPath))
if (-not $needsRebuild) {
    try {
        $prevMeta = Get-Content -LiteralPath $metaPath -Raw | ConvertFrom-Json
        if ($prevMeta.fingerprint -ne $fingerprint -or $prevMeta.archiveFileName -ne $ArchiveFileName) {
            $needsRebuild = $true
        }
    } catch {
        $needsRebuild = $true
    }
}

if ($needsRebuild) {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem

    $tmpArchivePath = "$publicArchivePath.building"
    if (Test-Path -LiteralPath $tmpArchivePath) {
        Remove-Item -LiteralPath $tmpArchivePath -Force
    }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    Write-Step "Packaging verified local Steam files (Store mode / zero recompression) -> $publicArchivePath ..."
    try {
        $zipStream = [System.IO.File]::Open($tmpArchivePath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try {
            $zip = New-Object System.IO.Compression.ZipArchive($zipStream, [System.IO.Compression.ZipArchiveMode]::Create, $false)
            try {
                $copyBuffer = New-Object byte[] (4 * 1024 * 1024)

                foreach ($item in $filesToPackage) {
                    $entry = $zip.CreateEntry($item.EntryName, [System.IO.Compression.CompressionLevel]::NoCompression)
                    $entry.LastWriteTime = $item.File.LastWriteTime
                    $entryStream = $entry.Open()
                    try {
                        $srcStream = [System.IO.File]::OpenRead($item.File.FullName)
                        try {
                            while (($n = $srcStream.Read($copyBuffer, 0, $copyBuffer.Length)) -gt 0) {
                                $entryStream.Write($copyBuffer, 0, $n)
                            }
                        } finally {
                            $srcStream.Dispose()
                        }
                    } finally {
                        $entryStream.Dispose()
                    }
                }

                foreach ($tf in $tauntFiles) {
                    # Forward slash required for POSIX / Emscripten 7z-wasm extraction
                    $entry = $zip.CreateEntry("Taunts/$($tf.Name)", [System.IO.Compression.CompressionLevel]::NoCompression)
                    $entry.LastWriteTime = $tf.LastWriteTime
                    $entryStream = $entry.Open()
                    try {
                        $srcStream = [System.IO.File]::OpenRead($tf.FullName)
                        try {
                            while (($n = $srcStream.Read($copyBuffer, 0, $copyBuffer.Length)) -gt 0) {
                                $entryStream.Write($copyBuffer, 0, $n)
                            }
                        } finally {
                            $srcStream.Dispose()
                        }
                    } finally {
                        $entryStream.Dispose()
                    }
                }
            } finally {
                $zip.Dispose()
            }
        } finally {
            $zipStream.Dispose()
        }

        if (Test-Path -LiteralPath $publicArchivePath) {
            Remove-Item -LiteralPath $publicArchivePath -Force
        }
        Move-Item -LiteralPath $tmpArchivePath -Destination $publicArchivePath -Force
    } catch {
        if (Test-Path -LiteralPath $tmpArchivePath) {
            Remove-Item -LiteralPath $tmpArchivePath -Force -ErrorAction SilentlyContinue
        }
        throw
    }

    $sw.Stop()
    $outSizeMb = [math]::Round((Get-Item -LiteralPath $publicArchivePath).Length / 1MB, 2)
    Write-Ok ("Packaged {0:N2} MB archive in {1:N1}s: {2}" -f $outSizeMb, $sw.Elapsed.TotalSeconds, $publicArchivePath)

    $metaObj = [ordered]@{
        sourceDir       = $install.Directory
        steamAppId      = $SteamAppId
        archiveFileName = $ArchiveFileName
        archiveUrl      = $archiveUrl
        fingerprint     = $fingerprint
        includedFiles   = @($filesToPackage | ForEach-Object { $_.EntryName })
        tauntsCount     = $tauntFiles.Count
        createdAt       = (Get-Date).ToString('o')
    }
    Write-Utf8NoBom $metaPath ($metaObj | ConvertTo-Json -Depth 4)
} else {
    $outSizeMb = [math]::Round((Get-Item -LiteralPath $publicArchivePath).Length / 1MB, 2)
    Write-Ok ("Local Steam archive already up-to-date ({0:N2} MB): {1} (use -Force to rebuild)" -f $outSizeMb, $publicArchivePath)
}

# Mirror archive into dist/ (if built) using NTFS hardlink so vite preview serves it with zero extra disk usage
if (Test-Path -LiteralPath $DistDir -PathType Container) {
    $distArchivePath = Join-Path (Join-Path $DistDir $ArchiveRelSubDir) $ArchiveFileName
    $linkMode = Sync-FileToDist -SourceFile $publicArchivePath -DestFile $distArchivePath
    Write-Ok "Synced archive to dist/ ($linkMode): $distArchivePath"
} else {
    Write-Step "dist/ does not exist yet; archive will be copied automatically on next Vite build."
}

# Update public/config.ini and dist/config.ini
$publicConfig = Join-Path $PublicDir 'config.ini'
if (Update-ConfigIni -ConfigPath $publicConfig -AbsoluteArchiveUrl $archiveUrl) {
    Write-Ok "Updated $publicConfig -> gameResArchiveUrl=$archiveUrl"
}

$distConfig = Join-Path $DistDir 'config.ini'
if (Test-Path -LiteralPath $distConfig) {
    if (Update-ConfigIni -ConfigPath $distConfig -AbsoluteArchiveUrl $archiveUrl) {
        Write-Ok "Updated $distConfig -> gameResArchiveUrl=$archiveUrl"
    }
}

Write-Host ""
Write-Host "========================================================================" -ForegroundColor Green
Write-Host "  Local Steam Red Alert 2 Assets Linked (100% Local / Gitignored)" -ForegroundColor Green
Write-Host "========================================================================" -ForegroundColor Green
Write-Host "  Source Steam Dir : $($install.Directory)" -ForegroundColor Gray
Write-Host "  Local Archive    : $publicArchivePath" -ForegroundColor Gray
Write-Host "  Engine URL       : $normalizedEngineUrl/?aicarry=1" -ForegroundColor Yellow
Write-Host "  Prefilled Import : $archiveUrl" -ForegroundColor Yellow
Write-Host ""
Write-Host "  Next step in browser (ONE-TIME import, ZERO file dragging):" -ForegroundColor Cyan
Write-Host "    1. Open or reload $normalizedEngineUrl/?aicarry=1" -ForegroundColor White
Write-Host "    2. The asset dialog URL box is prefilled & focused — click '点此自动导入' / 'Download' (or press Enter)." -ForegroundColor White
Write-Host "    3. After ~10-20s import into browser OPFS storage, ALL future reloads start with ZERO clicks!" -ForegroundColor White
Write-Host "========================================================================" -ForegroundColor Green
