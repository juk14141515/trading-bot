param([string]$Inputs = (Join-Path $PSScriptRoot 'inputs'), [string]$Python = 'python', [string]$LocalModel = '')
$ErrorActionPreference = 'Stop'
# Portable, stdlib-only worker. No startup tasks, broker configuration or remote shell.
if (-not (Test-Path -LiteralPath $Inputs -PathType Container)) {
    throw 'Supply a reviewed input snapshot folder. This launcher does not fetch data or connect to a broker.'
}
$environment = Join-Path $PSScriptRoot 'team-venv'
if (-not (Test-Path -LiteralPath (Join-Path $environment 'Scripts\python.exe'))) {
    & $Python -m venv --without-pip $environment
    if ($LASTEXITCODE -ne 0) { throw 'Could not create isolated worker environment.' }
}
$worker = Join-Path $environment 'Scripts\python.exe'
if ($LocalModel) {
    & $worker -I -B (Join-Path $PSScriptRoot 'research_team_runner.py') --inputs $Inputs --state (Join-Path $PSScriptRoot 'team-state') --publish (Join-Path $PSScriptRoot 'team-report') --loop --local-model $LocalModel
} else {
    & $worker -I -B (Join-Path $PSScriptRoot 'research_team_runner.py') --inputs $Inputs --state (Join-Path $PSScriptRoot 'team-state') --publish (Join-Path $PSScriptRoot 'team-report') --loop
}
if ($LASTEXITCODE -ne 0) { throw 'Worker exited. Preserve team-state and inspect the local error before restarting.' }
