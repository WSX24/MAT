# Shared checks for the Windows development scripts.
function Find-MatPython {
    param([string]$Requested)
    $candidate = $null
    if ($Requested) {
        $candidate = (Get-Command $Requested -ErrorAction Stop).Source
    } elseif (Test-Path -LiteralPath (Join-Path $script:MatRoot '.venv\Scripts\python.exe')) {
        $candidate = Join-Path $script:MatRoot '.venv\Scripts\python.exe'
    } elseif (Get-Command py.exe -ErrorAction SilentlyContinue) {
        $candidate = & py.exe -3.11 -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -ne 0) { $candidate = $null }
    }
    if (-not $candidate) { $candidate = (Get-Command python.exe -ErrorAction Stop).Source }
    $version = & $candidate -c 'import sys; print(sys.version_info.major * 100 + sys.version_info.minor)'
    if ($LASTEXITCODE -ne 0 -or $version -ne '311') {
        throw 'MAT uses Python 3.11. Install it or pass -Python with its full executable path.'
    }
    return [string]$candidate
}

function Find-MatNode {
    $candidate = (Get-Command node.exe -ErrorAction Stop).Source
    $version = & $candidate -p 'process.versions.node'
    $parts = $version.Split('.')
    $major = [int]$parts[0]; $minor = [int]$parts[1]
    if (-not (($major -eq 20 -and $minor -ge 19) -or ($major -eq 22 -and $minor -ge 12) -or $major -gt 22)) {
        throw "Node $version is unsupported by Vite. Install a supported LTS version (Node 24 is tested)."
    }
    return [string]$candidate
}

function Get-MatEnvironment {
    param([string]$Interpreter)
    $json = & $Interpreter -B -X utf8 -m backend.tools.dev_environment
    if ($LASTEXITCODE -ne 0) { throw 'Environment check failed. Run the command above directly for details.' }
    return ($json | ConvertFrom-Json)
}

function Show-MatEnvironment {
    param($State)
    Write-Host "Python: $($State.python)"
    Write-Host "Configuration: $($State.env_file) (exists: $($State.env_exists))"
    Write-Host "Backend missing packages: $($State.missing_packages -join ', ')"
    Write-Host "PPT vendor ready: $($State.vendor_ready); frontend ready: $($State.frontend_ready)"
    Write-Host "Retrieval enabled: $($State.retrieval_enabled); model files ready: $($State.model_ready)"
    Write-Host "Model directory: $($State.model_path)"
    Write-Host "DeepSeek key configured: $($State.api_key_configured)"
}

function Test-MatPort {
    param([int]$Port)
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Assert-MatReady {
    param($State)
    if (-not $State.env_exists) { throw 'Missing backend/.env. Run .\setup.ps1 first, then fill in your key.' }
    if ($State.missing_packages.Count -gt 0 -or -not $State.frontend_ready -or -not $State.vendor_ready) {
        throw 'Dependencies or PPT vendor are missing. Run .\setup.ps1; see the checks above.'
    }
    if ($State.retrieval_enabled -and -not $State.model_ready) {
        throw 'Local model files are missing/incomplete. Run .\setup.ps1, or set MAT_RETRIEVAL_ENABLED=false for account-only development.'
    }
}
