# MAT · 多智能体教学协同系统

**从学习需求出发，连接课程规划、课件生成与互动课堂。**

MAT 是一个面向学生自主学习的大学生创新训练项目，探索通过多个教学角色协同，提供课程设计、课件制作、课堂讲解与答疑支持。当前 Web 界面使用「智塾」作为名称，开发重点是完善「建课 → 出片 → 备课 → 上课 → 续学」的教学流程。

## 项目概况

| 模块 | 技术与位置 | 当前职责 |
| --- | --- | --- |
| Web 学生端 | Vue 3、TypeScript、Vite；`TeachingFlow/classroom/webapp/` | 对话式建课、大纲编辑、课程库、课堂学习与模型设置 |
| 应用后端 | FastAPI；根目录 `app.py`、`TeachingFlow/classroom/app/` | HTTP API、WebSocket、任务调度与前端静态资源服务 |
| 教学流水线 | Python；`TeachingFlow/` | 课程范围解析、学习方案、单元教学设计、课件大纲与出片编排 |
| 课件生成引擎 | Python、SVG、PPTX；`PPT-Agent/` | 按大纲生成页面、处理配图、导出 PPTX 与配套文本 |
| 课堂引擎 | `TeachingFlow/classroom/` | 课件解析、备课脚本、课堂状态机、讲解、答疑与语音 |
| 提示词模板库 | YAML、Python；`PromptTemplate/` | 规划、教学、课件与答疑等角色的模板、示例及结构校验 |
| 数据存储 | SQLite 与本地文件 | 保存课程、任务、学习记录、模型配置及教学产物 |

当前采用一个 FastAPI 应用统一提供 Web 服务，内部复用教学流水线与课堂引擎，并通过子进程调用出片链路。

```mermaid
flowchart LR
    Web[Vue 学生端] <-->|HTTP / WebSocket| API[FastAPI 应用]
    API --> Builder[课程规划与建课]
    Builder --> Flow[TeachingFlow]
    Flow --> PPT[PPT-Agent]
    PPT --> Prep[课件解析与备课]
    Prep --> Class[课堂运行时]
    API <--> Class
    API --> DB[(SQLite)]
```

已接入的功能包括多轮需求确认、可编辑课程大纲、逐课生成 PPT、课件导入、讲解与提问、学习进度保存和续学。助教批改、督学等后续角色，以及教学效果评价，仍需继续设计与实现。

## 教学流程

1. **明确需求**：在「生成课堂」描述想学什么，回答有关学习基础、目标和周期的问题，确认整理后的需求。
2. **确认大纲**：生成章与单元组成的大纲，可修改标题、增删单元和调整顺序；确认后编排各课教学设计并存入课程库。
3. **生成课件**：在课程详情生成下一课或指定单元的 PPT，查看任务阶段与日志。
4. **解析备课**：将 PPTX 解析为课件数据，生成讲解脚本、锚点与课件操作。
5. **互动学习**：进入课堂，查看课件、字幕与讲解，进行提问、暂停、翻页、语速调整和全屏学习。
6. **小结与续学**：保存学习位置、时长和问答记录；再次进入同一单元时恢复进度。

课程还可通过上传 `.pptx`，或扫描 TeachingFlow 已生成的课件导入。详细流程见[课程生成与渐进式课件](TeachingFlow/classroom/docs/课程生成与渐进式课件.md)。

## 快速开始

以下命令均在**仓库根目录**执行，建议使用独立的 Python 环境。

### 1. 准备环境

| 环境 | 用途 |
| --- | --- |
| Python 3.12（推荐） | 后端、教学流水线与课件处理 |
| Git | 拉取项目和第三方出片依赖 |
| Node.js 20.19+（20.x）或 22.12+、npm | 修改和构建前端时使用；运行已入库的 `dist/` 无需 Node.js |
| 网络与可用模型服务 | 安装依赖、调用远程模型及在线语音服务 |

安装依赖并准备第三方出片工具：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

脚本会拉取 `ppt-master/`、安装根目录与课堂子系统的 Python 依赖、生成本地配置，并执行流水线的离线自检。已有配置文件会保留。

如果只需要安装本仓库的 Python 依赖：

```powershell
python -m pip install -r requirements.txt
python -m pip install -r TeachingFlow/classroom/requirements.txt
```

完整的 PPT-Agent 出片还需要 `ppt-master`，安装位置与自定义路径见[出片依赖说明](docs/02-router.md#82-必须单独安装的外部依赖ppt-master-skill不入本仓)。

### 2. 启动应用

```powershell
python app.py
```

打开 <http://127.0.0.1:8000/>。也可以使用会自动打开浏览器的启动脚本：

```powershell
powershell -ExecutionPolicy Bypass -File .\start-app.ps1
```

健康检查：<http://127.0.0.1:8000/api/health>；HTTP 接口文档：<http://127.0.0.1:8000/docs>。停止服务时，在运行终端按 `Ctrl+C`。

### 3. 配置模型并开始学习

进入[设置页](http://127.0.0.1:8000/app/settings)，添加模型服务商，填写地址和 API Key，选择默认模型，并使用「测试对话」确认可用性。随后进入[生成课堂](http://127.0.0.1:8000/app/generate)，例如输入：

> 我想用两周学习高中生物的光合作用，有一些基础，希望能理解原理并完成典型题。

设置页的服务商与默认模型保存在本机 SQLite 中。课堂配置会优先采用库中的默认项，逐课出片时也会将它传给子进程。

命令行流水线主要读取 `PPT-Agent/.env`。首次配置时，可从根目录模板复制；已有文件时直接编辑：

```powershell
Copy-Item .env.example PPT-Agent\.env
```

填写 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`。设置页也提供将默认配置导出到该文件的入口。修改 `.env` 后重启服务；已有的本地环境变量和课堂配置也可能影响最终生效值。

## 开发与常用命令

### 前端开发

> 当前分支的源码引用了 `src/state/app.ts` 与 `src/state/toast.ts`，但这两个文件尚未入库；`TeachingFlow/.gitignore` 中的 `state/` 规则匹配到了该目录。重新构建前需补齐文件并修正忽略规则。仓库中已保留编译好的 `dist/`。

保持后端在 8000 端口运行，另开终端执行：

```powershell
cd TeachingFlow/classroom/webapp
npm ci
npm run dev
```

开发地址为 <http://127.0.0.1:5173/>，`/api` 和 `/ws` 代理到后端。前端使用真实 API；后端不可用时显示错误与重试入口。

在前端目录执行 `npm run build` 进行类型检查并构建。`dist/` 随仓库提交，修改源码后应同步更新构建产物。更多说明见[前端 README](TeachingFlow/classroom/webapp/README.md)。

### 命令行生成课件

以下命令在仓库根目录执行：

```powershell
# 真实模型调用与出片
python TeachingFlow/flow.py "我今天想学习高中生物的光合作用" --no-input

# 离线检查规划流程；默认跳过真实出片
python TeachingFlow/flow.py "我想系统学习高中语文" --mock --to plan
```

流水线出片后默认触发课堂备课，可用 `--no-classroom` 关闭。`--resume`、指定单元与产物说明见[流水线使用文档](TeachingFlow/docs/README.md)。`TeachingFlow/classroom/run.py` 用于解析、备课与运维，网页服务入口是根目录 `app.py`。

### 测试与排障

在仓库根目录运行课堂测试：

```powershell
python -m pytest -q
```

测试覆盖 API/WS 契约、建课与出片调度、课件解析、课堂状态机和续学等环节。真实模型、网络语音和浏览器表现需要另外联调，测试结果以实际执行为准。

启动日志会显示数据库路径、模型与语音状态。换端口可使用 `start-app.ps1 --port 8010`；`CLASSROOM_DB` 可指定数据库，`CLASSROOM_DEV=1` 可开启 `/dev/*` 诊断接口。详细排障见[课堂子系统说明](TeachingFlow/classroom/README.md)。

## 仓库结构

```text
MAT/
├── app.py                    # FastAPI 服务启动入口
├── setup.ps1                 # 依赖与出片工具准备
├── start-app.ps1             # 启动检查与浏览器入口
├── docs/                     # 项目文档（待继续完善）
├── TeachingFlow/
│   ├── flow.py               # 教学流水线 CLI
│   ├── core/                 # 配置、蓝图、校验与产物管理
│   ├── steps/                # 从范围解析到课件出片的各步骤
│   ├── promptpack/           # 流水线专用提示词
│   ├── fixtures/             # 离线样例
│   ├── docs/                 # 流水线使用说明
│   └── classroom/
│       ├── app/              # HTTP 路由、WebSocket 与依赖装配
│       ├── store/            # SQLite 结构、迁移与数据访问
│       ├── studio/           # 课程扫描、备课与课堂运行时适配
│       ├── course_plan.py    # 课程需求、大纲与单元设计的转换
│       ├── course_builder.py # 建课状态机与逐课出片任务
│       ├── webapp/           # Vue 源码与 dist 构建产物
│       ├── deck/             # PPTX 解析与课件数据契约
│       ├── director/         # 课堂决策与候选池
│       ├── agent/            # 教学分支候选生成等角色能力
│       ├── tests/            # 课堂子系统测试
│       └── docs/             # 课堂详细设计
├── PPT-Agent/                # 课件生成引擎
├── PromptTemplate/           # 共享提示词模板与校验
└── 集成路由V1.0/             # 独立的规则路由 CLI
```

`集成路由V1.0/router.py` 提供 `ppt / plan / sprint / lesson / qa` 五种路由，当前 Web 建课主线由 `course_builder.py` 与 TeachingFlow 负责。两种入口的使用范围见[集成路由说明](docs/02-router.md)。

## 数据与运行产物

| 内容 | 默认位置 |
| --- | --- |
| 档案、课程、会话、进度、事件、生成任务和模型配置 | `TeachingFlow/state/classroom.sqlite` |
| 课程大纲、单元设计、生成日志与课件交付件 | `TeachingFlow/runs/<日期>/<课程目录>/` |
| 课件解析与备课结果 | `TeachingFlow/classroom/decks/<deck_id>/` 下的 `deck.json`、`plan.json` 和 `media/` |
| 上传的原始课件 | `TeachingFlow/state/imports/<id>/` |
| 语音缓存 | `TeachingFlow/classroom/.cache/tts/` |

数据库记录业务状态与文件位置，PPTX、图片和讲解计划保存在文件系统。备份课程时需要同时保留数据库和对应教学文件。

运行数据库、`.env`、源 PPTX、媒体与大部分生成产物由 Git 忽略；部分课件的 `deck.json` 和 `plan.json` 作为样例随仓库保留，原文件与图片需另行准备。模型密钥保存在本地配置或数据库中，备份与提交时应注意其中的凭据。

## 文档导航

| 想了解什么 | 阅读入口 |
| --- | --- |
| 教学流水线的参数、产物、续跑与调试 | [TeachingFlow 使用说明](TeachingFlow/docs/README.md) |
| 流水线各步骤的数据契约与设计取舍 | [CHAIN.md](TeachingFlow/CHAIN.md) |
| 课堂启动、配置、命令与排障 | [课堂子系统 README](TeachingFlow/classroom/README.md) |
| Vue 前端开发、代理与构建 | [前端 README](TeachingFlow/classroom/webapp/README.md) |
| 对话式建课与逐课出片 | [课程生成与渐进式课件](TeachingFlow/classroom/docs/课程生成与渐进式课件.md) |
| 学生如何导入、上课与续学 | [课堂使用说明](TeachingFlow/classroom/docs/使用说明.md) |
| 课堂状态机、分支、P/J/C 与 MCP | [课堂设计文档索引](TeachingFlow/classroom/docs/README.md) |
| 课堂原始接口与数据模型设计 | [正式版设计](TeachingFlow/classroom/docs/正式版设计.md) |
| 独立路由 CLI、配图和出片依赖 | [集成路由 V1.0](docs/02-router.md) |

部分课堂文档仍包含 React、旧页面和早期配置说明，需随文档整理继续更新。新增功能或修改接口、数据结构时，应同步对应设计与使用说明。

## 当前边界

- **学习档案**：当前用本地档案区分学习进度，账号认证和完整的个性化学习画像仍待建设。
- **生成与降级**：建课在模型不可用时可走规则兜底；逐课出片失败后可按单元设计合成简版 PPT。任务完成不等同于完整 PPT-Agent 链路成功，应结合任务日志判断。
- **语音**：`edge-tts` 的依赖、版本与网络决定能否发声；语音失败时降级为字幕。语音服务和教学模型分别配置。
- **教学协同**：课堂已包含备课、决策与候选生成机制；导演和运行期候选生成分别由 `CLASSROOM_DIRECTOR`、`CLASSROOM_AGENT_C` 开启，默认关闭。课堂走向图展示讲解流程与分支。
- **运行状态**：会话运行器和后台任务包含进程内状态，服务重启后未完成生成任务会标为中断。多进程、多机部署仍需额外设计。
