<#
.SYNOPSIS
    开发版启动：打开 /dev/* 诊断端点、热重载、可选跑测试。

.DESCRIPTION
    正式版请用 start-app.ps1；这一份是**改代码时**用的，只在这几处不同：

      1) CLASSROOM_DEV=1 —— /dev/* 诊断端点可用（正式版一律 404）
      2) 热重载 —— 改 .py 自动重启，不用手动 Ctrl+C 再来
      3) 默认 8010 端口 —— 可以和正式版 8000 同时开着对照
      4) --db 换一份临时库 —— 试验用的数据不污染真实课程库

    检查项与正式版一致（Python / 依赖 / .env / 端口），所以**起不来时看到的提示
    和正式版是同一套话**，不用两边对照。

    没有 --offline 开关：key 的读取顺序是"先到先得"（config.load_repo_env 只补缺），
    把环境变量清空后 .env 会立刻补回来，做一个假开关反而骗人。降级路径由 pytest
    覆盖（没 key 也能跑完判分/错题/薄弱点），不要在启动参数上假装。

.PARAMETER Port
    端口，默认 8010。也可 --port 8010 / --port=8010 / -Port 8010。

.PARAMETER NoReload
    关掉热重载（调性能、看干净日志时用）。

.PARAMETER NoBrowser
    不自动开浏览器。

.PARAMETER Test
    先跑 pytest 再决定：全绿才起服务，红了直接退出（红了不该起服务）。

.PARAMETER Check
    只做检查并打印将执行的命令，不起服务。

.PARAMETER Db
    换一份 sqlite 库，例如 --db .\tmp\dev.sqlite（目录不存在会自动建）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -NoProfile -File ./start-dev.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -NoProfile -File ./start-dev.ps1 --test

.EXAMPLE
    powershell -ExecutionPolicy Bypass -NoProfile -File ./start-dev.ps1 --db .\tmp\dev.sqlite --port 8020
#>

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# 编码必须在**任何输出之前**设：--help 是脚本里第一段会打印的东西，
# 放到后面的话它自己先乱码一遍（管道/CI 下最明显）。
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
# 自己这份输出也钉成 UTF-8：输出被管道接走时 PowerShell 默认按控制台 ANSI 码页（GBK）写，
# 中文会变成乱码（日志、CI、`| Tee-Object` 都会中）。子进程的编码由 PYTHONUTF8 管。
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

# 参数不用 param 块读：理由同 start-app.ps1 —— 文档里写的是 `--no-reload`（Unix 习惯），
# 没有 param 块时两种写法都会原样落进 $args，少一层"参数找不到"的坑。
$port = 8010
$noReload = $false
$noBrowser = $false
$runTests = $false
$checkOnly = $false
$dbPath = ""
$help = $false

$i = 0
while ($i -lt $args.Count) {
    $a = [string]$args[$i]
    switch -Regex ($a) {
        '^(-h|--help|-Help)$' { $help = $true }
        '^--?no-?reload$'     { $noReload = $true }
        '^--?no-?browser$'    { $noBrowser = $true }
        '^--?test$'           { $runTests = $true }
        '^--?check$'          { $checkOnly = $true }
        '^--?port=(\d+)$'     { $port = [int]$Matches[1] }
        '^--?port$'           { $i++; if ($i -lt $args.Count) { $port = [int]$args[$i] } }
        '^-Port$'             { $i++; if ($i -lt $args.Count) { $port = [int]$args[$i] } }
        '^--?db=(.+)$'        { $dbPath = [string]$Matches[1] }
        '^--?db$'             { $i++; if ($i -lt $args.Count) { $dbPath = [string]$args[$i] } }
        default {
            Write-Host ("未知参数：{0}（-h 看用法）" -f $a) -ForegroundColor Yellow
        }
    }
    $i++
}

if ($help) {
    Write-Host @"
开发版启动（与 start-app.ps1 的区别：/dev/* 打开、热重载、默认 8010 端口）

用法：
    powershell -ExecutionPolicy Bypass -NoProfile -File ./start-dev.ps1 [参数]

参数：
    --port <端口>     默认 8010（正式版占 8000，可以同时开）
    --no-reload       关热重载
    --no-browser      不自动开浏览器
    --test            先跑 pytest，全绿才起服务
    --check           只做检查、打印将执行的命令，不起服务
    --db <路径>       换一份 sqlite 库（目录会自动建）
    -h, --help        这份说明
"@
    exit 0
}

Write-Host ("=" * 70)
Write-Host "  课堂 · 开发版启动检查"
Write-Host ("=" * 70)

# ---- 1) Python -------------------------------------------------------------
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "  ✗ 找不到 python" -ForegroundColor Red
    Write-Host "    装 Python 3.12（安装时勾选 Add python.exe to PATH），重开一个终端再来。"
    exit 1
}
& $py.Source -c "import sys; print('  ✓ Python ' + sys.version.split()[0])"
if ($LASTEXITCODE -ne 0) {
    Write-Host "  ✗ python 起不来（应用商店占位符？），把真 Python 放到 PATH 前面" -ForegroundColor Red
    exit 1
}

# ---- 2) 依赖 ---------------------------------------------------------------
$required = @{ fastapi = "fastapi"; uvicorn = "uvicorn"; dotenv = "python-dotenv";
               pptx = "python-pptx"; lxml = "lxml"; PIL = "Pillow"; multipart = "python-multipart" }
if ($runTests) { $required["pytest"] = "pytest" }
$missing = @()
foreach ($mod in $required.Keys) {
    & $py.Source -c "import $mod" 2>$null
    if ($LASTEXITCODE -ne 0) { $missing += $required[$mod] }
}
if ($missing.Count -gt 0) {
    Write-Host ("  ✗ 缺依赖：{0}" -f ($missing -join ", ")) -ForegroundColor Red
    Write-Host "    装齐再来："
    Write-Host "      python -m pip install -r TeachingFlow\classroom\requirements.txt"
    exit 1
}
Write-Host "  ✓ 依赖齐全"

# ---- 3) .env（缺了只提示，不拦） -------------------------------------------
$repoEnv = Join-Path $root "PPT-Agent\.env"
$rootEnv = Join-Path $root ".env"
$envPath = $null
if (Test-Path $repoEnv) { $envPath = $repoEnv }
elseif (Test-Path $rootEnv) { $envPath = $rootEnv }

if (-not $envPath) {
    Write-Host "  ! 没找到 .env：模型会降级（备课走规则兜底、答疑给课件原文），服务照常能起" -ForegroundColor Yellow
} else {
    $hasKey = Select-String -Path $envPath -Pattern '^\s*DEEPSEEK_API_KEY\s*=\s*\S' -Quiet
    if ($hasKey) {
        Write-Host ("  ✓ 配置：{0}（DEEPSEEK_API_KEY 已填）" -f $envPath)
    } else {
        Write-Host ("  ! 配置：{0} 里 DEEPSEEK_API_KEY 还是空的" -f $envPath) -ForegroundColor Yellow
        Write-Host "    照样能起：判分/错题/薄弱点全走确定性路径，只有讲解与结论段会退化。"
    }
}

# ---- 4) 库（--db 时换成临时库） --------------------------------------------
if ($dbPath) {
    $dbFull = $dbPath
    if (-not [System.IO.Path]::IsPathRooted($dbFull)) {
        $dbFull = Join-Path $root $dbPath
    }
    $dbDir = Split-Path -Parent $dbFull
    if ($dbDir -and -not (Test-Path $dbDir)) { New-Item -ItemType Directory -Path $dbDir -Force | Out-Null }
    $env:CLASSROOM_DB = $dbFull
    Write-Host ("  ✓ 课程库：{0}（临时库，随便折腾）" -f $dbFull)
} else {
    Write-Host "  · 课程库：默认那份（要隔离就加 --db .\tmp\dev.sqlite）"
}

# ---- 5) 端口 ---------------------------------------------------------------
$busy = $false
try {
    $probe = New-Object System.Net.Sockets.TcpClient
    $probe.Connect("127.0.0.1", $port)
    $probe.Close()
    $busy = $true
} catch { $busy = $false }
if ($busy) {
    Write-Host ("  ✗ 端口 {0} 已被占用（是不是正式版还开着？）" -f $port) -ForegroundColor Red
    Write-Host ("    换一个：--port {0}" -f ($port + 1))
    exit 1
}
Write-Host ("  ✓ 端口 {0} 空闲" -f $port)

$url = "http://127.0.0.1:$port/"

Write-Host ("=" * 70)
Write-Host "  /dev/* 已打开（正式版是 404）："
Write-Host ("    接口文档   {0}docs" -f $url)
Write-Host ("    健康检查   {0}api/health" -f $url)
Write-Host ("    决策轨迹   {0}dev/agent-traces" -f $url)
Write-Host ("    校验记录   {0}dev/verifier-runs" -f $url)
Write-Host ("    教学经验   {0}dev/experiences" -f $url)
Write-Host ("=" * 70)

# ---- 6) --test：先跑测试 ---------------------------------------------------
if ($runTests) {
    Write-Host "  跑测试（pytest -q，约 4 分钟）…"
    & $py.Source -m pytest -q
    if ($LASTEXITCODE -ne 0) {
        Write-Host ("  ✗ 测试没全绿（exit {0}）—— 先修测试，不起服务" -f $LASTEXITCODE) -ForegroundColor Red
        exit $LASTEXITCODE
    }
    Write-Host "  ✓ 测试全绿"
}

# ---- 7) 组命令 -------------------------------------------------------------
$reloadArg = ""
if (-not $noReload) {
    $reloadArg = " --reload --reload-dir TeachingFlow\classroom"
    Write-Host "  · 热重载：开（改 .py 自动重启；不想开加 --no-reload）"
} else {
    Write-Host "  · 热重载：关"
}

if ($checkOnly) {
    Write-Host "  · 将执行："
    if ($noReload) {
        Write-Host ("      `$env:PORT={0}; python app.py" -f $port)
    } else {
        Write-Host ("      python -m uvicorn app:app --app-dir TeachingFlow\classroom --port {0}{1}" -f $port, $reloadArg)
    }
    Write-Host "  （--check：检查完就退出，没起服务）"
    exit 0
}

# ---- 8) 等就绪后开浏览器（后台等，前台照常起服务） -------------------------
if (-not $noBrowser) {
    Start-Job -ScriptBlock {
        param($target, $p)
        for ($n = 0; $n -lt 120; $n++) {
            Start-Sleep -Milliseconds 500
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $client.Connect("127.0.0.1", $p)
                $client.Close()
                Start-Process $target
                return
            } catch {
                # 端口还没起来，继续等
            }
        }
    } -ArgumentList $url, $port | Out-Null
    Write-Host ("  → 服务就绪后自动打开 {0}（不想开加 --no-browser）" -f $url)
} else {
    Write-Host ("  → 不自动开浏览器；就绪后自己访问 {0}" -f $url)
}

# ---- 9) 起服务 -------------------------------------------------------------
$env:CLASSROOM_DEV = "1"
Write-Host ("=" * 70)
Write-Host "  启动中…（Ctrl+C 停止；改了 .env 要重启才生效）"
Write-Host ("=" * 70)

if ($noReload) {
    # 不热重载时走正式入口：横幅、降级说明、配置自述都由 app.py 打，和正式版完全一致。
    $env:PORT = "$port"
    & $py.Source "app.py"
} else {
    # 热重载必须传导入字符串（传 app 对象时 uvicorn 会拒绝 reload），
    # 所以 --app-dir 把 classroom 接进 sys.path；.env 由 config.py 导入时自己读。
    & $py.Source -m uvicorn app:app --app-dir TeachingFlow\classroom --host 127.0.0.1 --port $port --log-level info --reload --reload-dir TeachingFlow\classroom
}
exit $LASTEXITCODE
