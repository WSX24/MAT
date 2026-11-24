# 后端 SQLite 数据库设计（规划快照）

> 路径迁移说明：本文保留原需求／阶段设计的业务含义；当前源码入口、启动命令和运行目录见[迁移索引](../migration-guide.md)。实现范围以现行 API 和数据库文档为准。

> 保存于 2026-11-22 的完整目标设计，保留课程、PPT、课堂、报告和回放的讨论资料。本文不是当前实现清单；账号与档案的现行契约见[主文档](../02-database-design.md)，后续开发还需对照最新需求重新确认。

## 文档信息

- 版本：0.5
- 更新日期：2026-11-22
- 状态：目标数据模型草案；附带的新库 DDL 用于评审，不是已经执行的迁移脚本。
- 配套文档：[API 接口设计](api-target-design.md)。
- 需求依据：[账号与画像](../../requirement/01-student-account-and-profile.md)、[课程生成与管理](../../requirement/02-course-generation-and-management.md)、[课件与脚本生成](../../requirement/03-courseware-and-script-generation.md)、[课堂授课与互动](../../requirement/04-classroom-teaching-and-interaction.md)。
- 现状来源：[schema.sql](../../../backend/modules/teaching_flow/classroom/store/schema.sql)、[db.py](../../../backend/modules/teaching_flow/classroom/store/db.py)、[repo.py](../../../backend/modules/teaching_flow/classroom/store/repo.py)、[course_builder.py](../../../backend/modules/teaching_flow/classroom/course_builder.py)。

当前数据库版本为 4，默认位置为 TeachingFlow/state/classroom.sqlite。本文未移动、修改或清空该数据库。后续统一 backend/ 时，建议目标位置为 backend/data/mat.sqlite，教学文件归拢到 backend/storage/；最终目录由迁移实施确定，不能仅修改默认路径就把旧库留在原地。

账号阶段已新增独立 backend/data/mat.sqlite，版本 1，实现 users、auth_sessions、student_profiles、student_subject_profiles 四张业务表及 meta。实际建表代码见 [database.py](../../../backend/app/database.py)。下文完整 DDL 仍是包含课程和课堂的目标设计，不能当成已实现清单；旧课堂库未迁移，新服务会拒绝在已有非账号数据库上初始化。

## 1. 设计目标与保存边界

### 1.1 本版的数据主线

1. SQLite 保存账号、画像、课程方案、任务、学习状态、课堂事件、报告及相关查询索引。
2. 教学设计在建课阶段生成；最终课程方案确认并保存后固定。创建课程不创建 PPT 任务。
3. 每次手动出片先保存相关画像快照，排队、PPT 和脚本生成共同使用它。PPT 失败后新的手动重试使用新快照，脚本重试复用成功 PPT 的快照。
4. PPT 与脚本准备状态和学生学习状态独立；正常下课更新报告及画像，不自动创建下一节任务。
5. 实时课堂记录足以支持继续上课、实际报告和历史回放。回放不重复执行原课堂的副作用。
6. 不建立向量表、向量索引或向量数据库；先用学生归属、知识点及时间进行 SQLite 查询。

### 1.2 数据库与文件系统

| 内容 | 主要保存方式 | 说明 |
| --- | --- | --- |
| 用户、登录态、画像、课程和状态 | SQLite 结构化字段 | 需查询、关联、约束与事务处理 |
| 确认需求、大纲、固定设计 | SQLite 的 JSON 字段 | 业务真源；Markdown/YAML 是供流水线读取的导出副本 |
| 学习记录、报告、摘要 | SQLite，正文为 TEXT/JSON | 不只存一个文件 URL，否则知识点关联和画像筛选难以落实 |
| PPTX、SVG、图片、音频 | 服务端文件系统 | SQLite 保存 storage_key、归属、类型与校验信息 |
| deck.json、plan.json | 服务端文件系统与 artifacts 登记 | 前者为课件解析，后者为课堂脚本，不等同于固定教学设计 |
| 完整课堂事件 | SQLite events，必要的媒体存文件 | 不裁剪成最近几百条，不用短摘要替代原始文本 |
| 模型调用诊断、中间制作文件 | 按任务存文件，数据库登记必要位置 | 不把密钥或全部日志混入学生 API 响应 |

对外 URL 由 artifact_id 生成，不作为磁盘文件的唯一定位依据。storage_key 是相对后端存储根的路径，数据库不保存用于公开访问的服务器绝对路径。

## 2. 现有表与改造方向

| 现有表 | 已有作用 | 目标处理 |
| --- | --- | --- |
| meta | schema_version 等版本信息 | 继续保留，按增量升级 |
| profiles | 本地学习档案名称 | 保留为旧数据；不能直接当成邮箱账号 |
| courses | 课程目录、来源和标题 | 增加 owner_user_id、固定方案 JSON、方案版本和锁定时点 |
| units | 课程小节、PPT 路径及备课信息 | 关联固定设计与知识点，拆分 PPT、脚本准备状态 |
| course_builder_sessions | 对话、需求、大纲与设计进度 | 增加归属、revision、确认版本和设计草稿 |
| unit_ppt_jobs | 单节出片任务 | 增加尝试关系、画像快照、脚本阶段及完整成功判据 |
| sessions | 课堂会话及位置 | 增加账号归属、结束原因、恢复检查点及回放状态 |
| progress | 档案和小节的进度 | 增加账号归属与明确的学习状态，不从 percent 推断完成 |
| events | 最近课堂事件 | 改为完整持久化事件，增加场内序号、时间偏移和客户端去重键 |
| generations | 旧 CLI 式出片任务 | 保留历史，不作为新主线任务入口 |
| model_providers、app_settings | 全局模型服务商和默认模型 | 保留现有数据；学生是否独立配置模型尚未确定 |

当前表没有完整账号归属，部分记录只关联本地 profile_id，现有日志和事件还存在截短、裁剪行为。目标模型不能仅靠给前端加登录页实现，必须让查询、文件读取、任务和 WS 都使用同一账号身份。

## 3. 核心关系

~~~mermaid
erDiagram
    users ||--o{ auth_sessions : 登录
    users ||--|| student_profiles : 基本画像
    users ||--o{ student_subject_profiles : 分科基础
    users ||--o{ course_builder_sessions : 建课
    course_builder_sessions o|--o| courses : 发布
    users ||--o{ courses : 拥有
    courses ||--|{ units : 包含
    units ||--|| unit_designs : 固定设计
    units ||--o{ unit_knowledge_points : 关联
    knowledge_points ||--o{ unit_knowledge_points : 教授或前置
    units ||--o{ profile_snapshots : 出片背景
    profile_snapshots ||--o{ unit_ppt_jobs : 生成尝试
    unit_ppt_jobs ||--o{ artifacts : 产物
    users ||--o{ sessions : 学习
    units ||--o{ sessions : 历史与当前
    sessions ||--o{ events : 真实过程
    sessions ||--o| classroom_reports : 报告
    classroom_reports ||--o{ learning_records : 提取资料
    learning_records ||--o{ learning_record_knowledge_points : 关联
    knowledge_points ||--o{ learning_record_knowledge_points : 被检索
    users ||--o{ progress : 小节状态
    sessions ||--o| session_stat_contributions : 统计贡献
    users ||--o{ learning_stats : 汇总
    users ||--o{ learning_summaries : 摘要
~~~

业务上每个学生和小节只有一条当前逻辑课堂，暂停后继续同一条；图中允许多条 sessions 是为了保留迁移前的历史，不代表本版开放重新上课。数据库使用 is_primary 的条件唯一索引约束当前课堂。

## 4. 字段与状态约定

| 类型 | 约定 |
| --- | --- |
| 业务 ID | TEXT，随机不透明标识；保留已有合法 ID，不为整理目录重算历史 ID |
| 时间 | UTC ISO 8601 TEXT，统一精度和格式，兼容 API |
| 布尔 | INTEGER，0/1 |
| JSON | TEXT，写入时校验 JSON 合法性与业务结构 |
| 时长 | 秒使用 REAL；回放时间偏移使用 INTEGER 毫秒 |
| 版本 | INTEGER，revision 用于并发；内容 hash 用于校验固定设计和产物 |
| 文件路径 | storage_key 相对 backend/storage；文件大小、sha256 单独记录 |

### 4.1 准备和学习状态

- PPT/脚本：not_started、queued、running、ready、failed、interrupted。
- 任务：queued、running、succeeded、failed、interrupted；旧 cancelled 只作为历史兼容状态，不新增取消接口。
- 学习：not_started、in_progress、completed，存 progress.learning_status。
- 课堂底层状态沿用 active、paused、ended；ended 只有 end_reason=natural_completion 才映射为 API 的 completed。
- 主动退出保持 paused，原因记 user_exit；异常断线为 disconnected，不能写成自然完成。
- 报告：queued、running、ready、failed；画像回写：pending、applied、failed。
- 回放：not_started、building、ready、failed，独立于报告是否生成成功。

### 4.2 拥有者与跨表一致性

courses.owner_user_id 是课程归属的主链，units 通过 course_id 继承归属。任务、快照、会话和文件冗余 user_id 便于查询，但这些值必须从已校验父对象取得，不能从请求体复制。

外键保证引用对象存在，不自动保证所有冗余 user_id、course_id、unit_id 同属一条业务链。服务层创建或关联数据时必须验证：小节属于课程，课程属于登录用户，快照和文件属于同一个学生与小节。涉及多个字段的更新在同一事务完成；后续可根据实施需要补复合外键，但不能把单列 FK 当成完整的归属校验。

## 5. 表职责与关键字段

### 5.1 账号和学生填写的画像

| 表 | 主键与关键字段 | 规则 |
| --- | --- | --- |
| users | id、email、email_normalized、password_hash、created_at | 唯一登录账号；密码不存明文；首版无角色分支 |
| auth_sessions | id、user_id、token_hash、created_at、expires_at、revoked_at | 注册/登录产生固定 7 天会话；令牌原文只在 Cookie 中，库内存哈希 |
| student_profiles | user_id、stage、grade、stage_description、三组偏好 JSON、teaching_pace、interaction_frequency、preference_notes、revision | 每个账号一张；字段允许空；单选无默认值；与系统学习分析分开 |
| student_subject_profiles | user_id + subject、level、description、ability_ratings_json、updated_at | 学生自述及五档能力映射，按学科分别维护，更新物理不清空数学 |

邮箱首尾去空白并统一小写是技术草案，不替代需求中待确认的邮箱规则。哈希内容包含算法标识、盐及参数，使用统一校验函数；登录令牌不复用密码哈希。

注册在一个短事务中创建 users、空的 student_profiles 和 auth_sessions，任一失败则回滚；密码哈希计算在开启写事务前完成。登录成功创建新的登录会话，退出仅撤销当前会话；读取认证时同时检查 expires_at 和 revoked_at。修改任一学生填写字段或分科基础时，一并递增 student_profiles.revision，确保 P02 的并发校验覆盖整份主动填写资料。

ability_ratings_json 只存学生主动填写的能力程度，按[需求 05](../../requirement/05-my-profile-and-onboarding.md)的稳定维度代码映射到整数 1～5、uncertain、not_studied 或 null。来源由该实体固定为学生自评，updated_at 表示该科资料最近一次修改时间，不能伪装成逐维度观测时间。SQLite 约束 JSON 对象结构；具体科目代码、维度和值域由后端严格校验。PATCH 只合并列出的维度，null 清除一项，省略保留原值，整个更新事务同步递增 student_profiles.revision。旧资料新增列默认空对象，不根据基础等级填值；课堂报告更新 learning_records、learning_stats 和 learning_summaries，不覆盖该字段。PPT 输入快照仅选取与小节有关的科目能力。以上账号规则已在独立新库实现，未对旧课堂库执行迁移。

五组学习偏好分别保存：teaching_preferences_json、presentation_preferences_json、reinforcement_preferences_json 为数组；teaching_pace 为 slow / standard / compact 或 NULL；interaction_frequency 为 key_points / balanced / frequent 或 NULL；preference_notes 为最多 300 字符的选填说明。旧行新增数组默认 []，单选与说明默认 NULL；不依据能力等级填默认偏好。修改任一项同步递增画像 revision 和 updated_at，部分更新只修改列出的字段，数组 [] 清空对应分组。偏好只作为生成和脚本组织参考，不表示已实现语速控制、题库或自动评分，课堂报告不能直接改写这些学生填写字段。

### 5.2 建课、固定方案与知识点

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| course_builder_sessions | owner_user_id、phase、revision、messages_json、requirements_json、outline_json、designs_json、task_*、course_id | 草稿、对话和后台编排进度；同一会话只发布一门课 |
| courses | owner_user_id、builder_session_id、requirements_json、outline_json、outline_revision、locked_at | 最终大纲的业务真源；发布时所有小节设计已齐备 |
| units | course_id、outline_unit_key、chapter_key、order_index、ppt_status、script_status、ready_at | 小节清单与大纲一致；不把准备成功当成学习完成 |
| unit_designs | unit_id、design_json、design_sha256、locked_at | 已锁定教学设计；不随画像变化重写 |
| knowledge_points | subject、stage、canonical_key、name | 用稳定 ID 关联同一知识点，不以课程标题直接代替知识点 |
| unit_knowledge_points | unit_id、knowledge_point_id、role | role=taught 或 prerequisite，分别对应本课内容和前置知识 |

design_json 至少包含 teaching_goals、knowledge_points、prerequisites、lesson_flow、examples、exercises、common_mistakes、summary 和可选 slides。固定设计不是课堂可执行 plan.json；PPT 逐页大纲也不替代整门课程大纲。

同学科、学段的 canonical_key 初版通过统一词表或规范化映射维护，例如 physics.circular_motion.centripetal_force。此处是字段示例，不假定已经建成全学科知识图谱。跨课程记录只有关联到同一或明确相关的知识点时才进入查询；不因为标题相似就自动认定相关。

### 5.3 画像快照、出片尝试与文件

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| profile_snapshots | user_id、unit_id、design_sha256、request_received_at、captured_at、profile_revision、payload_json、sources_json、selection_policy_json | 保存本次筛选结果，不复制全部画像历史；创建后只读 |
| unit_ppt_jobs | user_id、unit_id、snapshot_id、attempt_no、retry_of_job_id、retry_target、status、stage、ppt_artifact_id | 同一小节最多一个活动任务；每次新尝试可追溯 |
| artifacts | user_id、course_id、unit_id、session_id、job_id、kind、storage_key、sha256、status | 文件登记，不存文件二进制；发布和归属均需校验 |
| api_idempotency_keys | user_id + operation + key、request_hash、resource_id、response_json、state | 幂等 HTTP 重试指向原任务；不保存注册密码或登录响应 |

快照 payload_json 存直接供生成使用的基本资料、相关记录摘录、统计与缺失说明；sources_json 存来源记录、报告、事件或统计的编号及取值时点；selection_policy_json 存筛选版本、知识点范围和输入预算。来源之后更新也不改快照中已经保存的材料。

文件 kind 至少覆盖 pptx、deck、script、image、audio、outline_text、design_export。PPT 生成成功后即使脚本失败也保留该 PPT；重试脚本引用同一 ppt_artifact_id 和 snapshot_id。成功资源不产生覆盖版本功能。

### 5.4 课堂、回放和报告

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| sessions | user_id、unit_id、is_primary、status、end_reason、position_*、checkpoint_json、ppt_artifact_id、script_artifact_id、last_event_seq、replay_status | 逻辑课堂跨多次连接保持同一 ID；绑定实际使用的课前资源 |
| events | session_id、event_seq、client_message_id、kind、ts、offset_ms、payload_json、replay_visible | 保存完整实际内容；场内序号唯一，客户端消息去重 |
| progress | user_id + unit_id、session_id、learning_status、percent、位置、study_sec、completed_at | 按学生和小节维护展示状态；percent=100 不自动填 completed |
| classroom_reports | session_id UNIQUE、user_id、status、profile_sync_status、source_last_event_seq、report_json、statistics_json、error | 一个逻辑课堂一份报告；记录真实证据范围，重试不重复创建 |

checkpoint_json 保存恢复课堂所需的页码、讲解段、主线/答疑/重讲状态、返回位置、待处理问题和播放确认信息。恢复不要求保留模型内存对象，但必须还原必要业务状态。单机运行器仍是执行主体，数据库并不自动带来多机实时同步。

event_seq 是整场严格递增的持久化序号；payload 中的 seq 是语音片段编号，必须分开。offset_ms 是该事件相对课堂起点的时间偏移，跨暂停和重连保持单调不减；学习有效时长另算，不直接等同 offset_ms。长暂停在回放中如何跳过仍待确认，原时间线先保留。

回放需要保存页面、揭示和高亮、完整讲解、实际问答、重讲、分支与音频引用。临时音频必须转入受管理的 artifacts 或具有同等保留保证；缓存清理不能让已完成课堂的音频失效。

### 5.5 学习资料与统计

| 表 | 关键字段 | 规则 |
| --- | --- | --- |
| learning_records | user_id、course_id、unit_id、session_id、report_id、kind、content_json、source_event_seqs_json、source_key、occurred_at | 可查询的具体学习资料，保留事实及依据；source_key 防止重复回写 |
| learning_record_knowledge_points | record_id + knowledge_point_id | 多对多关联，支持按本节知识点查跨课程记录 |
| learning_stats | user_id + scope_type + scope_key、各统计值、updated_at | 按 global、subject、knowledge_point 汇总；未知量不伪装成准确率 |
| session_stat_contributions | session_id、contribution_json、applied_at | 保存已计入统计的贡献，按差量更新而不是重复累加 |
| learning_summaries | user_id + scope_type + scope_key、summary_text、sources_json、updated_at | 有来源的摘要，不覆盖学生填写的基础和偏好 |

课堂报告是正常完成后的整理，learning_records 是其中适合后续查询的独立资料，例如一次关键疑问或有依据的困难。原始课堂事件仍保留，报告和提取记录都不能覆盖它。

## 6. 新库目标 DDL

下列 SQL 用于表达目标字段、引用和唯一性，可在空的内存 SQLite 中验证。它不包含旧 profiles、generations、模型设置等保留表的完整定义，不可对现有库直接执行来代替迁移。新建表和已有表的字段变化，实施时必须拆成有版本的增量操作。

~~~sql
PRAGMA foreign_keys = ON;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    email_normalized TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE auth_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE TABLE student_profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    stage TEXT,
    grade TEXT,
    stage_description TEXT,
    teaching_preferences_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(teaching_preferences_json) AND json_type(teaching_preferences_json) = 'array'),
    presentation_preferences_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(presentation_preferences_json) AND json_type(presentation_preferences_json) = 'array'),
    teaching_pace TEXT CHECK(teaching_pace IS NULL OR teaching_pace IN ('slow', 'standard', 'compact')),
    interaction_frequency TEXT CHECK(interaction_frequency IS NULL OR interaction_frequency IN ('key_points', 'balanced', 'frequent')),
    reinforcement_preferences_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(reinforcement_preferences_json) AND json_type(reinforcement_preferences_json) = 'array'),
    preference_notes TEXT CHECK(preference_notes IS NULL OR length(preference_notes) <= 300),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE student_subject_profiles (
    user_id TEXT NOT NULL REFERENCES users(id),
    subject TEXT NOT NULL,
    level TEXT,
    description TEXT,
    ability_ratings_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(ability_ratings_json) AND json_type(ability_ratings_json) = 'object'),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id, subject)
);

CREATE TABLE course_builder_sessions (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(id),
    phase TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    confirmed_outline_revision INTEGER,
    title TEXT,
    messages_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(messages_json)),
    requirements_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(requirements_json)),
    outline_json TEXT CHECK(outline_json IS NULL OR json_valid(outline_json)),
    designs_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(designs_json)),
    course_id TEXT UNIQUE REFERENCES courses(id),
    task_kind TEXT,
    task_status TEXT,
    task_stage TEXT,
    task_percent REAL NOT NULL DEFAULT 0 CHECK(task_percent BETWEEN 0 AND 100),
    task_error TEXT,
    task_log TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(task_log)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE courses (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(id),
    builder_session_id TEXT UNIQUE REFERENCES course_builder_sessions(id),
    title TEXT NOT NULL,
    subject TEXT NOT NULL,
    stage TEXT,
    source TEXT NOT NULL DEFAULT 'builder',
    requirements_json TEXT NOT NULL CHECK(json_valid(requirements_json)),
    outline_json TEXT NOT NULL CHECK(json_valid(outline_json)),
    outline_revision INTEGER NOT NULL DEFAULT 1,
    locked_at TEXT NOT NULL,
    run_dir TEXT,
    source_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE units (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id),
    outline_unit_key TEXT NOT NULL,
    chapter_key TEXT NOT NULL,
    chapter TEXT NOT NULL,
    title TEXT NOT NULL,
    order_index INTEGER NOT NULL CHECK(order_index >= 0),
    ppt_status TEXT NOT NULL DEFAULT 'not_started',
    script_status TEXT NOT NULL DEFAULT 'not_started',
    ppt_artifact_id TEXT REFERENCES artifacts(id),
    deck_artifact_id TEXT REFERENCES artifacts(id),
    script_artifact_id TEXT REFERENCES artifacts(id),
    slides INTEGER NOT NULL DEFAULT 0 CHECK(slides >= 0),
    est_sec REAL,
    plan_source TEXT,
    ready_at TEXT,
    UNIQUE(course_id, outline_unit_key),
    UNIQUE(course_id, order_index)
);

CREATE TABLE unit_designs (
    unit_id TEXT PRIMARY KEY REFERENCES units(id),
    design_json TEXT NOT NULL CHECK(json_valid(design_json)),
    design_sha256 TEXT NOT NULL,
    locked_at TEXT NOT NULL
);

CREATE TABLE knowledge_points (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT '',
    canonical_key TEXT NOT NULL,
    name TEXT NOT NULL,
    UNIQUE(subject, stage, canonical_key)
);

CREATE TABLE unit_knowledge_points (
    unit_id TEXT NOT NULL REFERENCES units(id),
    knowledge_point_id TEXT NOT NULL REFERENCES knowledge_points(id),
    role TEXT NOT NULL CHECK(role IN ('taught', 'prerequisite')),
    PRIMARY KEY(unit_id, knowledge_point_id, role)
);

CREATE TABLE profile_snapshots (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    unit_id TEXT NOT NULL REFERENCES units(id),
    design_sha256 TEXT NOT NULL,
    request_received_at TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    profile_revision INTEGER NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    sources_json TEXT NOT NULL CHECK(json_valid(sources_json)),
    selection_policy_json TEXT NOT NULL CHECK(json_valid(selection_policy_json))
);

CREATE TABLE unit_ppt_jobs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    course_id TEXT NOT NULL REFERENCES courses(id),
    unit_id TEXT NOT NULL REFERENCES units(id),
    snapshot_id TEXT NOT NULL REFERENCES profile_snapshots(id),
    attempt_no INTEGER NOT NULL CHECK(attempt_no >= 1),
    retry_of_job_id TEXT REFERENCES unit_ppt_jobs(id),
    retry_target TEXT NOT NULL DEFAULT 'initial'
        CHECK(retry_target IN ('initial', 'ppt', 'script')),
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    stage_label TEXT,
    percent REAL NOT NULL DEFAULT 0 CHECK(percent BETWEEN 0 AND 100),
    ppt_artifact_id TEXT REFERENCES artifacts(id),
    mode TEXT,
    degraded INTEGER NOT NULL DEFAULT 0 CHECK(degraded IN (0, 1)),
    warnings_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(warnings_json)),
    log_tail TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(log_tail)),
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    elapsed_sec REAL,
    UNIQUE(unit_id, attempt_no)
);

CREATE TABLE artifacts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    course_id TEXT NOT NULL REFERENCES courses(id),
    unit_id TEXT REFERENCES units(id),
    job_id TEXT REFERENCES unit_ppt_jobs(id),
    session_id TEXT REFERENCES sessions(id),
    kind TEXT NOT NULL,
    storage_key TEXT NOT NULL UNIQUE,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('staging', 'ready', 'quarantined')),
    created_at TEXT NOT NULL
);

CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    unit_id TEXT NOT NULL REFERENCES units(id),
    is_primary INTEGER NOT NULL DEFAULT 1 CHECK(is_primary IN (0, 1)),
    status TEXT NOT NULL CHECK(status IN ('active', 'paused', 'ended')),
    end_reason TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    elapsed_sec REAL NOT NULL DEFAULT 0 CHECK(elapsed_sec >= 0),
    position_slide INTEGER NOT NULL DEFAULT 0,
    position_unit INTEGER NOT NULL DEFAULT 0,
    checkpoint_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(checkpoint_json)),
    ppt_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    script_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    last_event_seq INTEGER NOT NULL DEFAULT 0,
    replay_status TEXT NOT NULL DEFAULT 'not_started',
    replay_error TEXT,
    replay_last_event_seq INTEGER,
    CHECK(status != 'ended' OR
          (end_reason IS NOT NULL AND end_reason = 'natural_completion'))
);

CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    event_seq INTEGER NOT NULL CHECK(event_seq >= 1),
    client_message_id TEXT,
    kind TEXT NOT NULL,
    ts TEXT NOT NULL,
    offset_ms INTEGER NOT NULL CHECK(offset_ms >= 0),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    replay_visible INTEGER NOT NULL DEFAULT 1 CHECK(replay_visible IN (0, 1)),
    UNIQUE(session_id, event_seq),
    UNIQUE(session_id, client_message_id)
);

CREATE TABLE progress (
    user_id TEXT NOT NULL REFERENCES users(id),
    unit_id TEXT NOT NULL REFERENCES units(id),
    session_id TEXT REFERENCES sessions(id),
    learning_status TEXT NOT NULL DEFAULT 'not_started'
        CHECK(learning_status IN ('not_started', 'in_progress', 'completed')),
    percent REAL NOT NULL DEFAULT 0 CHECK(percent BETWEEN 0 AND 100),
    last_slide INTEGER NOT NULL DEFAULT 0,
    last_unit INTEGER NOT NULL DEFAULT 0,
    study_sec REAL NOT NULL DEFAULT 0 CHECK(study_sec >= 0),
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id, unit_id),
    CHECK(learning_status != 'completed' OR completed_at IS NOT NULL)
);

CREATE TABLE classroom_reports (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'ready', 'failed')),
    profile_sync_status TEXT NOT NULL DEFAULT 'pending'
        CHECK(profile_sync_status IN ('pending', 'applied', 'failed')),
    source_last_event_seq INTEGER NOT NULL,
    report_json TEXT CHECK(report_json IS NULL OR json_valid(report_json)),
    statistics_json TEXT CHECK(statistics_json IS NULL OR json_valid(statistics_json)),
    error TEXT,
    profile_sync_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE learning_records (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    course_id TEXT NOT NULL REFERENCES courses(id),
    unit_id TEXT NOT NULL REFERENCES units(id),
    session_id TEXT NOT NULL REFERENCES sessions(id),
    report_id TEXT REFERENCES classroom_reports(id),
    kind TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK(json_valid(content_json)),
    source_event_seqs_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(source_event_seqs_json)),
    source_key TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, source_key)
);

CREATE TABLE learning_record_knowledge_points (
    record_id TEXT NOT NULL REFERENCES learning_records(id),
    knowledge_point_id TEXT NOT NULL REFERENCES knowledge_points(id),
    PRIMARY KEY(record_id, knowledge_point_id)
);

CREATE TABLE learning_stats (
    user_id TEXT NOT NULL REFERENCES users(id),
    scope_type TEXT NOT NULL CHECK(scope_type IN ('global', 'subject', 'knowledge_point')),
    scope_key TEXT NOT NULL,
    study_sec REAL NOT NULL DEFAULT 0 CHECK(study_sec >= 0),
    participated_units INTEGER NOT NULL DEFAULT 0 CHECK(participated_units >= 0),
    completed_units INTEGER NOT NULL DEFAULT 0 CHECK(completed_units >= 0),
    qa_count INTEGER NOT NULL DEFAULT 0 CHECK(qa_count >= 0),
    rephrase_count INTEGER NOT NULL DEFAULT 0 CHECK(rephrase_count >= 0),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id, scope_type, scope_key)
);

CREATE TABLE session_stat_contributions (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    contribution_json TEXT NOT NULL CHECK(json_valid(contribution_json)),
    applied_at TEXT NOT NULL
);

CREATE TABLE learning_summaries (
    user_id TEXT NOT NULL REFERENCES users(id),
    scope_type TEXT NOT NULL CHECK(scope_type IN ('global', 'subject', 'knowledge_point')),
    scope_key TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    sources_json TEXT NOT NULL CHECK(json_valid(sources_json)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id, scope_type, scope_key)
);

CREATE TABLE api_idempotency_keys (
    user_id TEXT NOT NULL REFERENCES users(id),
    operation TEXT NOT NULL,
    key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('processing', 'done')),
    resource_id TEXT,
    http_status INTEGER,
    response_json TEXT CHECK(response_json IS NULL OR json_valid(response_json)),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY(user_id, operation, key)
);

CREATE INDEX idx_auth_sessions_user ON auth_sessions(user_id, expires_at);
CREATE INDEX idx_courses_owner ON courses(owner_user_id, created_at, id);
CREATE INDEX idx_builder_owner ON course_builder_sessions(owner_user_id, updated_at);
CREATE INDEX idx_units_course ON units(course_id, order_index);
CREATE INDEX idx_unit_kp_reverse ON unit_knowledge_points(knowledge_point_id, unit_id);
CREATE INDEX idx_snapshots_unit ON profile_snapshots(unit_id, request_received_at);
CREATE INDEX idx_jobs_queue ON unit_ppt_jobs(status, created_at);
CREATE INDEX idx_jobs_owner ON unit_ppt_jobs(user_id, created_at);
CREATE UNIQUE INDEX uq_jobs_active_unit ON unit_ppt_jobs(unit_id)
    WHERE status IN ('queued', 'running');
CREATE UNIQUE INDEX uq_single_running_job ON unit_ppt_jobs((1))
    WHERE status = 'running';
CREATE UNIQUE INDEX uq_sessions_primary ON sessions(user_id, unit_id)
    WHERE is_primary = 1;
CREATE INDEX idx_events_replay_time ON events(session_id, offset_ms, event_seq);
CREATE INDEX idx_reports_owner ON classroom_reports(user_id, created_at);
CREATE INDEX idx_records_owner_time ON learning_records(user_id, occurred_at, id);
CREATE INDEX idx_record_kp_reverse
    ON learning_record_knowledge_points(knowledge_point_id, record_id);
CREATE INDEX idx_artifacts_unit ON artifacts(unit_id, kind, status);

CREATE TRIGGER protect_course_plan
BEFORE UPDATE OF outline_json, requirements_json, outline_revision, locked_at ON courses
BEGIN
    SELECT RAISE(ABORT, 'course plan is locked');
END;

CREATE TRIGGER protect_unit_design
BEFORE UPDATE ON unit_designs
BEGIN
    SELECT RAISE(ABORT, 'unit design is locked');
END;

CREATE TRIGGER protect_unit_structure
BEFORE UPDATE OF course_id, outline_unit_key, chapter_key, chapter, title, order_index ON units
BEGIN
    SELECT RAISE(ABORT, 'unit structure is locked');
END;

CREATE TRIGGER protect_profile_snapshot
BEFORE UPDATE ON profile_snapshots
BEGIN
    SELECT RAISE(ABORT, 'profile snapshot is immutable');
END;
~~~

DDL 中对 JSON 使用 json_valid，需要部署环境的 SQLite 支持 JSON 函数；安装自检应验证，不满足时明确报错。状态枚举的完整转移还须由服务层校验，不能把“字段存在”当成“允许任意跳转”。固定方案触发器不妨碍准备状态更新，但旧 upsert 不能继续每次都重写标题等锁定列，需改成精确更新。

events 的客户端去重键只用于一条入站受理事件；派生的回答和页面事件不重复填写该 client_message_id，可在 payload 内用 causation_id 关联。否则一个问题生成多个事件会误触唯一约束。

## 7. 画像筛选的 SQLite 实现

### 7.1 资料形成

课堂正常完成后：

1. 根据实际 events 形成报告，标记本次实际涉及的知识点及对应证据序号。
2. 将关键问题、困难和反馈提取到 learning_records，建立 learning_record_knowledge_points。
3. 根据真实课堂增量更新 learning_stats，生成有来源的 learning_summaries。
4. 不把“在大纲前面”或“观看完成”直接写成某知识已掌握。

### 7.2 查询示例

下例仅展示当前学生、本小节教授及前置知识相关的候选记录。命名参数必须绑定，不能把学生输入拼接进 SQL：

~~~sql
WITH target_points AS (
    SELECT knowledge_point_id
    FROM unit_knowledge_points
    WHERE unit_id = :unit_id
)
SELECT r.id, r.kind, r.content_json, r.session_id, r.report_id,
       r.source_event_seqs_json, r.occurred_at
FROM learning_records AS r
WHERE r.user_id = :user_id
  AND EXISTS (
      SELECT 1
      FROM learning_record_knowledge_points AS rk
      JOIN target_points AS tp ON tp.knowledge_point_id = rk.knowledge_point_id
      WHERE rk.record_id = r.id
  )
ORDER BY CASE WHEN r.kind IN ('difficulty', 'question') THEN 0 ELSE 1 END,
         r.occurred_at DESC, r.id DESC
LIMIT :candidate_limit;
~~~

这里直接以当前登录账号和已校验的小节 ID 绑定参数。跨课程记录可以命中，但其他学生不能命中。尚未归类的记录不会因为“看起来像同一主题”自动混进来；后续统一词表与映射需补齐，不用向量搜索冒充当前能力。

后端再读取相关学科基础、偏好、目标知识点统计和有来源摘要，合并相同问题并裁剪输入。初始技术建议同 API 文档：最多 10 条记录、3 组报告相关摘录、合计 6000 个 Unicode 字符，包含基本资料；参数可配置并记录到 selection_policy_json。候选条数可以大于最终条数，但不能无限查询。

统计查询以 global、当前 subject 和 target_points 对应的 knowledge_point scope 为主。全局统计只取必要的少量总量，不用全局学习时长推断本课掌握程度；同一记录关联多个知识点时仍只选一次。没有足够相关记录时不使用其他学生或无关课程补满数量。

### 7.3 快照事务

使用短的 BEGIN IMMEDIATE 事务：先检查幂等结果与该节已有任务，再读取固定方案和当前已提交画像，形成有预算的材料，插入 profile_snapshots、unit_ppt_jobs 并更新 units 准备状态，最后提交。事务内不调用模型、不下载图片、不读写大批文件。

BEGIN IMMEDIATE 是单机 SQLite 的初版并发选择，用来防止“检查无任务后两个请求各插一份”；唯一索引仍作为兜底。锁竞争时短暂等待或返回可恢复错误，不在数据库锁内做无限重试。

若将来筛选和摘要整理需要耗时模型调用，应先捕获一致的数据版本，再在锁外整理，不能把画像读取推迟到排队结束；当前版本只做确定性查询和文本整理。

## 8. 关键事务、约束与失败恢复

### 8.1 保存课程方案

- 模型生成在事务外进行，逐课设计先放建课草稿，不提前发布为可修改的最终设计。
- 发布前验证大纲非空、章节小节 ID 唯一、课时有效、全部小节都有可用设计，记录设计 hash。
- 在短事务中一次性写入 courses、units、unit_designs 和知识点关联，更新 builder.phase=ready 及 course_id。
- builder_session_id 的唯一性和幂等记录共同防止重复课程。
- 不在提交后自动创建 PPT 任务；导出供流水线使用的文件失败需要明确标记并重试导出，不能改写已确认课程。

### 8.2 手动准备与文件发布

- 同一小节 queued/running 唯一；初版所有小节任务只允许一个 running，其他 queued。
- 文件先写入 storage 下独立任务临时目录，成功校验后在同一文件系统重命名发布，再用数据库事务登记 artifacts.ready 与小节引用。
- 文件与 SQLite 无法共享同一个原子事务。若重命名成功但数据库提交失败，留下孤立文件待对账；若文件丢失但库指向 ready，重新校验时标记不可用，不允许开课。
- 每个任务保留 manifest 或等价清单，启动对账区分 staging、孤立文件和完整产物。目录整理不能删掉学生已用资源。
- PPT 成功即保存其文件和任务引用；脚本失败保留它。脚本重试引用同一快照，PPT 失败的新尝试创建新快照。
- succeeded 必须满足 PPT、deck、script 三份 ready 产物对应同一教学设计和画像快照。文件存在、进程退出 0 或有简版 PPT 均不单独构成整节就绪。

### 8.3 开始与继续课堂

- 先验证用户归属、资源完整和 progress 状态，再按当前主课堂唯一索引创建或复用 sessions。
- 新课堂在同一事务写 progress.in_progress；有未完成主课堂时复用，已 completed 时只返回回放入口。
- 运行器每次检查点保存完整必要状态；断开写 paused，不写 completed。
- 事件序号在持有该课堂写权的运行器中分配，并与 sessions.last_event_seq、检查点在短事务中衔接。同一会话不同时启动两个运行器。
- 需要回放的内容先持久化再推送。无法持久化时暂停并提示，不能继续讲完整堂课却没有记录。

### 8.4 正常完成、报告和画像

正常讲完的完成事务：

1. 保存最后一段实际事件和位置。
2. 标记 sessions.ended、end_reason=natural_completion 及 ended_at。
3. 更新 progress.completed 与 completed_at，不只更新 percent。
4. 按 session_id 唯一约束登记 queued 报告，并标记 replay.building。
5. 提交后后台分别生成报告及整理回放，不创建后续小节 PPT 任务。

报告模型失败只更新报告任务状态，不回退学习完成状态。生成报告以 source_last_event_seq 固定事件范围；它不能读取其他学生记录或把未执行的脚本段写成已经讲过。

画像回写事务：根据 report_id 和稳定 source_key 写入学习记录与知识点关联，读取 session_stat_contributions，对比旧贡献后将差额写入 learning_stats，最后把 profile_sync_status 标为 applied。部分失败回滚事务，后续重试只补失败阶段。摘要可在此后异步整理，失败保留旧摘要并记录诊断，不阻塞原始学习记录的查询，也不能借摘要失败重复累计统计。

### 8.5 统计口径的技术草案

- study_sec 取实际有效教学/互动播放区间，暂停和回放不计入；同一课堂多次继续的区间合并，不把“连接时长”当学习时长。
- qa_count 统计被实际受理的独立学生问题，client_message_id 去重；是否收到答案可另存记录，不重复算为另一个问题。
- rephrase_count 统计实际执行的重讲分支。
- participated_units、completed_units 是不同小节的参与和完成数，继续同一课堂不增加小节数。
- session_stat_contributions 保存按 global/subject/knowledge_point 分解的贡献；跨知识点汇总可能重叠，全局时长不能直接相加各知识点时长。
- 统计允许按检查点增量更新；正常下课回写根据最终贡献补差量。重复完成通知的最终差量为 0。

这些是便于实施的初始口径，需结合需求待确认项定案。尚无练习数据时不增加“正确率”“掌握分”等看似精确但没有来源的指标。

### 8.6 回放完整性

只有该场实际事件、资源引用和必要媒体检查完成，才将 replay_status 置为 ready，并保存 replay_last_event_seq 作为归档截止。后续读取只到该截止序号，不把报告处理通知追加成新的授课。

回放按事件顺序还原，不调用授课引擎生成新内容。时间定位可以从最近的状态检查点向前折叠；实现阶段可增加检查点表或索引，但本版不要求单独引入时序数据库。事件全文和媒体不能裁剪为最近 500 条或随意从缓存删除。

## 9. 数据库运行与文件目录建议

~~~text
backend/
  data/
    mat.sqlite
  storage/
    courses/<course_id>/exports/
    preparation/<job_id>/
    lessons/<unit_id>/
    classrooms/<session_id>/
~~~

目录是设计建议，不是本次迁移结果。SQLite 连接开启 foreign_keys，并采用 WAL；设置有限 busy_timeout。每个请求/任务独占连接，长模型调用期间不保持写事务，后台完成后短事务回写。

运行库、WAL/SHM、会话令牌、课程文件、媒体及本地配置均不入 Git。备份使用 SQLite backup API 或等价的一致性备份，再对照 artifacts 清单保存教学文件；直接复制正在写入的 mat.sqlite 而忽略 WAL 不能当成可靠备份。恢复后校验数据库完整性、外键和文件 hash。

本版不提供删除课程的产品契约，因此默认保留学习记录、报告和回放。后续设计删除与保留策略前，不通过外键级联删除教学历史。

## 10. 从现有版本迁移

本项目已有学生进度与生成产物，迁移按“只加不删”实施，不 DROP 旧表、不重建清空旧库、不自动合并或猜测数据所属账号。

1. **盘点与备份**：记录当前 schema_version、各表行数、旧路径与已有文件清单，备份数据库及教学文件；与目录迁移分开验证。
2. **追加账号和辅助表**：新增 users、auth_sessions、画像、快照、知识点、报告、学习资料等表。
3. **扩展已有表**：通过有版本检查的 ALTER TABLE 添加归属、revision、状态与引用等字段；旧行先允许为空，不能给全部旧课程填某个自动创建的学生。
4. **明确旧档案归属**：由开发者或数据所有者确认 profiles 与新账号的对应关系。旧课程可能被多个本地档案访问，不能仅按第一条进度记录判为私人课程；未确认归属的资料保持保留、暂不向新账号暴露。
5. **补回方案与产物**：按现有 outline.json、unit_design_*.json、03_unit_*.result.md 及 manifest 等导入可确认的内容，保留既有 ID。缺少固定设计时标记待处理，不虚构补成已经确认的设计。
6. **映射课堂历史**：旧 ended 不一定是自然讲完，percent=100 也不能证明完成；保留原状态和原事件，无法可靠判定的历史标记待核对。有明确归属后，选定唯一主课堂，其他保留为旧历史，不删除来凑唯一约束。
7. **适配旧 progress 键**：旧主键为 profile_id + unit_id；增量增加 user_id 并为已确认行建立条件唯一索引。新服务通过适配层按 user_id 访问，不要求重建旧表来换主键。
8. **适配旧字段**：旧 events.payload 与新 payload_json、旧绝对 pptx_path 与 artifacts 通过迁移适配读取；不因改字段名把已有数据视为空。旧截短文本和已裁剪事件无法从脚本可靠补回，回放完整性标为 unavailable/failed 并说明原因。
9. **检查约束后启用新流程**：先修正重复/未归属的数据，再建立对已确认数据有效的唯一索引及保护逻辑。不能给旧 ended 原样加新 CHECK 导致整体迁移失败。
10. **按版本发布**：沿用 meta.schema_version 机制，将账号、方案、准备、课堂与学习资料拆成递增迁移。每次检查迁移幂等、旧数据行数、外键、归属与文件可用性。

附带 DDL 的 NOT NULL、主键和触发器表达新库目标。老库通过可空追加字段、条件索引和精确更新逐步达到相同业务规则，不强行套用整段新库 SQL。

目录迁移时，数据库中的历史 run_dir、source_path、pptx_path 和 JSON 内的绝对引用需要逐项检查。对旧路径做可追溯映射或导入 artifacts，不依赖无边界的字符串全量替换。完成验证之前保留旧文件与备份。

## 11. 设计验收检查

| 场景 | 数据层应满足的结果 |
| --- | --- |
| 注册相同邮箱 | 规范化唯一性约束阻止第二个账号 |
| 退出或登录过期 | auth_sessions 不再认证该令牌；密码和令牌原文不出响应 |
| 账号 A 请求 B 的课程或文件 | 归属查询返回无权访问，不仅在页面上隐藏入口 |
| 确认课程 | 大纲与全部设计配套保存，无 unit_ppt_jobs |
| 修改已确认方案 | 接口和数据保护阻止改写固定大纲、结构及设计 |
| 双击生成同一小节 | 仅一条活动任务与其固定画像快照 |
| 排队期间画像更新 | 本次快照不变，之后新请求才使用新资料 |
| PPT 失败后点击重试 | 新尝试、新快照，旧尝试仍可追溯 |
| PPT 成功、脚本失败后重试 | 成功 PPT 与原快照保留，只补脚本 |
| 图片或脚本文件损坏 | 资源校验阻止将整节视为可上课 |
| 中途离开再进入 | 复用同一主课堂和检查点，不新增完成贡献 |
| 正常完成 | 明确 natural_completion、学习完成、唯一报告，未创建下一课任务 |
| 报告回写重试 | 学习资料和统计不重复，applied 只在事务成功后设置 |
| 学生有多门相关课程 | SQLite 仅按同一学生及相关知识点筛选，输入有预算 |
| 观看回放 | 无新授课、问答、完成或报告写入，原进度不变 |
| 升级旧库 | 旧行、归属待确认资料和教学文件保留，迁移可重复执行 |

## 12. 待明确项

画像补充文本的长度、知识点词表及维护方式、记录保留和学生纠错流程、统计最终口径、报告或画像更新失败提示、简版资源是否允许开课、原课堂长暂停的回放处理、课程删除及旧档案归属映射仍需后续确认。初始问卷及五组学习偏好按需求 05，基础与能力程度仅记录学生自述。模型服务商是否按学生隔离也需单独决定；本文不将现有全局服务商配置直接复制为所有学生可修改的配置。
