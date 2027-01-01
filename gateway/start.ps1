# Start the gateway with the local .venv when present.
# Extra arguments are passed through, e.g. --parent <pid>.
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest = @()
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $venvPython) {
    $python = $venvPython
} else {
    $python = 'python'
}
& $python (Join-Path $PSScriptRoot 'gateway.py') @Rest
exit $LASTEXITCODE
