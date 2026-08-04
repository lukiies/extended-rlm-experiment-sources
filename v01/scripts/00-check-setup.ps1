# =============================================================================
# 00-check-setup.ps1 (Experiment B v01) - one-time prerequisites check.
# Run BEFORE any pilot or main execution. Exit 0 = ready; exit 1 = fix and rerun.
# Covers everything a third party needs verified to repeat the tests on a
# fresh machine (the HOW-TO-REPEAT guideline references this script).
# =============================================================================
param([string]$Expected = "$PSScriptRoot\..\config\expected-env.json")
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$cfg = Get-Content $Expected -Raw -Encoding UTF8 | ConvertFrom-Json
if ($env:ENGINE_REPO) { $cfg.engineRepo = $env:ENGINE_REPO }
$fails = 0
function Check([string]$name, [bool]$ok, [string]$detail = "") {
    $tag = if ($ok) { "ok  " } else { $script:fails++; "FAIL" }
    $color = if ($ok) { "Green" } else { "Red" }
    Write-Host ("  [{0}] {1}{2}" -f $tag, $name, $(if ($detail) { " - $detail" } else { "" })) -ForegroundColor $color
}

Write-Host "Experiment B v01 - prerequisites check" -ForegroundColor Cyan

# 1. NVIDIA GPU enabled (never run without it - a GPU-less execution is an environment incident)
$gpu = ""
try { $gpu = (& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null | Select-Object -First 1) } catch {}
Check "NVIDIA GPU enabled (nvidia-smi responds)" ($gpu -ne "") "$gpu"

# 2. Python
$py = Get-KitSetting "PYTHON_LOCAL"
Check "python present" (Test-Path $py) $py

# 3. LM Studio app + lms CLI
Check "LM Studio installed" (Test-Path "$env:LOCALAPPDATA\Programs\LM Studio\LM Studio.exe")
$lms = "$env:USERPROFILE\.lmstudio\bin\lms.exe"
Check "lms CLI present" (Test-Path $lms) $lms

# 4. chat model downloaded - checked on DISK (daemon-independent): 'lms ls'
# needs the LM Studio daemon, which is unreliable right after a stack teardown.
# The GGUF file's directory name carries the model key (case-insensitive,
# separators ignored), e.g. Qwen3.5-9B-GGUF <-> qwen3.5-9b.
$wantKey = ($cfg.chatModelKey -replace "[-_.]", "").ToLower()
$modelFile = Get-ChildItem "$env:USERPROFILE\.lmstudio\models" -Recurse -Filter "*.gguf" -ErrorAction SilentlyContinue |
    Where-Object { (($_.Directory.Name -replace "[-_.]", "").ToLower()) -like "*$wantKey*" -or (($_.BaseName -replace "[-_.]", "").ToLower()) -like "*$wantKey*" } |
    Select-Object -First 1
Check "chat model downloaded ($($cfg.chatModelKey))" ($null -ne $modelFile) $(if ($modelFile) { $modelFile.Name } else { "no matching .gguf under .lmstudio\models" })

# 5. Ollama + reader model (needed for ON executions). Checked against the
# on-disk manifest store, because the Ollama server is deliberately stopped
# between executions and 'ollama list' needs a live server.
$ollama = (Get-Command ollama -ErrorAction SilentlyContinue)
Check "ollama installed" ($null -ne $ollama)
if ($ollama) {
    $rm = $cfg.readerModel -split ":", 2
    $tag = if ($rm.Count -eq 2) { $rm[1] } else { "latest" }
    $manifest = Join-Path $env:USERPROFILE ".ollama\models\manifests\registry.ollama.ai\library\$($rm[0])\$tag"
    $pulled = Test-Path $manifest
    if (-not $pulled) {
        try { $pulled = ((& ollama list 2>$null | Out-String) -like "*$($cfg.readerModel)*") } catch {}
    }
    Check "reader model pulled ($($cfg.readerModel))" $pulled $(if ($pulled) { "" } else { "run: ollama pull $($cfg.readerModel)" })
}

# 6. engine repo + API token
Check "extended-rlm engine repo present" (Test-Path (Join-Path $cfg.engineRepo "scripts\start-chat.ps1")) $cfg.engineRepo
$tokenOk = [bool]$env:LM_API_TOKEN   # kit .env (exported by load-config.ps1) first
$envFile = Join-Path $cfg.engineRepo ".env"
if (-not $tokenOk -and (Test-Path $envFile)) { $tokenOk = [bool](Get-Content $envFile | Where-Object { $_ -match '^\s*LM_API_TOKEN\s*=' }) }
Check "LM_API_TOKEN resolvable (kit .env, or engine .env fallback)" $tokenOk

# 7. experiment files
foreach ($f in @("..\config\experiment-stack.template.json", "..\config\run-matrix.json",
                 "..\config\system-prompt-experiment-B.md", "..\test-tasks\W1.json", "..\test-tasks\W2.json",
                 "..\master\W1\.kb\INDEX.md", "..\master\W2\.kb\INDEX.md")) {
    Check "file: $f" (Test-Path (Join-Path $PSScriptRoot $f))
}

# 8. power settings - sleep disabled for the duration of the tests
$acSleep = -1
try { $acSleep = [int]((powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE | Select-String "Current AC Power Setting Index: (0x[0-9a-f]+)").Matches[0].Groups[1].Value) } catch {}
Check "automatic sleep disabled (AC standby timeout = 0)" ($acSleep -eq 0) "value: $acSleep"

Write-Host ""
if ($fails -eq 0) { Write-Host "PREREQUISITES OK - proceed with the pilot." -ForegroundColor Green; exit 0 }
else { Write-Host "PREREQUISITES FAILED ($fails) - fix and rerun this script." -ForegroundColor Red; exit 1 }
