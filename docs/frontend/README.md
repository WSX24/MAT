# 前端开发指南

前端位于仓库根目录 `frontend/`，使用 Vue 3、TypeScript、Vue Router 和 Vite。注册、登录、资料问卷、课程规划、手动准备课件、实时课堂和历史回放均通过统一后端访问当前学生的数据。

日常开发只启动这个前端。原课堂 `webapp/` 属于历史界面，不作为当前应用入口；目录与旧文档的对应关系见[迁移索引](../backend/migration-guide.md)。

## 第一次启动

项目已在 Node.js 24、npm 11 下验证。新成员需要跑完整平台时，先按[根目录首次启动指南](../../README.md#第一次启动新开发者从这里开始)使用 setup 准备环境。只准备前端时，在仓库根目录打开 PowerShell：

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

终端显示地址后，打开 [首页](http://127.0.0.1:5173/) 或 [登录／注册页](http://127.0.0.1:5173/auth)。

前端启动命令只负责页面。登录、保存档案、创建课程和上课需要统一后端同时运行，启动方式见[后端开发指南](../backend/README.md)。模型和语音的服务端配置放在后端，浏览器不保存模型密钥。

## 后续常规启动

依赖安装完成后，每次只需在仓库根目录执行：

```powershell
cd frontend
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

首次换电脑、重建 Node 环境或 `package-lock.json` 更新后，再运行 `npm ci`。页面和样式修改会热更新；停止服务在对应终端按 **Ctrl+C**。

## 页面与业务流程

| 页面 | 地址 | 主要行为 |
| --- | --- | --- |
| 登录和注册 | `/auth` | 学生使用邮箱、密码注册或登录 |
| 基本资料问卷 | `/onboarding` | 首次引导与后续编辑；所有问题选填 |
| 我的档案 | `/app/profile` | 基本资料、偏好、实际课堂报告与学习统计 |
| 创建课程 | `/app/generate` | 对话明确需求、确认需求、调整并确认大纲 |
| 我的课堂 | `/app/courses` | 读取当前学生已保存的课程 |
| 课程详情 | `/app/courses/:id` | 查看固定大纲及每节课的准备和学习状态 |
| 小节学习 | `/app/units/:unitId` | 手动准备课件、开始／继续上课、查看报告和回放 |

课程保存时只生成固定大纲及所有小节的教学设计。学生进入小节后手动生成 PPT 和授课脚本，使用固定设计与点击时已保存的相关画像资料。跨过未完成的前置小节时，需要再次确认。

准备完成后由学生点击开始上课；中途离开保留原会话，返回后继续。正常完成后提供原课堂的历史回放，并将实际报告计入档案。回放还原原课件、字幕、历史提问与音频，不建立新的课堂连接，也不能提新问题。完成课堂不会自动生成下一节课件。

问卷、画像与课堂的详细业务边界见 [需求文档目录](../requirement/)。

## 代码入口

| 目录／文件 | 用途 |
| --- | --- |
| `src/views/AuthView.vue` | 注册和登录 |
| `src/views/ProfileOnboardingView.vue` | 问卷与编辑 |
| `src/views/MyProfileView.vue` | 我的档案、课堂报告与统计 |
| `src/views/GenerateView.vue` | 课程规划对话、大纲确认、任务轮询 |
| `src/views/CoursesView.vue`、`CourseDetailView.vue` | 课程列表与固定大纲 |
| `src/views/LessonLearningView.vue` | 小节准备状态及课堂入口 |
| `src/features/classroom/` | 实时课堂、WebSocket、音频与只读回放 |
| `src/features/deck/` | 课件布局渲染、揭示元素与讲解光标 |
| `src/api/client.ts` | Cookie、CSRF、错误处理 |
| `src/api/teaching.ts`、`teachingTypes.ts` | 教学 API 和前端数据类型 |
| `src/api/accounts.ts`、`profiles.ts` | 账号和基本画像 API |
| `src/data/profileQuestionnaire.ts` | 问卷选项、九科能力与五档程度 |
| `src/router/index.ts` | 路由与登录检查 |
| `src/components/AppShell.vue`、`src/styles/` | 工作区布局与公共样式 |

修改问卷选项或能力代码时，需要同步后端字段约定；账号联调脚本会检查前后端选项是否一致。

## 后端代理与联调

[vite.config.ts](../../frontend/vite.config.ts) 默认将以下请求代理到 `http://127.0.0.1:8001`：

| 前端请求 | 内容 |
| --- | --- |
| `/api/*` | `/api/v1` 账号、课程、任务、报告、受保护文件和媒体 |
| `/ws/*` | `/ws/classroom/:sessionId` 实时授课 WebSocket |

页面复用 `src/api/` 中的请求封装，登录使用 Cookie。写请求同时携带 CSRF 和当前学生标识，不在页面中另存登录 Token。回放通过 HTTP 分页加载已记录的事件，在浏览器本地播放。

需要更换后端端口时，在 `frontend/` 的启动终端设置后重启 Vite：

```powershell
$env:VITE_API_TARGET = 'http://127.0.0.1:8011'
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

HTTP 与 WebSocket 共用这个代理目标。浏览器访问端口改变时，还需要把实际页面来源加入后端允许的来源，见[后端配置](../backend/README.md#数据配置与文件)。也可在仓库根目录使用 `start-app.ps1 -BackendPort 8011 -FrontendPort 5174`，自动配置本次两端端口和来源。部署构建产物时，也要由部署服务配置对应的 `/api` 和 `/ws` 转发；Vite 开发代理不会被打包到 `dist/`。

## 构建与测试

以下命令均在 `frontend/` 执行：

```powershell
npm run build
npm run test:teaching
```

`build` 先检查 TypeScript，再输出 `dist/`。`test:teaching` 使用模拟 API 检查手动生成、跳课确认、继续上课、完成回放、档案记录、回放分页及状态还原，不调用付费模型。

账号 API 和账号页面测试需要一个可丢弃的 HTTP 后端。先按[独立测试环境说明](../../backend/README.md#自测)启动临时数据库服务，再在前端终端执行：

```powershell
$env:MAT_TEST_BASE_URL = 'http://127.0.0.1:18001'
npm run test:accounts
npm run test:account-pages
```

这些测试会创建账号和资料，请勿指向日常使用的数据库。`test:accounts` 调用真实前端 API 模块；`test:account-pages` 挂载 Vue 页面并验证路由、表单和教学状态。自动化组件测试不能替代真实浏览器中的排版、WebSocket 和声音检查。

人工联调建议走完整流程：**注册 → 填写／跳过问卷 → 对话建课 → 确认大纲 → 手动生成一节课件 → 开始 → 提问 → 保存离开 → 继续 → 正常完成 → 回放 → 我的档案查看报告**。

## 常见问题

| 问题 | 检查方向 |
| --- | --- |
| 找不到 `node` 或 `npm` | 检查 `node --version`、`npm --version`，使用 Node.js 24 |
| 5173 端口已占用 | 确认已有 Vite 是否属于本项目，已有实例可直接访问 |
| 页面能打开，API 请求失败 | 检查统一后端与代理目标；可打开 [健康检查](http://127.0.0.1:5173/api/health) |
| 登录或保存返回 403 | 核对浏览器实际来源与后端允许的来源配置 |
| PPT／脚本任务失败 | 查看小节页面的具体错误，按可用的重试入口处理；模型配置应在后端检查 |
| 课堂一直连接中 | 在浏览器网络面板检查 `/ws/classroom/…`，确认代理支持 WebSocket |
| 声音没有自动播放 | 点击课堂“播放声音”，允许浏览器在用户操作后播放 |
| 课堂提示被其他页面占用 | 回到原课堂页面，避免同一会话被多个标签页同时使用 |

## 课件准备加载页

加载页按后端任务状态展示阶段估算进度，并逐步呈现工作说明。正常约 1.5 秒轮询一次 `/api/v1/units/{id}/ppt`；查询断线保留进度并退避重试，切页／隐藏／卸载时停止，返回可见页面立即刷新。动效不产生虚构百分比，减少动态效果设置下关闭流光和位移动画。业务规则见[需求 03](../requirement/03-courseware-and-script-generation.md)第 5.1 节，响应字段见[API](../backend/01-api-design.md)第 6.3 节。
