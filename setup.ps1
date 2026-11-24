# MAT first-time setup: backend, frontend and PPT vendor. Existing keys/data are kept.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location -LiteralPath $root
$env:PYTHONUTF8 = "1"

$legacySources = @('PPT-Agent', 'TeachingFlow', 'PromptTemplate', '集成路由V1.0')
$legacyPresent = @($legacySources | Where-Object { Test-Path -LiteralPath (Join-Path $root $_) })
if ($legacyPresent.Count -gt 0) {
    Write-Host "[0/4] Preserve and relocate legacy local data"
    python -m backend.tools.finalize_layout --apply
    if ($LASTEXITCODE -ne 0) { throw "Legacy migration stopped safely; review the reported destination conflict before continuing." }
}

Write-Host "[1/4] Prepare ppt-master"
$skill = Join-Path $root "ppt-master\skills\ppt-master"
if (-not (Test-Path -LiteralPath $skill)) {
    git clone --depth 1 https://github.com/hugohe3/ppt-master.git (Join-Path $root "ppt-master")
    if ($LASTEXITCODE -ne 0) { throw "ppt-master download failed" }
}

Write-Host "[2/4] Install backend and PPT engine dependencies"
python -m pip install -r (Join-Path $root "backend\requirements-dev.txt")
if ($LASTEXITCODE -ne 0) { throw "Backend dependency installation failed" }
$skillReq = Join-Path $skill "requirements.txt"
if (Test-Path -LiteralPath $skillReq) {
    python -m pip install -r $skillReq
    if ($LASTEXITCODE -ne 0) { throw "ppt-master dependency installation failed" }
}

Write-Host "[3/4] Check model configuration"
$envFile = Join-Path $root "backend\.env"
if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath (Join-Path $root "backend\.env.example") -Destination $envFile
    Write-Host "Created backend/.env; fill in the model API key." -ForegroundColor Yellow
} else {
    Write-Host "Keeping existing backend/.env."
}

Write-Host "[4/4] Install frontend dependencies"
npm --prefix (Join-Path $root "frontend") install
if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed" }
Write-Host "Ready: .\start-app.ps1 starts frontend 5173 and backend 8001." -ForegroundColor Green
Write-Host 'Standalone CLI: python -m backend.modules.teaching_flow.flow "Your learning goal" --no-input'
