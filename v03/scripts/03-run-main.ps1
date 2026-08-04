# 03-run-main.ps1 (Experiment B v03, self-reader) - step 03 of the conduct sequence: the full main set in matrix order.
# Stops at the FIRST environment incident (plan Section 7): journal, fix, rerun the
# affected execution with --force, then rerun this script - it skips executions
# already completed. After a clean full set: check the journal; if it has main-set
# entries, the WHOLE set is repeated (delete runs\R-* folders, rerun this script).
param([switch]$Interim)  # print a one-line readout after each execution

$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$python = Get-KitSetting "PYTHON_LOCAL"
$v01 = Split-Path $PSScriptRoot -Parent
$matrix = Get-Content (Join-Path $v01 "config\run-matrix.json") -Raw -Encoding UTF8 | ConvertFrom-Json

foreach ($entry in $matrix.main) {
    $runId = $entry.runId
    $summaryFile = Join-Path $v01 "runs\$runId\run-summary.json"
    if (Test-Path $summaryFile) {
        $prior = Get-Content $summaryFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($prior.completed) { Write-Host "SKIP $runId (already complete)" -ForegroundColor DarkGray; continue }
    }
    Write-Host "`n===== EXECUTION $runId =====" -ForegroundColor Cyan
    & $python (Join-Path $PSScriptRoot "21-run-run.py") --run-id $runId --force
    if ($LASTEXITCODE -ne 0) {
        Write-Host "`nENVIRONMENT INCIDENT in $runId - main set STOPPED (plan Section 7: journal, fix, rerun)." -ForegroundColor Red
        exit 1
    }
    $s = Get-Content $summaryFile -Raw -Encoding UTF8 | ConvertFrom-Json
    Write-Host ("READOUT {0}: wall {1}s | chat in/out {2}/{3} | tools {4} | cost USD 0.00 (local)" -f `
        $runId, $s.wall_seconds_total, $s.chat_totals.input_tokens, $s.chat_totals.output_tokens, $s.chat_totals.tool_calls) -ForegroundColor Green
}
Write-Host "`nMAIN SET COMPLETE. Now check ..\incident-journal.md: if the main-set section has ANY entries, the whole set must be repeated (plan Section 7)." -ForegroundColor Yellow
exit 0
