# 教师 Agent · 出题接口设计 v1

> 状态：设计稿（未实施）。契约风格与 [助教Agent接口设计.md](助教Agent接口设计.md) §3/§12 一致：
> 前缀 `/api/v1`、错误统一 `{ok:false,message,code}`、ID/时间/分页约定沿用 §12.1。
>
> **范围只有一件事：出题。** 备课/讲课归现有流水线（`TeachingFlow/flow.py` + `Agent-P` + 状态机），
> 本文**不改它们一行**。

---

## 0. 一句话

读一个单元的知识点 → **生成题目（含 rubric / 步骤模型 / 难度）** → **自检门槛** → 入 `questions` 表
→ 助教拿它判分。

> **前提：产品是「单个学生自学」**——没有老师、没有班级。
> 所以**不存在人工审核环节**，质量卡口必须全部前移到自检（见 §8 D3）。

**教师只负责"生成 + 改进"，判断是助教的事。**

## 1. 为什么只做「出题」

| 能力 | 现状 | 本文档 |
|---|---|---|
| 备课（PPT → 带变体的讲稿） | ✅ 已有（`Agent-P`、`plan.json`） | 不动 |
| 讲课（状态机 + Agent-J/C + 语音） | ✅ 已有（`machine.py`、`director/`） | 不动 |
| 出题 | ❌ **不存在** | ✅ 本文档 |

理由很实际：仓库里 `PromptTemplate/teacher*.yaml` 是**备课**提示词（planner/unit/ppt/material/outline），
跟"出题"是两件事。全仓 grep `题库/出题/命题/组卷` 无任何实现。

> 所以"教师 Agent"不是新建一个从零开始的系统，而是**给已有教师角色补上唯一缺的那条腿**。

---

## 2. 与助教的三个窄接口（先定契约，再谈实现）

两个 Agent 之间只通过这三处相连。**这三处定了，两边可以并行开发。**

```
教师 Agent ──①写 questions（含 rubric/step_model）──► 题库 ──► 助教 Agent 判分
          ◄──③读 quality_flag='suspect' ────────────────────── 助教 Agent 举报
          ◄──②实现 QuestionSource.generate() ── 被 POST /units/{id}/questions 调用
```

### 契约① `questions` 表（字段级，见助教文档 §2.2）

| 字段 | 教师必须给 | 约束 |
|---|---|---|
| `stem` | ✅ | 非空；不含答案 |
| `type` | ✅ | `choice/fill/judge/short/calc` |
| `answer_key` | 客观题必填 | `choice` 只能是选项 key；`judge` 只能是 `对/错` |
| `answer` | 主观题必填 | 参考答案原文 |
| `rubric` | **主观题必填** | 每条 `{id,text,weight,aliases,evidence_required}`；`Σweight = 1.0` |
| `step_model` | `calc/proof` 必填 | 每步 `{id,goal,expect,score}`；`Σscore = 满分` |
| `intent` | ✅ | 一句话说明这题考什么（助教伪问题反向匹配要用） |
| `kp` | ✅ | 必须存在于 `kp_nodes`（否则 `kp_exists` 校验失败） |
| `difficulty` | ✅ | `easy/medium/hard`，**不许写"中等偏难"这种话** |
| `score` | ✅ | 满分，> 0 |
| `gen_meta` | ✅ | `{model,params,seed,job_id}`，出题可复现 |
| `status` | ✅ | 初始 `draft`；自检通过后 `available`（无人工审核，见 D3） |

**硬规则：没有 `rubric` 的主观题、没有 `step_model` 的计算题，一律不入库。**
理由：助教的判分是「要点抽取 → 逐点判定 → 确定性合成」，没有要点表就没法判 —— 那是废题。

### 契约② `QuestionSource.generate()`

```python
# classroom/agents/teacher/source.py
class QuestionSource(Protocol):
    name: str
    async def generate(self, *, unit_id: str, kp: list[str], types: list[str],
                       count: int, difficulty: str, seed: int | None = None) -> list[dict]:
        """返回待入库的题目 dict 列表（形状 = 契约①）。不负责落库。"""
```

### 契约③ `quality_flag`（助教写、教师读）

| 助教做什么 | 教师做什么 |
|---|---|
| 学生反复错同一题且反馈“这题有问题” / 参考答案与课件矛盾 → `quality_flag='suspect'` + 理由 | 下次出题时**把 suspect 题当负样本**读入 prompt：“这类题不要这样出” |

> 这是 GradeOpt（[2410.02165](https://arxiv.org/abs/2410.02165)）的「优化评分标准而非重判答案」的落地：
> 错误信号回流到**生成侧**，而不是让助教一遍遍重判。

---

## 3. 需求清单（由助教需求反推）

| 编号 | 需求 | 优先级 | 依赖 |
|---|---|---|---|
| **T-01** | 按单元 + 知识点出题（**题量由单元内容定**，§4.3） | P0 | `plan.json` 的 `kp`/`summary` |
| **T-02** | 题型覆盖：客观（选择/填空/判断）+ 主观（简答）+ 步骤（计算/证明） | P0 | 契约① |
| **T-03** | 难度可控（`easy/medium/hard` 显式参数 + 目标正确率区间） | P0 | — |
| **T-04** | 参考答案 + **rubric**（要点 + `aliases` + 权重） | P0 | 契约① |
| **T-05** | **步骤模型**（计算/证明题的分步 `expect/score`） | P1 | 契约① |
| **T-06** | 选择题干扰项（同 kp、看似合理、不全对） | P1 | — |
| **T-07** | 自检（rubric 覆盖率、答案可解性、kp 对齐、难度自评）—— **没人审，这是唯一质量卡口** | **P0** | 契约① |
| **T-08** | 消费 `quality_flag='suspect'` 作为负样本 | P1 | 契约③ |
| **T-09** | 查重（同单元相似题干不重复出） | P1 | — |
| **T-10** | 可复现（`gen_meta` 存模型/参数/seed） | P0 | — |
| **T-11** | 消费学生反馈（“这题不对”/“这题没学过”）→ 标记 suspect | P1 | 契约③ |

> 注意：T-04 的优先级是 **P0**，不是"锦上添花"。没有它，A-02 主观题判分直接不可用。

---

## 4. 出题流程（按论文，不按直觉）

```
① 抽锚点 ──► ② 生成 ──► ③ 自检 ──► ④ 入库
   (确定性)     (LLM)      (verifier)     (draft→available)
```

> 没有第④步“人审”——单人自学，没有老师。
> 自检从“建议”变成**硬门槛**：不过就不入库。

| 步 | 做什么 | 依据 |
|---|---|---|
| **① 抽锚点** | 从 `plan.json` 的 `units[].kp` / `summary` / `anchors` 抽出「可考的事实与关系」，每 kp 2~4 条 | [ECTEL 2024](https://arxiv.org/abs/2407.20578) 的「先从 slide 抽答案短语，再生成问题」——两步比一步好 |
| **② 生成** | 按 `(kp, type, difficulty, 锚点)` 生成题干/选项/答案/rubric/step_model | [EQPR](https://arxiv.org/abs/2506.00963) 的 plan-evaluate-optimize 简化版 |
| **③ 自检** | 跑 §7.1 的 7 项 `QUESTION_VERIFIERS`；不过的分两类：**可修的确定性修复**（权重归一/分值缩放/难度重标），**修不了的 retired** | AutoSCORE 的「证据与分数分离」思路反过来用：证据（rubric）本身要自洽 |
| **④ 入库** | 修好的 + 自检全过 → `available`；修不了的 → `retired` + 理由。顺手 `ensure_kp` 补节点，并 `dedupe` | §7.2 |
| **⑤ 入库** | 写 `questions`，顺手 `ensure_kp` 补节点，并 `dedupe` | — |

### 4.1 为什么必须两步（抽锚点 → 生成）

一步 prompt 的典型失败：模型直接"编一道题"，题干与课件内容脱节，`kp` 挂不上，rubric 与课件矛盾。

两步把"这单元到底有什么可考"（确定性，来自 `plan.json`）与"怎么问"（生成）分开。
**锚点是唯一事实源**，生成只能围绕它，不能自由发挥。

### 4.2 难度是参数，不是形容词

| `difficulty` | 目标正确率 | 生成约束（写进 prompt） |
|---|---|---|
| `easy` | 0.75~0.90 | 单一知识点；直接套用定义；干扰项明显错误 |
| `medium` | 0.45~0.70 | 1~2 个知识点；需要一步转换；干扰项为常见错误 |
| `hard` | 0.15~0.40 | 2~3 个知识点串联；需要多步推理；干扰项为似是而非 |

依据：[难度可控 MCQ](https://arxiv.org/abs/2510.19265) ——「生成难一点的题」不可靠，**难度要显式控制**。

### 4.3 题量由单元内容定（不是固定值）

**原则：学生学完一个单元，就出这一单元的题；题量跟着这个单元“有多少东西可考”走。**

输入全部来自**现有产物**（确定性，不靠 LLM 估）：

| 变量 | 来源 |
|---|---|
| `n_kp` | `plan.json` 里该单元去重后的 **语义 kp** 数（见下方过滤规则） |
| `n_unit` | `plan.json` 的 `units[]` 数（讲解单元数） |
| `est_sec` | `plan.json` 的 `coverage.est_sec` |
| `has_procedure` | 该单元是否有“步骤/过程/证明”类 `kp`（由 `intent` 关键词判） |

> ⚠️ **`n_kp` 必须先过滤**。仓库实测：10 个真实 deck 里语义 kp 298 个、
> 页号派生 kp（`P04-xxx-2`）144 个 —— **噪声占 33%**，其中一个 deck 100% 是页号派生。
> 不过滤的话题量会被噪声推到上限，而真实可考的知识点没那么多。
>
> ```python
> def is_semantic(kp: str) -> bool:
>     """页号派生 kp（P01/P02… 开头）是 _kp_for() 的兜底产物，不是知识点。"""
>     return not re.match(r"^P\d\d", kp)
> ```
>
> 页号派生的 kp **仍然保留**在 `plan.json` 里（用于页面定位/锚点），
> 但**不进题量公式、不进概念图、不进薄弱点**。

**公式**（写死在 `difficulty.py`，可单测）：

```
objective = clamp(round(n_kp × 1.0), 2, 8)      # 每个知识点大致一道
short     = clamp(ceil(n_kp / 3),   1, 3)      # 每三个知识点一道简答
calc      = 1 if has_procedure else 0          # 数学/物理才有

total     = clamp(objective + short + calc, 3, 12)
```

**难度分布**：

```
easy 40% / medium 40% / hard 20%
若 n_kp <= 2（小单元）→ 不出 hard，比例转 easy 60% / medium 40%
```

**实例**：

| `n_kp` | objective | short | calc | total |
|---|---|---|---|---|
| 2 | 2 | 1 | 0 | **3** |
| 3 | 3 | 1 | 0 | **4** |
| 5 | 5 | 2 | 0 | **7** |
| 8 | 8 | 3 | 0 | **11** |
| 12 | 8 | 3 | 1 | **12**（上限） |

> 为什么上下限是 3 和 12：
> 下限 3 —— 少于 3 道，判分结果对薄弱点没有统计意义（BKT 更新一次只看一道题会跳）。
> 上限 12 —— 单人自学，一次练 12 道已经是一节课的量；再多学生就不做了。
>
> `n_kp` 取不到（`plan.json` 缺失或**语义 kp 为空**）→ 退到 `max(3, round(est_sec / 180))`，
> 即“每 3 分钟课时一道题”，仍取不到就用 5。
>
> **语义 kp 为空是一个真实情况**：仓库里「导数与微分及其应用」这个 deck 就是 28 个 kp 全是页号派生。
> 这种单元走课时兜底，而不是报错 —— 学生还是该有题可练。

---

## 5. 数据模型（SCHEMA_VERSION 5 → 6）

> `questions` 表已在助教文档 §2.2 定义（含 `status`/`rubric`/`step_model`）。
> 这里只加**教师侧独有**的两张表。
>
> **迁移顺序（两份文档的实施依赖）**：
>
> | 版本 | 内容 | 归属 | 必须先做 |
> |---|---|---|---|
> | v5 | 助教 11 张表 + `questions` + `profiles` 三列 | 助教 S1 | — |
> | v6 | `question_jobs` + `question_reviews` | 教师 T-S1 | **v5** |
>
> 所以实施顺序必须是 **助教 S1 → 教师 T-S1**。教师文档单独实施会因缺 `questions` 表而失败。

```sql
-- 出题任务（异步，形状对齐现有 unit_ppt_jobs）
CREATE TABLE IF NOT EXISTS question_jobs (
    id           TEXT PRIMARY KEY,        -- 'qj-xxxxxxxxxxxx'
    unit_id      TEXT NOT NULL,
    course_id    TEXT,
    status       TEXT NOT NULL,           -- queued | running | succeeded | failed | cancelled | interrupted
    request      TEXT,                    -- JSON {types,count,difficulty,kp,seed}
    stage        TEXT,                    -- anchors | generate | selfcheck | persist
    percent      REAL,
    log_tail     TEXT,                    -- JSON 数组，最后 40 行
    produced     INTEGER,                 -- 生成条数
    accepted     INTEGER,                 -- 自检通过条数
    question_ids TEXT,                    -- JSON
    error        TEXT,
    created_at   TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    elapsed_sec  REAL
);

-- 质量记录（无人工审核：这里存自检驳回与学生反馈）
CREATE TABLE IF NOT EXISTS question_reviews (
    id          TEXT PRIMARY KEY,
    question_id TEXT,
    action      TEXT,                     -- selfcheck_reject | selfcheck_edit | student_report
    reason      TEXT,
    diff        TEXT,                     -- JSON 修改前后（selfcheck_edit）
    reviewer    TEXT,                     -- 'auto'（自检） | profile_id（学生反馈）
    created_at  TEXT
);
```

**对账**：`app.py` 的 `_lifespan` 里加一行 `question_jobs.reconcile()` ——
上一个进程留下的 `queued/running` 标成 `interrupted`（和 `generation` / `course_builder` 完全同构）。
不加这一步，出题按钮会永久点不动。

---

## 6. HTTP 契约（`/api/v1`）

### 6.1 出题（异步）

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| `POST` | `/units/{unit_id}/questions` | `{count:"auto"\|int, types?:[], difficulty?:{...}, kp?:[], seed?:int, force?:bool}` | `202 {job_id,status:"queued"}` |
| `GET` | `/question-jobs/{job_id}` | — | `{id,status,stage,percent,produced,accepted,question_ids,log_tail,error}` |
| `GET` | `/question-jobs?unit_id=&status=` | — | 列表 |
| `POST` | `/question-jobs/{job_id}/cancel` | — | `{ok:true}` |

**`count` 默认 `"auto"`** → 走 §4.3 的公式（由单元内容定）。
传数字则覆盖公式（学生点“再来 3 道”时用）。`difficulty` 不传也走 §4.3 的分布。

**`force`**：默认 `false`。同单元已有 `available` 题时，`force=false` 直接返回已有题（`{reused:true}`），
不重复生成；`force=true` 才真的再出一批（学生主动要更多）。

> **为什么异步**：出 5~12 道题要跑 3 个阶段（锚点/生成/自检），秒级到分钟级。
> 同步接口会超时，且前端没法显示进度 —— 和「生成下一课 PPT」是同一个理由。

**降级**：无 `DEEPSEEK_API_KEY` → `503 unavailable`
`{"ok":false,"message":"出题需要模型，当前没有配置 key","code":"unavailable"}`
（**出题没有确定性兜底** —— 这与判分不同，必须诚实报错而不是给假题。）

**并发与幂等**（沿用现有 `unit_ppt_jobs` 的「全局单并发」）：

| 情况 | 行为 |
|---|---|
| 已有 `queued`/`running` 的 job（任意单元） | `409 conflict`："正在为另一个单元出题，稍后" |
| 同单元已有 `available` 题且 `force=false` | `200 {reused:true, question_count:N}`，不入队 |
| 同单元已有 `succeeded` 的 job 但题全被 retired | 允许重新入队 |
| 前端重复点击 | 前端禁用按钮 + 后端 409 双保险 |

> 为什么全局单并发：现有 `unit_ppt_jobs` 就是这么做的（占着名额时其他按钮点不动），
> 单人自学场景下并发出题只会抢带宽、拖慢两边。

### 6.2 自检与反馈（无人工审核）

**没有 `approve` / `reject` 接口** —— 单人自学，没人审。
题目能不能用，由 `③ 自检` 这一步决定（全过 → `available`，否则 → `retired`）。

剩下需要人工接口的只有两件事：**学生反馈**与**单题重生**。

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| `GET` | `/questions?status=retired&unit_id=` | — | 自检被丢的题 + 理由（诊断用，`/dev` 下） |
| `POST` | `/questions/{id}/report` | `{reason:"答案不对"\|"没学过"\|"看不懂", note?}` | `{quality_flag:"suspect"}`（写 `question_reviews.action='student_report'`） |
| `POST` | `/questions/{id}/regenerate` | `{seed?}` | `202 {job_id}`（单题重生成，走同一 job 表） |

> `report` 是学生端的“这题有问题”按钮。它是**学生唯一能影响题库的入口**，
> 而且只能标记、不能改 —— 与助教的 `quality_flag` 权限同一条规则。
>
> 与助教的区别：助教是**基于证据**标（连续错 + 与课件矛盾），
> 学生是**基于体验**标（看不懂/没学过）。两种都写同一个字段，`quality_note` 里写清楚来源。

### 6.3 负样本回读（契约③）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/questions/negative-samples?unit_id=&kp=` | 返回 `quality_flag='suspect'` 与 `retired` 的题（含理由），供出题 prompt 注入 |

### 6.4 触发时机：学完一个单元就出题

**主路径是自动的，不是学生主动要。**

```
学生上完这个单元
   ↓
运行器判定单元结束（或 POST /sessions/{id}/end）
   ↓
检查该单元是否已有 status='available' 的题
   ├─ 有  → 不重复出；recap 带上 existing_question_count
   └─ 无  → 自动入队 question_job（count="auto", force=false）
   ↓
课后小结页（/sessions/{id}/summary）出现「练 7 道题」按钮
```

**幂等规则**：

| 情况 | 行为 |
|---|---|
| 同单元已有 `available` 题 | 不再生成，`{reused:true}` |
| 已有题但全被标 `suspect` 或 `retired` | 视为无可用题 → 重新生成 |
| 学生点“再来几道” | `force=true`，`count` 可指定 |
| 学生在做题中又点“出题” | `409 conflict`（已有 open 作业） |

**为什么绑在“学完单元”而不是“随时可出”**：

1. 题是从这个单元的 `kp` 长出来的，**没学过就出题，等于考没学的内容**；
2. 出题有成本（3 个阶段 + 多次 LLM 调用），不能让学生随手触发；
3. 课后小结是天然的落点 —— 学生刚学完，记忆最热，正好练。

**降级**：`plan.json` 缺失 → 不出题，recap 里写 `practice: null` + 人话说明
（“这节课的课件还没备好，暂时不能出题”）。

### 6.5 失败时用户看到什么

| 故障 | 学生看到的 | 接口返回 |
|---|---|---|
| 无 key | 课后小结无"练题"按钮 + 一句提示 | `503 unavailable` |
| `plan.json` 未备好 | "这节课的课件还没备好，暂时不能出题" | `400 bad_request` |
| 生成全被自检丢掉（`accepted=0`） | "这次没出好，稍后再试" | job `status=failed` + `error` |
| 超时 / 进程重启 | "出题中断了，可重试" | job `status=interrupted`（reconcile） |

> 铁律：**不影响"课上完了"这个事实**。出题失败只影响练题入口，绝不回滚会话或进度。

---

## 7. 模块接口

### 7.0 两个先说清楚的前提

**① 教师 Agent 是 L1 工作流，不是 L2 Agent。**

助教是 L2（工具循环 + 自主决策），**教师不是**：它的步骤是固定的
（抽锚点 → 生成 → 自检 → 入库），没有"看情况决定下一步"。
所以教师侧**不需要** `agent_traces`、不需要 `run()` 循环、不需要工具面。
它只有 prompt + 纯函数 + 一个 job 状态机。

> 这是有意的：把固定流程做成 Agent 只会变慢变贵。
> 教师需要的"判断"很少，而且都能被 verifier 结构化检查。

**② Prompt 资产放哪。**

| 类型 | 位置 | 理由 |
|---|---|---|
| 出题 prompt（生成题干/选项/rubric/步骤） | `classroom/agents/teacher/prompts.py` | 与模块同层，改动跟代码走 |
| 锚点抽取 | **没有 prompt** | 纯函数，从 `plan.json` 读 |
| 自检 | **没有 prompt** | 纯函数 verifier |

> 不放 `TeachingFlow/promptpack/`：那是**流水线**（S0~S5）的模板库，
> 与课堂运行时的 prompt 资产已经分家（后者在 `llm.py` 的 `prompt_*` 函数里）。
> 教师侧沿用后者的做法：prompt 是**函数**，不是 yaml 文件 —— 参数化、可单测、能直接拼上下文。

```
classroom/agents/teacher/
├─ source.py        QuestionSource 协议 + TeacherSource
├─ anchors.py       ★ 从 plan.json 抽可考锚点（确定性，无 LLM）
├─ generator.py     按 (kp,type,difficulty) 生成题目（LLM）
├─ rubric.py        ★ 生成/校验 rubric（Σweight=1、aliases 非空、与 answer 不矛盾）
├─ step_model.py    ★ 生成/校验步骤模型（Σscore=满分、步骤可解）
├─ difficulty.py    难度参数与自检（目标正确率区间）
├─ dedupe.py        同单元相似题干查重（字符 n-gram + kp）
└─ verifiers.py     QUESTION_VERIFIERS（纯函数表）
```

```python
# anchors.py —— 确定性，可单测，不花 token
def extract_anchors(unit_row: dict, *, max_per_kp: int = 4) -> list[dict]:
    """从 plan.json 的 units[].kp / summary / anchors 抽：
    [{kp, kind:"definition|relation|example|procedure", text, slide, anchor_id}]
    """

# generator.py
async def generate_one(anchor: dict, *, type: str, difficulty: str,
                       negative: list[dict], llm, seed: int | None) -> dict:
    """生成一道题（契约①的形状）。negative 是 §6.3 的负样本。"""

# rubric.py
def check_rubric(q: dict) -> dict:
    """{ok, why}：
    - 每条有 text 与 weight，Σweight ≈ 1.0（±0.01）
    - 每条至少 1 个 alias（否则判分时匹配不到）
    - rubric 的要点不能与 answer 全文重复（那是"抄答案"不是要点）
    """

# step_model.py
def check_step_model(q: dict) -> dict:
    """{ok, why}：Σscore == 满分；步数 2~8；首步是已知、末步是结论。"""

# verifiers.py —— 全部纯函数，无 LLM、无网络
QUESTION_VERIFIERS = {
    "kp_exists":        ...,   # kp 在 kp_nodes 里
    "rubric_complete":  ...,   # 主观题必须有 rubric，且结构合法
    "step_model_valid": ...,   # 计算题必须有 step_model，且分值和对得上
    "answer_solvable":  ...,   # 客观题 answer_key ∈ options
    "no_answer_in_stem":...,   # 题干不能泄漏答案
    "difficulty_matches":...,  # 难度自评与参数一致
    "not_duplicate":    ...,   # 与已有题不重复
}
```

### 7.1 「自检不过」具体是什么样（逐项给反例）

每一项都必须能说清楚"什么情况下不过"，否则它只是装饰。

| 检查项 | 什么算不过（具体例子） | 不过的后果 |
|---|---|---|
| `kp_exists` | 模型返回 `kp:["光合作用光反应"]`，但该单元 `kp_nodes` 里只有 `photosynthesis-light` | 判分后无法归错题本、无法算薄弱点 —— **题废了** |
| `rubric_complete` | ① 主观题 `rubric=[]`；② 权重和 `= 0.7`；③ 某要点 `aliases=[]` | 权重和 ≠ 1 → 学生全答对也拿不到满分，或分数超满分 |
| `step_model_valid` | 步骤 `score` 之和 `= 8`，但题目 `score=10`；或步数为 1 / 超过 10 | 助教的 `step_monotonic` 校验失败，**永远拿不到满分** |
| `answer_solvable` | 选择题 `answer_key="E"` 但 `options` 只有 A~D；或答案指向"以上都不对" | 学生选对了判错 |
| `no_answer_in_stem` | 题干里写了"（答案为 B）"、"显然 A 正确" | 白送分，且污染薄弱点统计 |
| `difficulty_matches` | 参数要 `hard`，但生成的题是"背定义"（模型自评 `easy`） | 难度分布失控，§4.3 的比例失效 |
| `not_duplicate` | 与同单元已有题题干相似度 `> 0.85` | 同一知识点重复考，浪费时间 |

### 7.2 不过之后：分两类，不是一律丢弃

这一点很重要 —— **「不过」不等于「丢掉」**。

| 类型 | 判定 | 处理 | 例子 |
|---|---|---|---|
| **结构坏了** | 救不回来 | `status='retired'` + 写 `question_reviews(action='selfcheck_reject')` | `rubric=[]`、`kp` 不存在、`answer_key` 不在选项里 |
| **数值/标注可修** | 确定性修复即可 | **修复后入库**，写 `selfcheck_edit` + `diff` | 权重和 0.7 → **归一化到 1.0**；步骤分 8 → **按比例缩放到 10**；难度自评不符 → **重标**为实际值 |

**修复必须是确定性的**（纯函数，可单测），不允许再调 LLM“改一改”——
那就成了自评自改的反思环，§10.3 已经说过它在无法验证的任务上会变差。

```python
def repair(q: dict) -> tuple[dict, list[str]]:
    """返回 (修好的题, 修了什么)。只做数值归一化与重标，不改语义。"""
    notes = []
    # 权重归一化
    w = sum(p["weight"] for p in q["rubric"])
    if w and abs(w - 1.0) > 0.01:
        for p in q["rubric"]:
            p["weight"] = round(p["weight"] / w, 4)
        notes.append(f"rubric 权重和 {w:.2f} → 1.0")
    # 步骤分缩放到满分
    s = sum(st["score"] for st in q.get("step_model", {}).get("steps", []))
    if s and abs(s - q["score"]) > 0.01:
        k = q["score"] / s
        for st in q["step_model"]["steps"]:
            st["score"] = round(st["score"] * k, 2)
        notes.append(f"步骤分 {s:.1f} → {q['score']:.1f}")
    return q, notes
```

### 7.3 一个健康度指标：`accepted / produced`

`question_jobs` 存了 `produced`（生成了几道）与 `accepted`（入库几道）。
**这个比值是 prompt 质量的体温计**：

| 比值 | 含义 | 该做什么 |
|---|---|---|
| ≥ 0.9 | 健康 | 不用管 |
| 0.6~0.9 | 有点差 | 看 `retired` 的理由分布，调 prompt |
| < 0.6 | prompt 或锚点抽取有问题 | **先修锚点**（§4.1），不要先调 prompt |

> 这个指标比"看几道题觉得还行"靠谱得多，而且不花 token。
>
> 不要自动重试：重试只会把成本翻倍、把同样的错再犯一遍。
> 把理由留在 `question_reviews` 里，下次出题把高频失败项写进 prompt 的“约束”段。

### 7.4 锚点长什么样（拿真实 deck 举例）

`extract_anchors()` 的输出（以仓库里的「单一变量对照实验」deck 为例）：

```json
[
  {"kp": "single-variable", "kind": "definition",
   "text": "每次只改变一个变量，其他条件保持相同",
   "slide": 12, "anchor_id": "s12-sh02-p01"},
  {"kp": "independent-dependent", "kind": "relation",
   "text": "自变量是自己改变的量，因变量是随之变化的量",
   "slide": 15, "anchor_id": "s15-sh01-p03"},
  {"kp": "four-steps", "kind": "procedure",
   "text": "提出问题 → 作出假设 → 设计实验 → 得出结论",
   "slide": 8, "anchor_id": "s08-sh03-p02"}
]
```

- **`kind` 决定能出什么题型**：`definition` → 选择/填空/判断；`procedure` → 步骤题；`relation` → 简答。
  这就是 `has_procedure`（§4.3 的 `calc` 项）的判据 —— 有 `procedure` 类锚点才出计算/步骤题。
- **`anchor_id` 只存不依赖**：它让题目可回溯到课件那一行（学生可以点回去看），
  但课件重新解析后锚点会变 —— 失效只影响“点回课件”，**不影响判分**（判分只认 `rubric`/`step_model`）。
- **只从 `is_semantic(kp)` 的单元抽**（§2.3 的过滤）—— 页号派生 kp 的锚点不进题库。

---

## 8. 四条设计决策

| # | 决策 | 理由 |
|---|---|---|
| **D1** | **没有 `rubric` 的主观题 / 没有 `step_model` 的计算题不入库** | 助教判分依赖它们。入库一道判不了的题，比不入库更糟 —— 它会污染错题本和薄弱点 |
| **D2** | **难度是显式参数 + 目标正确率区间** | [2510.19265](https://arxiv.org/abs/2510.19265)：「生成难一点的题」不可靠 |
| **D3** | **无人工审核：自检全过才入库（`auto_approve` + 硬门槛）** | 产品是单人自学，**没有老师可审题**。所以自检从“建议”变“门槛”：不过就不入库。学生端提供“这题有问题”反馈作为事后补救 |
| **D4** | **出题无确定性兜底，没 key 就 503** | 判分可以降级成规则；**出题不能** —— 假题比没有题危害更大 |
| **D5** | **题量由单元内容定（§4.3），不是固定值** | 单元有大有小。固定 5 道题会在小单元上过度考、在大单元上漏考。公式用 `n_kp` 这个已有事实，不靠 LLM 估 |
| **D6** | **触发绑在“学完单元”，不随时可出** | 题从 `kp` 长出来；没学过就出题等于考没学的内容 |

---

## 9. 分阶段

| 阶段 | 交付 | 验收 |
|---|---|---|
| **T-S1** | `anchors.py` + `generator.py`（客观题）+ `rubric.py`（主观题）+ `verifiers.py`（**硬门槛**）+ `question_jobs` + **内部函数 `generate_batch()`**（不起 HTTP） | 取一个真实单元，`count="auto"` 算出的题量与实际语义 `n_kp` 对得上；直调 `generate_batch()` 能入库 |
| **T-S2** | **HTTP 异步接口**（§6.1）+ 学生反馈（`report`）+ 查重 + 难度自检 + `retired` 诊断页 | 前端能看进度；自检不过的题不出现在学生面前；学生能标“这题有问题” |
| **T-S3** | `step_model.py`（计算题）+ 负样本回读 + `regenerate` | 计算题能被助教的 `align_steps` 正确对齐 |

> **为什么 T-S1 不起 HTTP**：出题的核心风险是「题好不好」，不是「接口通不通」。
> 先把 `generate_batch()` 跑通、拿真实单元测出 `accepted/produced` 比值，
> 确认质量可接受，再把 job 外壳套上 —— 否则会先花时间调进度条，而题还是废的。

### 验收口径（关键：不是"题看起来不错"）

| # | 检验 | 通过标准 |
|---|---|---|
| 1 | **助教可判性** | 出的题全部能过助教侧 `verifiers`（`points_coverage` / `step_monotonic`） |
| 2 | **rubric 自洽** | `Σweight = 1.0`；每条有 alias；要点不与答案全文重复 |
| 3 | **kp 对齐** | 每题 `kp` ∈ 该单元的 `kp_nodes`；不跨单元乱挂 |
| 4 | **难度可控** | 三档各出 5 题，人工标注正确率落在目标区间内 |
| 5 | **EQGBench 五维** | 用 [EQGBench](https://arxiv.org/abs/2508.10005) 的五维框架人工抽检 20 题 |
| 6 | **可复现** | 同 `gen_meta.seed` 重跑得到同题（或高度相似） |

> 第 1 条是最硬的：**教师出的题，助教判不了就是废题**。
> 这也是为什么 §2 要先定契约 —— 两边接口不一致时，最先崩的就是这里。

---

## 10. 两个 Agent 的边界（一句话对照）

| | 教师 Agent | 助教 Agent |
|---|---|---|
| 本质 | **生成** | **判断** |
| 写什么 | `questions` / `question_jobs` / `question_reviews` | `submissions` / `mistakes` / `weak_points` / `qa_*` |
| 唯一越界写 | — | `questions.quality_flag`（只能标可疑） |
| 失败代价 | 学生学到错的东西 | 错题本污染 |
| 验证 | rubric 自检（硬门槛，无人工） | verifier 纯函数（可判定） |
| 无 key 时 | **503**（不能造假题） | 降级到规则（能判就行） |

---

## 11. 还剩什么没定

下面三条已在前文给出默认答案，只需你点头或否：

| # | 已给默认 | 位置 |
|---|---|---|
| 1 | 出题失败不影响“课上完了”，只隐藏练题按钮 | §6.5 |
| 2 | 自检不过分两类：可修的修，修不了的 `retired` + 理由 | §7.2 |
| 3 | 学完不练不催（不弹窗不推送） | §6.4 |

**真正还没定的（影响实现范围）**：

| # | 问题 | 建议 |
|---|---|---|
| 4 | 是否要支持“从已有题库改题”（同 kp 换问法）？ | T-S2 做（复用 `dedupe` 的相似度） |
| 5 | 学生反馈入口放哪？ | 作业页每题旁一个“这题有问题” |
| 6 | 一个单元重复学（续学）时要不要重新出题？ | **不重新出**，复用已有题；学生要新的走 `force=true` |

## 12. 完成度自评

| 项 | 状态 |
|---|---|
| 与助教的三个窄接口（字段级） | ✅ 已定 |
| 数据模型（两张表 + 迁移顺序） | ✅ 已定 |
| HTTP 契约（含并发/幂等/降级/失败表现） | ✅ 已定 |
| 题量/难度/题型如何确定（确定性公式） | ✅ 已定 |
| 自检 7 项 + 修复/丢弃分流 + 健康度指标 | ✅ 已定 |
| 模块划分与 prompt 资产位置 | ✅ 已定 |
| 分阶段与验收标准 | ✅ 已定 |
| 具体 prompt 文本 | ❌ 实施时写（属代码，不属接口设计） |
| 前端页面 | ❌ 不在范围（只定契约） |
| 班级/教师端 | ❌ 永久不做（单人自学） |

> **结论**：接口设计层面已完成。剩下的是实施（T-S1~T-S3）与三个待定项。
