# 后端 API 设计

本文是当前 `backend/` 的接口契约，供前后端联调和后续维护使用。更新日期：2026-11-22。

已实现范围：**学生注册、登录、退出、首次问卷、基本资料查看与编辑**。课程生成、PPT、课堂、报告与回放尚未接入新后端，规划见[第 6 节](#6-后续接口规划)。

接口实现以 [main.py](../../backend/app/main.py)、字段校验以 [schemas.py](../../backend/app/schemas.py) 为依据。启动方式见[后端开发指南](README.md)，数据库字段见[数据库设计](02-database-design.md)。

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

当前接口没有分页列表，也没有 JWT、refresh-token 或 `Authorization: Bearer` 认证入口。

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
{"ok": true, "service": "mat-accounts", "version": "0.1.0"}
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

本节当前只实现学生主动填写的基本档案；课堂报告、学习记录、统计和摘要接口尚未实现。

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

能力评价属于学生自述，不是系统测评；节奏不等于 TTS 语速，主动提问频率不限制学生提问。目前只保存这些偏好，尚未连接生成器或课堂引擎。

## 6. 后续接口规划

以下模块尚未在新 backend/ 实现，不应提前调用规划路径或按原型页面推断已经可用。

| 模块 | 已确认的业务方向 | 需求依据 |
| --- | --- | --- |
| 课程与大纲 | 对话确认课程，保存大纲及所有小节教学设计后固定；不自动生成第一节 PPT | [需求 02](../requirement/02-course-generation-and-management.md) |
| PPT 与脚本 | 每节均手动生成，读取固定教学设计和点击时筛选的学生画像；不提供成功产物重新生成 | [需求 03](../requirement/03-courseware-and-script-generation.md) |
| 授课与互动 | 未开始时开始、未完成时继续、完成后回放；实时提问调整授课 | [需求 04](../requirement/04-classroom-teaching-and-interaction.md) |
| 报告与画像 | 正常完成后形成报告并更新学习记录、统计，不自动生成下一节；回放不接受新提问 | [需求 01](../requirement/01-student-account-and-profile.md)、[需求 04](../requirement/04-classroom-teaching-and-interaction.md) |

原完整路径、任务状态、快照、WebSocket 与回放方案保留在[API 目标设计快照](plans/api-target-design.md)，作为后续讨论资料，不是当前联调契约。

## 7. 维护与验证

修改路由同步第 1 节；修改字段同步第 5 节、schemas.py 与对应需求；修改保存规则同时核对[数据库设计](02-database-design.md)。不要将未经实现验证的规划直接标为已实现。

联调代码入口：[前端请求层](../../frontend/src/api/client.ts)、[账号调用](../../frontend/src/api/accounts.ts)、[档案调用](../../frontend/src/api/profiles.ts)。自动化测试和运行结果见[实现与自测记录](03-account-implementation-and-testing.md)。
