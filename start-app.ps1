<#
.SYNOPSIS
Start the MAT backend and Vue frontend. Does not install dependencies.
.EXAMPLE
.\start-app.ps1 -NoBrowser -Reload
.EXAMPLE
.\start-app.ps1 -BackendPort 8011 -FrontendPort 5174
#>
[CmdletBinding()]
param(
    [string]$Python,
    [Alias('Port')][ValidateRange(1,65535)][int]$BackendPort = 8001,
    [ValidateRange(1,65535)][int]$FrontendPort = 5173,
    [Alias('no-browser')][switch]$NoBrowser,
    [switch]$Reload,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$script:MatRoot = $PSScriptRoot
. (Join-Path $PSScriptRoot 'scripts\dev-common.ps1')
Push-Location -LiteralPath $MatRoot
$previousUtf8 = $env:PYTHONUTF8
$previousOrigins = $env:MAT_TRUSTED_ORIGINS
$frontendProcess = $null
$browserJob = $null
$appExitCode = 1
try {
    $env:PYTHONUTF8 = '1'
    if ($BackendPort -eq $FrontendPort) { throw 'BackendPort and FrontendPort must be different.' }
    $interpreter = Find-MatPython -Requested $Python
    $node = Find-MatNode
    $state = Get-MatEnvironment $interpreter
    Show-MatEnvironment $state
    Assert-MatReady $state
    if (-not $state.api_key_configured) {
        Write-Host 'DeepSeek key is empty: accounts work, but real course/PPT generation needs backend/.env configuration.' -ForegroundColor Yellow
    }
    if ($CheckOnly) {
        Write-Host "Backend port $BackendPort occupied: $(Test-MatPort $BackendPort)"
        Write-Host "Frontend port $FrontendPort occupied: $(Test-MatPort $FrontendPort)"
        Write-Host 'Checks passed. No services started and no files changed.' -ForegroundColor Green
        exit 0
    }
    foreach ($servicePort in @($BackendPort, $FrontendPort)) {
        if (Test-MatPort $servicePort) {
            throw "Port $servicePort is already in use. Stop its original terminal or choose -BackendPort / -FrontendPort. No existing service was stopped."
        }
    }

    $frontUrl = "http://127.0.0.1:$FrontendPort"
    $apiUrl = "http://127.0.0.1:$BackendPort"
    $origins = @($state.trusted_origins.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $env:MAT_TRUSTED_ORIGINS = (@($origins) + @($frontUrl, "http://localhost:$FrontendPort") | Select-Object -Unique) -join ','
    $logDir = Join-Path $state.storage_path ('dev-launcher\' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + $PID)
    $null = New-Item -ItemType Directory -Path $logDir -Force
    $stdoutLog = Join-Path $logDir 'frontend.out.log'
    $stderrLog = Join-Path $logDir 'frontend.err.log'
    $vite = Join-Path $MatRoot 'frontend\node_modules\vite\bin\vite.js'
    $previousTarget = $env:VITE_API_TARGET
    try {
        $env:VITE_API_TARGET = $apiUrl
        $frontendProcess = Start-Process -FilePath $node -ArgumentList @(('"' + $vite + '"'), '--host', '127.0.0.1', '--port', $FrontendPort, '--strictPort') -WorkingDirectory (Join-Path $MatRoot 'frontend') -WindowStyle Hidden -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog -PassThru
    } finally { $env:VITE_API_TARGET = $previousTarget }

    $frontendReady = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        if ($frontendProcess.HasExited) { break }
        try {
            $null = Invoke-WebRequest $frontUrl -UseBasicParsing -TimeoutSec 1
            $frontendReady = $true
            break
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $frontendReady) {
        if (Test-Path -LiteralPath $stderrLog) { Get-Content -LiteralPath $stderrLog -Tail 15 | Write-Host }
        throw "Frontend failed to become ready. Logs: $logDir"
    }
    if (-not $NoBrowser) {
        $browserJob = Start-Job -ScriptBlock {
            param($ApiUrl, $FrontUrl)
            for ($attempt = 0; $attempt -lt 120; $attempt++) {
                try {
                    $null = Invoke-WebRequest "$ApiUrl/api/health" -UseBasicParsing -TimeoutSec 1
                    Start-Process $FrontUrl
                    return
                } catch { Start-Sleep -Milliseconds 500 }
            }
        } -ArgumentList $apiUrl, $frontUrl
    }
    Write-Host "Frontend: $frontUrl" -ForegroundColor Green
    Write-Host "Backend:  $apiUrl/api/health ; API docs: $apiUrl/docs"
    Write-Host "Frontend logs: $logDir"
    Write-Host 'Ctrl+C stops the backend and this launcher-owned frontend. Keep this terminal open.'
    $backendArgs = @((Join-Path $MatRoot 'app.py'), '--host', '127.0.0.1', '--port', "$BackendPort")
    if ($Reload) { $backendArgs += '--reload' }
    & $interpreter @backendArgs
    $appExitCode = $LASTEXITCODE
} catch {
    Write-Host "START FAILED: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    if ($frontendProcess -and -not $frontendProcess.HasExited) {
        # Only terminate the process tree created by this invocation.
        & taskkill.exe /PID $frontendProcess.Id /T /F 2>$null | Out-Null
    }
    if ($browserJob) {
        Stop-Job -Job $browserJob -ErrorAction SilentlyContinue
        Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
    }
    $env:MAT_TRUSTED_ORIGINS = $previousOrigins
    $env:PYTHONUTF8 = $previousUtf8
    Pop-Location
}
exit $appExitCode
