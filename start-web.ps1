param([int]$Port = 8765)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
try {
    $existingPianyu = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/healthz" -TimeoutSec 2
    if ($existingPianyu.app -eq 'pianyu') {
        Write-Host "片语已经在运行：http://127.0.0.1:$Port"
        exit 0
    }
} catch { }
$webPython = Join-Path $PSScriptRoot '.venv-web\Scripts\python.exe'
if (!(Test-Path -LiteralPath $webPython)) {
    Write-Error '请先按 docs/WEB.md 安装网页运行环境。'
    exit 1
}
$bundledBrowser = Join-Path (Split-Path -Parent $PSScriptRoot) '片语\browsers'
if ((Test-Path -LiteralPath $bundledBrowser) -and !$env:PLAYWRIGHT_BROWSERS_PATH) {
    $env:PLAYWRIGHT_BROWSERS_PATH = $bundledBrowser
}
Write-Host "片语网页版：http://127.0.0.1:$Port"
& $webPython -m uvicorn web.app:app --host 127.0.0.1 --port $Port --workers 1
