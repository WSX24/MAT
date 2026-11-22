# 账号与学生档案后端

本阶段实现注册、登录、退出、首次问卷和基本资料编辑，使用独立 FastAPI 服务和 SQLite。PPT-Agent、TeachingFlow、PromptTemplate 保留原目录，尚未迁入或接入本服务。课程、课堂和学习记录页面仍处于原型阶段。

## 第一次启动

在仓库根目录执行：

```powershell
python -m pip install -r backend/requirements-dev.txt
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload
```

## 后续常规启动

在仓库根目录执行，无需再次安装依赖：

```powershell
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload
```

只有依赖文件更新或更换 Python 环境时才重新安装 requirements；使用虚拟环境时，启动前先激活。完整说明见[后端启动引导](../docs/backend/README.md)。

如果 http://127.0.0.1:8001/api/health 已经可访问，说明服务正在运行，不必重复启动。需要重启时，先在原服务终端按 Ctrl+C；Windows 上重复绑定端口也可能显示 WinError 10013，排查方式见引导文档的常见问题。

另开终端启动前端：

```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1
```

访问前端显示的地址（默认 http://127.0.0.1:5173）。前端将 /api 代理到 127.0.0.1:8001；旧课堂服务的 8000 端口不受影响。只运行原来的根 start-app.ps1 不会启动这份新账号服务。

接口说明：http://127.0.0.1:8001/docs 。健康检查：GET /api/health。

## 数据与实体

| 实体 | SQLite 表 | 保存内容 |
| --- | --- | --- |
| User | users | 唯一邮箱、scrypt 密码哈希、创建及更新时间 |
| AuthSession | auth_sessions | 会话令牌哈希、所属用户、7 天有效期与撤销时间 |
| StudentProfile | student_profiles | 学段年级、五组偏好、补充说明和并发版本 |
| StudentSubjectProfile | student_subject_profiles | 分科整体基础、46 项能力的自评映射、说明和更新时间 |

默认数据库为 backend/data/mat.sqlite，schema_version=1，仅包含账号阶段的四张业务表及 meta。首次启动自动初始化；不会打开、迁移或修改 TeachingFlow/state/classroom.sqlite。数据库重启保留，测试使用临时数据库。data/ 和本机密钥均已忽略提交。

Settings 支持 MAT_DATABASE_PATH、MAT_SECRET_KEY、MAT_COOKIE_SECURE、MAT_TRUSTED_ORIGINS，见 [.env.example](.env.example)。程序读取进程环境变量，不自动加载 .env；本地未指定密钥时生成并保留 backend/data/.csrf-secret。HTTPS 部署设置 MAT_COOKIE_SECURE=true，并显式配置来源和至少 32 字符的密钥。

## 已实现接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | /api/v1/auth/csrf | 获取签名且绑定当前会话的 CSRF 令牌 |
| POST | /api/v1/auth/register | 邮箱密码直接注册并自动登录，无验证码 |
| POST | /api/v1/auth/login | 登录，设置固定 7 天 HttpOnly Cookie |
| POST | /api/v1/auth/logout | 撤销当前会话并清除 Cookie，可重复退出 |
| GET | /api/v1/auth/me | 恢复当前账号与会话到期时间 |
| GET | /api/v1/me/profile | 读取当前账号基本资料与分科自评 |
| PATCH | /api/v1/me/profile | 部分更新、清空、删除科目及版本冲突校验 |

写请求同时校验 Origin（或 Referer）、签名 CSRF Cookie 和 X-CSRF-Token。注册/登录后返回新 csrf_token；密码和原始登录令牌不进入接口日志或 SQLite。

PATCH 需要 expected_revision，并使用 X-Expected-User 传回读取资料时的 user_id，防止另一个浏览器标签页切换账号后旧表单误写；该头只作一致性校验，实际归属始终由 Cookie 决定。subject_profiles 按科目合并，removed_subjects 显式移除取消勾选的科目，不提交的科目保持原值。清空、能力等级与其他字段约束见 [API 设计](../docs/backend/01-api-design.md)。

注册和登录分别限制每客户端地址每分钟 10、30 次，计数器为单进程内存；本阶段按单机单进程运行设计。个人响应 no-store，不在浏览器持久化登录令牌或资料。历史前端预览资料不自动导入账号。取消编辑或跳过问卷不保存未提交修改。

## 自测

```powershell
python -m pytest backend/tests -q
cd frontend
npm run build
```

另有前端真实 API 调用脚本，需要指向可丢弃的测试数据库。脚本会创建两个临时测试账号，不能指向正式数据：

```powershell
# 仓库根目录，测试后停止此服务并移除临时目录
$env:MAT_DATABASE_PATH = "$env:TEMP/mat-account-smoke/accounts.sqlite"
$env:MAT_TRUSTED_ORIGINS = 'http://127.0.0.1:18001'
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 18001
```

```powershell
# 另一终端
cd frontend
$env:MAT_TEST_BASE_URL = 'http://127.0.0.1:18001'
npm run test:accounts
npm run test:account-pages
```

test:accounts 执行实际前端 API 模块，通过 HTTP 完成注册→问卷→编辑→退出→登录恢复、冲突及账号隔离检查。test:account-pages 使用 Vitest、Vue Test Utils 和 jsdom 挂载实际 Vue 页面与路由，填写并提交表单，仍调用临时 HTTP 后端，覆盖问卷编辑、取消、跳过及重新登录。两者均不是实际浏览器视觉验收。后端单测还覆盖来源与 CSRF、密码不回显、过期、重启、并发和保护旧数据库。
