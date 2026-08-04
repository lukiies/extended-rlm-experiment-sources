# 03-run-main.ps1 (Experiment B v02) - step 03 of the conduct sequence: the full main set in matrix order.
# PAID STAGE. After EVERY execution it prints an interim readout: wall time,
# tokens, this execution's cost and the RUNNING programme cost (pilots + main),
# plus a forecast for the whole main set. If the forecast exceeds the
# costStopThresholdUsd from expected-env.json (15 USD), the set STOPS (exit 2)
# and the researcher decides whether to continue. Manual stop: Ctrl+C between executions.
# Stops at the FIRST environment incident (plan Section 7): journal, fix, rerun the
# affected execution with --force, then rerun this script - it skips executions
# already completed. After a clean full set: check the journal; if it has main-set
# entries, the WHOLE set is repeated (delete runs\R-* folders, rerun this script).
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$python = Get-KitSetting "PYTHON_V02"
$v02 = Split-Path $PSScriptRoot -Parent
$matrix = Get-Content (Join-Path $v02 "config\run-matrix.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$expected = Get-Content (Join-Path $v02 "config\expected-env.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$stopAt = [double]$expected.costStopThresholdUsd

function Get-ProgrammeCost {
    $total = 0.0
    Get-ChildItem (Join-Path $v02 "runs") -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        $sf = Join-Path $_.FullName "run-summary.json"
        if (Test-Path $sf) {
            $s = Get-Content $sf -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($null -ne $s.api_cost_usd_estimate) { $total += [double]$s.api_cost_usd_estimate }
        }
    }
    $total
}

$mainTotal = @($matrix.main).Count
foreach ($entry in $matrix.main) {
    $runId = $entry.runId
    $summaryFile = Join-Path $v02 "runs\$runId\run-summary.json"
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
    $programmeCost = Get-ProgrammeCost
    $doneMain = @(Get-ChildItem (Join-Path $v02 "runs") -Directory | Where-Object {
        $_.Name -like "R-*" -and (Test-Path (Join-Path $_.FullName "run-summary.json")) -and
        (Get-Content (Join-Path $_.FullName "run-summary.json") -Raw -Encoding UTF8 | ConvertFrom-Json).completed
    }).Count
    $mainCost = 0.0
    Get-ChildItem (Join-Path $v02 "runs") -Directory | Where-Object { $_.Name -like "R-*" } | ForEach-Object {
        $sf = Join-Path $_.FullName "run-summary.json"
        if (Test-Path $sf) { $mainCost += [double]((Get-Content $sf -Raw -Encoding UTF8 | ConvertFrom-Json).api_cost_usd_estimate) }
    }
    $forecast = if ($doneMain -gt 0) { ($programmeCost - $mainCost) + ($mainCost / $doneMain) * $mainTotal } else { $programmeCost }
    Write-Host ("READOUT {0}: wall {1}s | chat in/out {2}/{3} | tools {4} | this execution ~USD {5} | programme so far ~USD {6:N2} | full-set forecast ~USD {7:N2}" -f `
        $runId, $s.wall_seconds_total, $s.chat_totals.input_tokens, $s.chat_totals.output_tokens, `
        $s.chat_totals.tool_calls, $s.api_cost_usd_estimate, $programmeCost, $forecast) -ForegroundColor Green
    if ($forecast -gt $stopAt) {
        Write-Host ("COST STOP: the full-set forecast (~USD {0:N2}) exceeds the {1} USD threshold - set STOPPED - decide whether to continue." -f $forecast, $stopAt) -ForegroundColor Red
        exit 2
    }
}
Write-Host "`nMAIN SET COMPLETE. Now check ..\incident-journal.md: if the main-set section has ANY entries, the whole set must be repeated (plan Section 7)." -ForegroundColor Yellow
exit 0
