param([string]$WorkerFolder = 'D:\ddd\PonderResearchWorker-Windows-v1', [string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$configPath = Join-Path (Resolve-Path -LiteralPath $WorkerFolder).Path 'config.json'
if (-not (Test-Path -LiteralPath $configPath)) { throw 'Worker config.json was not found.' }
$pythonPath = (Get-Command $Python -ErrorAction Stop).Source
& $pythonPath (Join-Path $PSScriptRoot 'pc_monitor.py') --config $configPath --check
if ($LASTEXITCODE -ne 0) { throw 'Monitor connection check failed; background monitor was not started.' }
$runtimePath = Join-Path $PSScriptRoot 'monitor_runtime'
New-Item -ItemType Directory -Force -Path $runtimePath | Out-Null
$arguments = '"' + (Join-Path $PSScriptRoot 'pc_monitor.py') + '" --config "' + $configPath + '"'
Start-Process -FilePath $pythonPath -ArgumentList $arguments -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtimePath 'monitor-output.log') -RedirectStandardError (Join-Path $runtimePath 'monitor-errors.log')
Write-Output 'Monitor launched. Check PC Research Lab for a fresh hardware report. GPU work starts only when requested in the dashboard.'
