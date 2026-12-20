param(
    [ValidateRange(1024, 65535)][int]$Port = 3000,
    [ValidateRange(1024, 65535)][int]$ApiPort = 8000,
    [switch]$Production,
    [switch]$Background
)

$ErrorActionPreference = 'Stop'
$env:FINANCE_API_ORIGIN = "http://127.0.0.1:$ApiPort"
$env:NEXT_TELEMETRY_DISABLED = '1'
$node = (Get-Command node -CommandType Application).Source
$mode = if ($Production) { 'start' } else { 'dev' }
$arguments = @('node_modules/next/dist/bin/next', $mode, '--hostname', '127.0.0.1', '--port', $Port)
Push-Location $PSScriptRoot
try {
    if ($Background) {
        Start-Process -WindowStyle Hidden -FilePath $node -ArgumentList $arguments -WorkingDirectory $PSScriptRoot
    } else {
        & $node @arguments
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}
