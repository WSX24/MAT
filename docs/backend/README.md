# 后端开发指南

后端代码位于仓库根目录的 `backend/`，使用 FastAPI、Pydantic 和 SQLite，提供注册、登录、退出、问卷保存及基本资料编辑接口。

PPT-Agent、TeachingFlow 和 PromptTemplate 仍在原目录，尚未迁入或接入此服务。当前账号功能不需要模型 API Key。

## 第一次启动

本项目已在 **Python 3.11** 下验证。在仓库根目录打开 PowerShell，安装依赖并启动：

```powershell
python -m pip install -r backend/requirements-dev.txt
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload
```

使用虚拟环境时，先激活环境，再执行以上命令；安装和启动应使用同一个 Python 解释器。

看到 `Application startup complete` 后，打开：

| 用途 | 地址 |
| --- | --- |
| 健康检查 | http://127.0.0.1:8001/api/health |
| Swagger 接口文档 | http://127.0.0.1:8001/docs |

健康检查应返回 `ok: true`、`service: mat-accounts`。首次启动会自动建立账号数据库，无需手动建表。

## 后续常规启动

在仓库根目录执行：

```powershell
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload
```

无需重复安装依赖。只有 requirements 文件更新或更换 Python 环境时，才重新执行安装命令。使用虚拟环境时，每次启动前先激活。

`--reload` 会在代码变化时自动重启服务。在当前终端按 **Ctrl+C** 停止，已保存的账号和资料不会删除。

同一端口只启动一份服务。如果健康检查已经能访问，说明服务正在运行，无需重复执行启动命令；要重启时，先停止旧服务，再运行上述命令。

新账号服务使用 **8001** 端口，与旧课堂服务的 8000 区分。根目录旧 `start-app.ps1` 不会启动这里的服务。前端启动见[前端开发指南](../frontend/README.md)。

## 开发入口

| 要开发的部分 | 代码入口 |
| --- | --- |
| 路由、请求入口与统一错误响应 | [main.py](../../backend/app/main.py) |
| 注册、登录、会话与档案读写 | [services.py](../../backend/app/services.py) |
| 请求／响应类型和字段校验 | [schemas.py](../../backend/app/schemas.py) |
| 用户、登录会话、基本档案、分科档案实体 | [models.py](../../backend/app/models.py) |
| SQLite 建表、连接及版本检查 | [database.py](../../backend/app/database.py) |
| 密码哈希、会话期限及 CSRF 签名 | [security.py](../../backend/app/security.py) |
| 年级、九科能力代码和偏好选项 | [profile_catalog.json](../../backend/app/profile_catalog.json) |
| 本地配置 | [config.py](../../backend/app/config.py) |
| 后端测试 | [test_accounts.py](../../backend/tests/test_accounts.py) |

接口字段和错误码查[API 设计](01-api-design.md)，表结构查[数据库设计](02-database-design.md)。其中课程与课堂部分属于后续规划，实际已实现接口以本服务 Swagger 为准。

## 数据与配置

默认数据库是 `backend/data/mat.sqlite`，包含用户、登录会话、学生基本档案和分科档案四张业务表，以及版本表 `meta`。重启后保留数据。

原课堂数据库 `TeachingFlow/state/classroom.sqlite` 独立保留，本阶段没有迁移。不要将账号服务指向旧课堂库。

默认配置可直接本地启动。需要调整时，在启动服务的终端设置环境变量：

| 环境变量 | 默认行为 |
| --- | --- |
| `MAT_DATABASE_PATH` | 使用 `backend/data/mat.sqlite` |
| `MAT_SECRET_KEY` | 自动生成并保留在 `backend/data/.csrf-secret`；自行设置时至少 32 字符 |
| `MAT_COOKIE_SECURE` | `false`，适用于本机 HTTP；HTTPS 环境设为 `true` |
| `MAT_TRUSTED_ORIGINS` | 允许 localhost／127.0.0.1 的 HTTP 5173、8001 来源；自定义值用逗号分隔 |

例如，前端改到 5174 时：

```powershell
$env:MAT_TRUSTED_ORIGINS = 'http://127.0.0.1:5174,http://127.0.0.1:8001'
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload
```

本服务读取进程环境变量，**不自动加载 `.env`**。数据库和本机密钥已由 `.gitignore` 排除。

## 接口联调

浏览器从前端 5173 进入，Vite 将 `/api` 转发到本服务。登录使用固定 7 天的 HttpOnly Cookie，退出会撤销当前会话。

写请求先获取 `/api/v1/auth/csrf`，保留 Cookie，并携带 `X-CSRF-Token` 和可信来源；注册、登录也适用。前端已有统一封装，直接使用 Swagger 或其他接口工具时，需要自行满足这些条件。

档案更新使用 `expected_revision` 检查版本，使用 `X-Expected-User` 检查账号是否切换。冲突返回 409，不应自动重试覆盖。请求示例、字段清空及科目删除规则见[API 设计](01-api-design.md#5-学生画像与学习资料接口)。

## 自动化测试

在仓库根目录执行，测试会自动创建临时数据库：

```powershell
python -m pytest backend/tests -q
```

需要同时验证前端 HTTP 调用与页面流程时，按[独立测试环境说明](../../backend/README.md#自测)启动临时 18001 服务，再运行前端测试。不要让这些测试指向日常账号库。

测试覆盖和已取得的结果集中记录在[实现与自测记录](03-account-implementation-and-testing.md)。

## 常见问题

| 问题 | 处理方式 |
| --- | --- |
| `No module named backend` | 回到仓库根目录运行 uvicorn，不能在 `backend/` 内照抄相同模块路径 |
| 缺少 FastAPI、email_validator 等依赖 | 确认安装与启动使用同一 Python 环境，再安装 requirements |
| WinError 10013 或 8001 端口已占用 | 先用下方命令检查监听进程；若本项目服务已运行可直接使用，要重启则先在旧终端按 Ctrl+C |
| 写请求返回 403 | 检查 Origin、CSRF Cookie 和请求头；本机 HTTP 不要启用 Secure Cookie |
| 初始化提示已有非账号数据库 | 检查 `MAT_DATABASE_PATH` 是否错误地指向旧数据库 |
| 修改 `.env` 后未生效 | 在启动终端设置进程环境变量，再重启服务 |

检查 8001 是否已有服务监听：

```powershell
Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue |
    Select-Object LocalAddress, LocalPort, OwningProcess
```

有输出时先确认进程归属。不要重复启动，也不要仅根据 10013 就改用管理员权限或结束所有 Python 进程。
