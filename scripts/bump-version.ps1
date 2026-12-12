<#
.SYNOPSIS
    Bump Chamfer's SemVer version across VERSION, all package manifests, Dockerfile, README badge, and CHANGELOG.md.

.EXAMPLE
    .\scripts\bump-version.ps1 patch           # 0.7.0 -> 0.7.1
    .\scripts\bump-version.ps1 minor           # 0.7.0 -> 0.8.0
    .\scripts\bump-version.ps1 0.8.0 -Commit   # set explicit version, commit, and tag v0.8.0
#>
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Target,
    [switch]$Commit
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
function Write-Utf8NoBom([string]$Path, [string]$Content) {
    [System.IO.File]::WriteAllText($Path, $Content, $Utf8NoBom)
}
$VersionFile = Join-Path $Root "VERSION"
$Current = (Get-Content -Raw -Encoding UTF8 $VersionFile).Trim()

if ($Current -notmatch '^(\d+)\.(\d+)\.(\d+)$') {
    throw "Invalid current VERSION: '$Current'"
}
$maj = [int]$Matches[1]; $min = [int]$Matches[2]; $pat = [int]$Matches[3]

switch ($Target.ToLowerInvariant()) {
    "major" { $Next = "$($maj + 1).0.0" }
    "minor" { $Next = "$maj.$($min + 1).0" }
    "patch" { $Next = "$maj.$min.$($pat + 1)" }
    default {
        if ($Target -notmatch '^\d+\.\d+\.\d+$') {
            throw "Target must be 'major', 'minor', 'patch', or X.Y.Z (got '$Target')"
        }
        $Next = $Target
    }
}

Write-Host "Bumping Chamfer: $Current -> $Next" -ForegroundColor Cyan

# 1. Root VERSION
Write-Utf8NoBom $VersionFile "$Next`n"

# 2. backend/pyproject.toml
$pyproj = Join-Path $Root "backend\pyproject.toml"
Write-Utf8NoBom $pyproj ((Get-Content -Raw -Encoding UTF8 $pyproj) -replace '(?m)^version = "[^"]+"', "version = `"$Next`"")

# 3. JSON manifests
foreach ($rel in @(
    "frontend\package.json",
    "website\package.json",
    "cloudflare-gateway\package.json",
    "fusion_addin\ChamferCamBridge\ChamferCamBridge.manifest"
)) {
    $p = Join-Path $Root $rel
    if (Test-Path $p) {
        Write-Utf8NoBom $p ((Get-Content -Raw -Encoding UTF8 $p) -replace '(?m)^(\s*"version"\s*:\s*)"[^"]+"', "`$1`"$Next`"")
    }
}

# 4. Dockerfile default build-arg
$df = Join-Path $Root "Dockerfile"
Write-Utf8NoBom $df ((Get-Content -Raw -Encoding UTF8 $df) -replace '(?m)^ARG CHAMFER_VERSION=.*$', "ARG CHAMFER_VERSION=$Next")

# 5. README release badge
$readme = Join-Path $Root "README.md"
$readmeText = (Get-Content -Raw -Encoding UTF8 $readme) -replace 'release-v\d+\.\d+\.\d+-1d2024', "release-v$Next-1d2024" `
    -replace 'alt="Release v\d+\.\d+\.\d+"', "alt=`"Release v$Next`""
Write-Utf8NoBom $readme $readmeText

# 6. Stamp CHANGELOG.md [Unreleased] -> [Next] - YYYY-MM-DD (if not already present)
$cl = Join-Path $Root "CHANGELOG.md"
$clText = Get-Content -Raw -Encoding UTF8 $cl
$today = Get-Date -Format "yyyy-MM-dd"
if ($clText -notmatch [regex]::Escape("## [$Next]")) {
    $clText = $clText -replace "## \[Unreleased\]\r?\n", "## [Unreleased]`n`n---`n`n## [$Next] - $today`n"
    Write-Utf8NoBom $cl $clText
}

Write-Host "Updated all manifests to v$Next." -ForegroundColor Green

if ($Commit) {
    Push-Location $Root
    try {
        git add VERSION CHANGELOG.md README.md Dockerfile backend/pyproject.toml frontend/package.json website/package.json cloudflare-gateway/package.json fusion_addin/ChamferCamBridge/ChamferCamBridge.manifest
        git commit -m "chore(release): v$Next"
        git tag -a "v$Next" -m "Chamfer v$Next"
        Write-Host "Created commit and annotated tag v$Next. Run: git push origin main --follow-tags" -ForegroundColor Green
    } finally {
        Pop-Location
    }
} else {
    Write-Host "Review CHANGELOG.md, then run:" -ForegroundColor Gray
    Write-Host "  git add -A && git commit -m `"chore(release): v$Next`" && git tag -a `"v$Next`" -m `"Chamfer v$Next`" && git push origin main --follow-tags"
}
