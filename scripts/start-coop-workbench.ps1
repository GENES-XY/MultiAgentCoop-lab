param([string]$Python = 'python', [int]$Port = 8766, [string]$DataRoot = 'outputs/coop-lab')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
& $Python -m coop_lab.workbench serve --port $Port --root $DataRoot
exit $LASTEXITCODE
