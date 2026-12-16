$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
Write-Host 'Starting the local Ponder conversational worker. No model downloads or paid calls are performed.'
py -3 -B worker.py
if ($LASTEXITCODE -ne 0) { Read-Host 'Worker stopped. Check the message above; press Enter to close' }
