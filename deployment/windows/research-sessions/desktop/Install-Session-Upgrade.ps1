param([Parameter(Mandatory=$true)][string]$MonitorFolder,[string]$Python='python')
$ErrorActionPreference='Stop'
$pythonPath=(Get-Command $Python -ErrorAction Stop).Source
& $pythonPath (Join-Path $PSScriptRoot 'install_session_upgrade.py') --monitor-folder $MonitorFolder
if($LASTEXITCODE -ne 0){throw 'Session upgrade stopped. Do not start a second monitor.'}
