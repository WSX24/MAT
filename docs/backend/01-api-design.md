# 后端 API 设计

本文第 1～8 节是当前 `backend/` 的接口契约，供前后端联调和后续维护使用；第 9 节描述已接入的学习记录向量检索内部流程与验收边界。更新日期：2026-11-25。

已实现范围：学生账号与问卷、课程对话与大纲确认、固定教学设计、手动生成PPT与授课脚本、互动课堂、断线续学、课堂回放及学习记录统计。统一服务为 FastAPI `backend.app.main:app`，默认8001端口。

账号入口见 [main.py](../../backend/app/main.py)，教学HTTP与WebSocket入口见 [teaching_routes.py](../../backend/app/teaching_routes.py)，课堂运行及归档见 [teaching_runtime.py](../../backend/app/teaching_runtime.py)。启动方式见[后端开发指南](README.md)，数据库字段见[数据库设计](02-database-design.md)。

## 1. 当前接口索引

开发服务为 `http://127.0.0.1:8001`，Swagger 为 `/docs`，OpenAPI 为 `/openapi.json`。浏览器通过前端同源 `/api` 代理请求。

下表路径均为完整路径，全部已实现。“写保护”表示需要 CSRF 和可信来源校验。

| 编号 | 方法与路径 | 登录要求 | 写保护 | 用途 |
| --- | --- | --- | --- | --- |
| H01 | GET /api/health | 无 | 无 | 服务及数据库连通检查 |
| A01 | GET /api/v1/auth/csrf | 无 | 无 | 获取当前 Cookie 对应的 CSRF 令牌 |
| A02 | POST /api/v1/auth/register | 无 | 需要 | 创建账号并自动登录 |
| A03 | POST /api/v1/auth/login | 无 | 需要 | 邮箱密码登录 |
| A04 | POST /api/v1/auth/logout | 无；允许重复退出 | 需要 | 撤销当前会话、清除 Cookie |
| A05 | GET /api/v1/auth/me | 需要 | 无 | 恢复当前用户与会话期限 |
| P01 | GET /api/v1/me/profile | 需要 | 无 | 读取当前学生的完整基本档案 |
| P02 | PATCH /api/v1/me/profile | 需要 | 需要 | 保存、清空资料，更新或移除科目 |

## 2. 通用约定

### 2.1 请求与成功响应

- JSON 字段使用 `snake_case`，请求体使用 `Content-Type: application/json`。
- 标识为不透明字符串，客户端不依赖其格式；时间为 UTC ISO 8601 字符串，以 `Z` 结尾。
- 可选标量为空时返回 `null`，集合为空时返回 `[]` 或 `{}`。前端表单可以显示空字符串，但提交时按字段规则转换。
- 成功直接返回资源对象，不套 `code/data` 外层；退出成功为 `204`，没有响应体。
- 注册、登录和资料更新拒绝未声明的请求字段。不要提交 `user_id`、学习统计或课堂分析来指定、修改归属。
- 当前响应设置 `Cache-Control: no-store`。密码、原始登录令牌、哈希和本机文件路径不作为业务响应返回。

课程列表暂不分页；建课会话取最近30条，学习记录取最近100条，回放按事件序号分页。认证仍使用Cookie，没有JWT或Bearer入口。

### 2.2 错误响应

业务错误使用以下结构；`field_errors` 可能为空或省略：

```json
{
  "ok": false,
  "code": "invalid",
  "message": "请检查填写内容",
  "field_errors": {
    "password_confirm": ["两次密码不一致"]
  }
}
```

| HTTP 状态 | code | 含义与处理 |
| --- | --- | --- |
| 401 | invalid_credentials | 邮箱或密码错误；不区分账号是否存在 |
| 401 | unauthenticated | 未登录、会话过期或已撤销；转到登录 |
| 403 | origin_forbidden | Origin／Referer 不在可信来源中 |
| 403 | csrf_invalid | CSRF Cookie、请求头、签名或期限不合法；重新引导后可重试一次 |
| 409 | email_exists | 规范化后的邮箱已注册 |
| 409 | stale_revision | 档案版本已变化；保留输入，由学生决定重新载入 |
| 409 | account_changed | 读取档案时的账号与当前 Cookie 账号不一致，或缺少账号校验头 |
| 422 | invalid | 格式、字段、取值或组合校验失败；展示字段错误 |
| 429 | rate_limited | 注册／登录尝试过于频繁，稍后重试 |
| 503 | storage_unavailable | 数据库暂不可用，不能展示保存成功 |

未匹配的路由仍使用 FastAPI 默认 404 响应，不保证符合上述业务错误结构。

## 3. 登录态与写请求

### 3.1 Cookie 与有效期

| Cookie | 用途 | 当前规则 |
| --- | --- | --- |
| mat_session | 服务端登录会话 | HttpOnly、SameSite=Lax、Path=/，固定 7 天，不滚动续期 |
| mat_csrf | 签名的双提交令牌 | HttpOnly、SameSite=Lax、Path=/，有效 2 小时，绑定当前会话令牌 |

本地 HTTP 默认不启用 Secure；HTTPS 配置见[后端引导](README.md#数据与配置)。浏览器负责保存 Cookie，JavaScript 从接口响应取得 CSRF 令牌，不读取 HttpOnly Cookie。

注册／登录成功会设置新会话、返回新 `csrf_token`，并撤销该浏览器原 Cookie 指向的会话；不撤销其他设备的全部会话。退出只撤销当前会话。重启服务后，未到期且未撤销的会话继续有效。

### 3.2 调用顺序

1. GET `/api/v1/auth/csrf`，保留服务端 Cookie，并从响应取 `csrf_token`。
2. POST 注册或登录，附带 `X-CSRF-Token`。使用响应里的新令牌处理后续写操作。
3. GET 当前用户／档案时只需 Cookie。
4. PATCH 档案或 POST 退出时，继续携带 Cookie 和 CSRF 请求头。

写操作还要求 `Origin` 在可信来源中；没有 Origin 时尝试校验 Referer，二者都没有时拒绝。默认来源为 localhost／127.0.0.1 的 HTTP 5173、8001 端口。

浏览器同源请求通常自动携带 Origin 和 Cookie。接口工具则需要自行维护。跨标签页令牌轮换导致 `csrf_invalid` 时，前端现有请求层会重新获取令牌并重试一次；不会自动重试 409 资料冲突。

## 4. 账号接口

### 4.1 健康检查 · H01

`GET /api/health`，无需登录。数据库可连接时返回 `200`：

```json
{"ok": true, "service": "mat-backend", "version": "0.2.0"}
```

### 4.2 CSRF 引导 · A01

`GET /api/v1/auth/csrf`，无需登录。返回 `200`，同时设置 mat_csrf Cookie：

```json
{"csrf_token": "<signed-csrf-token>"}
```

### 4.3 注册 · A02

`POST /api/v1/auth/register`，需要写保护，不需要原登录态。

| 请求字段 | 类型 | 规则 |
| --- | --- | --- |
| email | string | 必填；去首尾空白、转小写后校验邮箱格式，最长 254 字符，唯一 |
| password | string | 必填，8～64 字符，不限制字符组合 |
| password_confirm | string | 必填，8～64 字符，与密码一致，不持久化 |

```json
{
  "email": "student@example.com",
  "password": "study-mat-2026",
  "password_confirm": "study-mat-2026"
}
```

成功为 `201`，在同一事务中创建用户、空档案与会话，自动登录：

```json
{
  "user": {
    "id": "9b94175d87ed41d3b689c0b30eb9bf04",
    "email": "student@example.com",
    "created_at": "2026-11-22T10:00:00Z"
  },
  "expires_at": "2026-11-29T10:00:00Z",
  "csrf_token": "<new-signed-csrf-token>",
  "profile_onboarding_required": true
}
```

前端随后进入可跳过的问卷。`profile_onboarding_required` 表示注册后的引导入口，不表示必须填完资料才能使用工作区。

重复邮箱返回 `409 email_exists`；输入不合法返回 `422 invalid`。没有邮箱验证码、条款勾选、密码找回或第三方登录字段。

### 4.4 登录 · A03

`POST /api/v1/auth/login`，需要写保护。

```json
{"email": "student@example.com", "password": "study-mat-2026"}
```

邮箱和密码的格式规则与注册一致。成功返回 `200`，字段为 `user`、`expires_at`、`csrf_token`，含义同注册响应，**不包含** `profile_onboarding_required`。

格式正确但凭据不匹配时统一返回 `401 invalid_credentials`。格式错误（例如密码不足 8 字符）返回 `422`。

注册与登录分别按客户端地址、接口限制每分钟 10 和 30 次尝试，计数位于单个服务进程内存中。

### 4.5 当前用户 · A05

`GET /api/v1/auth/me`，需要有效会话。成功返回 `200`：

```json
{
  "user": {
    "id": "9b94175d87ed41d3b689c0b30eb9bf04",
    "email": "student@example.com",
    "created_at": "2026-11-22T10:00:00Z"
  },
  "expires_at": "2026-11-29T10:00:00Z"
}
```

刷新页面时据此恢复身份。无效会话返回 `401 unauthenticated`，不返回匿名学生的资料。

### 4.6 退出 · A04

`POST /api/v1/auth/logout`，需要写保护，无业务请求字段；前端可提交 `{}`。

返回 `204`，撤销当前会话并清除两个 Cookie。允许重复退出和清理过期会话，但重复请求仍需先完成 CSRF 引导。账号与问卷数据保留。

## 5. 学生画像与学习资料接口

本节描述学生主动填写的基本档案。课堂报告、学习记录与统计的现有接口见第 7 节；学科摘要已持久化，目前没有单独的摘要读取接口。向量检索内部流程见第 9 节。

### 5.1 读取档案 · P01

`GET /api/v1/me/profile`，需要登录。返回 `200`，下例为保存过的档案：

```json
{
  "user_id": "9b94175d87ed41d3b689c0b30eb9bf04",
  "stage": "高中",
  "grade": "高一",
  "stage_description": null,
  "teaching_preferences": ["多用生活中的类比"],
  "presentation_preferences": ["相近概念放在一起对比"],
  "teaching_pace": "slow",
  "interaction_frequency": "key_points",
  "reinforcement_preferences": ["对比常见错误与正确做法"],
  "preference_notes": "公式首次出现时说明字母含义",
  "subject_profiles": [
    {
      "subject": "数学",
      "level": "学过一些，但还不熟悉",
      "description": "计算基本能完成，抽象概念需要例子",
      "ability_ratings": {"calculation": 3, "abstraction": 2},
      "updated_at": "2026-11-22T10:05:00Z"
    }
  ],
  "profile_revision": 2,
  "updated_at": "2026-11-22T10:05:00Z"
}
```

新账号的可选标量为 `null`，偏好数组和科目列表为 `[]`，`profile_revision=1`。不返回虚构学习记录或默认能力等级。

`user_id`、`profile_revision`、`updated_at` 和分科 `updated_at` 为只读信息。不要把整个 GET 响应原样作为 PATCH 请求体。

### 5.2 保存档案 · P02

`PATCH /api/v1/me/profile`，需要登录和写保护，额外请求头为：

```http
X-Expected-User: <读取档案时返回的 user_id>
```

该头只检查标签页是否仍属于同一账号；缺失或不一致返回 `409 account_changed`，不能借它选择其他学生。

| 请求字段 | 类型 | 校验规则 |
| --- | --- | --- |
| expected_revision | integer | 必填，严格整数且 ≥1，等于上次读取的 profile_revision |
| stage | string/null | 小学、初中、高中、大学、其他 |
| grade | string/null | 最长 24 字符，非空时必须属于当前学段 |
| stage_description | string/null | 最长 100 字符，仅学段为其他时保留 |
| teaching_preferences | string[] | 讲解方式，多选、去重，选项见 5.4；不接受 null |
| presentation_preferences | string[] | 课件呈现，多选、去重；不接受 null |
| teaching_pace | string/null | slow、standard、compact |
| interaction_frequency | string/null | key_points、balanced、frequent |
| reinforcement_preferences | string[] | 巩固方式，多选、去重；不接受 null |
| preference_notes | string/null | 最长 300 字符 |
| subject_profiles | object[] | 本次要合并的科目，最多 30 项；不接受 null |
| removed_subjects | string[] | 显式移除的科目名称，最多 30 项，默认 [] |

三组偏好数组最多 20 项，选项必须来自预置值。一个账号最终最多保存 30 个科目。科目资料的每项字段如下：

| 字段 | 类型 | 校验规则 |
| --- | --- | --- |
| subject | string | 必填，1～24 字符，去首尾空白；允许自定义名称 |
| level | string/null | 刚开始接触；学过一些，但还不熟悉；基础比较熟悉，想进一步学习 |
| description | string/null | 最长 300 字符 |
| ability_ratings | object | 维度代码到程度的映射；只能使用所属科目的代码，不接受整个对象为 null |

能力程度为严格整数 `1～5`，分别表示很弱、较弱、中等、较强、很强；也可为 `uncertain`、`not_studied` 或 `null`。数字字符串、小数和布尔值被拒绝。自定义科目暂不接受非空能力映射。

首次保存示例（先通过 P01 取得账号和版本，再设置上述请求头）：

```json
{
  "expected_revision": 1,
  "stage": "高中",
  "grade": "高一",
  "teaching_preferences": ["多用生活中的类比"],
  "presentation_preferences": ["相近概念放在一起对比"],
  "teaching_pace": "slow",
  "interaction_frequency": "key_points",
  "reinforcement_preferences": ["对比常见错误与正确做法"],
  "preference_notes": "公式首次出现时说明字母含义",
  "subject_profiles": [
    {"subject": "数学", "level": "学过一些，但还不熟悉", "ability_ratings": {"calculation": 3, "abstraction": 2}},
    {"subject": "物理", "ability_ratings": {"modeling": 1, "experimental_evidence": "not_studied"}}
  ]
}
```

成功返回 `200` 和完整档案，结构同 P01，版本递增为 2。即使本次只提交 expected_revision，合法保存仍会递增版本。

### 5.3 部分更新、清空和删除

| 提交方式 | 结果 |
| --- | --- |
| 省略一个字段 | 保留原值 |
| 可选标量提交 null | 清空该项，其他字段保留 |
| grade、stage_description、preference_notes 或科目 description 提交空文本 | 去空白后清空；stage、level、节奏和互动枚举须用 null 清空 |
| 偏好提交 [] | 清空对应分组，不影响其他分组 |
| subject_profiles 只列出数学 | 合并数学，其他科目保持原值 |
| subject_profiles 提交 [] | 不更新科目，不表示删除全部 |
| ability_ratings 提交 {} | 不更新已有维度 |
| 某维度提交 null | 清空该维度，保留为 null；不等于很弱或零分 |
| removed_subjects 列出物理 | 删除该账号的物理自述与能力评价，不影响数学 |

承接首次保存示例，第二次编辑可以这样清空节奏、取消巩固偏好、清除数学运算评价并移除物理：

```json
{
  "expected_revision": 2,
  "teaching_pace": null,
  "reinforcement_preferences": [],
  "subject_profiles": [{"subject": "数学", "ability_ratings": {"calculation": null}}],
  "removed_subjects": ["物理"]
}
```

同一请求不能重复列出同一科目，也不能同时修改和删除同一科目。更换学段且未显式提交年级时，清空旧年级；显式提交的年级不匹配时整次拒绝。学段不是其他时，阶段说明自动清空。

所有修改在同一事务中提交，失败不保留部分结果。版本过期返回 `409 stale_revision`，前端应保留输入并提示重新载入，不能静默覆盖。取消编辑或跳过问卷不调用 P02。

### 5.4 问卷选项与能力代码

| 字段 | 当前选项 |
| --- | --- |
| teaching_preferences | 先举例，再讲原理；先看整体框架，再展开细节；过程一步步讲清楚；多用生活中的类比；多解释“为什么” |
| presentation_preferences | 配合示意图、流程图理解；例题保留完整的解题步骤；重点、公式和易错点明确标出；每页少一些内容，分步展示；相近概念放在一起对比；每个知识点后有简短小结 |
| teaching_pace | slow＝慢一些；standard＝正常推进；compact＝紧凑一些 |
| interaction_frequency | key_points＝少量主动提问；balanced＝适当穿插；frequent＝较多主动提问 |
| reinforcement_preferences | 用几句话总结；回顾关键公式及适用条件；看一道典型例题；尝试一道简短练习；对比常见错误与正确做法 |

九科能力的代码和行为说明见[问卷需求 2.2.2](../requirement/05-my-profile-and-onboarding.md#222-分科学习基础)，实际校验值在 [profile_catalog.json](../../backend/app/profile_catalog.json)。前后端修改选项时同步更新并运行联调检查。

能力评价属于学生自述，不是系统测评；节奏不等于 TTS 语速，主动提问频率不限制学生提问。相关偏好已进入本次准备的画像快照，供 PPT 和授课脚本使用；不直接覆盖课堂中的实际语速控制。

## 6. 课程与课件

所有教学资源由登录账号归属。读取他人的课程、单元、任务、文件或课堂会话返回404。下表所有POST都需要Cookie、CSRF、可信Origin，以及`X-Expected-User: <当前user.id>`；此头用于防止标签页切换账号，不能指定资源归属。

| 方法与路径 | 请求体／用途 |
| --- | --- |
| GET /api/v1/course-builder/sessions | 最近30个建课会话，返回`{items: [...]}` |
| POST /api/v1/course-builder/sessions | `{message: "我想学习高中物理必修二"}`，201，建立对话 |
| GET /api/v1/course-builder/sessions/{id} | 当前对话、需求、大纲、任务进展及revision |
| POST /api/v1/course-builder/sessions/{id}/messages | `{text: "希望多讲建模", expected_revision: 2}`，继续澄清或确认前修改大纲 |
| POST /api/v1/course-builder/sessions/{id}/confirm-requirements | `{expected_revision: 3, accepted: true, feedback: ""}`，202，开始生成大纲 |
| POST /api/v1/course-builder/sessions/{id}/outline/confirm | `{expected_revision: 4}`，202，确认大纲并生成全部小节教学设计、保存课程 |
| GET /api/v1/courses | 当前账号课程列表`{items: [...]}` |
| GET /api/v1/courses/{id} | 课程、大纲、chapters与units |
| GET /api/v1/units/{id} | 小节及固定design、准备状态和学习状态 |
| GET /api/v1/units/{id}/ppt | PPT／脚本准备状态、最近job、已就绪文件链接 |
| POST /api/v1/units/{id}/ppt | `{confirm_out_of_order: false}`，202，手动生成PPT并随后备课 |
| POST /api/v1/units/{id}/script/retry | 无业务请求体，202，复用PPT和原画像快照，仅重试脚本 |
| GET /api/v1/files/{artifact_id} | 下载当前学生有权访问的PPT、脚本等文件 |
| GET /api/v1/units/{id}/media/{name} | 课堂PPT图片资源；校验归属和目录边界 |

### 6.1 建课与确认

学生先对话澄清，确认学习需求后异步生成大纲；大纲确认前可继续对话提出修改。每次修改使用返回的最新`revision`作为`expected_revision`。发生`409 stale_revision`应重新读取会话，不能自动覆盖。

确认大纲后，后端生成每小节教学设计，将课程、大纲及设计保存后返回`course_id`。**保存课程不自动生成第一节PPT**。确认后的大纲和设计固定，本版没有修改、重新生成或覆盖这些资源的接口。异步请求返回202表示已接收任务，不代表完成；轮询会话直到任务完成后进入课程详情。

建课会话包含`phase`、`requirements`、`outline`、`messages`、`revision`与任务状态；工作目录和原始密钥不进入响应。具体阶段枚举以服务Swagger和前端类型为准。

### 6.2 手动生成PPT与脚本

1. 学生点击某小节“生成PPT”。若前面有未完成小节，返回`409 out_of_order`；确认提示后以`confirm_out_of_order: true`再次提交。
2. 后端在接受本次生成时读取画像，保存不可变`profile_snapshots`，与固定教学设计一起交给生成链。跳课和顺序学习使用同一读取规则。
3. 生成PPT成功后解析课件，再生成授课脚本。PPT和脚本分别记录状态；两者ready后才可开始上课。
4. PPT失败允许重新发起；PPT已ready时返回`409 ppt_exists`，本版不提供主动重新生成。脚本失败只调用`script/retry`，不重复生成PPT。

任务响应示意：

```json
{
  "id": "pj-...", "unit_id": "un-...", "course_id": "co-...", "snapshot_id": "sn-...",
  "status": "running", "ppt_status": "running", "script_status": "not_started",
  "stage": "正在生成PPT", "percent": 30, "error": null, "degraded": false
}
```

`status`用于整体作业，`ppt_status`和`script_status`用于各阶段；各字段应独立读取，不能把“PPT已生成”当作“可以上课”。状态值与阶段文案由服务返回。使用`GET /units/{id}/ppt`或课程详情轮询，当前没有单独jobs查询接口。

小节`action`驱动界面按钮：`generate_ppt`、`view_preparation`、`retry_ppt`、`retry_script`、`start`、`continue`、`replay`。已完成小节只回放；学完不会自动生成下一节课件。

### 6.3 课件准备进度与工作说明

加载页轮询 `GET /api/v1/units/{id}/ppt`，正常约 1.5 秒一次，收到响应后再安排下一次。接口继续校验当前账号归属，不新建生成任务。终态后读取 `GET /api/v1/units/{id}` 更新开始上课／重试入口。

`job` 在原有 `stage`、`percent` 和准备状态之外增加 `updates` 数组，表示最多 60 条近期结构化工作说明。单条格式如下：

```json
{
  "seq": 8,
  "at": "2026-11-25T12:00:00Z",
  "stage": "制作课件页面",
  "percent": 42,
  "message": "正在制作第 4/13 页的文字与图示。"
}
```

`seq` 在同一任务中递增，客户端按它去重。百分比为后端阶段估算，前端只展示和平滑过渡，不按计时虚增；只有 PPT 和脚本成功可到 100%。请求尚未返回 job 时显示不定进度。

后端根据真实流水线阶段、受限页数事件和准备结果生成固定业务文案，不直接回传 stdout、模型推理、提示词、错误堆栈或服务器路径。进展文件缺失时仍返回数据库当前状态，`updates` 可为空。查询失败由前端保留状态并按 1.5／3／6／10 秒退避重试；401／403／404 等认证或归属错误停止轮询，不能重发 POST。

## 7. 课堂、续学与回放

| 方法与路径 | 用途 |
| --- | --- |
| POST /api/v1/sessions | `{unit_id: "un-..."}`；201，建立或复用该小节会话 |
| GET /api/v1/sessions/{id} | 位置、累计用时、状态与completed |
| POST /api/v1/sessions/{id}/end | 保存断点并离开，返回`{ok, recap}`，不算学完 |
| GET /api/v1/sessions/{id}/recap | 已完成报告或未完成提示 |
| GET /api/v1/sessions/{id}/report | 同一课堂报告读取入口 |
| GET /api/v1/sessions/{id}/replay?after_seq=0&limit=500 | 按序读取历史帧，limit为1～1000 |
| WS /ws/classroom/{session_id} | 当前账号的实时课堂连接 |
| GET /api/v1/me/learning-records | 最近100条学习记录，`{items: [...]}` |
| GET /api/v1/me/learning-stats | 完成小节数、累计用时、问答和重讲次数 |

开始或继续返回：

```json
{"session_id":"se-...","resumed":false,"position":{"slide":0,"unit_index":0},"ws_url":"/ws/classroom/se-..."}
```

### 7.1 WebSocket协议

连接使用登录Cookie并检查Origin。身份失效、来源不允许、资源不存在或重复打开同一课堂时，以4401／4403／4404／4409拒绝连接。连接后每次处理操作还会检查会话是否被撤销；账号退出后不能继续使用旧连接。

客户端消息：

```json
{"t":"input","text":"为什么向心力不是一种新的力？"}
{"t":"speech_done","seq":12}
{"t":"rate","value":1.2}
{"t":"cmd","cmd":"pause"}
```

`cmd`还支持`resume`、`prev`、`next`、`finish`。本平台将`finish`解释为保存进度并离开，继续上课从断点恢复。`speech_done.seq`必须与对应语音段一致，避免错误推进。输入文字最多6000字符。

服务端发送`hello`、`page`、`segment_start`、`segment_end`、`audio`、`state`、`transcript`、`notify`、`recap`等完整帧。帧有`kind`、时间及对应业务字段；page携带可渲染课件数据，audio保留实际音频，segment携带讲解文本、锚点和操作。课堂提问交给原状态机，在讲解边界让位、回答并续接；前端需按协议回报播放结束。

运行器的完成帧为扁平结构，例如`{"kind":"recap","completed":true,"elapsed_sec":300,"qa_count":2,"topics":[]}`；前端同时兼容旧的`{kind:"recap",recap:{...}}`结构。自然完成先保存报告与学习记录，再通知页面切到报告和回放入口。

`segment_end`表示本句已提交，不代表音频播放完毕；字幕保留到下一句、新页或课堂结束。实时音频已经由服务端按课堂语速合成，浏览器保持`playbackRate=1`，避免双重变速；历史回放可由学生另外选择本地播放倍速。

### 7.2 断点与自然完成

关闭页面、网络断开、手动离开都保存为暂停，包含实际动态脚本、理解反馈、问题历史与队列、教学路线、当前位置和累计用时。重新连接读取checkpoint，不只恢复页码；未完成的模型调用按已恢复上下文重新发起。

只有自然完成才标记`completed: true`，生成报告并更新学习记录、统计和学科摘要。报告写入成功后才通知前端完成。报告以session唯一约束幂等，重复断线或回放不会重复累加。

### 7.3 历史回放

回放仅用于已自然完成的课堂，未完成返回`409 not_completed`。响应：

```json
{
  "session_id":"se-...","duration_sec":960,
  "events":[{"seq":1,"offset_ms":0,"kind":"page","payload":{"kind":"page"}}],
  "next_cursor":500
}
```

有`next_cursor`时将它作为下次`after_seq`继续拉取；null表示本次已到末尾。按`offset_ms`还原真实课堂的页面、语音、讲解、状态和互动。**回放不能提出新问题，不创建新课堂、不调用模型重新授课、不更新画像**。归档使用完整classroom_events，不依赖旧引擎仅保留500条的辅助events。

## 8. 维护与验证

修改接口时同步实际路由、前端`frontend/src/api/teaching.ts`及本文。以`/openapi.json`核对HTTP路径和字段；WebSocket以本节及运行器协议为准。

后端测试使用临时SQLite和临时产物目录：`python -m pytest backend/tests backend/modules/tests -q`。离线测试可设置`MAT_TEACHING_OFFLINE=true`，使用可控的课件和规则脚本验证业务链；这不代表已经验过真实模型、联网配图、TTS供应商或完整PPT视觉质量。

## 9. 学习记录向量检索内部流程

更新日期：2026-11-25。检索已接入现有后端流程，没有新增公共查询或向量管理接口。模型首次准备及真实语义效果验收见 [backend 实现说明](../../backend/learning-record-vector-search-plan.md)。

| 现有入口 | 内部行为 | 对外约定 |
| --- | --- | --- |
| 课堂自然完成 | 同事务保存报告、记录、统计及索引任务，提交后后台向量化 | 报告不等待模型推理；索引失败不改写课堂完成结果 |
| POST /api/v1/units/{id}/ppt | 固定请求时基础资料和已完成记录集合，语义检索候选，回查 SQLite，冻结选中片段 | 请求体不变；用户从登录态取得，不接收前端指定的 owner、向量或检索参数。受理包含有界检索过程，202 不表示模型出片完成 |
| GET /api/v1/units/{id}/ppt | 查询已有准备作业 | 沿用现有响应结构，不返回 Chroma 或模型缓存路径；当前没有新增检索明细响应字段 |
| POST /api/v1/units/{id}/script/retry | 复用成功 PPT 和对应画像快照 | 不重新检索，不覆盖成功 PPT |
| 学习记录、统计、报告及回放读取 | 继续读取 SQLite 和已有课堂产物 | 索引未就绪不隐藏学习资料；回放不建新索引、不更新统计 |

检索限定当前学生、规范化相关学科及本次请求允许的记录集合，可以跨该学生的不同课程。向量命中后回查来源归属、自然完成状态、来源哈希和有效索引版本；相似度不等同于知识掌握程度。

默认检索时间预算 30 秒。模型或索引不可用时，使用 SQLite 受限匹配并在快照中记录 embedding_unavailable、embedding_model_revision_mismatch、vector_index_in_use 或 embedding_or_index_error 等原因；超时记录 query_timeout；停用或离线测试记录 retrieval_disabled。空历史和正常检索但无相关命中分别记录，不将故障误报为学生没有学习记录。已运行的本地推理无法由请求超时强制终止，但不会因此改写已冻结输入。

补录和按小节查询诊断由本机 `backend.tools.learning_index` 工具执行；先停止使用相同索引目录的后端，工具退出后再启动。它不是公共 API，不提供学生自行操作索引的权限。现有 Cookie、CSRF、可信 Origin 和 X-Expected-User 保护继续生效。

验收仍需核对实际 S4 提示词与脚本使用的同一快照，确认正确学习记录和片段进入输入；模拟向量业务测试与真实 embedding 语义评估分别记录。
