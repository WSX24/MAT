# MAT统一后端

FastAPI服务整合学生账号、问卷与档案、课程大纲与固定教学设计、手动生成PPT及授课脚本、互动课堂、断线续学、回放与学习画像更新。业务数据统一存SQLite，运行产物存backend/storage。

## 第一次启动

仓库根目录执行：

```powershell
python -m pip install -r backend/requirements-dev.txt
python app.py --reload
```

首次需要PPT vendor和前端环境时可运行根setup.ps1；配置统一为backend/.env，已有文件保留。

模板为`backend/.env.example`，运行依赖集中在`backend/requirements.txt`。应用与各独立模块入口自动加载`backend/.env`，非空进程环境变量优先。

## 后续启动

```powershell
python app.py
```

后端默认8001，Swagger位于http://127.0.0.1:8001/docs。前端独立运行5173；根start-app.ps1可同时启动两端，不重复安装依赖。

## 开发资料

- [后端开发与启动指南](../docs/backend/README.md)
- [API与课堂协议](../docs/backend/01-api-design.md)
- [数据库schema2与画像筛选](../docs/backend/02-database-design.md)

业务API在app/，迁入的教学、PPT和提示词引擎在modules/；原根目录已归档到storage/legacy，独立工具的运行产物统一放在storage对应子目录；旧匿名业务数据不自动导入当前账号。

## 自测

```powershell
python -m pytest backend/tests backend/modules/tests -q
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
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 18001
```

前端测试终端在 `frontend/` 执行：

```powershell
$env:MAT_TEST_BASE_URL = 'http://127.0.0.1:18001'
npm run test:accounts
npm run test:account-pages
```

测试结束后停止临时服务；测试环境变量只在该终端有效，日常启动请使用正常终端。目录与历史资料索引见[迁移说明](../docs/backend/migration-guide.md)。
