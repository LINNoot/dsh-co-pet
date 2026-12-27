# Run Node bridge benchmarks against a baseline worktree and the current repo.
# Example:
#   git worktree add ../dsh-co-pet-baseline b394cda
#   powershell -ExecutionPolicy Bypass -File benchmarks/run_node_bench.ps1 -Baseline ../dsh-co-pet-baseline
param(
    [Parameter(Mandatory = $true)][string]$Baseline,
    [string]$Current = ".",
    [int]$Events = 300,
    [int]$Runs = 5
)
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Repo = Split-Path -Parent $Here
$baselineAbs = (Resolve-Path $Baseline).Path
$currentAbs = (Resolve-Path $Current).Path

function Invoke-BenchJson([string[]]$NodeArgs) {
    $lines = & node @NodeArgs 2>$null
    if ($LASTEXITCODE -ne 0) { throw "node benchmark failed: $($NodeArgs -join ' ')" }
    return (($lines | Select-Object -Last 1) | ConvertFrom-Json)
}

$oldChannel = Invoke-BenchJson @("$Here/channel_bench.mjs", "--root", $baselineAbs, "--events", "$Events", "--runs", "$Runs")
$newChannel = Invoke-BenchJson @("$Here/channel_bench.mjs", "--root", $currentAbs, "--events", "$Events", "--runs", "$Runs")
$oldIdle = Invoke-BenchJson @("$Here/idle_timers.mjs", "--root", $baselineAbs)
$newIdle = Invoke-BenchJson @("$Here/idle_timers.mjs", "--root", $currentAbs)
$result = [ordered]@{
    environment = [ordered]@{
        node = (& node --version)
        events = $Events
        runs = $Runs
        baseline_commit = (& git -C $baselineAbs rev-parse HEAD 2>$null)
    }
    channel = [ordered]@{
        old = $oldChannel
        new = $newChannel
        throughput_ratio = [math]::Round($newChannel.events_per_second / $oldChannel.events_per_second, 1)
    }
    idle_timers = [ordered]@{
        old = $oldIdle
        new = $newIdle
        callback_rate_ratio = [math]::Round($oldIdle.callbacks_per_second / $newIdle.callbacks_per_second, 1)
    }
}
$outDir = Join-Path $Here "results"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$outPath = Join-Path $outDir "node.json"
[System.IO.File]::WriteAllText($outPath, ($result | ConvertTo-Json -Depth 10), [System.Text.UTF8Encoding]::new($false))
Write-Output $outPath
