<#
.SYNOPSIS
Prepare MAT once: project .venv, dependencies, configuration and local model.
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
#>
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$SkipModelDownload,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$script:MatRoot = $PSScriptRoot
. (Join-Path $PSScriptRoot 'scripts\dev-common.ps1')
Push-Location -LiteralPath $MatRoot
$previousUtf8 = $env:PYTHONUTF8
try {
    $env:PYTHONUTF8 = '1'
    $interpreter = Find-MatPython -Requested $Python
    $node = Find-MatNode
    $npm = (Get-Command npm.cmd -ErrorAction Stop).Source
    $git = (Get-Command git.exe -ErrorAction Stop).Source
    Write-Host "Node: $(& $node --version); Git: $(& $git --version)"
    if ($CheckOnly) {
        $state = Get-MatEnvironment $interpreter
        Show-MatEnvironment $state
        Assert-MatReady $state
        Write-Host 'Checks passed. No files were installed or changed.' -ForegroundColor Green
        exit 0
    }

    Write-Host '[1/6] Prepare the project Python environment'
    $venvPython = Join-Path $MatRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        if (Test-Path -LiteralPath (Join-Path $MatRoot '.venv')) {
            throw '.venv exists but has no Python executable. Inspect or rename that folder before retrying.'
        }
        & $interpreter -m venv (Join-Path $MatRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    }
    $interpreter = Find-MatPython -Requested $venvPython
    Write-Host "Using: $interpreter"

    Write-Host '[2/6] Prepare local configuration'
    $envFile = Join-Path $MatRoot 'backend\.env'
    if (-not (Test-Path -LiteralPath $envFile)) {
        Copy-Item -LiteralPath (Join-Path $MatRoot 'backend\.env.example') -Destination $envFile
        Write-Host 'Created backend/.env. Fill in DEEPSEEK_API_KEY before generating courses.' -ForegroundColor Yellow
    } else { Write-Host 'Keeping existing backend/.env.' }

    Write-Host '[3/6] Prepare PPT Master'
    $vendor = Join-Path $MatRoot 'ppt-master'
    $skill = Join-Path $vendor 'skills\ppt-master'
    $revision = 'e2820d326d049f1fcbe90523983def3d52280233'
    if (-not (Test-Path -LiteralPath $vendor)) {
        & $git clone --no-checkout --filter=blob:none https://github.com/hugohe3/ppt-master.git $vendor
        if ($LASTEXITCODE -ne 0) { throw 'PPT Master clone failed. Check GitHub connectivity; inspect the partial ppt-master folder before retrying.' }
        & $git -C $vendor checkout --detach $revision
        if ($LASTEXITCODE -ne 0) { throw "PPT Master checkout failed. Retry: git -C ppt-master checkout --detach $revision" }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $skill 'scripts\svg_to_pptx.py'))) {
        throw 'ppt-master exists but is incomplete. Inspect it and restore skills/ppt-master; setup will not overwrite an existing folder.'
    }
    Write-Host 'Keeping the existing PPT Master checkout and local changes.'

    Write-Host '[4/6] Install backend and PPT dependencies (first run may take several minutes)'
    & $interpreter -m pip install -r (Join-Path $MatRoot 'backend\requirements-dev.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Backend dependency installation failed. Fix the reported download/package error and rerun setup.' }
    & $interpreter -m pip install -r (Join-Path $skill 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'PPT Master dependency installation failed. Fix the reported error and rerun setup.' }

    Write-Host '[5/6] Install frontend dependencies from package-lock.json'
    & $npm --prefix (Join-Path $MatRoot 'frontend') ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend installation failed. Check the npm error and rerun setup.' }

    Write-Host '[6/6] Prepare the local learning-history model'
    $state = Get-MatEnvironment $interpreter
    if ($SkipModelDownload) {
        Write-Host 'Model download skipped. If absent, disable MAT_RETRIEVAL_ENABLED for account-only work or rerun setup without this flag.' -ForegroundColor Yellow
    } elseif ($state.model_ready) {
        Write-Host "Keeping the existing model: $($state.model_path)"
    } else {
        & $interpreter -X utf8 -m backend.tools.learning_index download
        if ($LASTEXITCODE -ne 0) { throw 'Model download failed. Check Hugging Face connectivity and rerun setup; existing keys/data are kept.' }
        $state = Get-MatEnvironment $interpreter
        if (-not $state.model_ready) { throw 'Downloaded model files are incomplete; rerun setup to finish the download.' }
    }
    Write-Host 'Setup finished. Next:' -ForegroundColor Green
    Write-Host '  1. Edit backend/.env and fill in DEEPSEEK_API_KEY.'
    Write-Host '  2. Run: powershell -NoProfile -ExecutionPolicy Bypass -File .\start-app.ps1'
    Write-Host 'No API generation was requested. Existing configuration and learning data were preserved.'
} catch {
    Write-Host "SETUP FAILED: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    $env:PYTHONUTF8 = $previousUtf8
    Pop-Location
}
