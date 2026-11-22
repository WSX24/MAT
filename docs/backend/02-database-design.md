# 后端数据库设计

本文描述当前 `backend/` 已实现的账号和学生档案数据库，供实体、接口和数据维护共同核对。更新日期：2026-11-22。

建表依据：[database.py](../../backend/app/database.py)；业务实体：[models.py](../../backend/app/models.py)；写入规则：[services.py](../../backend/app/services.py)。接口字段见[API 设计](01-api-design.md)。

## 1. 当前存储与设计边界

| 项目 | 当前实现 |
| --- | --- |
| 数据库 | SQLite，默认 backend/data/mat.sqlite |
| 版本 | PRAGMA user_version=1；meta 中 schema_version 初始值为 1 |
| 业务表 | users、auth_sessions、student_profiles、student_subject_profiles |
| 元数据表 | meta |
| 连接 | 每次操作独立连接，启用外键，连接超时 10 秒 |
| 并发 | WAL；资料写入使用 BEGIN IMMEDIATE 和 revision 校验 |
| 文件归属 | 运行数据位于 backend/data/，不提交 Git |

第一版只有学生角色，不另建角色权限表。密码和登录令牌不存明文；学生主动填写的数据与未来系统生成的学习记录分开。

原课堂库 `TeachingFlow/state/classroom.sqlite` 保持独立。它的版本与表结构不属于本库；本阶段没有迁移课程、课堂或历史学生资料。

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

当前启动兼容性检查依据 PRAGMA user_version，不仅检查 meta。初始化支持空库和本账号库版本 1；遇到不支持的版本或已有非账号库时停止，不猜测旧库归属、不自动覆盖。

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

自评来源由实体本身表示为学生填写，没有独立 source 列；updated_at 是整科最近保存时间，不能当作每个维度的独立测评时间。未来课堂报告不应直接覆盖这些自述。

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

当前没有声明 ON DELETE CASCADE，也没有账号删除接口。不能假设删除用户会级联清空所有数据。JSON 内没有额外索引或向量索引，本阶段不引入向量数据库。

连接采用 WAL，SQLite 仍以单个写事务为主；本阶段按本机单进程服务运行设计。完整建表 SQL 直接维护在 [database.py](../../backend/app/database.py)，本文不复制另一份可独立修改的 DDL。

首次启动自动初始化，重启不清库。将来修改结构需要有版本的迁移和旧数据验证；当前的 CREATE TABLE IF NOT EXISTS 不会自动给已有表补列。启动与配置见[后端引导](README.md)。

## 7. 后续数据模型规划

| 业务 | 后续需要保存 | 当前状态 |
| --- | --- | --- |
| 课程 | 归属学生、固定大纲、各小节教学设计 | 未建入账号库 |
| 课件准备 | 点击时的画像快照、任务、PPT 与脚本产物引用 | 未建入账号库 |
| 课堂 | 会话、真实事件、进度与恢复检查点 | 未建入账号库 |
| 学习画像 | 课堂报告、学习记录、统计、摘要及知识点关联 | 未建入账号库 |
| 回放 | 实际授课事件、音频及资源关联 | 未建入账号库 |

这些设计会复用当前用户归属，学生自填档案与系统学习数据分别保存。PPT 和媒体文件后续落在磁盘，数据库记录归属与文件引用；当前没有 artifacts 表，也没有文件存储迁移。

此前完整 ER 图、目标 DDL、画像筛选 SQL 和迁移讨论保留在[数据库目标设计快照](plans/database-target-design.md)。它们需要按届时实际代码和最新需求重新评审，不能直接在当前账号库执行。

## 8. 维护与验证

表或字段变化时，同步更新本节字典、database.py、实体和接口映射；新增迁移必须验证原账号和资料可恢复。修改 JSON 结构还需核对前端类型与问卷字典。

当前测试覆盖重复邮箱、会话到期和撤销、重启持久化、字段与能力校验、部分更新／清空／删除、并发版本、账号隔离和拒绝覆盖旧库，见[测试代码](../../backend/tests/test_accounts.py)与[自测记录](03-account-implementation-and-testing.md)。
