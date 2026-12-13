$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment not found: $python"
}

Start-Process -FilePath $python -ArgumentList @('-m', 'uvicorn', 'backend.app:app', '--host', '127.0.0.1', '--port', '8000') -WorkingDirectory $projectRoot -WindowStyle Hidden
Start-Sleep -Seconds 2
Start-Process -FilePath $python -ArgumentList @('-m', 'pc_bridge.bridge') -WorkingDirectory $projectRoot -WindowStyle Hidden
