param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$outputPath = Join-Path $PSScriptRoot ('gpu-test-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.json')
& $Python (Join-Path $PSScriptRoot 'gpu_research.py') --input (Join-Path $PSScriptRoot 'synthetic-gpu-job.json') --output $outputPath
if ($LASTEXITCODE -ne 0) { throw 'GPU study failed. Check that this is the Python environment used for the successful desktop CUDA test.' }
Write-Output "GPU test result: $outputPath"
