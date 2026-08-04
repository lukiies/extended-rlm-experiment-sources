# =============================================================================
# 01-memory-probe.ps1 (Experiment B v02) - step 01 of the conduct sequence.
# Proves the REMOTE endpoint keeps NOTHING between sessions (plan Section 2),
# before any pilot or main execution. No stack to start: the probe talks to the
# stateless chat-completions endpoint directly (helper: probe-memory.py) and
# archives the evidence, including the statelessness documentation note, in
# ..\probes\. Any provider feature resembling memory or chat history found
# enabled = STOP: the stateless baseline is broken.
# Exit 0 = probe passed. Exit 1 = memory detected - STOP and report.
# Exit 2 = environment problem - journal it, fix, rerun this script.
# =============================================================================
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$python = Get-KitSetting "PYTHON_V02"

& $python (Join-Path $PSScriptRoot "probe-memory.py")
$probeRc = $LASTEXITCODE

if ($probeRc -eq 0) { Write-Host "STEP 01 PASSED - no cross-session memory at the endpoint. Continue with 02-run-pilots.ps1." -ForegroundColor Green }
elseif ($probeRc -eq 1) { Write-Host "STEP 01 FAILED - memory detected. DO NOT PROCEED: the stateless baseline is broken." -ForegroundColor Red }
else { Write-Host "STEP 01 environment problem - journal, fix, rerun." -ForegroundColor Yellow }
exit $probeRc
