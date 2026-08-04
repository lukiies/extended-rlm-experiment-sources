# =============================================================================
# 02-run-pilots.ps1 (Experiment B v02) - step 02 of the conduct sequence.
# Runs the two abbreviated pilot executions (OFF then ON, session S1 only),
# excluded from analysis. They exist to debug the procedure before anything
# counts. On an environment incident: journal (..\incident-journal.md, pilot
# section), fix the cause, rerun this script - it redoes both pilots fresh.
# Prints the running API cost after each pilot (paid stage - interim readouts).
# Exit 0 = both pilots completed. Exit 1 = incident.
# =============================================================================
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$python = Get-KitSetting "PYTHON_V02"
$v02 = Split-Path $PSScriptRoot -Parent

foreach ($runId in @("PILOT-W1-OFF", "PILOT-W1-ON")) {
    Write-Host "`n===== PILOT $runId =====" -ForegroundColor Cyan
    & $python (Join-Path $PSScriptRoot "21-run-run.py") --run-id $runId --force
    if ($LASTEXITCODE -ne 0) {
        Write-Host "`nENVIRONMENT INCIDENT in $runId - journal it (pilot section), fix, rerun 02." -ForegroundColor Red
        exit 1
    }
    $s = Get-Content (Join-Path $v02 "runs\$runId\run-summary.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    Write-Host ("READOUT {0}: wall {1}s | chat in/out {2}/{3} | tools {4} | cost ~USD {5}" -f `
        $runId, $s.wall_seconds_total, $s.chat_totals.input_tokens, $s.chat_totals.output_tokens, `
        $s.chat_totals.tool_calls, $s.api_cost_usd_estimate) -ForegroundColor Green
}
Write-Host "`nSTEP 02 PASSED - both pilots complete. Review them, then continue with 03-run-main.ps1." -ForegroundColor Green
exit 0
