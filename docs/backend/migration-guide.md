# 后端目录迁移索引

本轮将代码、文档与运行产物分开管理。当前学生端为 `frontend/`，鉴权与业务服务为 `backend/app/`，教学引擎为 `backend/modules/`。根目录旧模块不再作为启动入口；可逆归档位于 `backend/storage/legacy/`。

## 新旧位置

| 迁移前 | 当前位置 |
| --- | --- |
| `TeachingFlow/` 源码 | `backend/modules/teaching_flow/` |
| `TeachingFlow/classroom/` 引擎 | `backend/modules/teaching_flow/classroom/` |
| `PPT-Agent/` 源码 | `backend/modules/ppt_agent/` |
| `PromptTemplate/` | `backend/modules/prompt_template/` |
| `集成路由V1.0/` 源码 | `backend/modules/integration/` |
| `PPT-Agent/.env` | `backend/.env`；自定义路径兼容 `PPT_AGENT_ENV_FILE` |
| 原根配置模板 | `backend/.env.example` |
| 原根运行依赖清单 | `backend/requirements.txt`；开发依赖为 `backend/requirements-dev.txt` |
| `TeachingFlow/docs/` | [teaching-flow/](teaching-flow/) |
| `TeachingFlow/CHAIN.md` | [teaching-flow/CHAIN.md](teaching-flow/CHAIN.md) |
| `TeachingFlow/classroom/docs/` | [classroom/](classroom/) |
| 原课堂 README | [classroom/legacy-readme.md](classroom/legacy-readme.md) |
| 原独立路由 README | [integration.md](integration.md) |
| 后端业务与课堂测试 | `backend/tests/`，含 `classroom/` |
| 引擎测试 | `backend/modules/tests/` |

`backend/storage/teaching_flow/`、`classroom/`、`ppt_agent/`、`integration/` 分别保存独立工具的数据。鉴权业务的课程、作业、课件、音频和报告保存在 `backend/storage/` 对应业务目录。业务数据库默认 `backend/data/mat.sqlite`；旧匿名课堂库不自动并入学生账号。

所有应用与工具入口自动加载`backend/.env`，非空进程环境变量优先。根配置模板与根依赖清单已合并到backend对应文件，原文件随迁移归档。

## 当前入口

以下命令在仓库根目录执行：

```powershell
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8001 --reload
python -m backend.modules.teaching_flow.flow --help
python -m backend.modules.ppt_agent.pipeline --help
python -m backend.modules.integration.router --help
python -m pytest backend/tests backend/modules/tests -q
```

应用的前端启动、代理和测试见[前端指南](../frontend/README.md)，后端配置见[后端指南](README.md)。CLI 是独立工具，不替代学生端的鉴权、固定大纲、手动准备与课堂流程。

## 历史文档的适用范围

- `docs/requirement/` 保留已确认的需求含义；需求描述不代表实现已完成。
- `docs/backend/plans/` 和账号阶段自测记录保留原阶段设计与结果。
- `docs/backend/classroom/` 保存原课堂状态机、分支和技术设计，其中旧 UI、匿名 profile、端口与 `/api/...` 协议只作为历史说明。
- 原型中的 React/Vue 旧界面不作为 `frontend/` 的页面入口；未鉴权旧应用、旧模型设置、旧导入接口没有自动挂载到统一后端。
- 历史材料中出现的旧目录、启动器或数据库名，用本索引定位对应源码；当前业务契约以 [API](01-api-design.md) 和 [数据库设计](02-database-design.md) 为准。

本轮目录迁移不重写历史研究结论，也不将旧匿名课程自动映射为某位学生的数据。

## 已有本地数据的工作区

保留旧根目录、配置或运行数据的同学，拉取更新后在仓库根目录执行：

```powershell
python -m backend.tools.finalize_layout --apply
```

工具会保留已有本地配置，将旧根目录可逆归档到 `backend/storage/legacy/`，整理运行数据并修复历史文件路径。它不会把旧匿名课堂变成当前学生账号下的课程；执行后按当前前后端指南启动。

测试仍放在 `backend/tests/`（含课堂测试子目录）与 `backend/modules/tests/`，`pytest.ini` 也使用这两个目标。
