$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
Push-Location -LiteralPath $PSScriptRoot
try {
    & $python -m streamlit run demo_app.py --server.address=127.0.0.1 --server.port=8510 --server.headless=true --server.fileWatcherType=none --browser.gatherUsageStats=false
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
