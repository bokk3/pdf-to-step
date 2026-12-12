<#
.SYNOPSIS
    Install or update the ChamferCamBridge Autodesk Fusion Add-In on Windows.

.DESCRIPTION
    Copies fusion_addin/ChamferCamBridge into %APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\ChamferCamBridge,
    preserving any existing config.json, and removes the legacy PdfToStepCamBridge add-in folder if present so
    two pollers never run simultaneously.
#>
param(
    [string]$ApiBaseUrl = ""
)

$ErrorActionPreference = "Stop"

$SourceDir = Join-Path $PSScriptRoot "ChamferCamBridge"
$AddInsRoot = Join-Path $env:APPDATA "Autodesk\Autodesk Fusion 360\API\AddIns"
$TargetDir = Join-Path $AddInsRoot "ChamferCamBridge"
$LegacyDir = Join-Path $AddInsRoot "PdfToStepCamBridge"

if (-not (Test-Path $SourceDir)) {
    throw "Source add-in directory not found: $SourceDir"
}

New-Item -ItemType Directory -Force -Path $AddInsRoot | Out-Null

# Preserve existing config.json (from ChamferCamBridge or legacy PdfToStepCamBridge)
$SavedConfig = $null
foreach ($cand in @((Join-Path $TargetDir "config.json"), (Join-Path $LegacyDir "config.json"))) {
    if (Test-Path $cand) {
        $SavedConfig = Get-Content -Raw -Encoding UTF8 $cand
        break
    }
}

if (Test-Path $LegacyDir) {
    Write-Host "Removing legacy add-in folder: $LegacyDir" -ForegroundColor Yellow
    Remove-Item -Recurse -Force $LegacyDir
}

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
Get-ChildItem -Path $SourceDir -File | Where-Object { $_.Extension -ne ".log" } | ForEach-Object {
    Copy-Item -Force $_.FullName (Join-Path $TargetDir $_.Name)
}

if ($SavedConfig) {
    $cfgPath = Join-Path $TargetDir "config.json"
    Set-Content -Path $cfgPath -Value $SavedConfig -Encoding UTF8
    Write-Host "Preserved existing config.json" -ForegroundColor Cyan
}

if ($ApiBaseUrl) {
    $cfgPath = Join-Path $TargetDir "config.json"
    $cfg = Get-Content -Raw -Encoding UTF8 $cfgPath | ConvertFrom-Json
    $cfg.api_base_url = $ApiBaseUrl
    $cfg | ConvertTo-Json -Depth 10 | Set-Content -Path $cfgPath -Encoding UTF8
    Write-Host "Updated api_base_url to $ApiBaseUrl" -ForegroundColor Cyan
}

Write-Host ""
Write-Host "Installed ChamferCamBridge -> $TargetDir" -ForegroundColor Green
Write-Host "Next step in Autodesk Fusion: Shift+S -> Add-Ins -> ChamferCamBridge -> Run on Startup -> Run." -ForegroundColor Gray
