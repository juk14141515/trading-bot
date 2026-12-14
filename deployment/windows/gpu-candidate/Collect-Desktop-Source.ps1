param([string]$WorkerFolder = 'D:\ddd\PonderResearchWorker-Windows-v1')
$ErrorActionPreference = 'Stop'
$rootPath = (Resolve-Path -LiteralPath $WorkerFolder).Path
$archiveFolder = Join-Path $PSScriptRoot ('desktop-source-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $archiveFolder | Out-Null
$files = Get-ChildItem -LiteralPath $rootPath -File | Where-Object { $_.Extension -in '.py', '.ps1', '.md' }
foreach ($file in $files) {
    Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $archiveFolder $file.Name)
}
Get-ChildItem -LiteralPath $archiveFolder -File | Get-FileHash -Algorithm SHA256 | Select-Object Hash,@{Name='File';Expression={Split-Path $_.Path -Leaf}} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $archiveFolder 'manifest.json') -Encoding utf8
Compress-Archive -LiteralPath $archiveFolder -DestinationPath ($archiveFolder + '.zip')
Write-Output ('Review these source files for embedded secrets before sharing: ' + $archiveFolder + '.zip')
