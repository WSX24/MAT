# 独立规则路由 CLI

集成路由位于 `backend/modules/integration/`，将用户的一句话需求分流到提示词模板，必要时调用 PPT 生成引擎。它是独立命令行工具；当前学生端的鉴权建课、固定大纲、手动准备和课堂会话由统一后端处理，不经过这个 CLI。

## 入口与依赖

| 内容 | 位置 |
| --- | --- |
| 路由入口 | `backend/modules/integration/router.py` |
| 讲稿与页面说明导出 | `backend/modules/integration/export_notes.py` |
| 提示词源 | `backend/modules/prompt_template/` |
| PPT 引擎 | `backend/modules/ppt_agent/` |
| 模型配置 | `backend/.env`，可用 `PPT_AGENT_ENV_FILE` 指定其他文件 |
| 提示词与非 PPT 结果 | `backend/storage/integration/templates/` |
| PPT 交付与工作目录 | `backend/storage/integration/ppt/` |

这些产物是工具输出，不会自动变成某位学生的课程或画像数据。模板源与生成的提示词副本分开存放。

## 五类路由

| 路由 | 场景 | 默认模板 | 产出 |
| --- | --- | --- | --- |
| `ppt` | 明确要课件或 PPT | `teacher_ppt`／`ppt_general` | PPTX 与配套文本 |
| `plan` | 系统学习或长期备考 | `teacher_planner` | 课程蓝图 |
| `sprint` | 一周突击或考前学习 | `teacher_sprint` | 速成学习内容 |
| `lesson` | 单个知识点讲解 | `teacher` | 单次讲解 |
| `qa` | 问题与错题讨论 | `qa` | 引导式答疑 |

## 使用

在仓库根目录执行：

```powershell
python -m backend.modules.integration.router --help
python -m backend.modules.integration.router "做一份 8 页的《一次函数》PPT" --dry-run
python -m backend.modules.integration.router "系统学完初中化学" --weeks 8 --hours-per-week 3
python -m backend.modules.integration.router "这道题为什么做错了"
python -m backend.modules.ppt_agent.image_pipeline --selftest
```

`--dry-run` 只渲染提示词，不调用模型；真实生成需要有效模型配置及 PPT vendor。完整参数、配图、文本导出与外部依赖见[路由详细说明](../02-router.md)。当前 Web 业务入口见[统一后端指南](README.md)，旧路径对应见[迁移索引](migration-guide.md)。
