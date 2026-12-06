# MAT · 多智能体教学协同系统

MAT 是面向学生的智能教学平台：从学习需求出发生成课程大纲和每节课的教学设计，再结合学生档案准备 PPT 与授课脚本，支持课堂提问、继续学习、课后报告和历史回放。

当前使用 **Vue 3 + TypeScript + Vite 前端、FastAPI 后端、SQLite 业务数据库**。教学、PPT 和提示词模块统一放在 `backend/modules/`；学习记录的语义检索使用本地 embedding 模型与 Chroma。开发时只需启动前端、后端两个服务，数据库由后端管理。

## 第一次启动

以下以 **Windows + PowerShell** 为例。按顺序完成一次；以后直接看[日常启动](#日常启动)。

### 1. 安装基础工具

| 工具 | 本项目使用的版本 | 用途 |
| --- | --- | --- |
| Python | **3.11** | 后端、教学与 PPT 引擎 |
| Node.js / npm | **Node.js 24 已验证**；npm 随 Node.js 安装 | 前端依赖与开发服务器 |
| Git | 2.x | 获取项目及 PPT Master |

已经安装的工具可以跳过。使用 WinGet 安装：

```powershell
winget install --id Python.Python.3.11 --exact --source winget
winget install --id OpenJS.NodeJS.LTS --exact --source winget
winget install --id Git.Git --exact --source winget
```

也可以从 [Python](https://www.python.org/downloads/windows/)、[Node.js](https://nodejs.org/en/download)、[Git](https://git-scm.com/downloads/win) 官网安装。Python 安装时启用 Python Launcher；没有 WinGet 时可使用这些安装包。

安装后**关闭并重新打开终端**，检查：

```powershell
py -3.11 --version
node --version
npm.cmd --version
git --version
```

Python 应显示 `3.11.x`。前端的 Node 最低要求为 `20.19+` 或 `22.12+`，建议团队统一使用已验证的 24.x，详见 [Vite 环境要求](https://vite.dev/guide/)。某条命令找不到时，先解决工具安装或 PATH，再继续。

### 2. 获取项目，进入仓库根目录

通过团队提供的 Git 地址克隆 MAT；已有代码就直接打开项目文件夹。在 VS Code 中选择「终端 → 新建终端」，确认当前目录下能看到：

```text
MAT/
├─ README.md
├─ setup.ps1
├─ start-app.ps1
├─ backend/
└─ frontend/
```

**下面的命令都在这个目录执行，不是在 `backend/` 或 `frontend/` 里面。** 不需要把路径改成其他成员电脑上的 `D:\Project\MAT`。

### 3. 运行首次配置脚本

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
```

脚本按顺序完成六件事：

1. 创建或复用 `.venv/`，将 Python 依赖安装到项目自己的虚拟环境。
2. 缺少 `backend/.env` 时，从模板创建；已有配置保留。
3. 下载 PPT Master 到 `ppt-master/`；首次下载使用脚本内固定的版本，已有目录保留。
4. 安装后端开发依赖和 PPT Master 的 Python 依赖。
5. 根据 `frontend/package-lock.json` 执行 `npm ci`，安装前端依赖。
6. 下载固定版本的中文学习记录检索模型；已有完整模型则跳过下载。

首次需要访问 Python/npm 软件源、GitHub 和 Hugging Face，机器学习依赖下载可能较大，请等到出现 **`Setup finished`**。这个过程不调用课程或 PPT 生成 API。失败时脚本会停在对应步骤，处理错误后可以重新运行；配置、账号和学习数据会保留。

`.venv` 用于隔离本项目的 Python 包，无需手动激活；两个脚本会自动使用它。[Python 虚拟环境说明](https://docs.python.org/3.11/library/venv.html)

#### 不运行 setup.ps1：手动完成相同配置

以下命令与上面的 setup **二选一**。所有命令均在仓库根目录的 PowerShell 中执行，按顺序操作；某一步报错时先解决，再继续下一步。已经准备好的虚拟环境、配置、PPT Master 和模型可以跳过对应步骤。

**① 创建项目 Python 环境。** 已有 `.venv` 时直接复用，不覆盖它：

```powershell
if (-not (Test-Path -LiteralPath .\.venv)) {
    py -3.11 -m venv .venv
}
.\.venv\Scripts\python.exe --version
```

应显示 `Python 3.11.x`。后续安装和启动都使用这个解释器，不需要执行激活脚本。

**② 创建配置文件。** 只在缺失时复制，保留已有密钥和配置：

```powershell
if (-not (Test-Path -LiteralPath .\backend\.env)) {
    Copy-Item -LiteralPath .\backend\.env.example -Destination .\backend\.env
}
```

**③ 准备 PPT Master。** 首次克隆后切换到与 setup 相同的固定版本；已有目录不切换版本：

```powershell
if (-not (Test-Path -LiteralPath .\ppt-master)) {
    git clone --no-checkout --filter=blob:none https://github.com/hugohe3/ppt-master.git ppt-master
    if ($LASTEXITCODE -ne 0) { throw 'PPT Master 下载失败，请检查网络和下载目录。' }
    git -C ppt-master checkout --detach e2820d326d049f1fcbe90523983def3d52280233
    if ($LASTEXITCODE -ne 0) { throw 'PPT Master 版本切换失败，请先处理 Git 错误。' }
}
if (-not (Test-Path -LiteralPath .\ppt-master\skills\ppt-master\scripts\svg_to_pptx.py)) {
    throw 'PPT Master 目录不完整，请先修复目录，再安装依赖。'
}
```

**④ 安装后端与 PPT 依赖。** 分别执行，确认每条命令成功：

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -r .\ppt-master\skills\ppt-master\requirements.txt
```

**⑤ 安装前端依赖：**

```powershell
npm.cmd --prefix frontend ci
```

**⑥ 下载学习记录检索模型。** 只需首次下载，模型或版本变更后再更新；已有完整模型时可以跳过：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m backend.tools.learning_index download
```

完成后继续下面第 4 步，编辑 `backend/.env` 填写密钥。数据库会在后端首次启动时自动创建，无需另外安装或启动数据库服务。

### 4. 填写模型配置

在编辑器中打开 **`backend/.env`**，找到并填写：

```dotenv
DEEPSEEK_API_KEY=在这里填入你自己的有效密钥
```

保留模板内的供应商、接口地址和模型配置作为本项目默认值。密钥从 [DeepSeek 开放平台](https://platform.deepseek.com/) 获取；如团队使用其他可用模型名，再修改 `DEEPSEEK_MODEL`。不要把示例文字当作密钥，也不要把真实密钥提交到 Git。

| 配置 | 首次需要做什么 |
| --- | --- |
| `DEEPSEEK_API_KEY` | 真实建课、生成 PPT 和授课前必须填写有效密钥，并确保 API 账户可用 |
| `PIXABAY_API_KEY`、`PEXELS_API_KEY` | 可选配图服务密钥，初次跑通流程可以留空 |
| `TTS_ENABLED` | 默认 `true`；语音使用 Edge TTS，需要网络 |
| `MAT_RETRIEVAL_ENABLED` | 默认 `true`；使用 setup 下载的本地模型检索当前学生的学习历史 |
| 数据库与存储路径 | 本机开发保留默认值，后端会自动创建 |

依赖中的 `openai` 是兼容 API 的 Python 客户端，当前默认请求仍发往 DeepSeek。[DeepSeek 兼容接口说明](https://api-docs.deepseek.com/)

仅开发注册、问卷、档案页面时可以暂不填模型密钥。若暂时无法下载检索模型，可运行 `setup.ps1 -SkipModelDownload`，并在 `.env` 设置 `MAT_RETRIEVAL_ENABLED=false`；需要检索时恢复 `true` 并重新运行完整 setup。跳过模型下载不会跳过其他 Python 依赖。

### 5. 启动项目

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-app.ps1
```

脚本检查环境后，启动前端和后端；后端健康检查通过后自动打开浏览器。**保持这个终端运行，按 Ctrl+C 停止两端。** 不要同时再启动另一套相同端口的服务。

不运行 `start-app.ps1` 时，使用下方[手动启动命令](#不运行-start-appps1分开启动两端)，分别在两个终端启动后端、前端，再手动打开浏览器。两种方式启动的是同一套服务。

| 入口 | 默认地址 | 正常结果 |
| --- | --- | --- |
| 学生前端 | http://127.0.0.1:5173 | 出现平台首页，可进入注册／登录 |
| 后端健康检查 | http://127.0.0.1:8001/api/health | JSON 中 `ok` 为 `true` |
| 接口文档 | http://127.0.0.1:8001/docs | 出现 Swagger 页面 |
| 前端代理检查 | http://127.0.0.1:5173/api/health | 能读到后端健康响应 |

健康检查成功表示 API 服务可访问；模型密钥是否可用、PPT 和语音是否正常，需要实际走一次下面的业务流程确认。

### 6. 走通第一次学习

1. 使用邮箱和密码注册，无需邮箱验证码。
2. 填写或跳过基础资料问卷；以后在「我的档案」编辑。
3. 在创建课程页面输入学习目标，例如「我想学习高中物理必修二，从曲线运动开始」。
4. 通过对话确认学习需求和大纲；确认后保存课程，同时形成每小节固定的教学设计。
5. 打开某一小节，**手动点击生成 PPT 与授课脚本**。加载页会轮询后端，显示阶段进度和工作说明。
6. 准备完成后点击开始上课，体验讲解和提问；中途离开后可继续。
7. 正常学完后查看课堂报告、「我的档案」中的学习记录及回放。

课程保存和课堂结束都不会自动生成下一节 PPT。本版不提供已成功课件的主动重新生成；回放还原历史课堂，不能发起新提问。每次生成使用固定教学设计，以及点击生成时筛选并冻结的学生画像和相关学习记录。

## 日常启动

配置完成后，只执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-app.ps1
```

**不用每次安装 requirements、运行 npm ci 或下载模型。** 拉取代码后，若 Python requirements、前端锁文件或模型版本发生变化，再停止服务并重新运行 `setup.ps1`；只有业务代码变化时，重启即可。修改 `backend/.env` 后也要重启。

### 不运行 start-app.ps1：分开启动两端

这是 `start-app.ps1` 在默认端口下的手动启动方式。**先完成上面的首次配置，并等待所有依赖安装成功；仅创建 `.venv` 还不能运行后端。** 每天也可以只执行下面两条命令，无需重新安装依赖。在仓库根目录打开两个 PowerShell 终端，并保持它们运行。

后端终端：

```powershell
.\.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 8001
```

前端终端：

```powershell
npm.cmd --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

两端启动成功后，手动打开 http://127.0.0.1:5173 。停止时分别在两个终端按 Ctrl+C；手动启动不会替你检查全部依赖、自动打开浏览器或联动停止另一端。

前端代理默认指向后端 8001，页面和样式会热更新。修改后端代码时，可在后端命令末尾加 `--reload`；需要稳定测试长时间 PPT 生成或课堂时使用上面的普通启动。不要与一键启动同时使用相同端口。

### 脚本参数

以下参数追加到对应的 `powershell ... -File` 命令末尾；PowerShell 参数使用单横线。

| 脚本／参数 | 用途 |
| --- | --- |
| `setup.ps1 -CheckOnly` | 检查当前已有环境，不安装依赖、不初始化数据库；缺少条件时返回失败 |
| `setup.ps1 -Python "C:\Python311\python.exe"` | 指定创建 `.venv` 的 Python 3.11；已有 `.venv` 继续复用 |
| `setup.ps1 -SkipModelDownload` | 暂缓下载 embedding 模型 |
| `start-app.ps1 -NoBrowser` | 启动服务但不自动打开浏览器 |
| `start-app.ps1 -Reload` | 启用后端源码热重载 |
| `start-app.ps1 -BackendPort 8011 -FrontendPort 5174` | 更换两端端口，自动设置本次前端代理和可信来源 |
| `start-app.ps1 -CheckOnly` | 检查环境并报告端口占用，不启动服务 |
| `start-app.ps1 -Python "完整的python.exe路径"` | 显式使用另一个已安装依赖的 Python 3.11 环境 |

启动脚本优先使用 `.venv`；没有项目虚拟环境时兼容已有 Python 3.11 安装。任一端口被占用都会停止并提示，不会接管或结束已有服务。后台前端日志位置会打印到终端，默认在 `backend/storage/dev-launcher/`。

## 常见启动问题

| 现象 | 处理 |
| --- | --- |
| PowerShell 禁止运行脚本 | 使用上面完整的 `powershell -NoProfile -ExecutionPolicy Bypass -File ...` 命令，只对本次进程生效 |
| 找不到 Python 3.11、node、npm 或 git | 重新打开终端检查工具版本；多个 Python 可用 `-Python` 指定完整路径 |
| 无法识别 `.\.venv\Scripts\python.exe` | 确认终端位于仓库根目录；`Test-Path .\.venv\Scripts\python.exe` 应为 `True`，缺失时先完成首次配置中的虚拟环境创建 |
| `No module named ...` | 确认使用 `.venv\Scripts\python.exe`；停止服务后重新运行 setup |
| `No module named 'fastapi'`，或缺少 `watchfiles` | 当前虚拟环境的后端依赖未装完整；先等待安装结束，失败时重跑 `.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt`，再启动后端 |
| 下载或安装中断 | 看清脚本报告的步骤，检查对应软件源／GitHub／Hugging Face 的网络，再重跑 setup |
| `ppt-master` 目录不完整 | 检查该目录；首次下载的固定版本见 setup。先保留已有本地修改，再手动修复目录，脚本不会覆盖它 |
| 8001／5173 已占用 | 在原终端 Ctrl+C 停止，或通过两个端口参数换一组端口 |
| `WinError 10013`，没有监听进程 | 可能是 Windows 保留端口或安全软件限制；换其他可用端口后再试 |
| 网页能开但登录失败／API 502 | 检查后端健康地址和前端代理地址；分开启动时确认代理端口一致 |
| 写请求 403 | 确认浏览器使用的地址在 `MAT_TRUSTED_ORIGINS` 中；换前端端口时优先使用启动脚本 |
| 课程／PPT 生成返回 401、余额或模型错误 | 检查 `.env` 中密钥、API 账户及模型配置，修改后重启后端 |
| 提示本地模型未准备 | 重跑 setup，或用 `.venv\Scripts\python.exe -X utf8 -m backend.tools.learning_index download` 下载 |
| 课堂没有声音 | 检查网络、`TTS_ENABLED=true`；在课堂中点击允许播放声音，再检查后端错误 |

检查占用进程可以执行 `Get-NetTCPConnection -LocalPort 8001,5173 -State Listen -ErrorAction SilentlyContinue`。只处理自己确认属于本项目的服务。

## 目录与数据

```text
frontend/                    Vue 页面、课堂播放器、API 请求封装
backend/app/                 账号、档案、课程、课堂、检索等业务 API
backend/modules/             teaching_flow / ppt_agent / prompt_template / integration
backend/tools/               环境检查、索引维护与迁移工具
backend/tests/               后端测试
backend/.env.example         本地配置模板
backend/data/                SQLite、会话密钥及升级备份（本地生成）
backend/storage/             课件、脚本、课堂归档、音频与生成日志（本地生成）
ppt-master/                  setup 获取的外部 PPT 工具（本地目录）
docs/                        需求、接口、数据库与开发指南
```

业务库默认 `backend/data/mat.sqlite`；embedding 模型默认在 `backend/storage/models/`，Chroma 索引在 `backend/storage/vector_index/`。正式学习记录和报告保留在 SQLite，向量索引可根据它们重建。每位开发者使用自己的本地配置和数据；`.env`、`.venv`、`node_modules`、数据库和运行产物均已忽略，不随 Git 提交。

当前后端采用单进程运行任务与课堂，不使用多 worker。索引补录和诊断需要先停止使用同一索引目录的后端，具体命令见[后端指南](docs/backend/README.md#学习记录向量检索)。

## 开发资料与检查

| 资料 | 内容 |
| --- | --- |
| [需求文档](docs/requirement/) | 账号、画像、课程、课件、课堂与回放规则 |
| [前端指南](docs/frontend/README.md) | 页面入口、代理、构建与前端测试 |
| [后端指南](docs/backend/README.md) | 代码职责、配置、联调、索引维护 |
| [接口设计](docs/backend/01-api-design.md) | HTTP、鉴权、作业状态与课堂 WebSocket |
| [数据库设计](docs/backend/02-database-design.md) | 表结构、数据关联、画像与学习记录 |
| [向量检索实现说明](backend/learning-record-vector-search-plan.md) | SQLite 与 Chroma 的分工、索引和检索流程 |
| [模块迁移说明](docs/backend/migration-guide.md) | 旧目录与当前入口的对应关系 |

在仓库根目录进行常规代码检查：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests backend/modules/tests -q
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:teaching
```

账号 HTTP 联调测试的临时服务配置见 [backend/README.md](backend/README.md#自测)。自动化离线测试之外，真实课程生成、PPT 出片和联网语音仍需实际体验确认。
