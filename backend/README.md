# MAT统一后端

FastAPI服务整合学生账号、问卷与档案、课程大纲与固定教学设计、手动生成PPT及授课脚本、互动课堂、断线续学、回放与学习画像更新。业务数据统一存SQLite，运行产物存backend/storage。

## 第一次启动

新成员请先按[根目录首次启动指南](../README.md#第一次启动新开发者从这里开始)安装 Python 3.11、Node.js 和 Git。在仓库根目录执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
```

setup 会创建 `.venv`，安装后端、PPT Master 和前端依赖，创建缺失的配置文件并准备本地 embedding 模型。完成后填写 `backend/.env` 中的 `DEEPSEEK_API_KEY`；已有配置和数据保留，不需要每次安装依赖。

模板为`backend/.env.example`，运行依赖集中在`backend/requirements.txt`。应用与各独立模块入口自动加载`backend/.env`，非空进程环境变量优先。

## 后续启动

```powershell
.\.venv\Scripts\python.exe app.py
```

后端默认8001，Swagger位于http://127.0.0.1:8001/docs。开发时可加 `--reload`，长时间生成或上课时使用普通启动。前端独立运行5173；根 `start-app.ps1` 可同时启动两端，不重复安装依赖。参数见[根目录指南](../README.md#脚本参数)。

## 开发资料

- [后端开发与启动指南](../docs/backend/README.md)
- [API与课堂协议](../docs/backend/01-api-design.md)
- [数据库schema3与画像筛选](../docs/backend/02-database-design.md)
- [学习记录向量检索实现说明](learning-record-vector-search-plan.md)

业务API在app/，迁入的教学、PPT和提示词引擎在modules/；原根目录已归档到storage/legacy，独立工具的运行产物统一放在storage对应子目录；旧匿名业务数据不自动导入当前账号。

学习记录与报告保留在 SQLite，后端已接入本地 Chroma 和中文 embedding：课后增量索引、启动补录已有记录、生成前检索并冻结画像快照。首次显式下载模型，此后常规启动只加载本地文件，不每次全量重算。模型未就绪或检索异常时明确降级。真实语义质量与完整验收证据见实现说明，代码接入不等于全部质量验证完成。

维护前先停止使用同一索引目录的后端，再运行 `.\.venv\Scripts\python.exe -X utf8 -m backend.tools.learning_index backfill` 补录；用 `.\.venv\Scripts\python.exe -X utf8 -m backend.tools.learning_index query --unit-id "un-实际小节ID"` 诊断检索。工具结束后重新常规启动，不需要另外启动数据库服务。

## 自测

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests backend/modules/tests -q
```

测试使用临时数据库和storage。离线模式覆盖业务链，真实模型、联网配图和TTS需要实际验收；日常账号数据库不作为测试环境。

前端账号 HTTP 测试需要单独的临时服务。在仓库根目录另开终端：

```powershell
$taskTestRoot = Join-Path $env:TEMP ('mat-test-' + [guid]::NewGuid().ToString('N'))
$env:MAT_DATABASE_PATH = Join-Path $taskTestRoot 'mat.sqlite'
$env:MAT_STORAGE_PATH = Join-Path $taskTestRoot 'storage'
$env:MAT_SECRET_KEY = 'temporary-test-key-must-have-at-least-32-characters'
$env:MAT_TRUSTED_ORIGINS = 'http://127.0.0.1:18001'
$env:MAT_TEACHING_OFFLINE = 'true'
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 18001
```

前端测试终端在 `frontend/` 执行：

```powershell
$env:MAT_TEST_BASE_URL = 'http://127.0.0.1:18001'
npm run test:accounts
npm run test:account-pages
```

测试结束后停止临时服务；测试环境变量只在该终端有效，日常启动请使用正常终端。目录与历史资料索引见[迁移说明](../docs/backend/migration-guide.md)。
