$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

Write-Host "=== Project Yui Launcher ===" -ForegroundColor Cyan

# 1. Ensure Ollama is listening on 127.0.0.1:11434
$ollamaUp = $false
try {
    Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null
    $ollamaUp = $true
    Write-Host "[OK] Ollama already running." -ForegroundColor Green
} catch {
    Write-Host "[..] Starting Ollama server minimized..." -ForegroundColor Yellow
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Minimized
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null
            $ollamaUp = $true
            break
        } catch {}
    }
}

if (-not $ollamaUp) {
    Write-Host "[WARN] Ollama did not respond on 11434; continuing in fallback mode." -ForegroundColor Yellow
}

# 2. Start FastAPI + Uvicorn backend (serving UI + WS + API on 8321)
$uvicornExe = Join-Path $ProjectRoot ".venv\Scripts\uvicorn.exe"
$backendProc = Start-Process -FilePath $uvicornExe `
    -ArgumentList "backend.main:app", "--host", "127.0.0.1", "--port", "8321" `
    -WorkingDirectory $ProjectRoot `
    -WindowStyle Minimized `
    -PassThru

Write-Host "[..] Waiting for Project Yui backend (/health)..." -ForegroundColor Yellow
$healthy = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 250
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:8321/health" -TimeoutSec 2
        if ($resp.status -eq "ok") {
            $healthy = $true
            break
        }
    } catch {}
}

if (-not $healthy) {
    Write-Host "[ERR] Backend failed to start." -ForegroundColor Red
    exit 1
}

Write-Host "[OK] Backend healthy at http://127.0.0.1:8321" -ForegroundColor Green

# 3. Launch Microsoft Edge (fallback Chrome) in frameless desktop app mode
$edgePaths = @(
    "$env:ProgramFiles(x86)\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
)
$chromePaths = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "$env:ProgramFiles(x86)\Google\Chrome\Application\chrome.exe"
)

$browser = ($edgePaths + $chromePaths) | Where-Object { Test-Path $_ } | Select-Object -First 1
$appArgs = "--app=http://127.0.0.1:8321", "--window-size=460,760"

if ($browser) {
    Start-Process -FilePath $browser -ArgumentList $appArgs
    Write-Host "[OK] Launched Project Yui desktop window." -ForegroundColor Cyan
} else {
    Start-Process "http://127.0.0.1:8321"
    Write-Host "[OK] Opened Project Yui in default browser." -ForegroundColor Cyan
}
