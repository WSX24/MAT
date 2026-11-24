# Start unified backend (8001) and Vue frontend (5173), without reinstalling dependencies.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location -LiteralPath $root
$env:PYTHONUTF8 = "1"
$port = if ($env:PORT) { [int]$env:PORT } else { 8001 }
$noBrowser = $false
for ($i = 0; $i -lt $args.Count; $i++) {
    switch -Regex ([string]$args[$i]) {
        '^--?no-?browser$' { $noBrowser = $true }
        '^--?port$' { $i++; $port = [int]$args[$i] }
        '^--?port=(\d+)$' { $port = [int]$Matches[1] }
        default { throw "Unknown argument: $($args[$i]); use --no-browser / --port 8001" }
    }
}
if ($port -ne 8001) {
    Write-Host "The new frontend process will proxy API and WebSocket requests to $port."
}
$py = Get-Command python -ErrorAction Stop
$node = Get-Command node -ErrorAction Stop
& $py.Source -c "import fastapi, uvicorn, pydantic, email_validator, openai, pptx, dotenv"
if ($LASTEXITCODE -ne 0) { throw "Missing backend dependencies; run .\setup.ps1 first." }
$vite = Join-Path $root "frontend\node_modules\vite\bin\vite.js"
if (-not (Test-Path -LiteralPath $vite)) { throw "Missing frontend dependencies; run .\setup.ps1 first." }
if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    throw "Backend port $port is already in use. Reuse MAT or stop its original terminal before restarting."
}
$frontendProcess = $null
if (-not (Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue)) {
    $previousApiTarget = $env:VITE_API_TARGET
    try {
        $env:VITE_API_TARGET = "http://127.0.0.1:$port"
        $frontendProcess = Start-Process -FilePath $node.Source -ArgumentList @(('"' + $vite + '"'), '--host', '127.0.0.1', '--port', '5173', '--strictPort') -WorkingDirectory (Join-Path $root 'frontend') -WindowStyle Hidden -PassThru
    } finally {
        $env:VITE_API_TARGET = $previousApiTarget
    }
} else {
    Write-Host "Keeping the existing service on frontend port 5173."
}
$browserJob = $null
if (-not $noBrowser) {
    $browserJob = Start-Job -ScriptBlock {
        param($backendPort)
        for ($attempt = 0; $attempt -lt 120; $attempt++) {
            try {
                $null = Invoke-WebRequest "http://127.0.0.1:$backendPort/api/health" -UseBasicParsing -TimeoutSec 1
                $null = Invoke-WebRequest "http://127.0.0.1:5173" -UseBasicParsing -TimeoutSec 1
                Start-Process 'http://127.0.0.1:5173'
                return
            } catch { Start-Sleep -Milliseconds 500 }
        }
    } -ArgumentList $port
}
Write-Host "Frontend http://127.0.0.1:5173 ; backend http://127.0.0.1:$port/docs ; Ctrl+C to stop."
try {
    & $py.Source (Join-Path $root 'app.py') --port $port
    $appExitCode = $LASTEXITCODE
} finally {
    if ($frontendProcess -and -not $frontendProcess.HasExited) { Stop-Process -Id $frontendProcess.Id -ErrorAction SilentlyContinue }
    if ($browserJob) {
        Stop-Job -Job $browserJob -ErrorAction SilentlyContinue
        Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
    }
}
exit $appExitCode
