# =============================================================================
# 00-check-setup.ps1 (Experiment B v02) - one-time prerequisites check.
# Run BEFORE any pilot or main execution. Exit 0 = ready; exit 1 = fix and rerun.
# v02 differences from v01: the engine is REMOTE (Alibaba Cloud Model Studio),
# so there is no GPU / LM Studio / Ollama requirement. In their place: the API
# key must resolve, the endpoint must serve both models, and the API contract
# check (internal building block 11-check-api.py) must pass.
# =============================================================================
param([string]$Expected = "$PSScriptRoot\..\config\expected-env.json")
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$cfg = Get-Content $Expected -Raw -Encoding UTF8 | ConvertFrom-Json
if ($env:ENGINE_REPO) { $cfg.engineRepo = $env:ENGINE_REPO }
$fails = 0
function Check([string]$name, [bool]$ok, [string]$detail = "") {
    $tag = if ($ok) { "ok  " } else { $script:fails++; "FAIL" }
    $color = if ($ok) { "Green" } else { "Red" }
    Write-Host ("  [{0}] {1}{2}" -f $tag, $name, $(if ($detail) { " - $detail" } else { "" })) -ForegroundColor $color
}

Write-Host "Experiment B v02 - prerequisites check (large API engine)" -ForegroundColor Cyan

# 1. Python (conda env with the engine + API clients installed)
$py = Get-KitSetting "PYTHON_V02"
Check "python present (GenAI_FA env)" (Test-Path $py) $py

# 2. python packages: openai, mcp, httpx, extended_rlm (the agent server module)
$pkgs = ""
try { $pkgs = & $py -c "import openai, mcp, httpx, extended_rlm; print('all importable')" 2>$null } catch {}
Check "packages openai + mcp + httpx + extended_rlm importable" ($pkgs -like "*all importable*") "$pkgs"

# 3. API key resolvable (process env or user registry; value never printed)
$keyInfo = ""
try { $keyInfo = & $py -c @"
import os
key = os.environ.get('$($cfg.chatApiKeyEnvVar)', '').strip()
src = 'process env'
if not key:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as k:
            key = str(winreg.QueryValueEx(k, '$($cfg.chatApiKeyEnvVar)')[0]).strip()
        src = 'user registry'
    except OSError:
        src = 'not found'
print(f'{src}, length={len(key)}' if key else 'NOT RESOLVABLE')
"@ 2>$null } catch {}
Check "API key $($cfg.chatApiKeyEnvVar) resolvable" ($keyInfo -notlike "*NOT RESOLVABLE*" -and $keyInfo -ne "") "$keyInfo"

# 4. engine repo present (spawned as the ON-condition knowledge agent)
Check "extended-rlm engine repo present" (Test-Path (Join-Path $cfg.engineRepo "COMMON-RULES.md")) $cfg.engineRepo

# 5. experiment files
foreach ($f in @("..\config\experiment-stack.template.json", "..\config\run-matrix.json",
                 "..\config\system-prompt-experiment-B.md", "..\test-tasks\W1.json", "..\test-tasks\W2.json",
                 "..\master\W1\.kb\INDEX.md", "..\master\W2\.kb\INDEX.md")) {
    Check "file: $f" (Test-Path (Join-Path $PSScriptRoot $f))
}

# 6. power settings - sleep disabled for the duration of the tests
$acSleep = -1
try { $acSleep = [int]((powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE | Select-String "Current AC Power Setting Index: (0x[0-9a-f]+)").Matches[0].Groups[1].Value) } catch {}
Check "automatic sleep disabled (AC standby timeout = 0)" ($acSleep -eq 0) "value: $acSleep"

# 7. API contract check (internal building block 11) - endpoint, models,
#    streaming + thinking, tool round trip, reader path
if ($fails -eq 0) {
    Write-Host "`nAPI contract check (11-check-api.py)..." -ForegroundColor Cyan
    & $py (Join-Path $PSScriptRoot "11-check-api.py")
    if ($LASTEXITCODE -ne 0) { $fails++ }
} else {
    Write-Host "`nSkipping the API contract check until the failures above are fixed." -ForegroundColor Yellow
}

Write-Host ""
if ($fails -eq 0) { Write-Host "PREREQUISITES OK - proceed with 01-memory-probe.ps1." -ForegroundColor Green; exit 0 }
else { Write-Host "PREREQUISITES FAILED ($fails) - fix and rerun this script." -ForegroundColor Red; exit 1 }
