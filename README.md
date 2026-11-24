# MAT · 多智能体教学协同系统

**从学习需求出发，连接课程规划、课件生成与互动课堂。**

MAT 是一个面向学生自主学习的大学生创新训练项目，探索通过多个教学角色协同，提供课程设计、课件制作、课堂讲解与答疑支持。当前 Web 界面使用「智塾」作为名称，开发重点是完善「账号与画像 → 建课 → 手动准备课件 → 上课 → 续学／回放」的教学流程。

## 项目概况

| 模块 | 技术与位置 | 当前职责 |
| --- | --- | --- |
| Web 学生端 | Vue 3、TypeScript、Vite；`frontend/` | 注册登录、资料问卷、课程规划、课程库、课堂和回放 |
| 统一应用后端 | FastAPI；`backend/app/` | 身份与资源归属、HTTP API、WebSocket、作业和报告 |
| 教学流水线 | Python；`backend/modules/teaching_flow/` | 范围解析、学习方案、固定教学设计和课件编排 |
| 课件生成引擎 | Python、SVG、PPTX；`backend/modules/ppt_agent/` | 生成页面、处理配图、导出 PPTX 与配套文本 |
| 课堂引擎 | `backend/modules/teaching_flow/classroom/` | 课件解析、脚本、课堂状态机、答疑与语音 |
| 提示词模板库 | YAML、Python；`backend/modules/prompt_template/` | 教学角色的模板、示例及结构校验 |
| 独立路由 CLI | `backend/modules/integration/` | `ppt / plan / sprint / lesson / qa` 五类规则路由 |
| 数据存储 | SQLite 与 `backend/storage/` | 账号、画像、课程、作业、课堂记录和教学产物 |

生产业务共用一个 FastAPI 后端，前端通过 HTTP 与 WebSocket 调用；原根目录的引擎实现已统一迁入 `backend/modules/`。

```mermaid
flowchart LR
    Web[Vue 学生端] <-->|HTTP / WebSocket| API[统一 FastAPI]
    API --> Builder[课程规划与固定设计]
    Builder --> Flow[教学流水线]
    Flow --> PPT[PPT 生成引擎]
    PPT --> Prep[课件解析与脚本]
    Prep --> Class[课堂运行时]
    API <--> Class
    API --> DB[(账号与教学 SQLite)]
    API --> Files[课程与媒体文件]
```

助教批改、督学等后续角色，以及教学效果评价，仍需继续设计与实现。

## 教学流程

1. **账号与画像**：学生使用邮箱和密码注册，填写或跳过基本资料问卷；之后可以在「我的档案」编辑资料。
2. **明确需求**：通过对话描述学习内容、目标与周期，确认系统整理的学习需求。
3. **确认大纲**：大纲生成后通过对话调整；确认后生成各小节教学设计并保存课程，大纲与设计保持固定。
4. **手动准备课件**：在课程详情选择小节，手动生成 PPT 与脚本；输入为固定教学设计和点击时筛选的相关画像快照。第一节也不会自动生成。
5. **互动学习**：学生明确点击开始或继续上课，查看课件、字幕与讲解，进行提问、暂停、翻页和语速调整。
6. **报告与回放**：中途离开保存进度；自然完成后形成实际课堂报告并更新学习记录与统计，提供原课堂回放。回放不能提出新问题，不会生成下一节 PPT。

本版已成功生成的 PPT 与脚本不提供主动重新生成。旧界面的课件导入、模型设置等能力不等于已经接入当前鉴权 API，现行边界以 [接口契约](docs/backend/01-api-design.md) 为准。

## 快速开始

按 **准备工具 → 安装依赖 → 配置模型 → 启动后端 → 启动前端 → 开始学习** 的顺序操作。以下以 **Windows + PowerShell** 为例，默认从项目根目录 `MAT/` 执行。

**首次运行完成第 1～6 步；以后只需第 4、5 步。依赖文件变化或更换 Python 环境时，再重新安装依赖。**

### 1. 准备基础工具（首次）

| 工具 | 版本建议 | 用途 |
| --- | --- | --- |
| Python | 3.11，当前已验证版本 | 运行后端、教学与 PPT 引擎 |
| Node.js、npm | Node.js LTS，当前已验证 Node.js 24、npm 11 | 安装依赖并启动前端；npm 随 Node.js 安装 |
| Git | 2.x | 下载项目和 `ppt-master` |

已安装的工具可以跳过。缺少工具时，可使用 Windows [WinGet](https://learn.microsoft.com/windows/package-manager/winget/install) 安装：

```powershell
winget install --id Python.Python.3.11 --exact --source winget
winget install --id OpenJS.NodeJS.LTS --exact --source winget
winget install --id Git.Git --exact --source winget
```

安装后重新打开终端，检查工具是否可用：

```powershell
python --version
node --version
npm --version
git --version
```

后面的 Python 命令应使用同一个 Python 3.11 环境；使用虚拟环境时，先激活该环境。

### 2. 安装项目依赖（首次）

在项目根目录执行：

```powershell
# 后端、教学引擎和测试工具
python -m pip install -r backend/requirements-dev.txt

# PPT 底层生成工具：已有目录时不重复下载
if (-not (Test-Path .\ppt-master\skills\ppt-master)) {
    git clone --depth 1 https://github.com/hugohe3/ppt-master.git ppt-master
}
python -m pip install -r ppt-master/skills/ppt-master/requirements.txt

# 前端：按锁定版本安装
npm --prefix frontend ci
```

这些命令会安装以下主要库，无需逐个安装：

| 部分 | 主要依赖 |
| --- | --- |
| 后端接口与账号 | FastAPI、Uvicorn、Pydantic、email-validator |
| 模型与提示词 | openai（用于兼容 DeepSeek 的接口）、PyYAML、python-dotenv |
| PPT 生成与解析 | python-pptx、Pillow、lxml、XlsxWriter、skia-pathops、uharfbuzz、NumPy |
| 课堂通信与语音 | websockets、edge-tts |
| 前端页面 | Vue 3、TypeScript、Vite、Vue Router |

完整列表见 [后端依赖](backend/requirements.txt) 和 [前端依赖](frontend/package.json)。SQLite 随 Python 提供，首次启动会自动建表，**不用另外安装或启动数据库服务**。

也可以用 `powershell -ExecutionPolicy Bypass -File .\setup.ps1` 代替本步骤，自动准备项目依赖与配置模板；Python、Node.js 和 Git 仍需先安装。

### 3. 配置模型（首次）

在根目录创建本地配置，已有文件会保留：

```powershell
if (-not (Test-Path .\backend\.env)) {
    Copy-Item .\backend\.env.example .\backend\.env
}
```

打开 `backend/.env`，填写自己的 DeepSeek API Key，其余参数可先使用模板默认值：

```dotenv
DEEPSEEK_API_KEY=你的_API_Key
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
DEEPSEEK_MODEL=deepseek-chat
```

后端会自动读取这个文件，修改后重启后端。注册、登录和问卷不需要模型 Key；生成课程与 PPT 需要可用的模型服务，在线语音也需要网络。

### 4. 启动后端（每次）

**终端 A：在项目根目录执行，并保持终端运行。**

```powershell
python app.py --reload
```

此入口只监控后端源码，生成课件等运行产物不会触发服务重启。看到 `Application startup complete` 后，可打开 [健康检查](http://127.0.0.1:8001/api/health) 确认返回 `ok: true`；接口文档位于 [Swagger](http://127.0.0.1:8001/docs)。

### 5. 启动前端（每次）

**另开终端 B：从项目根目录进入 `frontend/`，执行：**

```powershell
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

浏览器打开 **[http://127.0.0.1:5173/](http://127.0.0.1:5173/)**。前端会将接口和课堂 WebSocket 请求转发到后端 8001；使用期间两个终端都要保持运行，在各自终端按 `Ctrl+C` 停止。

完成首次准备后，也可在项目根目录执行 `powershell -ExecutionPolicy Bypass -File .\start-app.ps1`，同时启动前后端。

### 6. 走通第一节课

1. **注册并完善资料**：使用邮箱和密码直接注册，填写学习问卷，也可以跳过后到「我的档案」补充。
2. **创建课程**：进入「生成课堂」，例如输入「我想用两周学习高中物理必修二，有一些基础，希望讲解慢一点，多用生活中的例子」，通过对话确认需求和课程大纲。
3. **准备课件**：课程保存后，在「我的课堂」打开课程、选择小节，手动生成本节 PPT 与授课脚本，等待准备完成。
4. **开始学习**：点击开始上课，进行讲解与提问；中途离开后可继续，学完可回放，并在「我的档案」查看学习记录。下一节课件仍需手动生成。

遇到启动或配置问题，查阅 [前端指南](docs/frontend/README.md) 与 [后端指南](docs/backend/README.md)。

## 开发与常用命令

### 前端开发

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

仅首次或依赖变化时执行 `npm ci`。`/api` 和 `/ws` 默认代理到 8001；`npm run build` 检查类型并构建。迁移保留的旧 `webapp` 不作为当前前端入口。

### 命令行生成课件

```powershell
python -m backend.modules.teaching_flow.flow "我今天想学习高中生物的光合作用" --no-input
python -m backend.modules.teaching_flow.flow "我想系统学习高中语文" --mock --to plan
python -m backend.modules.ppt_agent.pipeline --help
```

CLI 是独立工具入口，其自动编排参数与学生端手动生成流程不同。参数、续跑与产物见 [流水线使用说明](docs/backend/teaching-flow/README.md)；独立规则路由入口见 [integration](docs/backend/integration.md)。

### 测试与排障

```powershell
python -m pytest backend/tests backend/modules/tests -q
cd frontend
npm run test:teaching
npm run build
```

账号 HTTP 测试需单独启动临时后端，见 [前端测试说明](docs/frontend/README.md#构建与测试)。测试不使用日常用户数据库；离线业务链通过不能替代真实模型、联网图片、语音质量和 PPT 视觉验收。

## 仓库结构

```text
MAT/
├── app.py                      # 统一后端启动入口
├── setup.ps1 / start-app.ps1    # 环境准备与日常启动
├── frontend/                   # 当前 Vue 学生端
├── backend/
│   ├── app/                    # 鉴权与教学业务 API、课堂运行时
│   ├── modules/
│   │   ├── teaching_flow/      # 教学流水线与课堂引擎
│   │   ├── ppt_agent/          # PPT 生成引擎
│   │   ├── prompt_template/    # 提示词模板库
│   │   └── integration/        # 独立规则路由 CLI
│   ├── tests/                  # 账号、教学业务与课堂测试
│   ├── data/                   # SQLite 与本地会话密钥
│   ├── storage/                # 课程、作业、媒体及旧目录归档
│   └── .env                    # 本地模型配置（不提交）
└── docs/                       # 需求、开发指南与技术资料
```

## 数据与运行产物

| 内容 | 默认位置 |
| --- | --- |
| 账号、档案、课程、会话、作业和学习记录 | `backend/data/mat.sqlite` |
| 鉴权业务课程、生成作业、课件、报告与音频 | `backend/storage/` 中的业务目录 |
| 独立流水线运行数据 | `backend/storage/teaching_flow/` |
| 独立课堂工具数据 | `backend/storage/classroom/` |
| PPT 工具运行数据 | `backend/storage/ppt_agent/` |
| 独立集成路由产物 | `backend/storage/integration/` |
| 迁移前的旧根目录归档 | `backend/storage/legacy/`，不参与运行 |

数据库记录业务状态、归属和文件位置，PPTX、图片、音频与脚本保存在文件系统。备份需要同时保留业务数据库和关联文件；旧匿名课堂库不自动导入当前学生账号。运行数据和本地配置不提交 Git。

## 文档导航

| 想了解什么 | 阅读入口 |
| --- | --- |
| 需求与业务约定 | [需求目录](docs/requirement/) |
| 当前前端开发与代理 | [前端指南](docs/frontend/README.md) |
| 当前统一后端启动与配置 | [后端指南](docs/backend/README.md) |
| API、课堂和回放协议 | [接口契约](docs/backend/01-api-design.md) |
| SQLite、画像快照和报告 | [数据库设计](docs/backend/02-database-design.md) |
| 教学流水线参数、产物与续跑 | [TeachingFlow 使用说明](docs/backend/teaching-flow/README.md) |
| 流水线数据契约与取舍 | [CHAIN](docs/backend/teaching-flow/CHAIN.md) |
| 课堂状态机与原型技术资料 | [课堂文档索引](docs/backend/classroom/README.md) |
| 独立路由 CLI 与出片依赖 | [集成路由](docs/backend/integration.md)、[详细参数](docs/02-router.md) |
| 新旧路径与历史文档范围 | [迁移索引](docs/backend/migration-guide.md) |

## 当前边界

- **学习档案**：账号与问卷已持久化，课堂完成更新实际学习记录；时长和提问统计不等同于知识掌握程度。
- **生成与降级**：缺少服务配置时可能明确降级；任务完成不等于真实 PPT-Agent 出片质量已验收，需要结合日志和产物确认。
- **语音**：在线 TTS 受依赖与网络影响；失败时保留字幕，教学模型与语音分别配置。
- **教学协同**：保留备课、决策与候选生成机制；后续角色和教学评价仍需讨论。
- **运行状态**：作业与实时课堂包含进程内状态，开发阶段使用单 worker；重启后根据任务状态和 checkpoint 恢复，多机部署仍需额外设计。
