# =============================================================================
# 01-memory-probe.ps1 (Experiment B v03, self-reader) - step 01 of the conduct sequence.
# Proves the engine keeps NOTHING between sessions (plan Section 2), before any
# pilot or main execution. Starts a dry OFF stack, runs the two-session probe
# (helper: probe-memory.py), archives the evidence in ..\probes\, stops the stack.
# Exit 0 = probe passed. Exit 1 = memory detected - STOP: the stateless baseline is broken.
# Exit 2 = environment problem - journal it, fix, rerun this script.
# =============================================================================
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$python = Get-KitSetting "PYTHON_LOCAL"
$v01 = Split-Path $PSScriptRoot -Parent
$probeDir = Join-Path $v01 "probes\stack-run"
New-Item -ItemType Directory -Force $probeDir | Out-Null

# Build the OFF stack config from the template (all agents disabled, no file server).
$template = Get-Content (Join-Path $v01 "config\experiment-stack.template.json") -Raw -Encoding UTF8
$template = $template.Replace("{{WORKSPACE}}", ($probeDir -replace "\\", "\\"))
$template = $template.Replace("{{STATS_LOG}}", ((Join-Path $probeDir "logs") -replace "\\", "\\"))
$template = $template.Replace("{{SYSTEM_PROMPT}}", ((Join-Path $v01 "config\system-prompt-experiment-B.md") -replace "\\", "\\"))
$cfgPath = Join-Path $probeDir "stack-config.json"
[System.IO.File]::WriteAllText($cfgPath, $template, (New-Object System.Text.UTF8Encoding($false)))

# Start + verify the dry OFF stack (internal building block 10).
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "10-switch-condition.ps1") `
    -RunDir $probeDir -Condition OFF -StackConfig $cfgPath -AgentName extended-rlm-w1
if ($LASTEXITCODE -ne 0) {
    Write-Host "Stack verification failed - environment incident: journal, fix, rerun 01." -ForegroundColor Red
    exit 2
}

# Run the probe itself.
& $python (Join-Path $PSScriptRoot "probe-memory.py")
$probeRc = $LASTEXITCODE

# Tear the stack down regardless of the probe outcome.
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "10-switch-condition.ps1") -StopOnly | Out-Null

if ($probeRc -eq 0) { Write-Host "STEP 01 PASSED - no cross-session memory. Continue with 02-run-pilots.ps1." -ForegroundColor Green }
elseif ($probeRc -eq 1) { Write-Host "STEP 01 FAILED - memory detected. DO NOT PROCEED: the stateless baseline is broken." -ForegroundColor Red }
else { Write-Host "STEP 01 environment problem - journal, fix, rerun." -ForegroundColor Yellow }
exit $probeRc
