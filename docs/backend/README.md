# 后端开发与启动指南

统一后端位于`backend/`，使用FastAPI、Pydantic和SQLite。账号、学生档案、课程、大纲、教学设计、手动生成PPT、脚本备课、互动课堂与回放共用一个8001服务。前端Vue/Vite单独运行在5173。

## 第一次启动

在仓库根目录打开PowerShell，使用同一个Python环境安装和启动。本业务与新增引擎测试已在Python3.11验证；部分旧测试需要3.11兼容引号，已作语义不变修正。PPT vendor自己的环境要求以其说明为准。

已有ppt-master时，安装后端开发依赖即可：

```powershell
python -m pip install -r backend/requirements-dev.txt
python app.py --reload
```

`backend/requirements.txt`统一声明API、课堂和PPT运行依赖，`backend/requirements-dev.txt`再补充pytest等开发依赖，不引用根依赖文件。首次需要同时准备PPT vendor与前端时，可改用仓库根`setup.ps1`完成安装。它只在缺失时创建`backend/.env`，不会覆盖已有配置。

模型配置统一在`backend/.env`，填写可用的模型API配置；PPT实际生成另需根`ppt-master/skills/ppt-master`及其依赖。账号与档案操作本身不需要模型。模型密钥不入库、不返回前端。

首次启动自动建立schema2业务库；旧账号库schema1会先备份再增量升级。正常启动不会删除账号、问卷或学习资料，也不会导入旧课堂库。

## 后续常规启动

仓库根目录执行：

```powershell
python app.py --reload
```

也可执行`python app.py`启动同一个统一后端，默认8001。使用虚拟环境时先激活；只有依赖变化或更换环境才重新安装requirements。Ctrl+C停止服务，`--reload`仅用于本地开发。

需要同时启动两端：

```powershell
powershell -ExecutionPolicy Bypass -File .\start-app.ps1
```

脚本启动Vite5173与统一后端8001，默认打开前端；加`--no-browser`关闭自动打开。已有5173进程会保留，退出时只清理本次脚本创建的前端进程。前端开发细节见[前端指南](../frontend/README.md)。

| 检查 | 地址／结果 |
| --- | --- |
| 健康检查 | http://127.0.0.1:8001/api/health，`ok: true` |
| Swagger | http://127.0.0.1:8001/docs |
| OpenAPI | http://127.0.0.1:8001/openapi.json |
| 业务前端 | http://127.0.0.1:5173 |

健康响应为`service: mat-backend`、`version: 0.2.0`，与统一FastAPI应用版本一致。

## 代码入口与职责

| 部分 | 入口 |
| --- | --- |
| 应用生命周期、账号API | [backend/app/main.py](../../backend/app/main.py) |
| 注册、会话、档案 | [services.py](../../backend/app/services.py)、[schemas.py](../../backend/app/schemas.py) |
| 教学HTTP／WebSocket边界 | [teaching_routes.py](../../backend/app/teaching_routes.py) |
| 建课、固定设计、画像筛选、PPT和备课作业 | [teaching.py](../../backend/app/teaching.py) |
| 实时课堂、checkpoint、完整归档、报告与统计 | [teaching_runtime.py](../../backend/app/teaching_runtime.py) |
| SQLite初始化／版本升级 | [database.py](../../backend/app/database.py)、[teaching_schema.py](../../backend/app/teaching_schema.py) |
| 教学业务实体 | [teaching_models.py](../../backend/app/teaching_models.py) |
| 课程生成与课堂引擎 | [backend/modules/teaching_flow](../../backend/modules/teaching_flow) |
| PPT生成执行器 | [backend/modules/ppt_agent](../../backend/modules/ppt_agent) |
| 提示词库 | [backend/modules/prompt_template](../../backend/modules/prompt_template) |
| 路径与旧运行目录兼容 | [paths.py](../../backend/modules/paths.py) |

TeachingFlow、PPT-Agent、PromptTemplate和独立集成路由的实现统一位于backend/modules；原根目录已归档，不再作为兼容入口。教学CLI使用`python -m backend.modules.teaching_flow.flow --help`；旧未鉴权课堂应用没有挂载到统一后端。

课程链路：对话澄清→确认需求→生成大纲→确认并生成固定设计→保存课程→学生手动生成某节PPT与脚本→开始或继续上课→自然完成报告→更新画像→回放。第一节及后续节的PPT都需手动触发，本版不重新生成已有PPT。

## 数据、配置与文件

| 环境变量 | 默认／用途 |
| --- | --- |
| MAT_DATABASE_PATH | backend/data/mat.sqlite；账号和教学统一SQLite |
| MAT_STORAGE_PATH | backend/storage；课程、生成作业、课件、音频等文件 |
| MAT_SECRET_KEY | 默认持久化backend/data/.csrf-secret；自行指定至少32字符 |
| MAT_COOKIE_SECURE | 本机HTTP为false，HTTPS设true |
| MAT_TRUSTED_ORIGINS | localhost／127.0.0.1的HTTP5173与8001，覆盖时逗号分隔 |
| MAT_TEACHING_OFFLINE | 默认false；true仅用于可控离线链路测试 |
| PPT_AGENT_ENV_FILE | 默认backend/.env；引擎模型配置 |

应用、流水线、PPT和独立路由的入口均自动加载`backend/.env`，已有非空进程环境变量优先。首次从`backend/.env.example`初始化本地配置；引擎通过`PPT_AGENT_ENV_FILE`兼容自定义配置路径，默认仍为`backend/.env`。修改配置后重启；不在终端打印真实密钥。

原根目录及旧库归档至`backend/storage/legacy/`；独立工具的运行目录分别为`backend/storage/teaching_flow/`、`classroom/`、`ppt_agent/`、`integration/`。统一业务文件进入backend/storage，库中保存路径与归属，接口返回鉴权下载地址。不要把MAT_DATABASE_PATH指向旧课堂库，也不要手动合并两份不同结构的库。

当前作业队列和实时课堂按单个服务进程运行；开发阶段不要使用多worker启动。已中断作业由启动恢复逻辑标记失败以便重试，课堂由checkpoint续学。

## 接口联调

浏览器从5173进入，Vite将`/api`与`/ws`代理到8001。账号采用固定7天HttpOnly Cookie；写请求获取`/api/v1/auth/csrf`后携带`X-CSRF-Token`并满足可信Origin校验。

档案修改与教学写操作还携带`X-Expected-User`，防止标签页切换账号后误写。档案和建课对话的修改使用`expected_revision`，409冲突应重新读取，不能自动覆盖。

API详细请求、状态和回放协议见[接口契约](01-api-design.md)，表结构与画像筛选见[数据库设计](02-database-design.md)。首次课程保存只形成大纲和设计；生成PPT时冻结画像，后续上课不会重写既有课件。

## 自动化验证

在仓库根目录：

```powershell
python -m pytest backend/tests backend/modules/tests -q
```

测试使用临时数据库和产物目录，包含账号隔离、schema1升级、建课、PPT／脚本状态、断线恢复、报告幂等及完整回放。新增引擎测试还验证画像进入实际S4prompt、动态脚本checkpoint和超过10次问答的累计统计。

离线测试验证控制流程与数据一致性；真实模型出片、联网图片、供应商语音质量需要另做实际验收，不应把离线结果描述成真实服务已验证。

文档与旧目录的对应关系见[迁移索引](migration-guide.md)；原账号专项实现与历史测试记录保留在[账号实现记录](03-account-implementation-and-testing.md)，其中“未接入教学”的范围描述仅对应当时阶段。

## 常见问题

| 问题 | 处理 |
| --- | --- |
| No module named backend | 回到仓库根目录执行命令，或使用根app.py |
| WinError10013／端口占用 | 先确认8001是否已有MAT；重启先停止原终端，不要结束所有Python进程 |
| 写请求403 | 检查Origin、CSRF Cookie及请求头，本机HTTP不启用Secure Cookie |
| 409 account_changed | 当前Cookie账号已切换，刷新后重新读取资料 |
| 409 out_of_order | 让学生确认跳课后再次提交confirm_out_of_order=true |
| PPT成功但不能上课 | 检查script_status；失败只重试脚本 |
| 缺模型或vendor | 检查backend/.env、ppt-master路径和首次依赖安装；离线测试模式不能替代真实生成 |
| 后端8001已起但页面404 | 前端独立Vite5173；当前后端不托管dist |

检查端口：

```powershell
Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue |
    Select-Object LocalAddress, LocalPort, OwningProcess
```
