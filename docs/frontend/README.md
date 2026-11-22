# 前端开发指南

前端代码位于仓库根目录的 `frontend/`，使用 Vue 3、TypeScript、Vue Router 和 Vite。

目前已接通注册、登录、退出、首次资料问卷和“我的档案”的查看与编辑。课程生成、课程列表和课堂仍是前端原型，尚未接入教学服务。

## 第一次启动

本项目已在 **Node.js 24、npm 11** 下验证。安装好 Node.js 后，在仓库根目录打开 PowerShell：

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

终端显示 `Local: http://127.0.0.1:5173/` 后，打开[首页](http://127.0.0.1:5173/)或[登录／注册页](http://127.0.0.1:5173/auth)。

前端可以单独启动。注册、登录和个人页面需要账号服务运行，启动方式见[后端开发指南](../backend/README.md)。

## 后续常规启动

依赖已经安装后，在仓库根目录执行：

```powershell
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

只有 `package-lock.json` 更新、首次换电脑或重新建立 Node 环境时，才需要再次执行 `npm ci`。

修改 Vue、TypeScript 和 CSS 后，开发服务会热更新。停止服务时，在运行命令的终端按 **Ctrl+C**；关闭浏览器不会停止服务。

## 页面与开发入口

| 要开发的部分 | 页面／代码入口 |
| --- | --- |
| 登录和注册 | `/auth` · [AuthView.vue](../../frontend/src/views/AuthView.vue) |
| 首次资料问卷 | `/onboarding` · [ProfileOnboardingView.vue](../../frontend/src/views/ProfileOnboardingView.vue) |
| 我的档案、编辑入口 | `/app/profile` · [MyProfileView.vue](../../frontend/src/views/MyProfileView.vue) |
| 工作区侧栏和布局 | [AppShell.vue](../../frontend/src/components/AppShell.vue) |
| 问卷选项、九科能力、五档程度 | [profileQuestionnaire.ts](../../frontend/src/data/profileQuestionnaire.ts) |
| 能力评价表 | [SubjectAbilityTable.vue](../../frontend/src/components/SubjectAbilityTable.vue) |
| 路由与登录检查 | [router/index.ts](../../frontend/src/router/index.ts) |
| 请求与错误处理 | [api/](../../frontend/src/api/) |
| 学生档案类型与数据转换 | [studentProfile.ts](../../frontend/src/data/studentProfile.ts) |

问卷分为学习阶段、学习基础、学习偏好三步，全部选填。保存才会提交资料；取消或跳过不会发布本次修改。具体问题和业务规则见[问卷与我的档案需求](../requirement/05-my-profile-and-onboarding.md)。

公共样式在 `src/styles/` 等现有样式文件中，页面专用样式放在对应 `.vue` 文件。调整问卷选项或能力代码时，需要同步接口约定，联调脚本会检查前后端选项是否一致。

## 接口联调

前端通过 `/api` 代理调用账号服务，默认目标为 `http://127.0.0.1:8001`，配置位于 [vite.config.ts](../../frontend/vite.config.ts)。账号请求使用 `src/api/` 中的封装，页面不自行维护登录 Token。

需要更换目标地址时，在 `frontend/` 的启动终端设置：

```powershell
$env:VITE_API_TARGET = 'http://127.0.0.1:8011'
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

修改这个进程环境变量后需要重启前端。若同时更换浏览器访问端口，还需同步账号服务允许的来源，见[后端配置](../backend/README.md#数据与配置)。

## 构建与检查

在 `frontend/` 执行：

```powershell
npm run build
```

命令先检查 TypeScript 类型，再构建页面，产物位于 `frontend/dist/`。

修改账号页面后，手动检查这条流程：**注册 → 填写或跳过问卷 → 我的档案 → 编辑并保存／取消 → 退出 → 重新登录查看资料**。

自动化联调使用临时账号服务；先按[测试环境说明](../../backend/README.md#自测)启动 18001 服务，再在 `frontend/` 执行：

```powershell
$env:MAT_TEST_BASE_URL = 'http://127.0.0.1:18001'
npm run test:accounts
npm run test:account-pages
```

前者检查真实 HTTP 调用，后者检查 Vue 页面和路由流程。它们会创建测试账号，应连接临时数据库。已有测试结果见[自测记录](../backend/03-account-implementation-and-testing.md)。

## 常见问题

| 问题 | 处理方式 |
| --- | --- |
| 找不到 `node`／`npm`，或安装失败 | 用 `node --version`、`npm --version` 检查环境，确认使用 Node.js 24 |
| 5173 端口已占用 | 确认是否已有本项目的 Vite 服务，已有实例可直接访问 |
| 页面能打开，登录或保存失败 | 打开 [API 健康检查](http://127.0.0.1:5173/api/health)；连不上时检查账号服务和代理目标 |
| 保存返回 403 | 核对浏览器来源与账号服务配置，见[后端常见问题](../backend/README.md#常见问题) |
| 保存提示资料已更新 | 保留当前输入，确认后使用页面提供的重新载入入口，避免覆盖其他页面的修改 |
