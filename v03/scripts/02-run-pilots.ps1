# =============================================================================
# 02-run-pilots.ps1 (Experiment B v03, self-reader) - step 02 of the conduct sequence.
# Runs the two abbreviated pilot executions (OFF then ON, session S1 only),
# excluded from analysis. They exist to debug the procedure before anything
# counts. On an environment incident: journal (..\incident-journal.md, pilot
# section), fix the cause, rerun this script - it redoes both pilots fresh.
# Exit 0 = both pilots completed. Exit 1 = incident.
# =============================================================================
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$python = Get-KitSetting "PYTHON_LOCAL"

foreach ($runId in @("PILOT-W1-OFF", "PILOT-W1-ON")) {
    Write-Host "`n===== PILOT $runId =====" -ForegroundColor Cyan
    & $python (Join-Path $PSScriptRoot "21-run-run.py") --run-id $runId --force
    if ($LASTEXITCODE -ne 0) {
        Write-Host "`nENVIRONMENT INCIDENT in $runId - journal it (pilot section), fix, rerun 02." -ForegroundColor Red
        exit 1
    }
}
Write-Host "`nSTEP 02 PASSED - both pilots complete. Review them, then continue with 03-run-main.ps1." -ForegroundColor Green
exit 0
