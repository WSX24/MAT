# 后端数据库设计

本文描述当前 `backend/` 的账号、学生画像、课程、课件准备、课堂和学习索引数据库，供实体、接口和数据维护共同核对。更新日期：2026-11-25；当前 schema3 在原 schema2 基础上新增索引任务与片段表，第 10 节说明实际结构与 Chroma 分工。

账号建表见 [database.py](../../backend/app/database.py)，教学增量结构见 [teaching_schema.py](../../backend/app/teaching_schema.py)；实体见 [models.py](../../backend/app/models.py) 与 [teaching_models.py](../../backend/app/teaching_models.py)。教学业务见 [teaching.py](../../backend/app/teaching.py) 和 [teaching_runtime.py](../../backend/app/teaching_runtime.py)。接口字段见[API 设计](01-api-design.md)。

## 1. 当前存储与设计边界

| 项目 | 当前实现 |
| --- | --- |
| 数据库 | SQLite，默认 backend/data/mat.sqlite |
| 版本 | PRAGMA user_version=3；meta.schema_version=3 |
| 业务表 | 4张账号／档案表、15张教学业务表、2张检索辅助表；共21张业务表 |
| 元数据表 | meta |
| 连接 | 每次操作独立连接，启用外键，连接超时 10 秒 |
| 并发 | WAL；资料写入使用 BEGIN IMMEDIATE 和 revision 校验 |
| 文件归属 | 业务库及备份位于 backend/data/，课程与课堂产物位于 backend/storage/，均不提交 Git |

第一版只有学生角色，不另建角色权限表。密码和登录令牌不存明文；学生主动填写的数据与已实现的系统学习记录分开保存。

原课堂库归档在 `backend/storage/legacy/TeachingFlow/state/classroom.sqlite`，保持独立。它的版本与表结构不属于本库；新后端不自动导入旧课程、课堂或匿名历史；源码迁移与运行数据迁移分别处理。

## 2. 实体关系

```mermaid
erDiagram
    USERS ||--o{ AUTH_SESSIONS : has
    USERS ||--|| STUDENT_PROFILES : owns
    USERS ||--o{ STUDENT_SUBJECT_PROFILES : describes

    USERS {
        TEXT id PK
        TEXT email
        TEXT email_normalized UK
        TEXT password_hash
    }
    AUTH_SESSIONS {
        TEXT id PK
        TEXT user_id FK
        TEXT token_hash UK
        TEXT expires_at
        TEXT revoked_at
    }
    STUDENT_PROFILES {
        TEXT user_id PK, FK
        INTEGER revision
        TEXT stage
        TEXT grade
    }
    STUDENT_SUBJECT_PROFILES {
        TEXT user_id PK, FK
        TEXT subject PK
        TEXT ability_ratings_json
    }
```

每次注册在一个事务中建立一个用户、一份空基本档案和一个登录会话。一个学生可以同时拥有多个设备的会话；分科学习基础按 `(user_id, subject)` 独立维护。

基本档案的一对一关系由主键和注册事务共同保证，不能通过手工删档案行来代替清空资料。

## 3. 当前表结构

以下列出真实 SQLite 列名。时间均为 UTC ISO 8601 的 TEXT，服务端生成的业务 ID 为不透明字符串。

### 3.1 users · 用户

| 字段 | 类型 | 约束／默认值 | 说明 |
| --- | --- | --- | --- |
| id | TEXT | 主键 | 服务端生成的用户 ID |
| email | TEXT | NOT NULL | 规范化后的展示邮箱 |
| email_normalized | TEXT | NOT NULL、UNIQUE | 唯一性比较；当前与 email 写入相同的规范化值 |
| password_hash | TEXT | NOT NULL | 带独立盐和参数的 scrypt 哈希，不返回前端 |
| created_at | TEXT | NOT NULL | 账号创建时间 |
| updated_at | TEXT | NOT NULL | 账号行更新时间；编辑档案不更新此列 |

邮箱去首尾空白、转小写、格式和长度由请求校验完成；数据库唯一约束避免并发重复注册。确认密码只校验，不建立列，也不建明文密码表。

### 3.2 auth_sessions · 登录会话

| 字段 | 类型 | 约束／默认值 | 说明 |
| --- | --- | --- | --- |
| id | TEXT | 主键 | 服务端生成的会话 ID |
| user_id | TEXT | NOT NULL、外键 users.id | 会话所属学生 |
| token_hash | TEXT | NOT NULL、UNIQUE | mat_session 原始令牌的 SHA-256 哈希 |
| created_at | TEXT | NOT NULL | 登录成功时间 |
| expires_at | TEXT | NOT NULL | 创建后固定 7 天，不随请求续期 |
| revoked_at | TEXT | 可空，默认 NULL | 主动退出或替换该浏览器会话时填写 |

认证通过 token_hash 查询，要求 `revoked_at IS NULL` 且 `expires_at > 当前 UTC 时间`。过期和撤销都会失效；当前没有定时物理清理历史会话的任务。

CSRF 令牌不建表，由服务端密钥签名并绑定当前会话。密钥默认保存在 `backend/data/.csrf-secret`，不写入数据库。

### 3.3 student_profiles · 学生基本档案

| 字段 | 类型 | 约束／默认值 | 说明 |
| --- | --- | --- | --- |
| user_id | TEXT | 主键、外键 users.id | 一名学生一行 |
| stage | TEXT | 可空 | 小学、初中、高中、大学、其他 |
| grade | TEXT | 可空 | 与学段匹配的年级 |
| stage_description | TEXT | 可空 | 其他学习阶段的说明，最多 100 字符 |
| teaching_preferences_json | TEXT | NOT NULL，默认 []，合法 JSON 数组 | 讲解方式偏好 |
| presentation_preferences_json | TEXT | NOT NULL，默认 []，合法 JSON 数组 | 课件呈现偏好 |
| teaching_pace | TEXT | 可空；CHECK 枚举 | slow、standard、compact |
| interaction_frequency | TEXT | 可空；CHECK 枚举 | key_points、balanced、frequent |
| reinforcement_preferences_json | TEXT | NOT NULL，默认 []，合法 JSON 数组 | 巩固方式偏好 |
| preference_notes | TEXT | 可空；CHECK 长度 ≤300 | 其他讲课习惯 |
| revision | INTEGER | NOT NULL，默认 1，CHECK ≥1 | 整份学生自填档案的并发版本 |
| created_at | TEXT | NOT NULL | 空档案创建时间 |
| updated_at | TEXT | NOT NULL | 任意自填资料成功保存的时间 |

空档案保留 NULL 和空数组，不按年级推断能力或自动勾选偏好。学段、年级、阶段说明的长度及组合规则由 schemas.py 和服务层校验，数据库没有为每一项都建立 CHECK。

### 3.4 student_subject_profiles · 分科学习基础

| 字段 | 类型 | 约束／默认值 | 说明 |
| --- | --- | --- | --- |
| user_id | TEXT | NOT NULL，复合主键、外键 users.id | 所属学生 |
| subject | TEXT | NOT NULL，复合主键 | 科目名称，接口要求 1～24 字符，允许自定义 |
| level | TEXT | 可空 | 整体基础的学生自述，不是五档能力程度 |
| description | TEXT | 可空 | 科目补充说明，接口最多 300 字符 |
| ability_ratings_json | TEXT | NOT NULL，默认 {}，合法 JSON 对象 | 维度代码到学生自评程度的映射 |
| updated_at | TEXT | NOT NULL | 该科资料最近一次保存时间 |

主键为 `(user_id, subject)`。能力代码只在所属科目内解释，例如数学和物理都可使用 modeling，但含义分别为数学建模和物理模型建构。没有单独的自评总分、能力雷达分或知识掌握等级列。

当前九科共 46 个预置维度。自定义科目只保存整体基础与说明，不自动套用预置能力表。接口限制每账号最多 30 个科目，此上限由服务事务检查，不是 SQL 行数 CHECK。

### 3.5 meta · 数据库元信息

| 字段 | 类型 | 约束／默认值 | 说明 |
| --- | --- | --- | --- |
| key | TEXT | 主键 | 当前有 schema_version |
| value | TEXT | 可空 | 初始 schema_version 为字符串 1 |

启动依据PRAGMA user_version。空库直接初始化到2；本账号库版本1先通过SQLite backup生成`data/backups/before-teaching-v2-*.sqlite`，再追加教学表升级到2，同时更新meta。版本2正常启动；未知版本或已有非账号库停止初始化。原账号与自填资料保留。

## 4. JSON 与接口字段映射

### 4.1 偏好字段

| SQLite 列 | API 字段 | 读写方式 |
| --- | --- | --- |
| teaching_preferences_json | teaching_preferences | JSON 文本与字符串数组互转 |
| presentation_preferences_json | presentation_preferences | JSON 文本与字符串数组互转 |
| reinforcement_preferences_json | reinforcement_preferences | JSON 文本与字符串数组互转 |
| ability_ratings_json | subject_profiles[].ability_ratings | JSON 文本与代码映射互转 |
| student_profiles.revision | profile_revision | GET／PATCH 响应中的只读版本 |

请求中的 expected_revision 是更新前置条件，不是持久化列。removed_subjects 是本次删除指令，也不建列。

### 4.2 能力评价示例

数学一行的 ability_ratings_json 可以保存：

```json
{
  "calculation": 3,
  "abstraction": 2,
  "modeling": null,
  "spatial_visualization": "uncertain",
  "data_probability": "not_studied"
}
```

| 保存值 | 含义 |
| --- | --- |
| 整数 1～5 | 很弱、较弱、中等、较强、很强 |
| 缺失键或 null | 未填写或已清除，不等于中等或零分 |
| uncertain | 暂不确定 |
| not_studied | 尚未接触，不等于能力薄弱 |

SQLite 只检查 JSON 对象结构，代码白名单、整数值域及拒绝布尔值等由接口校验完成。字典依据是 [profile_catalog.json](../../backend/app/profile_catalog.json) 和[问卷需求](../requirement/05-my-profile-and-onboarding.md)。

自评来源由实体本身表示为学生填写，没有独立 source 列；updated_at 是整科最近保存时间，不能当作每个维度的独立测评时间。课堂报告写入独立学习记录和统计，不覆盖这些自述。

## 5. 关键事务与一致性

| 操作 | 事务内执行 | 失败结果 |
| --- | --- | --- |
| 注册 | 创建 users、空 student_profiles、新 auth_sessions，撤销该浏览器旧会话 | 全部回滚；邮箱冲突返回 409 |
| 登录 | 验证密码后创建新会话、撤销该浏览器旧会话 | 不留下半个会话替换结果 |
| 退出 | 对当前 token_hash 写 revoked_at | 保留用户和档案；重复退出无业务错误 |
| 读取档案 | 同一读事务读取基本档案与分科行 | 不拼接不同提交版本的数据 |
| 保存档案 | BEGIN IMMEDIATE；比对 revision；更新基本项；合并或删除科目；版本加一 | 任一步失败整次回滚 |

密码派生在开启注册写事务前完成。有效字段即使没有实际变化，成功 PATCH 仍会递增 revision 并更新基本档案时间。

分科更新只合并显式提交的字段和维度，未提交项保留；维度 null 保留为清空状态。removed_subjects 物理删除当前用户对应的整科行，不涉及其他科目。更新、删除任何分科资料时，同步递增基本档案 revision。

账号切换先由路由检查 X-Expected-User，再由会话用户 ID 进入服务查询。客户端不能通过请求体更改这些外键。

## 6. 索引、约束与运行方式

| 位置 | 已有约束／索引 | 作用 |
| --- | --- | --- |
| users | 主键 id、唯一 email_normalized | 用户定位、重复注册兜底 |
| auth_sessions | 主键 id、唯一 token_hash、idx_auth_sessions_user(user_id) | Cookie 查询与用户会话关联 |
| student_profiles | 主键 user_id、revision 和 JSON／枚举等 CHECK | 一对一资料与基本数据形状 |
| student_subject_profiles | 复合主键(user_id, subject)、JSON 对象 CHECK | 用户隔离下的科目唯一性 |
| 所有 user_id 外键 | 引用 users.id；每个连接启用 foreign_keys | 防止产生无所属用户的行 |

当前没有声明 ON DELETE CASCADE，也没有账号删除接口。不能假设删除用户会级联清空所有数据。SQLite 内不直接保存向量列；schema3 的任务和片段目录及独立 Chroma 向量索引见第 10 节。

连接采用 WAL，SQLite 仍以单个写事务为主；本阶段按本机单进程服务运行设计。完整建表SQL维护在database.py、teaching_schema.py和retrieval/schema.py，本文提供字段字典。

首次启动自动初始化，重启不清库。schema1升级保留原教学迁移备份，schema2升级前新增before-retrieval-v3备份；后续补列仍需显式迁移，CREATE TABLE IF NOT EXISTS不会修改已有列。启动与配置见[后端引导](README.md)。

## 7. 教学业务表（schema2 引入，schema3 保留）

```mermaid
erDiagram
    USERS ||--o{ COURSES : owns
    USERS ||--o{ COURSE_BUILDER_SESSIONS : discusses
    COURSES ||--o{ UNITS : contains
    UNITS ||--|| UNIT_DESIGNS : fixes
    UNITS ||--o{ PREPARATION_JOBS : prepares
    PROFILE_SNAPSHOTS ||--o{ PREPARATION_JOBS : freezes
    PREPARATION_JOBS ||--o{ ARTIFACTS : produces
    UNITS ||--o| SESSIONS : studies
    SESSIONS ||--o{ CLASSROOM_EVENTS : archives
    SESSIONS ||--o| CLASSROOM_REPORTS : reports
    SESSIONS ||--o| LEARNING_RECORDS : updates
    USERS ||--o| LEARNING_STATS : aggregates
    USERS ||--o{ LEARNING_SUMMARIES : summarizes
```

自填档案、生成时的画像快照与系统学习数据分开保存。owner_user_id来自Cookie身份；单元通过所属课程校验学生归属。数据库外键保证关联存在，业务查询还必须检查归属。

下表字段从当前建表SQL核对。JSON在SQLite中存TEXT，在API中解析为对象或数组。PK为主键，复合主键标注序号；业务枚举与外键约束以teaching_schema.py为准。

### 7.1 courses

课程与确认后锁定的大纲；owner_user_id确定归属。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| title | TEXT | NOT NULL |
| subject | TEXT | 可空 |
| goal | TEXT | 可空 |
| stage | TEXT | 可空 |
| source | TEXT | NOT NULL；DEFAULT 'builder' |
| run_dir | TEXT | 可空 |
| source_path | TEXT | 可空 |
| outline_json | TEXT | NOT NULL |
| locked_at | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |
| updated_at | TEXT | NOT NULL |

### 7.2 units

小节知识点、准备状态、课件目录和学习展示信息。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| course_id | TEXT | NOT NULL |
| chapter | TEXT | 可空 |
| chapter_id | TEXT | 可空 |
| title | TEXT | NOT NULL |
| order_index | INTEGER | NOT NULL |
| plan_unit_id | TEXT | NOT NULL |
| knowledge_json | TEXT | NOT NULL；DEFAULT '[]' |
| pptx_path | TEXT | 可空 |
| deck_dir | TEXT | 可空 |
| slides | INTEGER | DEFAULT 0 |
| est_sec | REAL | 可空 |
| plan_source | TEXT | 可空 |
| prepared_at | TEXT | 可空 |
| ppt_status | TEXT | NOT NULL；DEFAULT 'not_started' |
| script_status | TEXT | NOT NULL；DEFAULT 'not_started' |

### 7.3 unit_designs

固定教学设计与内容哈希；UPDATE由触发器拒绝。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| unit_id | TEXT | PK |
| design_json | TEXT | NOT NULL |
| content_hash | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |

### 7.4 course_builder_sessions

建课对话、需求、大纲草稿、并发版本和异步任务状态。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| title | TEXT | 可空 |
| phase | TEXT | NOT NULL |
| messages_json | TEXT | NOT NULL；DEFAULT '[]' |
| requirements_json | TEXT | 可空 |
| outline_json | TEXT | 可空 |
| profile_json | TEXT | NOT NULL；DEFAULT '{}' |
| outline_path | TEXT | 可空 |
| run_dir | TEXT | 可空 |
| course_id | TEXT | 可空 |
| revision | INTEGER | NOT NULL；DEFAULT 1 |
| unit_designs_count | INTEGER | DEFAULT 0 |
| task_kind | TEXT | 可空 |
| task_status | TEXT | 可空 |
| task_stage | TEXT | 可空 |
| task_percent | REAL | DEFAULT 0 |
| task_error | TEXT | 可空 |
| task_log | TEXT | NOT NULL；DEFAULT '[]' |
| created_at | TEXT | NOT NULL |
| updated_at | TEXT | NOT NULL |

### 7.5 profile_snapshots

点击生成时的画像、设计、来源及筛选策略。UPDATE由触发器拒绝；后续编辑档案不改变此快照。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| unit_id | TEXT | NOT NULL |
| profile_revision | INTEGER | NOT NULL |
| design_json | TEXT | NOT NULL |
| payload_json | TEXT | NOT NULL |
| sources_json | TEXT | NOT NULL；DEFAULT '[]' |
| selection_policy_json | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |

### 7.6 preparation_jobs

一次手动准备作业，分别记录PPT和脚本状态。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| course_id | TEXT | NOT NULL |
| unit_id | TEXT | NOT NULL |
| snapshot_id | TEXT | NOT NULL |
| status | TEXT | NOT NULL |
| ppt_status | TEXT | NOT NULL |
| script_status | TEXT | NOT NULL |
| stage | TEXT | 可空 |
| percent | REAL | NOT NULL；DEFAULT 0 |
| error | TEXT | 可空 |
| degraded | INTEGER | NOT NULL；DEFAULT 0 |
| work_dir | TEXT | 可空 |
| pptx_path | TEXT | 可空 |
| deck_dir | TEXT | 可空 |
| created_at | TEXT | NOT NULL |
| updated_at | TEXT | NOT NULL |

### 7.7 artifacts

PPT与讲稿文件引用和归属。文件本体在磁盘，前端使用鉴权artifact_id地址。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| unit_id | TEXT | NOT NULL |
| job_id | TEXT | 可空 |
| kind | TEXT | NOT NULL |
| path | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |

### 7.8 sessions

每小节一个可续课堂。status为active/paused/ended；自然完成以completion_reason为准。checkpoint_json保存动态教学状态。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| unit_id | TEXT | NOT NULL |
| profile_id | TEXT | NOT NULL |
| status | TEXT | NOT NULL；DEFAULT 'paused' |
| started_at | TEXT | NOT NULL |
| ended_at | TEXT | 可空 |
| elapsed_sec | REAL | NOT NULL；DEFAULT 0 |
| position_slide | INTEGER | DEFAULT 0 |
| position_unit | INTEGER | DEFAULT 0 |
| comprehension | TEXT | DEFAULT '{}' |
| qa_count | INTEGER | DEFAULT 0 |
| completion_reason | TEXT | 可空 |
| checkpoint_json | TEXT | 可空 |

### 7.9 progress

旧引擎兼容进度；profile_id在统一服务中指向users.id。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| profile_id | TEXT | PK1；NOT NULL |
| unit_id | TEXT | PK2；NOT NULL |
| percent | REAL | 可空 |
| last_slide | INTEGER | 可空 |
| last_unit | INTEGER | 可空 |
| study_sec | REAL | 可空 |
| updated_at | TEXT | 可空 |

### 7.10 events

旧引擎节流辅助事件，有数量裁剪，不能用于完整回放。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | INTEGER | PK |
| session_id | TEXT | 可空 |
| ts | TEXT | 可空 |
| kind | TEXT | 可空 |
| payload | TEXT | 可空 |

### 7.11 classroom_events

实际完整帧，以(session_id,seq)唯一、offset_ms记录课堂时间；含页面、音频、文本和互动，UPDATE由触发器拒绝。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| session_id | TEXT | PK1；NOT NULL |
| seq | INTEGER | PK2；NOT NULL |
| offset_ms | INTEGER | NOT NULL |
| kind | TEXT | NOT NULL |
| payload_json | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |

### 7.12 classroom_reports

自然完成后按session唯一保存报告，作为幂等更新门槛。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| session_id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| unit_id | TEXT | NOT NULL |
| report_json | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |

### 7.13 learning_records

学习记录和知识点；session_id唯一，重复收尾不重复增加。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| id | TEXT | PK |
| owner_user_id | TEXT | NOT NULL |
| course_id | TEXT | NOT NULL |
| unit_id | TEXT | NOT NULL |
| session_id | TEXT | NOT NULL |
| knowledge_json | TEXT | NOT NULL |
| details_json | TEXT | NOT NULL |
| created_at | TEXT | NOT NULL |

### 7.14 learning_stats

每学生一行，累计完成小节、用时、问答及重讲。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| owner_user_id | TEXT | PK |
| completed_lessons | INTEGER | NOT NULL；DEFAULT 0 |
| study_sec | REAL | NOT NULL；DEFAULT 0 |
| qa_count | INTEGER | NOT NULL；DEFAULT 0 |
| reexplain_count | INTEGER | NOT NULL；DEFAULT 0 |
| updated_at | TEXT | NOT NULL |

### 7.15 learning_summaries

每学生每学科一行摘要，保留来源记录ID。

| 字段 | SQLite类型 | 约束／默认值 |
| --- | --- | --- |
| owner_user_id | TEXT | PK1；NOT NULL |
| subject | TEXT | PK2；NOT NULL |
| summary_text | TEXT | NOT NULL |
| sources_json | TEXT | NOT NULL |
| updated_at | TEXT | NOT NULL |

## 8. 不变量与画像闭环

| 规则 | 实现 |
| --- | --- |
| 大纲和教学设计固定 | courses大纲／锁定时间与unit_designs的UPDATE触发器 |
| 生成时冻结画像 | 不可变profile_snapshots，作业引用snapshot_id |
| 每小节仅一个活动准备任务 | preparation_jobs(unit_id)在queued/running状态的部分唯一索引 |
| 不主动重新生成已有PPT | 服务检查ppt_status=ready；脚本失败复用PPT重试 |
| 一小节使用同一可续课堂 | sessions.unit_id UNIQUE；断线保存checkpoint |
| 学习统计只累加一次 | classroom_reports主键与learning_records.session_id唯一，报告与统计在同一事务中更新 |
| 回放只读取历史 | 读取classroom_events，不运行Runner、不更新画像 |

画像筛选已接入本地中文 embedding 和 Chroma：先固定当前学生、相关学科和请求时允许的已完成记录集合，检索片段并回查 SQLite 校验来源，最多选5个片段、每课堂最多2个，再按约6000字符预算整理基础资料和相关历史。相关记录最多10条，统计按课堂去重。sources_json 保留实际采用的记录ID；selection_policy_json保存模型、索引版本、来源距离、请求范围和降级依据。显式关闭、离线测试或检索失败时仍使用SQLite精确匹配降级，不把故障误报为没有历史。

PPT链路S4的选页和逐页大纲从本作业student_profile.json读取快照；脚本备课及课堂LLM使用同一快照。固定设计确定教学内容，画像调整讲解难度、节奏、例子和补缺。画像文字作为不可信背景，不能覆盖系统指令。

自然完成才产生报告，事务内写学习记录、累加统计、刷新学科摘要，不修改学生自评。问答上下文只保留最近10条，但qa_total累计整个课堂；完整互动仍在classroom_events中。下一次手动生成才读取新画像，学完不自动生成下一节PPT。

## 9. 文件、迁移与验证

统一业务库默认`backend/data/mat.sqlite`，产物根默认`backend/storage`。文件按账号和作业隔离，包含PPTX、课程JSON、设计Markdown、deck.json、plan.json和媒体。数据库保存内部路径，前端使用鉴权下载URL。运行数据、备份和密钥不提交Git。

原根目录及旧数据库归档到backend/storage/legacy，不作为运行入口。独立工具分别使用backend/storage/teaching_flow、classroom、ppt_agent、integration；统一鉴权业务使用backend/storage中的业务目录，不自动将旧匿名课堂映射到学生账号。

测试使用临时库和临时storage：`python -m pytest backend/tests backend/modules/tests -q`。覆盖账号库升级备份、归属隔离、不可变设计和快照、重复任务、失败恢复、断线续学、完整回放和报告幂等。离线通过不等于已验证真实模型输出和PPT视觉质量。

[原目标设计快照](plans/database-target-design.md)仅作历史参考；当前结构以schema3 SQL和本契约为准。

## 10. 学习记录向量索引

实现说明及维护流程见 [backend/learning-record-vector-search-plan.md](../../backend/learning-record-vector-search-plan.md)。SQLite 是报告、学习记录和统计的正式来源；Chroma 是可重建索引，不替代业务库。下述两表已加入 [retrieval/schema.py](../../backend/app/retrieval/schema.py)，由 schema3 迁移创建。

### 10.1 learning_index_jobs · 索引任务

| 字段 | SQLite类型 | 约束／用途 |
| --- | --- | --- |
| id | TEXT | PK，按记录、源哈希和索引版本稳定计算 |
| owner_user_id | TEXT | NOT NULL，FK users.id |
| record_id | TEXT | NOT NULL，FK learning_records.id |
| source_hash | TEXT | NOT NULL，实际索引来源的内容哈希 |
| index_version | TEXT | NOT NULL，模型和分段等配置签名 |
| status | TEXT | NOT NULL，pending／running／ready／failed，默认pending |
| attempts | INTEGER | NOT NULL，默认0，CHECK>=0 |
| last_error | TEXT | 可空，失败异常类型，不保存密钥 |
| created_at | TEXT | NOT NULL |
| updated_at | TEXT | NOT NULL |

UNIQUE(record_id,source_hash,index_version) 保证重复完成或补录不增加同版本任务；按版本、状态、更新时间索引待处理任务，按用户、记录、版本索引来源。

### 10.2 learning_chunks · 学习片段目录

| 字段 | SQLite类型 | 约束／用途 |
| --- | --- | --- |
| id | TEXT | PK，按任务与片段序号稳定计算，也是Chroma文档ID |
| index_job_id | TEXT | NOT NULL，FK learning_index_jobs.id |
| owner_user_id | TEXT | NOT NULL，FK users.id |
| record_id | TEXT | NOT NULL，FK learning_records.id |
| session_id | TEXT | NOT NULL，FK sessions.id |
| kind | TEXT | NOT NULL，overview／narration／qa／question／reexplain |
| source_locator_json | TEXT | NOT NULL，CHECK(json_valid)，来源字段或事件序号范围与part |
| text | TEXT | NOT NULL，带学科／标题上下文的真实片段，默认最多320 token |
| content_hash | TEXT | NOT NULL，片段文字哈希 |
| index_version | TEXT | NOT NULL |
| ordinal | INTEGER | NOT NULL，CHECK>=0 |
| created_at | TEXT | NOT NULL |

UNIQUE(index_job_id,ordinal) 保证片段序号幂等；按用户、记录和版本建立索引。SQLite保存来源定位和文字，方便核验、快照冻结和向量重建，不从相似度生成新的学习事实。

### 10.3 Chroma collection 与元数据

默认位置为 `<MAT_STORAGE_PATH>/vector_index/`，由单个后端服务进程管理，目录有独占锁。PPT子进程不打开索引，运行中维护同一目录前应先停止后端。

每个文档对应一个学习片段，存向量、检索文本及 owner_user_id、subject、record_id、index_job_id 元数据。session、课程、小节和具体定位通过 SQLite 关联核验，不只信任索引元数据。

当前索引版本由模型名称及revision、归一化、cosine距离和分段规则签名确定，collection名称含版本签名。默认本地模型 BAAI/bge-small-zh-v1.5 的 revision 为7999e1d3359715c523056ef9478215996d62a620；配置变更形成新版本，不混写不同模型向量。

### 10.4 不可变画像快照

现有 profile_snapshots 保持不可变，使用已有JSON列承载检索结果：

- payload_json：基础画像、所选 matched_excerpts 文字、相关记录摘要、去重后的局部统计、缺失或降级说明；仍受约6000字符预算约束。
- sources_json：沿用实际采用的学习记录ID数组，不将旧数组改为另一种类型。
- selection_policy_json：method、model、revision、index_version、distance、门槛、hits、fallback、requested_at和allowed_record_ids，以及记录数与字符预算。hits关联实际采用的记录，包含片段ID、来源定位、距离等审计信息。

快照保存选中文字，生成时不重新查向量库。旧快照不UPDATE，脚本重试也不重新选材。请求时先固定一致性读取的来源集合，之后补索引不能把新完成课堂加入原请求。

### 10.5 一致性、迁移和恢复

报告、学习记录、统计与索引任务同 SQLite 事务提交；向量化在提交后执行。SQLite和Chroma没有共同事务，通过任务状态、幂等文档ID和重试恢复。全部片段写入后才标ready；ready任务若丢失向量，补录会重建。源内容变更或失效后，回查拒绝旧版本残留索引。

首次补录已有记录；启动发现遗漏并将中断running任务恢复pending，不每次全量重算。后台失败最多自动尝试3次，维护补录和生成前补录可再次尝试。失败不丢失报告、不重复累计统计。

schema2升级前在业务库同级backups目录建立before-retrieval-v3备份；schema1升级保留原before-teaching-v2备份规则。原用户、资料、报告、生成快照和成功课件保留。Chroma内部数据库不能与mat.sqlite合并或直接修改。

备份以正式SQLite和业务产物为基础，向量索引可从正式资料重建。原始记录删除、旧索引物理清理和多进程服务部署不是本轮新增的学生功能。模型、运行索引和备份不提交Git。

## 11. 课件准备进展文件

生成任务的正式状态、阶段和百分比仍保存在 preparation_jobs，本次加载页优化不增加业务表、不改变 schema3。每个任务在自己的受控 work_dir 下维护 `progress_updates.json`，原子替换保存最近最多 60 条结构化工作说明（seq、at、stage、percent、message）。文件不包含原始模型推理或日志，不能通过任意路径下载接口直接访问。

GET 小节及准备状态接口在校验归属后返回该任务的 updates；文件缺失或损坏时按空数组处理，不能影响课件产出或覆盖数据库状态。文件关联既有任务目录，不注册为可下载学习产物。任务重新进入时复用同一进展，脚本重试可追加新说明，成功课件不因此重做。
