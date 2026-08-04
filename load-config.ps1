# =============================================================================
# load-config.ps1 - researcher configuration loader. Dot-sourced by the .ps1
# conduct scripts in v01\scripts\, v02\scripts\ and v03\scripts\.
# Reads <this folder>\.env (copy .env.example and fill it in), exposes the
# values as $KitConfig, and exports ENGINE_REPO / DASHSCOPE_API_KEY /
# READER_API_KEY to the process environment so every child process (the python
# drivers and the stack scripts) sees them. A key left empty in .env is
# skipped, which leaves any system environment variable of the same name in
# force. This file changes configuration resolution only - it takes no part
# in the conduct itself.
# =============================================================================
$kitEnvFile = Join-Path $PSScriptRoot ".env"
if (-not (Test-Path $kitEnvFile)) {
    Write-Host "Researcher configuration missing: $kitEnvFile" -ForegroundColor Red
    Write-Host "Copy .env.example to .env (same folder), fill in your values, then rerun." -ForegroundColor Red
    # throw, not exit: exit inside a dot-sourced file returns to the caller
    # instead of stopping it, and the sequence must not continue unconfigured
    throw "researcher .env missing"
}
# Distinctive variable names: this file is dot-sourced into the calling
# script's scope, so short names could collide with the caller's variables.
$KitConfig = @{}
foreach ($kitCfgLine in (Get-Content $kitEnvFile)) {
    $kitCfgText = "$kitCfgLine".Trim()
    if (-not $kitCfgText -or $kitCfgText.StartsWith("#") -or ($kitCfgText -notlike "*=*")) { continue }
    $kitCfgKey, $kitCfgVal = $kitCfgText -split "=", 2
    $kitCfgKey = $kitCfgKey.Trim()
    $kitCfgVal = $kitCfgVal.Trim()
    if ($kitCfgKey -and $kitCfgVal) { $KitConfig[$kitCfgKey] = $kitCfgVal }
}
foreach ($kitCfgName in @("ENGINE_REPO", "LM_API_TOKEN", "DASHSCOPE_API_KEY", "READER_API_KEY")) {
    if ($KitConfig.ContainsKey($kitCfgName)) { Set-Item -Path "Env:$kitCfgName" -Value $KitConfig[$kitCfgName] }
}
# READER_API_KEY defaults to LM_API_TOKEN when not set anywhere else (the
# documented v03 fallback: reader and chat authenticate with the same token).
if ($KitConfig.ContainsKey("LM_API_TOKEN") -and -not $env:READER_API_KEY) {
    Set-Item -Path "Env:READER_API_KEY" -Value $KitConfig["LM_API_TOKEN"]
}
function Get-KitSetting([string]$name) {
    if (-not $KitConfig.ContainsKey($name)) {
        Write-Host "Missing '$name' in $kitEnvFile - fill it in and rerun." -ForegroundColor Red
        throw "researcher .env incomplete: $name"
    }
    return $KitConfig[$name]
}
