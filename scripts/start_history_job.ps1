# Start a user process; no scheduled task, elevation or chat session required.
param([ValidateSet('mainland','supplement','charts','newswire','domestic','markets2018')][string]$ProfileName='mainland')
$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = $RepoRoot
$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
if ($ProfileName -eq 'markets2018') {
    foreach ($lane in @(@('config/history/history_markets_2018.json','history-markets-2018'), @('config/history/history_cnstockwire_2018.json','history-cnstockwire-2018'), @('config/history/history_fomc_2018.json','history-fomc-2018'), @('config/history/history_etf_orders_2018.json','history-etf-orders-2018'))) {
        & $python -B -u -X utf8 -m history.job run --plan (Join-Path $RepoRoot $lane[0]) --db (Join-Path $RepoRoot ('data/ops/{0}/job.sqlite3' -f $lane[1]))
        if ($LASTEXITCODE -ne 0) { throw "History job failed: $($lane[0]) (exit $LASTEXITCODE)" }
    }
    foreach ($bodySource in @('safe-qa', 'voa-markets')) {
        & $python -B -u -X utf8 (Join-Path $RepoRoot 'market_body_cache.py') run $bodySource
        if ($LASTEXITCODE -ne 0) { throw "Body cache failed: $bodySource" }
    }
    & $python -B -X utf8 (Join-Path $RepoRoot 'finance_rights_queue.py')
    if ($LASTEXITCODE -ne 0) { throw 'Market editorial review packet failed' }
    return
}
$folder = @{mainland='mainland-history'; supplement='history-supplement'; charts='history-charts'; newswire='history-newswire'; domestic='history-domestic'}[$ProfileName]
$plan = @{mainland='config/history/history_2018_2026.json'; supplement='config/history/history_supplement.json'; charts='config/history/history_charts.json'; newswire='config/history/history_newswire.json'; domestic='config/history/history_domestic.json'}[$ProfileName]
$dir = Join-Path $RepoRoot "data/ops/$folder"
[IO.Directory]::CreateDirectory($dir) | Out-Null
$prefix = Join-Path $dir ('run-' + [Guid]::NewGuid().ToString('N'))
$arguments = if ($ProfileName -eq 'domestic') { '-B -u -X utf8 -m history.domestic_watch run' } else { "-B -u -X utf8 -m history.job run --plan $plan --db data/ops/$folder/job.sqlite3" }
$worker = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput "$prefix.log" -RedirectStandardError "$prefix.err" -PassThru -ErrorAction Stop
if ($worker.WaitForExit(1200) -and $worker.ExitCode -ne 0) { throw "Worker failed; see $prefix.err" }
[pscustomobject]@{ WorkerPid=$worker.Id; Log="$prefix.log"; Errors="$prefix.err" }
