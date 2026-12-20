param(
    [Parameter(Mandatory = $true)][string]$Python,
    [ValidateRange(1024, 65535)][int]$Port = 8501,
    [ValidateRange(1024, 65535)][int]$ApiPort = 8000,
    [switch]$Background
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$env:FINANCE_API_URL = "http://127.0.0.1:$ApiPort"
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = 'false'
$arguments = @('-m', 'streamlit', 'run', 'app/multi_user_streamlit.py',
    '--server.address', '127.0.0.1', '--server.port', $Port, '--server.headless', 'true')
Push-Location $root
try {
    if ($Background) {
        Start-Process -WindowStyle Hidden -FilePath $Python -ArgumentList $arguments -WorkingDirectory $root
    } else {
        & $Python @arguments
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}
