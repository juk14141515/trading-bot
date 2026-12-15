param(
    [string]$WorkerFolder = 'D:\ddd\PonderResearchWorker-Windows-v1',
    [string]$MonitorFolder = ''
)
# Local inspection only: no process starts/stops, SSH requests, config writes or research jobs.
$ErrorActionPreference = 'Stop'
$report = [ordered]@{
    checked_at_utc = (Get-Date).ToUniversalTime().ToString('o')
    worker_folder_exists = (Test-Path -LiteralPath $WorkerFolder -PathType Container)
    monitor_folder_exists = $false
    config_valid_json = $false
    restricted_user = $false
    identity_file_exists = $false
    known_hosts_file_exists = $false
    processes = @()
    source_hashes = @()
    recent_log_files = @()
    failure_categories = @()
    notices = @()
}
$configPath = Join-Path $WorkerFolder 'config.json'
if (Test-Path -LiteralPath $configPath -PathType Leaf) {
    try {
        $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
        $report.config_valid_json = $true
        $report.restricted_user = ($config.remote.user -eq 'ponder-worker')
        if ($config.remote.identity_file) {
            $report.identity_file_exists = Test-Path -LiteralPath $config.remote.identity_file -PathType Leaf
        }
        if ($config.remote.known_hosts_file) {
            $report.known_hosts_file_exists = Test-Path -LiteralPath $config.remote.known_hosts_file -PathType Leaf
        }
    } catch { $report.notices += 'Worker config could not be parsed; contents omitted.' }
}
try {
    $report.processes = @(Get-Process python,pythonw -ErrorAction SilentlyContinue |
        Select-Object Id,ProcessName,StartTime)
} catch { $report.notices += 'Some process observations unavailable.' }
$folders = @($WorkerFolder)
if ($MonitorFolder) {
    $report.monitor_folder_exists = Test-Path -LiteralPath $MonitorFolder -PathType Container
    $folders += $MonitorFolder
}
foreach ($folder in ($folders | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) { continue }
    $report.source_hashes += @(Get-ChildItem -LiteralPath $folder -File |
        Where-Object { $_.Extension -in '.py','.ps1' } |
        Get-FileHash -Algorithm SHA256 | Select-Object Hash,@{Name='File';Expression={Split-Path $_.Path -Leaf}})
    foreach ($name in 'monitor_runtime','research_sessions','gpu_jobs') {
        $directory = Join-Path $folder $name
        if (-not (Test-Path -LiteralPath $directory -PathType Container)) { continue }
        $logs = @(Get-ChildItem -LiteralPath $directory -Filter '*.log' -File -Recurse |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 5)
        $report.recent_log_files += @($logs | Select-Object Name,Length,LastWriteTimeUtc)
        foreach ($log in $logs) {
            # Output only fixed categories; never export raw logs, paths, config values or credentials.
            $tail = (Get-Content -LiteralPath $log.FullName -Tail 100 -ErrorAction SilentlyContinue) -join "`n"
            foreach ($category in @('out of memory','CUDA','Permission denied','Host key verification failed','Connection timed out','Traceback','temperature')) {
                if ($tail -match [regex]::Escape($category)) { $report.failure_categories += $category }
            }
        }
    }
}
$report.failure_categories = @($report.failure_categories | Select-Object -Unique)
$report.notices += 'No raw config, private keys, host names, account IDs or log contents are exported.'
$report | ConvertTo-Json -Depth 6
