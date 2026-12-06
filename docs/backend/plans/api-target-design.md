# 后端 API 接口设计（规划快照）

> 路径迁移说明：本文保留原需求／阶段设计的业务含义；当前源码入口、启动命令和运行目录见[迁移索引](../migration-guide.md)。实现范围以现行 API 和数据库文档为准。

> 保存于 2026-11-22 的完整目标设计，保留课程、PPT、课堂、报告和回放的讨论资料。本文不是当前实现清单；账号与档案的现行契约见[主文档](../01-api-design.md)，后续开发还需对照最新需求重新确认。

## 文档信息

- 版本：0.5
- 更新日期：2026-11-22
- 状态：整体目标接口设计；账号 A01～A05、画像 P01～P02 和健康检查已在 backend/ 实现，其余仍为规划。
- 技术方向：统一 FastAPI 后端、SQLite、本地教学文件；前端代码后续统一到 frontend/。
- 配套文档：[数据库设计](database-target-design.md)。
- 需求依据：[账号与画像](../../requirement/01-student-account-and-profile.md)、[课程生成与管理](../../requirement/02-course-generation-and-management.md)、[课件与脚本生成](../../requirement/03-courseware-and-script-generation.md)、[课堂授课与互动](../../requirement/04-classroom-teaching-and-interaction.md)。

本文约定前端需要调用的业务接口及后台处理边界。本阶段新增独立 backend/，已完成注册、登录、退出、问卷与基本资料编辑；frontend/ 的账号链路已调用真实接口。PPT-Agent、TeachingFlow、PromptTemplate 尚未迁移或接入，课程、课堂、学习记录和画像生成筛选仍待实施。运行与测试见 [backend README](../../../backend/README.md)。

## 1. 业务边界与调用关系

### 1.1 本版固定规则

1. 只有学生角色；邮箱和密码直接注册，不发送邮箱验证码。
2. 注册成功自动登录；登录保持 7 天，退出立即失效；画像可以跳过或只填写一部分。
3. 建课时完成课程大纲和全部小节教学设计，最终确认后固定，不生成任何小节 PPT。
4. 第一节和后续各节 PPT 全部手动触发。一次准备先生成 PPT，再解析实际 PPT 并生成匹配的授课脚本。
5. 生成输入为固定教学设计和点击生成时的相关画像快照。SQLite 按学生及相关知识点筛选资料，不引入向量检索。
6. 正常下课生成报告、更新画像，不自动准备下一节；暂停和中断保留未完成进度。
7. 本版不提供成功 PPT 的重新生成、主动覆盖或重新上课。准备就绪后，入口依次为开始上课、继续上课、回放。
8. 回放还原实际课堂，不能新提问、重新生成回答或重复累计课堂完成记录。

### 1.2 前后端和内部模块

~~~mermaid
sequenceDiagram
    participant F as frontend 学生端
    participant A as FastAPI 业务接口
    participant D as SQLite 与教学文件
    participant T as TeachingFlow
    participant P as PPT-Agent
    participant C as 课堂引擎
    F->>A: 登录、维护画像、对话建课
    A->>T: 整理课程大纲和各节教学设计
    T-->>A: 课程方案
    A->>D: 固定方案并保存课程
    F->>A: 手动生成指定小节
    A->>D: 读取设计、筛选画像、保存快照与任务
    A-->>F: 202 与任务编号
    A->>P: 固定教学设计与画像快照
    P-->>A: PPTX 及制作产物
    A->>C: 解析 PPT 并生成授课脚本
    A->>D: 登记准备结果与文件
    F->>A: 开始或继续上课
    F<<->>C: 经 FastAPI WebSocket 进行实时课堂
    C->>D: 实际事件、进度、完成状态
    A->>D: 正常下课报告及画像更新
    F->>A: 读取报告或只读回放
~~~

PPT-Agent、TeachingFlow 和 PromptTemplate 是后端内部能力，不要求前端分别连接它们。耗时生成通过持久化任务和后台执行承接；本版先按单机、一个课堂运行服务设计，不宣称支持多进程共享运行器。

## 2. 通用约定

### 2.1 路径、字段与响应

| 项目 | 约定 |
| --- | --- |
| HTTP 前缀 | /api/v1；健康检查保留 /api/health |
| 实时课堂 | /ws/classroom/{session_id} |
| 数据格式 | JSON，UTF-8，字段使用 snake_case |
| 标识 | 业务 ID 为不透明字符串，前端不解析其含义 |
| 时间 | UTC ISO 8601，例如 2026-11-21T08:00:00Z；页面按用户时区展示 |
| 索引 | 课件页码、页内讲解段从 0 开始；展示时可转换为第 1 页 |
| 空值 | 可选标量使用 null，列表使用 []；未知学习情况不能填成已掌握 |
| 成功 | 直接返回资源对象，不套 code/data 双层结构；列表返回 items、next_cursor |
| 分页 | cursor 为不透明字符串；limit 默认 20、最大 100；回放事件默认 200、最大 1000 |
| 文件 | 返回有权限校验的相对 URL，不返回服务器绝对路径 |

错误响应延续当前 FastAPI 的基本形状，增加可选的字段错误：

~~~json
{
  "ok": false,
  "code": "invalid",
  "message": "两次密码不一致",
  "field_errors": {"password_confirm": ["请与密码保持一致"]}
}
~~~

| HTTP 状态 | 主要含义 |
| --- | --- |
| 200 / 201 | 查询或操作成功 / 创建成功 |
| 202 | 异步任务已受理，不表示产物已经可用 |
| 204 | 操作成功且无响应体，例如退出登录 |
| 400 / 422 | 业务输入不成立 / 字段格式不合法 |
| 401 | 未登录、会话失效或登录凭据不正确 |
| 403 | CSRF 或来源校验失败 |
| 404 | 对象不存在或不属于当前账号；不泄露其他学生的资源是否存在 |
| 409 | 状态冲突，例如大纲已锁定、资源未就绪或课程已学完 |
| 429 | 请求频率超过限制 |
| 503 | 所需能力暂时不可用 |

异常详情及堆栈只写服务端日志，对外不回显密钥、数据库内容或本地文件路径。

### 2.2 登录态与权限：本设计采用的技术草案

采用服务端登录会话与 HttpOnly Cookie，避免同时维护两套认证方案：

- Cookie 名称 mat_session；有效期固定为成功注册或登录后的 7 天，不因访问而滚动延长。
- 浏览器关闭后 Cookie 仍保留；生产 HTTPS 使用 Secure，设置 HttpOnly、SameSite=Lax、Path=/。
- SQLite 仅存会话令牌哈希；退出时撤销该会话并清除 Cookie。密码使用带独立盐的 scrypt 哈希，参数与格式由实现统一维护。
- 前端请求携带 Cookie；开发时通过 frontend 的代理访问 /api 和 /ws，部署时建议同源。跨源配置需明确来源和凭据，不使用任意来源。
- 登录后由后端会话确定 user_id。请求不接受 user_id 或 profile_id 来指定所操作的学生。
- 所有课程、生成任务、学习记录、报告、回放和文件访问都校验当前账号归属；WebSocket 握手也需要认证和 Origin 校验。

为写操作提供 CSRF 引导接口：签名的双提交令牌通过 Cookie 与 X-CSRF-Token 同时验证，并验证请求来源。签名密钥放在服务端配置，不放 SQLite 或前端代码。登录前的注册和登录也要校验，不能只保护登录后的写操作。

以上会话、密码哈希、CSRF 与来源校验已在账号阶段实现；课程和课堂资源权限仍需随模块接入。前端原 Django 路径、验证码及 sessionStorage 双 Token 代码已移除，改为同源 Cookie 请求。

### 2.3 幂等、并发与异步任务

- 建课消息、确认需求、确认大纲、初次生成和失败重试请求携带 Idempotency-Key。相同账号、操作、键和请求体返回原结果；键相同但请求体不同返回 409 idempotency_conflict。
- 不同幂等键重复触发同一小节，仍要依据数据库中的运行任务和成功产物去重，不能只靠前端禁用按钮。
- 建课会话使用 revision 做乐观并发校验；生成、修改或确认的请求必须带 expected_revision。旧页面的请求返回 409 stale_revision。
- 幂等重试复用原任务及其画像快照。已失败后，学生另行点击“重试生成”使用新的幂等键，构成新的尝试。
- 模型调用、PPT 渲染和脚本生成在事务外执行；快照、任务登记和状态变更使用短事务，不能长时间占用 SQLite 写锁。
- 第一版课件任务采用单执行槽，可排队；排队中的任务已经有固定画像快照。服务重启后将遗留 queued/running 任务标记 interrupted，提供明确重试，不声称无损续跑。
- HTTP 轮询只读持久化状态，不扫描整个产物目录，也不因 GET 请求推进生成。

## 3. 状态与前端入口

### 3.1 建课状态

~~~text
clarifying
  → confirming_requirements
  → generating_outline
  → editing_outline
  → generating_course
  → ready
~~~

拒绝需求确认回到 clarifying；大纲生成失败回到 confirming_requirements；设计生成失败保留大纲与已有草稿，回到 editing_outline 并显示 task.status=failed。最终课程及全部固定设计发布完成才进入 ready；ready 后不能通过消息或确认接口再次修改。

### 3.2 小节的三组独立状态

| 字段 | 枚举与含义 |
| --- | --- |
| preparation.ppt_status | not_started、queued、running、ready、failed、interrupted |
| preparation.script_status | 同上；PPT 未成功时保持 not_started |
| learning.status | not_started、in_progress、completed |
| report.status | not_started、queued、running、ready、failed |
| report.profile_sync_status | not_started、pending、applied、failed |
| replay.status | not_started、building、ready、failed |

prepared 只有在 PPT、解析后的课件和匹配脚本均校验成功时才成立；任务不能在 PPT 写完时就提前 succeeded。报告或回放仍在准备时，学习已经完成这个事实不回退。

| 条件 | primary_action |
| --- | --- |
| 未发起准备 | generate |
| 准备任务排队或运行 | view_preparation |
| 准备失败或中断 | retry_preparation |
| 资源完整、未开始学习 | start |
| 资源完整、学习未完成 | continue |
| 已完成、回放就绪 | replay |
| 已完成、回放构建中 | view_replay_preparation |
| 已完成、回放失败 | view_replay_error |

回放失败或尚未就绪时不伪装成可播放，更不能退回“开始上课”。生成成功后不返回 regenerate 或 restart 操作。

## 4. 账号接口

以下路径均在 /api/v1 下。CSRF 引导、注册和登录无需已有登录态，其余需要。

| 编号 | 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- | --- |
| A01 | GET /auth/csrf | 无 | 200，csrf_token，并设置签名 CSRF Cookie；Cache-Control: no-store |
| A02 | POST /auth/register | email、password、password_confirm | 201，创建账号和 7 天登录会话，返回 user、expires_at、csrf_token、profile_onboarding_required=true |
| A03 | POST /auth/login | email、password | 200，设置登录 Cookie，返回 user、expires_at、csrf_token |
| A04 | POST /auth/logout | 空对象 | 204，撤销当前会话并清除 Cookie；重复退出不报业务错误 |
| A05 | GET /auth/me | 无 | 200，当前 user、expires_at |

~~~json
{
  "email": "student@example.com",
  "password": "example-password",
  "password_confirm": "example-password"
}
~~~

邮箱必填且格式正确，密码 8～64 字符，不强制字符组合；确认密码仅校验。本文草案按邮箱首尾去空白、统一小写做唯一性比较，最终产品口径见待确认项。重复邮箱返回 409 email_exists；错误邮箱或密码统一返回 401 invalid_credentials。不提供验证码、密码找回、第三方登录或 refresh-token 接口。

注册后前端进入可跳过的画像引导，再到生成课堂。普通登录进入生成课堂；有合法站内返回目标时由前端返回，并由目标接口再次校验权限。后端不接受任意外部跳转 URL。

## 5. 学生画像与学习资料接口

| 编号 | 方法与路径 | 请求或筛选 | 成功响应 |
| --- | --- | --- | --- |
| P01 | GET /me/profile | 无 | 只读 user_id、基本资料、分科基础、偏好、profile_revision |
| P02 | PATCH /me/profile | expected_revision、修改字段、可选 removed_subjects；X-Expected-User 请求头 | 更新后的画像；不要求填写全部字段 |
| P03 | GET /me/learning-records | course_id、unit_id、knowledge_point_id、cursor、limit，可选 | 当前学生的记录列表，附 report_id、来源及时间 |
| P04 | GET /me/learning-records/{record_id} | 无 | 完整记录及可访问的关联报告、课堂 |
| P05 | GET /me/learning-stats | scope=global/subject/knowledge_point，及对应 scope_key | 时长、参与及完成小节数、提问与重讲等统计 |

P02 示例：

~~~json
{
  "expected_revision": 3,
  "stage": "高中",
  "grade": "高一",
  "teaching_preferences": ["先举例，再讲原理", "过程一步步讲清楚"],
  "presentation_preferences": ["配合示意图、流程图理解"],
  "teaching_pace": "slow",
  "interaction_frequency": "key_points",
  "reinforcement_preferences": ["对比常见错误与正确做法"],
  "preference_notes": "出现新术语时先解释含义",
  "subject_profiles": [
    {
      "subject": "物理",
      "level": "学过一些，但还不熟悉",
      "description": "受力分析需要加强",
      "ability_ratings": {"concepts": 3, "modeling": 1, "experimental_evidence": "not_studied"}
    }
  ]
}
~~~

PATCH 省略的字段不改；显式 null 清空可空字段，空数组清空对应偏好。subject_profiles 按 subject 更新列出的学科，不删除未列出的其他学科。取消勾选已保存科目时，显式提交 removed_subjects 名称数组；同一科目不能在本次请求中同时修改和删除。

P01 返回的 user_id 仅用于识别所读档案。P02 的 X-Expected-User 必须等于会话当前用户，不一致或缺失返回 409 account_changed，避免其他标签页换账号后旧表单误写。它不能指定操作对象，实际归属始终由 HttpOnly Cookie 确定；请求体中的 user_id 等归属字段仍被拒绝。

问卷内容按[需求 05 第 2.2 节](../../requirement/05-my-profile-and-onboarding.md)实现。stage=其他 时允许填写 stage_description，其他学段不保存不适用的阶段说明；年级同样按学段校验。基础等级是学生自述文字，不是测评成绩；五组偏好及说明分别保存，不默认选中。

| 学习偏好字段 | 类型与范围 | 清空规则 |
| --- | --- | --- |
| teaching_preferences | 讲解方式字符串数组，按需求 05 选项校验并去重 | [] 清空此组 |
| presentation_preferences | 课件呈现字符串数组，按需求 05 选项校验并去重 | [] 清空此组 |
| teaching_pace | slow / standard / compact / null | null 清空；不是 TTS 语速 |
| interaction_frequency | key_points / balanced / frequent / null | null 清空；不限制学生主动提问 |
| reinforcement_preferences | 巩固方式字符串数组，按需求 05 选项校验并去重 | [] 清空此组 |
| preference_notes | 字符串，最多 300 个字符，或 null | null 或空字符串清空 |

PATCH 省略上述任一字段时保留原值，更新一个分组不影响其他偏好或分科能力。非法单选值、错误类型与超长说明返回字段错误，不替学生选默认值。GET 对新增多选返回 []、单选和说明缺失返回 null，前端展示未填写；旧资料不推断新增偏好。修改任一组或说明均递增同一 profile_revision，纳入之后生成时的画像快照。补充说明作为学生提供的数据处理，不提升为系统指令。P02 已实现上述规则，引擎接入仍待后续实施。

分科 ability_ratings 为 dimension_code 到程度的映射：整数 1～5 分别表示很弱、较弱、中等、较强、很强；uncertain 表示暂不确定，not_studied 表示尚未接触，null 表示清除该项。省略 ability_ratings 或其中某维度时保留原值，空对象不清空既有维度。GET 返回已保存映射，缺失项由前端展示未填写；旧档案缺少映射时返回空对象。后端按需求 05 的科目维度白名单校验，拒绝越界数字、小数、布尔值、数字字符串和未知维度；自定义科目不接受非空能力映射。来源固定为学生自评，不接受客户端将它标记为系统测评；更新时递增整份画像 revision，并维护分科 updated_at。以上规则已在账号阶段实现。

系统学习记录、报告、统计和摘要由后端维护，P02 不接受这些字段；本版不提供学生手动改统计或掌握结论的接口。无资料返回空列表或未知，不返回虚构正确率。

## 6. 对话建课与课程方案

### 6.1 接口

| 编号 | 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- | --- |
| B01 | POST /course-builder/sessions | message | 201，建课会话；保存首条消息，后台完成本轮理解或追问 |
| B02 | GET /course-builder/sessions/{builder_id} | 无 | 会话、当前需求、大纲草稿、revision、task |
| B03 | POST /course-builder/sessions/{builder_id}/messages | text、expected_revision | 202，本轮处理已受理；clarifying 时补充需求，editing_outline 时按对话修改大纲 |
| B04 | POST /course-builder/sessions/{builder_id}/confirm-requirements | accepted、expected_revision；拒绝时可带 feedback | 接受返回 202 并生成大纲；拒绝返回 200 并继续澄清 |
| B05 | POST /course-builder/sessions/{builder_id}/outline/confirm | expected_revision | 202，按当前展示的大纲编排全部小节教学设计并保存课程 |

B01、B03～B05 返回的 task 统一为 status、stage、percent、error、log_tail。生成内容通过 B02 轮询读取，不把等待模型的整个过程阻塞在 HTTP 请求中。已运行时重复请求返回原任务；不允许并行修改同一会话。

B02 响应示例：

~~~json
{
  "id": "cb_example",
  "phase": "editing_outline",
  "revision": 5,
  "messages": [
    {"id": "msg_1", "role": "user", "text": "我想学习高中物理必修二"}
  ],
  "requirements": {
    "subject": "物理",
    "stage": "高中",
    "goal": "理解基本概念并完成典型题",
    "weeks": 6,
    "hours_per_week": 3
  },
  "outline": {
    "course_title": "高中物理必修二",
    "chapters": [
      {
        "id": "ch_1",
        "title": "圆周运动",
        "units": [
          {"id": "u_1", "title": "向心力", "hours": 1, "knowledge_points": ["向心力", "受力分析"]}
        ]
      }
    ]
  },
  "task": {"status": "succeeded", "stage": "大纲已生成", "percent": 100, "error": null, "log_tail": []},
  "course_id": null
}
~~~

### 6.2 确认和锁定

- 以 expected_revision 对应的当前大纲为准，不接受确认请求悄悄携带另一份未展示的大纲。
- B03 在大纲确认前可以更新草稿；学生仍需明确确认，不将沉默或刷新视为确认。
- 确认后内部逐节生成教学设计，不要求学生再次逐份确认。
- 全部设计与最终大纲对应、完成校验后，发布课程和小节，标记方案 locked，B02 返回 phase=ready、course_id。
- 只有草稿设计时不能把课程宣告为最终可用；失败保留草稿及错误，可重试未完成的设计编排。
- ready 后再次确认同一会话返回已有 course_id，不新增课程。继续修改或提交消息返回 409 outline_locked。
- 本阶段不创建 unit_ppt_jobs、不调用 PPT-Agent、不生成授课脚本。

课程大纲与固定设计以 SQLite 为业务真源；Markdown、YAML 和供现有流水线使用的文件是导出材料，内容必须与锁定版本对应，不能形成两份可独立修改的方案。

## 7. 课程列表、详情与资源

| 编号 | 方法与路径 | 请求或筛选 | 成功响应 |
| --- | --- | --- | --- |
| C01 | GET /courses | cursor、limit | 当前学生的课程，包括尚无 PPT 的已保存课程 |
| C02 | GET /courses/{course_id} | 无 | 课程信息、locked 大纲、小节状态及 primary_action |
| C03 | GET /courses/{course_id}/ppt-plan | 无 | 各节准备状态；可附第一个尚无 PPT 的 next_unit_id，仅作手动建议 |
| U01 | GET /units/{unit_id} | 无 | 单节准备状态、学习状态、当前课堂、报告、回放状态及入口 |
| U02 | GET /units/{unit_id}/outline | 无 | PPT 已解析后提供页与讲解段导航；不是整门课大纲 |
| F01 | GET /artifacts/{artifact_id}/content | 可带 Range | 鉴权后的 PPTX、deck.json、脚本、图片或音频内容 |

U01 的目标返回形状：

~~~json
{
  "id": "unit_example",
  "course_id": "course_example",
  "title": "向心力",
  "preparation": {
    "ppt_status": "ready",
    "script_status": "ready",
    "job_id": "up_example",
    "snapshot_id": "ps_example",
    "artifact_ids": {"pptx": "af_ppt", "deck": "af_deck", "script": "af_plan"},
    "degraded": false,
    "warnings": []
  },
  "learning": {"status": "not_started", "session_id": null, "percent": 0},
  "report": {"id": null, "status": "not_started", "profile_sync_status": "not_started"},
  "replay": {"status": "not_started", "manifest_url": null},
  "primary_action": "start"
}
~~~

文件 ID 到磁盘位置的转换只在后端完成。文件接口校验拥有者、产物发布状态和 storage_key，支持音视频 Range 读取，不允许客户端提交任意磁盘路径。回放所用音频应纳入教学文件管理，不能依赖随时清理的临时 TTS 缓存。

课程搜索、重命名、删除、课件导入和全盘扫描尚未确认本版范围，不在本次新增学生端契约中承诺；现有能力见第 12 节。

## 8. 手动生成 PPT 和授课脚本

### 8.1 接口

| 编号 | 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- | --- |
| G01 | POST /units/{unit_id}/ppt | allow_skip=false，expected_outline_revision | 202，新任务；已有运行任务返回 200 和原任务；已有完整产物返回 200 reused=true |
| G02 | GET /units/{unit_id}/ppt | 无 | 小节准备状态与最近任务摘要 |
| G03 | GET /preparation-jobs/{job_id} | 无 | 指定准备尝试的完整状态、阶段、画像快照编号与日志尾部 |
| G04 | POST /units/{unit_id}/ppt/retry | failed_job_id、target=ppt/script | 202，新尝试；运行中的重复请求返回原尝试 |

G01 在已有成功 PPT、仅缺脚本时返回 409 script_retry_required，提示通过 G04 补脚本，不重新制作 PPT。已有失败或中断尝试时返回 409 preparation_retry_required，通过 G04 处理；G01 不隐式替代失败尝试。

跳课时，allow_skip=false 返回 409 skip_confirmation_required，并给出待提醒的小节列表。前端弹窗提供取消和继续；确认后用新的幂等键提交 allow_skip=true。后端重新校验归属和课程方案。取消不创建任务、快照或扣占执行槽。

### 8.2 快照时点与处理

后端在受理 G01 或重试 PPT 的 G04 时，以该请求到达并被接受时已提交的数据为准，在同一 SQLite 一致性读取中完成：

1. 校验账号、课程 locked、设计存在、无成功 PPT 和无重复任务。
2. 用设计中的知识点及前置知识查询该学生基本背景、偏好、相关报告、记录和统计。
3. 去重、排序、控制条数与总长度；保留可追溯来源和缺失说明。
4. 保存 profile_snapshots 和 queued 任务，然后提交事务并返回任务编号。

以服务端受理时点代表“点击生成”，不信任客户端传来的历史时间戳，不在后台开始执行时重新查询画像。等待期间画像更新不改变该任务。

SQLite 查询参数的初始技术建议为：相关学习记录最多 10 条、报告相关摘录最多 3 组，画像文字总量不超过 6000 个 Unicode 字符；基本资料计入总预算。此数值是可配置的设计起点，需联调验证，未作为已经确认的产品指标。没有命中时使用可用基本资料，不能虚构掌握程度或阻止生成。

如果其他课堂的报告或画像回写仍 pending/failed，草案默认使用已经保存的资料并在 warnings 返回 profile_update_pending；是否需要更强的等待或拦截规则仍待确认。无论如何不能将未写入的结果当成已经更新。

### 8.3 任务和失败规则

~~~json
{
  "id": "up_example",
  "unit_id": "unit_example",
  "status": "running",
  "stage": "script",
  "percent": 85,
  "snapshot_id": "ps_example",
  "ppt_status": "ready",
  "script_status": "running",
  "degraded": false,
  "warnings": [],
  "error": null,
  "reused": false
}
~~~

status 为 queued/running/succeeded/failed/interrupted；stage 为 queued/ppt_outline/ppt_render/deck_parse/script/publish。阶段只表示执行位置，不代替资源可用性。

- PPT 成功、脚本失败：保留成功 PPT 和快照，G04 target=script 只补解析或脚本缺失步骤，使用同一快照。
- PPT 未成功：G04 target=ppt 创建新尝试和新的点击时点快照，固定设计不变；旧失败现场保留。
- 成功资源不通过 G04 改写；请求 target=ppt 但已有成功 PPT 时返回 409 ppt_already_ready。
- PPT、deck.json 和 plan.json 全部校验成功、文件发布完成后，准备任务才 succeeded。
- 规则或简版降级必须显式返回 degraded 和 warnings，不能把正式出片失败藏进“成功”。是否允许降级资源开课仍待产品确认；实施前不能仅凭 PPT 文件存在就判为 ready。
- 暂不增加取消任务、修改意见或重新生成接口；不会在课程确认、正常下课、回放或 GET 轮询时自动调用 G01。

## 9. 开始、继续与退出课堂

| 编号 | 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- | --- |
| S01 | POST /sessions | unit_id | 第一次 201；未完成课堂复用返回 200，含 resumed、session_id、position、ws_url |
| S02 | GET /sessions/{session_id} | 无 | 课堂业务状态、位置、报告与回放状态 |
| S03 | POST /sessions/{session_id}/end | 空对象 | 200，保存位置并暂停；若早已正常完成则返回 completed |

S01 只接受当前用户自己的小节，不接受 profile_id、force_new、restart 或任意 start_slide。后端同时校验 PPT、解析课件及脚本就绪：

- not_started：创建该学生和小节的唯一逻辑课堂，从第 0 页第 0 段开始。
- in_progress：恢复同一课堂及已保存的运行检查点；重复请求不能创建另一堂课。
- completed：409 lesson_completed，返回回放入口，不能重新开一堂互动课。

~~~json
{
  "session_id": "ls_example",
  "resumed": true,
  "status": "paused",
  "position": {"slide": 3, "unit_index": 1},
  "ws_url": "/ws/classroom/ls_example"
}
~~~

S03 表示学生中途离开，不表示完成。断开、刷新和关闭页面同样保存并暂停；只有引擎确认正常讲完才能产生 natural_completion。前端不能通过设置 percent=100、调用 end 或发送 completed 消息完成课程。跳页到末尾的细化完成规则仍待确认。

同一课堂同时只允许一条可推进运行器的连接；重复连接返回 classroom_busy，不能在 LIVE 中覆盖旧运行器。网络重连恢复原课堂，不自动从头播放。检查点应包含主线、分支及待处理问题等必要状态，不仅是页码。

## 10. 实时课堂 WebSocket

### 10.1 握手与消息

W01：/ws/classroom/{session_id}。握手校验 Cookie、Origin、归属和未完成状态。未登录关闭码 4401，无权访问或不存在 4404，已完成或重复运行冲突 4409；不使用 URL 查询参数传登录令牌。

沿用当前客户端字段 t、服务端字段 kind；增加 client_message_id 和持久化 event_seq。与当前运行器兼容适配时，event_seq 是整场事件序号，seq 仍是语音片段序号，两者不能混用。

客户端示例：

~~~json
{"t":"input","client_message_id":"cm_1","text":"速度大小不变，为什么还有加速度？","via":"text"}
~~~

~~~json
{"t":"cmd","client_message_id":"cm_2","cmd":"pause"}
~~~

~~~json
{"t":"speech_done","seq":17}
~~~

| t | 字段与处理 |
| --- | --- |
| input | text、via；问题入队，段末处理；“没听懂”等反馈沿用引擎识别机制 |
| cmd | cmd=pause/resume/prev/next；由接口适配为运行器命令，不接受 restart 或 complete |
| rate | value，初始技术范围 0.5～2.0；只改变实时播放速度 |
| speech_done | seq，确认对应语音片段播放完成；旧序号不能推进新片段 |

input、cmd 需要 client_message_id，后端对同一课堂去重，并回 ack。rate 可重复设置，speech_done 按片段去重。确认收到问题不等于问题已回答：ack 返回 queued，后续课堂事件表达处理结果。

### 10.2 服务端事件

~~~json
{
  "kind": "segment_start",
  "event_seq": 42,
  "ts": "2026-11-21T08:30:00Z",
  "seq": 17,
  "text": "速度包含大小和方向两个方面。",
  "seg_kind": "lecture",
  "slide_index": 3,
  "anchor_ids": ["s04-t1"],
  "ops": []
}
~~~

| kind | 含义 |
| --- | --- |
| hello | 课堂、课件、状态、位置与当前段等初始化信息 |
| ack | 对 input/cmd 的受理结果，含 client_message_id |
| page / highlight / transcript | 页面、元素操作、实际讲解与互动文本 |
| segment_start / segment_end | 当前讲解或答疑片段内容与顺序；segment_end 不等于浏览器已经播完 |
| audio | 对应 seq 的鉴权音频 URL；无音频时明确降级，保留文字 |
| state / progress | 运行状态、检查点与进度 |
| completed | 引擎已正常讲完，含 report_status、replay_status；不触发下一节出片 |
| notify | 可恢复提示或消息格式错误 |

实际可见、可听的内容与操作需持久化完整事件；不截短讲解或问答来充当回放数据。瞬时通知、心跳不要求加入回放。客户端输入先持久化再 ack，服务端事件持久化后再推送。重连的 hello 提供完整当前状态；若使用事件补传，则按 event_seq 去重，不把旧语音确认当成新确认。

## 11. 课堂报告、画像回写与回放

### 11.1 报告

| 编号 | 方法与路径 | 请求 | 成功响应 |
| --- | --- | --- | --- |
| R01 | GET /sessions/{session_id}/report | 无 | 200，报告状态、画像回写状态、报告内容或错误；尚未正常学完时 409 |
| R02 | POST /sessions/{session_id}/report/retry | 空对象及 Idempotency-Key | 202，重试失败的报告或画像回写阶段；已成功则返回已有结果 |

~~~json
{
  "id": "report_example",
  "session_id": "ls_example",
  "status": "ready",
  "profile_sync_status": "applied",
  "content": {
    "topics": ["速度方向变化", "向心加速度"],
    "questions": [{"text": "为什么速度大小不变还有加速度？", "source_event_seqs": [18, 23]}],
    "difficulties": [{"text": "需要加强对速度方向变化的理解", "source_event_seqs": [18]}],
    "suggestions": ["结合汽车转弯示意图复习"]
  },
  "statistics": {"study_sec": 1800, "qa_count": 1, "rephrase_count": 0},
  "error": null
}
~~~

正常完成后后端异步生成报告，不需要前端额外提交报告文本。报告引用真实事件，事实、学生自述与系统分析分开；不凭观看时间认定掌握。

报告 ready 与画像 applied 分开。画像回写将学习记录、知识点关联和统计增量作为可重试事务处理；每个逻辑课堂只计算一次完成贡献。重试不能重复累计时长、提问或完成次数。报告失败不把已学完的小节恢复成未学完，也不自动调用 PPT 接口。

### 11.2 回放

| 编号 | 方法与路径 | 查询 | 成功响应 |
| --- | --- | --- | --- |
| V01 | GET /sessions/{session_id}/replay | 无 | status、duration_ms、event_count、课件资源、initial_state；构建中也返回 200 和状态 |
| V02 | GET /sessions/{session_id}/replay/events | after_seq，默认 0；limit | 按 event_seq 排序的已归档事件，含 offset_ms、next_cursor、complete |
| V03 | GET /sessions/{session_id}/replay/state | at_ms | 目标时间之前折叠出的页面、元素、讲解与播放状态，以及继续读取的 after_seq |

V02 的 next_cursor 表达最后事件序号，前端原样用作下一次 after_seq；时间定位由 V03 返回对齐的序号。回放 ready 时事件集合固定，读取不得产生课堂写操作。构建未就绪或失败时 V02/V03 返回 409 replay_not_ready，并提示查看 V01。

~~~json
{
  "session_id": "ls_example",
  "items": [
    {"event_seq": 1, "offset_ms": 0, "kind": "page", "payload": {"slide_index": 0}},
    {"event_seq": 2, "offset_ms": 500, "kind": "transcript", "payload": {"speaker": "teacher", "text": "先看汽车转弯的例子。"}}
  ],
  "next_cursor": "2",
  "complete": false
}
~~~

回放使用录下的实际文本、音频和操作，不连接实时课堂 WebSocket，不调用答疑模型。暂停、倍速和定位在播放器内执行，不修改原课堂进度，也不重复生成报告。是否记录回放复习时长尚未确认，本版先不提供相应写接口。

## 12. 现有实现与迁移对照

源码位置均为迁移前路径，待目录重构时一起更新链接：

| 现有能力 | 本设计处理 | 实施差异 |
| --- | --- | --- |
| [builder.py](../../../backend/modules/teaching_flow/classroom/app/routes/builder.py) 建课路径 | 沿用会话和确认路径 | 增加账号归属、对话修改、revision、幂等与锁定 |
| 同文件指定小节 PPT 与状态接口 | 沿用 /units/{id}/ppt | 增加快照、脚本状态、失败重试和任务查询契约 |
| [sessions.py](../../../backend/modules/teaching_flow/classroom/app/routes/sessions.py) | 沿用开始、详情、end 路径 | 移除客户端选择 profile、任意起始页的业务入口；自然结束与主动退出分开 |
| [ws.py](../../../backend/modules/teaching_flow/classroom/app/ws.py) | 保留 W01 路径和基础消息方向 | 增加认证、唯一运行连接、完整事件、ack 和检查点恢复 |
| [units.py](../../../backend/modules/teaching_flow/classroom/app/routes/units.py) 的 prepare | 作为内部准备能力适配 | 避免绕过 G01/G04 另建画像或重做成功资源 |
| [profiles.py](../../../backend/modules/teaching_flow/classroom/app/routes/profiles.py) 的本地档案切换 | 不作为邮箱账号方案 | 旧档案归属按数据库迁移方案人工确认 |
| [accounts.ts](../../../frontend/src/api/accounts.ts) | 需要调整调用 | 旧 Django、验证码、双 Token 和响应包裹均与本文不同 |
| [model_providers.py](../../../backend/modules/teaching_flow/classroom/app/routes/model_providers.py) | 现有模型设置保留为待明确的运维能力 | 服务商配置是全局还是学生独立尚未确认，不默认开放全局写接口给学生 |

现有课程导入、扫描、删除、独立 generations、课堂走向图及服务商管理均有代码，但不等于已纳入本版已确认需求；接入范围和权限单独确认。健康检查只返回可用性与版本，公开响应不包含学生课程数量或配置详情。

## 13. 待确认事项与联调顺序

待确认：邮箱规范化规则、画像补充文本长度、知识点统一标识、画像筛选预算、报告回写未就绪时的生成提示、降级资源是否可开课、细化完成判定、长暂停回放策略，以及模型设置与导入删除的范围。问卷内容已按需求 05 确认，其余默认技术选择仍为草案，不回写成已经确认的产品要求。

建议联调顺序：

1. A01～A05 与 P01/P02：账号、7 天会话、可跳过画像及权限隔离。
2. B01～B05、C01/C02：对话建课、方案锁定与无自动出片。
3. G01～G04、U01、F01：SQLite 快照、真实出片、脚本准备、失败重试。
4. S01～S03 与 W01：开始、暂停续学、提问排队及正常完成。
5. R01/R02 与 P03～P05：真实报告、知识点关联、幂等统计与画像更新。
6. V01～V03：完整事件、可用媒体和只读回放。

以上是后续实施顺序，不表示这些接口已经上线；验收条件仍以四份需求文档为准。
