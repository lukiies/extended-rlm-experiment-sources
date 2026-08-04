# =============================================================================
# 10-switch-condition.ps1 (Experiment B v03, self-reader) - reconfigure the
# stack for one execution, with evidence. Dry-baseline design: NO file server,
# NO tools in OFF, agent-only tools in ON. v03: the layer's reader reuses the
# chat model instance in LM Studio - Ollama must be ABSENT throughout (check
# 5.5 proves it), and the reader check verifies the recorded backend instead
# of a pinned Ollama model.
# =============================================================================
#   PHASE 1  STOP          - shut down any running stack instance
#   PHASE 2  VERIFY-EMPTY  - prove the environment is empty (processes, ports)
#   PHASE 3  START         - start the stack via the engine's start-chat.ps1
#   PHASE 4  TOOL SURFACE  - strip mcp.json to the condition's exact tool set:
#                            OFF -> no MCP servers at all; ON -> the one agent
#   PHASE 5  VERIFY-CONFIG - check the ACTUAL running configuration against
#                            config\expected-env.json; write verification-report.json
# Exit 0 = every check passed. Exit 1 = a check failed; DO NOT start test traffic
# (environment incident - journal it, fix, repeat).
# =============================================================================
param(
    [string]$RunDir = "",
    [ValidateSet("ON", "OFF")][string]$Condition = "ON",
    [string]$StackConfig = "",
    [string]$AgentName = "",
    [string]$Expected = "$PSScriptRoot\..\config\expected-env.json",
    [switch]$StopOnly,
    [switch]$SkipSystemPromptCheck
)

$ErrorActionPreference = "Stop"
# Parameter validation FIRST - before anything is stopped or changed. This
# script is an internal building block driven by 21-run-run.py; run it
# directly only where the conduct guideline says so.
if (-not $StopOnly -and (-not $RunDir -or -not $StackConfig)) {
    Write-Host "10-switch-condition.ps1 is an internal building block of the sequence (called by 21-run-run.py)." -ForegroundColor Red
    Write-Host "Direct use needs: -RunDir <folder> -Condition ON|OFF -StackConfig <file> -AgentName <name>," -ForegroundColor Red
    Write-Host "or -StopOnly to only stop the stack and verify the environment is empty." -ForegroundColor Red
    exit 1
}
. (Join-Path $PSScriptRoot "..\..\load-config.ps1")   # researcher settings from <kit>\.env
$expectedCfg = Get-Content $Expected -Raw -Encoding UTF8 | ConvertFrom-Json
if ($env:ENGINE_REPO) { $expectedCfg.engineRepo = $env:ENGINE_REPO }
$engineRepo = $expectedCfg.engineRepo
$checks = New-Object System.Collections.ArrayList

function Add-Check([string]$name, $expectedVal, $actualVal, [bool]$pass, [bool]$enforced = $true) {
    [void]$checks.Add([ordered]@{
        check = $name; expected = "$expectedVal"; actual = "$actualVal"
        pass = $pass; enforced = $enforced
    })
    $tag = "FAIL"; $color = "Red"
    if ($pass) { $tag = "ok  "; $color = "Green" }
    elseif (-not $enforced) { $tag = "warn"; $color = "Yellow" }
    Write-Host ("  [{0}] {1}: expected={2} actual={3}" -f $tag, $name, $expectedVal, $actualVal) -ForegroundColor $color
}

function Get-RlmProcesses {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*extended_rlm*" }
}

function Test-PortListening([int]$port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $port); $true } catch { $false } finally { $c.Dispose() }
}

# --- PHASE 1: STOP -------------------------------------------------------------
Write-Host "PHASE 1: stopping any running stack..." -ForegroundColor Cyan
try {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:11434/api/generate" `
        -Body (@{ model = $expectedCfg.readerModel; keep_alive = 0 } | ConvertTo-Json) `
        -ContentType "application/json" -TimeoutSec 5 | Out-Null
} catch {}
foreach ($name in @("ollama app", "ollama", "LM Studio")) {
    try { Stop-Process -Name $name -Force -Confirm:$false -ErrorAction Stop; Write-Host "  stopped: $name" } catch {}
}
foreach ($p in (Get-RlmProcesses)) {
    try { Stop-Process -Id $p.ProcessId -Force -Confirm:$false -ErrorAction Stop; Write-Host "  stopped: extended_rlm python pid $($p.ProcessId)" } catch {}
}

# --- PHASE 2: VERIFY-EMPTY -------------------------------------------------------
Write-Host "PHASE 2: verifying the environment is empty..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds(30)
$empty = $false
while ((Get-Date) -lt $deadline) {
    $lm = Get-Process "LM Studio" -ErrorAction SilentlyContinue
    $ol = Get-Process "ollama*" -ErrorAction SilentlyContinue
    $py = Get-RlmProcesses
    $p1234 = Test-PortListening 1234
    $p11434 = Test-PortListening 11434
    $p8765 = Test-PortListening 8765
    $p8766 = Test-PortListening 8766
    if (-not $lm -and -not $ol -and -not $py -and -not $p1234 -and -not $p11434 -and -not $p8765 -and -not $p8766) {
        $empty = $true; break
    }
    Start-Sleep -Seconds 2
}
Add-Check "environment-empty (no LM Studio / ollama / extended_rlm processes, ports 1234/11434/8765/8766 free)" $true $empty $empty
if (-not $empty) {
    Write-Host "Environment did not become empty within 30 s." -ForegroundColor Red
    if ($RunDir) {
        @{ phase = "verify-empty"; checks = $checks } | ConvertTo-Json -Depth 5 |
            Out-File (Join-Path $RunDir "verification-report.json") -Encoding utf8
    }
    exit 1
}
if ($StopOnly) { Write-Host "StopOnly: environment empty. Done."; exit 0 }

New-Item -ItemType Directory -Force $RunDir | Out-Null
$RunDir = (Resolve-Path $RunDir).Path
$statsLog = Join-Path $RunDir "logs"
New-Item -ItemType Directory -Force $statsLog | Out-Null

# --- PHASE 3: START ----------------------------------------------------------------
Write-Host "PHASE 3: starting the stack (condition $Condition)..." -ForegroundColor Cyan
& (Join-Path $engineRepo "scripts\start-chat.ps1") -Config (Resolve-Path $StackConfig).Path `
    -Condition $Condition -StatsLog $statsLog
if ($LASTEXITCODE -ne 0 -and $null -ne $LASTEXITCODE) {
    Write-Host "start-chat.ps1 reported exit code $LASTEXITCODE" -ForegroundColor Red
}

# --- PHASE 4: TOOL SURFACE (dry baseline) -------------------------------------------
# Strip mcp.json to EXACTLY the condition's tool surface. The dry-baseline
# design forbids the filesystem server (and anything else) in BOTH conditions:
# OFF keeps no MCP servers at all, ON keeps only the execution's agent.
Write-Host "PHASE 4: enforcing the dry-baseline tool surface in mcp.json..." -ForegroundColor Cyan
$mcpPath = Join-Path $env:USERPROFILE ".lmstudio\mcp.json"
$mcp = $null
if (Test-Path $mcpPath) { $mcp = Get-Content $mcpPath -Raw -Encoding UTF8 | ConvertFrom-Json }
if (-not $mcp) { $mcp = [pscustomobject]@{ mcpServers = [pscustomobject]@{} } }
$keep = @()
if ($Condition -eq "ON") { $keep = @($AgentName) }
$removed = @()
foreach ($prop in @($mcp.mcpServers.PSObject.Properties.Name | Where-Object { $_ })) {
    if ($keep -notcontains $prop) {
        $mcp.mcpServers.PSObject.Properties.Remove($prop)
        $removed += $prop
    }
}
[System.IO.File]::WriteAllText($mcpPath, ($mcp | ConvertTo-Json -Depth 10), (New-Object System.Text.UTF8Encoding($false)))
Write-Host ("  removed entries: {0}; kept: {1}" -f ($(if ($removed) { $removed -join ', ' } else { '(none)' }), $(if ($keep) { $keep -join ', ' } else { '(none)' })))

# --- PHASE 5: VERIFY-CONFIG -----------------------------------------------------------
Write-Host "PHASE 5: verifying the actual running configuration..." -ForegroundColor Cyan

# 5.1 session-start.json written by start-chat.ps1
$ssPath = Join-Path $statsLog "session-start.json"
$ss = $null
if (Test-Path $ssPath) { $ss = Get-Content $ssPath -Raw -Encoding UTF8 | ConvertFrom-Json }
Add-Check "session-start.json exists" $true (Test-Path $ssPath) (Test-Path $ssPath)
if ($ss) {
    Add-Check "session-start condition" $Condition $ss.condition ($ss.condition -eq $Condition)
    Add-Check "session-start chat model" $expectedCfg.chatModelKey $ss.chatModel ($ss.chatModel -eq $expectedCfg.chatModelKey)
    if ($Condition -eq "ON") {
        $agentNames = @($ss.agents | ForEach-Object { $_.name })
        Add-Check "session-start agent list" $AgentName ($agentNames -join ',') ($agentNames -contains $AgentName -and $agentNames.Count -eq 1)
        Add-Check "session-start reader model" $expectedCfg.readerModel $ss.readerModel ($ss.readerModel -eq $expectedCfg.readerModel)
    }
}

# 5.2 mcp.json state - the dry-baseline core check
$mcp = Get-Content $mcpPath -Raw -Encoding UTF8 | ConvertFrom-Json
# Where-Object filter: an EMPTY property collection yields @($null) under @(),
# which counts as 1 - filtering keeps the empty case a genuinely empty array.
$serverNames = @($mcp.mcpServers.PSObject.Properties.Name | Where-Object { $_ })
foreach ($forbidden in @($expectedCfg.forbiddenMcpEntries)) {
    Add-Check "mcp.json '$forbidden' entry ABSENT" $true (-not ($serverNames -contains $forbidden)) (-not ($serverNames -contains $forbidden))
}
if ($Condition -eq "ON") {
    Add-Check "mcp.json entries (agent only)" $AgentName ($serverNames -join ',') ($serverNames.Count -eq 1 -and $serverNames[0] -eq $AgentName)
} else {
    Add-Check "mcp.json entries (must be NONE - dry baseline)" "none" ($(if ($serverNames) { $serverNames -join ',' } else { 'none' })) ($serverNames.Count -eq 0)
}

# 5.2b NVIDIA GPU present, enabled and actually carrying the model (an
# execution without the GPU is an environment incident, never a result).
if ($expectedCfg.requireNvidiaGpu) {
    $gpuName = ""; $gpuMemUsed = -1
    try {
        $q = & nvidia-smi --query-gpu=name,memory.used --format=csv,noheader,nounits 2>$null
        if ($q) {
            $parts = ($q | Select-Object -First 1) -split ",\s*"
            $gpuName = $parts[0].Trim()
            $gpuMemUsed = [int]$parts[1].Trim()
        }
    } catch {}
    Add-Check "NVIDIA GPU enabled (nvidia-smi responds)" $true ($gpuName -ne "") ($gpuName -ne "")
    if ($gpuName -ne "") {
        Add-Check "GPU name (recorded)" "(recorded only)" $gpuName $true $false
        $memOk = $gpuMemUsed -ge [int]$expectedCfg.minGpuMemUsedMiB
        Add-Check "model resident in VRAM (memory.used >= $($expectedCfg.minGpuMemUsedMiB) MiB)" ">=$($expectedCfg.minGpuMemUsedMiB) MiB" "$gpuMemUsed MiB" $memOk
    }
}

# 5.3 loaded chat model + context
$lmsCli = "$env:USERPROFILE\.lmstudio\bin\lms.exe"
$loaded = $null
try { $loaded = @((& $lmsCli ps --json | ConvertFrom-Json)) | Where-Object { $_.identifier -eq $expectedCfg.chatModelKey -or $_.modelKey -eq $expectedCfg.chatModelKey } | Select-Object -First 1 } catch {}
Add-Check "chat model loaded" $expectedCfg.chatModelKey $(if ($loaded) { $expectedCfg.chatModelKey } else { "not loaded" }) ($null -ne $loaded)
if ($loaded) {
    # The current LM Studio build rounds the pinned 65535 up to 65536 at load
    # time - the expected LOADED value is recorded separately in expected-env
    # (chatContextLengthLoaded); the pinned on-disk value is checked in 5.4.
    $expectedLoadedCtx = if ($expectedCfg.PSObject.Properties["chatContextLengthLoaded"]) { $expectedCfg.chatContextLengthLoaded } else { $expectedCfg.chatContextLength }
    Add-Check "chat context length (loaded)" $expectedLoadedCtx $loaded.contextLength ([int]$loaded.contextLength -eq [int]$expectedLoadedCtx)
}

# 5.4 pinned load config on disk (seed + KV quant)
$pinned = Get-Content (Join-Path $engineRepo "host\lmstudio\chat-model-load.config.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$pinnedCtx = ($pinned.load.fields | Where-Object { $_.key -eq "llm.load.contextLength" }).value
$pinnedSeed = ($pinned.load.fields | Where-Object { $_.key -eq "llm.load.seed" }).value.value
$pinnedKv = ($pinned.load.fields | Where-Object { $_.key -eq "llm.load.llama.kCacheQuantizationType" }).value.value
Add-Check "pinned config context" $expectedCfg.chatContextLength $pinnedCtx ([int]$pinnedCtx -eq [int]$expectedCfg.chatContextLength)
Add-Check "pinned config seed" $expectedCfg.chatSeed $pinnedSeed ([int]$pinnedSeed -eq [int]$expectedCfg.chatSeed)
Add-Check "pinned config KV quant" $expectedCfg.kvCacheQuant $pinnedKv ($pinnedKv -eq $expectedCfg.kvCacheQuant)

# 5.5 reader (v03 self-reader): the reader is the SAME LM Studio chat model
# instance - verify the recorded backend and prove Ollama is NOT serving.
if ($Condition -eq "ON") {
    Add-Check "reader backend recorded as lmstudio (self-reader)" "lmstudio" $ss.readerBackend ($ss.readerBackend -eq "lmstudio")
    Add-Check "reader model = chat model (one model, both roles)" $expectedCfg.chatModelKey $ss.readerModel ($ss.readerModel -eq $expectedCfg.chatModelKey)
}
if ($expectedCfg.forbidOllama) {
    $ollamaUp = Test-PortListening 11434
    $ollamaProc = Get-Process "ollama*" -ErrorAction SilentlyContinue
    Add-Check "Ollama ABSENT (no process, port 11434 closed - single LLM in VRAM)" $true ((-not $ollamaUp) -and (-not $ollamaProc)) ((-not $ollamaUp) -and (-not $ollamaProc))
}

# 5.6 API reachability + auth
$token = "$env:LM_API_TOKEN"   # kit .env (exported by load-config.ps1) first
if (-not $token) {
    $envFile = Join-Path $engineRepo ".env"
    if (Test-Path $envFile) {
        $tl = Get-Content $envFile | Where-Object { $_ -match '^\s*LM_API_TOKEN\s*=' } | Select-Object -First 1
        if ($tl) { $token = ($tl -split '=', 2)[1].Trim() }
    }
}
Add-Check "LM_API_TOKEN resolvable (kit .env, or engine .env fallback)" $true ($token -ne "") ($token -ne "")
$apiOk = $false
if ($token) {
    try {
        Invoke-RestMethod "$($expectedCfg.apiBaseUrl)/api/v1/models" -Headers @{ Authorization = "Bearer $token" } -TimeoutSec 15 | Out-Null
        $apiOk = $true
    } catch {}
}
Add-Check "native API reachable with auth" $true $apiOk $apiOk

# 5.7 system prompt - OBJECTIVE disk checks. The model itself may refuse to
# quote its prompt (qwen3.5-9b does), so the generation-based quote check is
# kept only as a non-enforced warning.
$firstSentence = $expectedCfg.systemPromptFirstSentence
$presetPath = "$env:USERPROFILE\.lmstudio\config-presets\extended-rlm-eval.preset.json"
$presetOk = $false
if (Test-Path $presetPath) {
    $presetJson = Get-Content $presetPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $pv = [string](($presetJson.operation.fields | Where-Object { $_.key -eq 'llm.prediction.systemPrompt' }).value)
    $presetOk = $pv.StartsWith($firstSentence)
}
Add-Check "system prompt in preset file (disk)" $firstSentence $(if ($presetOk) { "present" } else { "absent/mismatch" }) $presetOk

$dcDir = "$env:USERPROFILE\.lmstudio\.internal\user-concrete-model-default-config"
$dcOk = $false
$dcFile = Get-ChildItem $dcDir -Recurse -Filter "*.json" -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -like "*$($expectedCfg.chatModelKey)*" } | Select-Object -First 1
if ($dcFile) {
    $dcText = Get-Content $dcFile.FullName -Raw -Encoding UTF8
    $dcOk = $dcText -like "*$($firstSentence.Substring(0, 40))*"
}
Add-Check "system prompt pinned in model defaults (disk)" $firstSentence $(if ($dcOk) { "present ($($dcFile.Name))" } else { "absent/mismatch" }) $dcOk

if (-not $SkipSystemPromptCheck -and $apiOk) {
    $checkBody = @{ model = $expectedCfg.chatModelKey; temperature = 0
        input = "Quote the first sentence of your system prompt exactly, with no commentary." } | ConvertTo-Json -Depth 4
    $checkText = ""
    try {
        $pr = Invoke-RestMethod -Method Post -Uri "$($expectedCfg.apiBaseUrl)/api/v1/chat" `
            -Headers @{ Authorization = "Bearer $token" } -Body $checkBody -ContentType "application/json" -TimeoutSec 300
        $msg = @($pr.output | Where-Object { $_.type -eq 'message' })
        if ($msg) { $checkText = [string]$msg[-1].content }
    } catch {}
    $promptOk = $checkText -like "*$firstSentence*"
    Add-Check "system prompt quote check (informational - model may refuse to quote)" $firstSentence $checkText.Trim() $promptOk $false
}

# 5.9 reader auth (ON only) - ENFORCED. Lesson of 2026-07-16: a missing
# READER_API_KEY made every distillation call fail with 401 and the engine
# silently served raw-chunk fallbacks through an entire main set. This check
# replays the engine reader client's exact call (same endpoint, same bearer
# resolution) BEFORE any test traffic; 21-run-run.py aborts the execution when
# any enforced check fails.
if ($Condition -eq "ON") {
    $readerKey = "$env:READER_API_KEY"
    if (-not $readerKey) { $readerKey = $token }   # same fallback as start-chat.ps1 (engine .env LM_API_TOKEN)
    Add-Check "reader auth key resolvable (READER_API_KEY env or engine .env)" $true ($readerKey -ne "") ($readerKey -ne "")

    $mcpNow = Get-Content $mcpPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $agentEnvBlock = $mcpNow.mcpServers.$AgentName.env
    $keyWired = ($null -ne $agentEnvBlock -and $null -ne $agentEnvBlock.PSObject.Properties["READER_API_KEY"])
    Add-Check "mcp.json agent env carries READER_API_KEY (reader auth wired into the agent process)" $true $keyWired $keyWired

    $readerBase = if ($ss -and $ss.readerBaseUrl) { $ss.readerBaseUrl } else { "http://127.0.0.1:1234/v1" }
    $readerOk = $false
    $readerDetail = ""
    try {
        $pingBody = @{ model = $expectedCfg.readerModel; max_tokens = 8; stream = $false; temperature = 0
            messages = @(@{ role = "user"; content = "ping" }) } | ConvertTo-Json -Depth 4
        $pr = Invoke-RestMethod -Method Post -Uri "$readerBase/chat/completions" `
            -Headers @{ Authorization = "Bearer $readerKey" } -Body $pingBody -ContentType "application/json" -TimeoutSec 180
        $readerOk = ($null -ne $pr.choices -and @($pr.choices).Count -gt 0)
        $readerDetail = if ($readerOk) { "HTTP 200, completion returned" } else { "HTTP 200 but no choices in response" }
    } catch {
        $readerDetail = $_.Exception.Message
    }
    Add-Check "reader endpoint authenticated completion (engine reader-client path)" "HTTP 200 + completion" $readerDetail $readerOk
}

# 5.8 engine commit - RECORDED, not enforced (no freeze in Experiment B)
$head = ""
try { $head = (git -C $engineRepo rev-parse HEAD 2>$null).Trim() } catch {}
Add-Check "engine commit (recorded, not enforced - no freeze)" "(recorded only)" $head $true $false

# --- Report ---------------------------------------------------------------------------
$failed = @($checks | Where-Object { -not $_.pass -and $_.enforced })
$report = [ordered]@{
    runDir = $RunDir; condition = $Condition
    stackConfig = (Resolve-Path $StackConfig).Path
    verifiedAt = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss")
    passed = ($failed.Count -eq 0)
    checks = $checks
}
$report | ConvertTo-Json -Depth 6 | Out-File (Join-Path $RunDir "verification-report.json") -Encoding utf8
Write-Host ""
if ($failed.Count -eq 0) {
    Write-Host "VERIFICATION PASSED - the test program may start. Report: $RunDir\verification-report.json" -ForegroundColor Green
    exit 0
} else {
    Write-Host "VERIFICATION FAILED ($($failed.Count) check(s)) - environment incident: journal it, fix, repeat." -ForegroundColor Red
    exit 1
}
