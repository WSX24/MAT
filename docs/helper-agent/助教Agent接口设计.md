# 助教 Agent · 能力清单与接口设计 v1

> 状态：设计稿（未实施）。契约风格与 [正式版设计.md](正式版设计.md) §4 一致：
> 前缀 `/api/v1`、成功响应不带 `ok`、错误统一 `{ok:false,message,code}`（`app/errors.py`）。
> 答疑 Agent 已**解散**，其 Q-01~Q-06 全部并入本 Agent，不再单独存在。

## 0. 一句话

学生学完一个单元 → **教师 Agent 出题** → 学生作答 → **助教 Agent 判分 / 归错 / 找薄弱点 / 出学情**
→ 学生有疑问时**助教 Agent 答疑**（分层讲解 + 多轮追问 + 溯源 + 同类题）。

助教 Agent 只有两条腿：**判分分析链** 与 **答疑链**。两者共用 `llm.LLM` 与 `profiles`。

---

## 1. 能力清单（按依赖程度分级）

### 1.1 一档：零依赖题目，现在就能做完

| 编号 | 能力 | 依赖 | 说明 |
|---|---|---|---|
| Q-01 | 实时问答 | `llm.answer_stream` + `prompt_answer` | 现有 `machine.py` 的 `ANSWERING` 已具备；本 Agent 把它**脱离课堂**独立成会话 |
| Q-02 | 分层讲解 | 新增 `level` 参数 + 新提示词 | 基础版 / 进阶版两套 prompt，同一 `LLM` |
| Q-03 | 解题过程展示 | 新提示词（CoT） | 输出 `reasoning` 字段，与正文分开 |
| Q-06 | 多轮追问 | 新增 `qa_turns` 表 | 上下文按轮落库，跨请求保持 |

### 1.2 二档：只依赖「题目数据结构」，不依赖「谁出题」

| 编号 | 能力 | 依赖 | 说明 |
|---|---|---|---|
| — | **13 张新表**（§2） | 新增 sqlite 迁移（v5） | 只加不删；含概念图/经验库/轨迹 |
| — | **概念图** `kp_nodes` / `kp_edges` | `plan.json` 的 `kp` + `routes` | 从现有数据即可建，不需教师 Agent |
| A-01 | 客观题判分 | 纯确定性代码 | 选择/填空/判断，**不需要 LLM**，可 100% 单测 |
| A-02 | 主观题要点匹配 | `rubric`（要点+aliases）+ LLM | **要点抽取 → 逐点判定 → 确定性合成**（§4.1） |
| A-03 | 步骤分评分 | `step_model` + **结构化对齐** | 对齐不用 LLM（TutorGym 证据），LLM 只解释 |
| A-04 | 错题归类 | 概念图 + `kp` 快照 | 按知识点归档错题本 |
| A-05 | 薄弱点提取 | **BKT-lite 确定性更新** | LLM 不参与计算，只写解释 |
| A-06 | 学情报告 | 聚合 + 渲染 | **只有个人报告**（单人自学，无班级） |
| Q-04 | 错题溯源 | 概念图前置链（`prereq_chain`） | 沿 `prerequisite` 边找最早失守的一环 |
| Q-05 | 同类题推送 | 题库检索（`kp` + `type`） | 排除 `quality_flag='suspect'` |

### 1.3 三档：必须等教师 Agent

| 项 | 原因 |
|---|---|
| 题目**内容质量** | 题干是否贴合本单元、干扰项是否合理、要点是否覆盖、难度是否分层 —— 这些是生成侧的事 |

> 结论：**除"题从哪来"，助教 Agent 现在可以全量搭完并全量离线测试。**

### 1.4 题源抽象（让链路今天就通）

```python
# classroom/agents/teacher/source.py（S3 才真正接教师）
class QuestionSource(Protocol):
    name: str
    async def generate(self, *, unit_id: str, kp: list[str], types: list[str],
                       count: int, difficulty: str = "medium") -> list[dict]: ...
```

| 实现 | 何时可用 | 说明 |
|---|---|---|
| `ImportedSource` | ✅ 现在 | `POST /questions/import` 直接塞题（从外部题库/手工 JSON 导入） |
| `DeckSource` | ✅ 现在 | 从 deck 的 `kp` + `summary` **规则式**生成占位题（非 LLM） |
| `TeacherSource` | ⏳ 将来 | 教师 Agent 出题后写题库，**助教侧零改动** |

---

## 2. 数据模型 v2（`store/schema.sql`，SCHEMA_VERSION 4 → 5）

> **v2 说明**：本节已按 §10.6 的 9 处修正重写。相对 v1 的改动用 **★** 标出。
> 口径同 [db.py](../../store/db.py)：只加不删、全 `IF NOT EXISTS`、版本记 `meta.schema_version`。

### 2.1 改动清单（先看这个，再看 SQL）

| # | v1 | v2 | 依据 |
|---|---|---|---|
| 1 | `points` 只有 `{id,text,weight}` | **★** 加 `aliases[]`（同义表述），判分靠它做语义匹配 | AutoSCORE / SteLLA |
| 2 | 无 | **★** `questions.intent`（这题考什么）——伪问题反向匹配要它 | Human-Like Grading |
| 3 | 无 | **★** `questions.quality_flag` + `quality_note`：助教**唯一的写题库权限** | GradeOpt 反向信号 |
| 4 | `kp` 是扁平 JSON 数组 | **★** 新建 `kp_nodes` / `kp_edges` 概念图；`questions.kp` 退化为**快照** | SINKT / L-HAKT / TransKT |
| 5 | `submissions.detail` 一个大 JSON | **★** 拆成 `point_hits` / `step_align` / `verifier` 三个字段 | TIKTOC（细粒度才可追踪） |
| 6 | `submissions` 直接覆盖 | **★** 加 `regrade_of` 链，重判可追溯 | §5 决策 D2 |
| 7 | `weak_points.score_rate` 推算 | **★** 改 BKT-lite：`p_mastery` + `alpha/beta`，**确定性更新** | §10.4 |
| 8 | 无 | **★** `pedagogy_experiences`：第四层记忆（教学经验库） | REAT |
| 9 | 无 | **★** `agent_traces` + `verifier_runs`：决策轨迹与校验记录 | §9.2 构件 6 |

### 2.2 题库

```sql
-- source: teacher | imported | deck | deleted
-- 写入者：教师 Agent（或手动导入）；助教**只读**（除 quality_flag）
CREATE TABLE IF NOT EXISTS questions (
    id            TEXT PRIMARY KEY,
    unit_id       TEXT,
    course_id     TEXT,
    type          TEXT,        -- choice | fill | judge | short | calc
    stem          TEXT,
    options       TEXT,        -- JSON [{"key":"A","text":"..."}]
    answer        TEXT,        -- 参考答案原文（主观题）
    answer_key    TEXT,        -- 客观题：'A' | '对' | 填空文本
    intent        TEXT,        -- ★ 这题考什么（一句话，供伪问题反向匹配）
    rubric        TEXT,        -- ★ JSON 要点表，见下
    step_model    TEXT,        -- ★ JSON 步骤模型（calc/proof 用），见下
    kp            TEXT,        -- ★ 快照 JSON ["unit2-vocab"]；真源是 kp_nodes；只存语义 kp
    difficulty    TEXT,        -- easy | medium | hard（★ 显式参数，不是形容词）
    score         REAL,
    source        TEXT,
    status        TEXT,        -- ★ draft | pending_review | available | retired
    quality_flag  TEXT,        -- ★ ok | suspect（助教唯一可写字段）
    quality_note  TEXT,        -- ★ 存疑理由（人话）
    gen_meta      TEXT,        -- ★ JSON {model,params,seed,job_id}，出题可复现
    approved_by   TEXT,        -- ★ 审核人（auto | <profile_id>）
    approved_at   TEXT,
    created_at    TEXT
);
```

> **字段归属**（两张文档共用的契约）：
>
> | 字段 | 教师写 | 助教读 | 助教写 |
> |---|---|---|---|
> | `stem/options/answer/answer_key/intent/rubric/step_model/kp/difficulty/score` | ✅ | ✅ | ❌ |
> | `status`（draft→pending_review→available→retired） | ✅ | ✅（只取 `available`） | ❌ |
> | `quality_flag` / `quality_note` | 读（当负样本） | ✅ | ✅ **唯一写权限** |
>
> 助教**只选 `status='available'` 且 `quality_flag != 'suspect'` 的题**。这两道门槛写在 SQL 里，不靠调用方记得。

**`rubric` 的形状**（A-02 的判分依据，逐点独立判定）：

```json
[
  {"id":"p1","text":"能说出光合作用发生在叶绿体","weight":0.4,
   "aliases":["叶绿体中进行","chloroplast"],"evidence_required":true},
  {"id":"p2","text":"提到光反应与暗反应两阶段","weight":0.6,
   "aliases":["光反应、暗反应","光依赖/光不依赖"],"evidence_required":true}
]
```

**`step_model` 的形状**（A-03 的结构化对齐基准，**不是**让 LLM 判对错）：

```json
{
  "given":   ["f(x)=x^2-2x"],
  "target":  "求 f 在 x=1 处的切线方程",
  "steps": [
    {"id":"s1","goal":"求导","expect":"f'(x)=2x-2","score":2},
    {"id":"s2","goal":"求斜率","expect":"f'(1)=0","score":2},
    {"id":"s3","goal":"求切点","expect":"f(1)=-1","score":2},
    {"id":"s4","goal":"写方程","expect":"y=-1","score":4}
  ]
}
```

### 2.3 概念图（★ 新增）

```sql
CREATE TABLE IF NOT EXISTS kp_nodes (
    id         TEXT PRIMARY KEY,   -- 沿用 plan.json 的 kp 字符串，如 'unit2-vocab'
    course_id  TEXT,
    unit_id    TEXT,
    name       TEXT,               -- 人话名（学生看到的就是它）
    aliases    TEXT,               -- JSON 同义表述
    kind       TEXT,               -- ★ semantic | page_derived
    difficulty TEXT,               -- easy | medium | hard
    order_index INTEGER
);

CREATE TABLE IF NOT EXISTS kp_edges (
    src_kp TEXT,                   -- 前置
    dst_kp TEXT,                   -- 后继
    kind   TEXT,                   -- prerequisite | part_of | related
    PRIMARY KEY (src_kp, dst_kp, kind)
);
```

**⚠️ 先过滤：`kp` 有两类，必须分开**

仓库实测（10 个真实 deck）：语义 kp **298** 个、页号派生 kp **144** 个 —— 噪声占 **33%**。
其中一个 deck（「导数与微分及其应用」）**28 个 kp 全是页号派生**。

| 类型 | 样子 | 来源 | 进概念图？ | 进薄弱点？ |
|---|---|---|---|---|
| `semantic` | `pack-usage` / `four-steps` / `derivative-geometry` | 备课 Agent 命名 | ✅ | ✅ |
| `page_derived` | `P04-1pack用法讲解-2` / `P02-离散的核心概念12个一` | `script_gen._kp_for()` 兜底 | ❌ | ❌ |

```python
def is_semantic(kp: str) -> bool:
    """页号派生 kp（P01/P02… 开头）是 _kp_for() 的兜底产物，不是知识点。"""
    return not re.match(r"^P\d\d", kp)
```

为什么必须过滤：`P04-1pack用法讲解-2` 作为"薄弱知识点"显示给学生完全没法看，
而且每个页号都是独立 kp，BKT 永远学不出东西。

**从哪来**（S1 就能建，不需要教师 Agent）：

| 来源 | 得到什么 |
|---|---|
| `plan.json` 的 `units[].kp`（**只取 `is_semantic`**） | 节点（`kind='semantic'`） |
| `plan.json` 的 `routes[].when.comprehension` + `fork/merge` | `revisit` 边 |
| `units.order_index` + 同一 `chapter` | `part_of` 边 |
| 单元内 kp 出现顺序 | 弱 `prerequisite` 边（标 `inferred=1`） |

> 说明：`inferred` 边只用于「推题方向」，不用于「判分」。判分只认 `questions.kp`。
>
> **`name` 怎么来**：`kp` 本身是英文/拼音短标签（如 `pack-usage`），学生看不懂。
> S1 先直接用 kp 字符串当 `name`；教师出题时顺手用 `intent` 补一个中文名（不阻塞）。

### 2.4 作业与作答

```sql
CREATE TABLE IF NOT EXISTS assignments (
    id           TEXT PRIMARY KEY,
    profile_id   TEXT,
    unit_id      TEXT,
    title        TEXT,
    question_ids TEXT,         -- JSON 顺序数组
    status       TEXT,         -- open | submitted | graded
    created_at   TEXT,
    due_at       TEXT
);

CREATE TABLE IF NOT EXISTS submissions (
    id            TEXT PRIMARY KEY,
    assignment_id TEXT,
    profile_id    TEXT,
    question_id   TEXT,
    answer        TEXT,
    score         REAL,
    max_score     REAL,
    verdict       TEXT,        -- correct | partial | wrong | suspect
    point_hits    TEXT,        -- ★ JSON 逐要点判定
    step_align    TEXT,        -- ★ JSON 逐步对齐（A-03）
    verifier      TEXT,        -- ★ JSON 跑过哪些 verifier、结论
    graded_by     TEXT,        -- auto | llm（单人自学：无人可手判）
    degraded      INTEGER,     -- 1 = LLM 不可用，走了规则兜底
    regrade_of    TEXT,        -- ★ 上一次判分的 submission_id（链式可追溯）
    graded_at     TEXT
);
```

**`point_hits`**（A-02 的核心产物，**分数由它确定性算出**）：

```json
[{"point_id":"p1","hit":true, "confidence":0.92,
  "evidence":"在叶绿体里进行的","judged_by":"llm"},
 {"point_id":"p2","hit":false,"confidence":0.81,
  "evidence":"","judged_by":"llm","note":"只提到光反应"}]
```

**`step_align`**（A-03：先对齐，再解释；**对齐不用 LLM**）：

```json
[{"step_id":"s1","status":"ok",     "matched":"f'(x)=2x-2","score":2},
 {"step_id":"s2","status":"ok",     "matched":"f'(1)=0",   "score":2},
 {"step_id":"s3","status":"missing","matched":"",          "score":0},
 {"step_id":"s4","status":"wrong",  "matched":"y=x-1",     "score":0}]
```

**`verifier`**（外部可判定信号，见 §4.2）：

```json
[{"name":"score_bounds","ok":true},
 {"name":"points_coverage","ok":true},
 {"name":"unit_consistency","ok":false,"why":"参考答案与课件第3页矛盾"}]
```

### 2.5 错题本与薄弱点

```sql
CREATE TABLE IF NOT EXISTS mistakes (
    profile_id    TEXT,
    question_id   TEXT,
    unit_id       TEXT,
    kp            TEXT,        -- JSON 快照（留当时口径）
    wrong_times   INTEGER,
    evidence_count INTEGER,    -- ★ 支撑"已掌握"的证据数
    last_wrong_at TEXT,
    status        TEXT,        -- open | reviewing | mastered
    PRIMARY KEY (profile_id, question_id)
);

-- ★ 改 BKT-lite：确定性更新，LLM 不参与
CREATE TABLE IF NOT EXISTS weak_points (
    profile_id TEXT,
    kp         TEXT,
    attempts   INTEGER,
    wrong      INTEGER,
    p_mastery  REAL,           -- ★ 掌握概率（BKT 后验），学生看到的是这个
    alpha      REAL,           -- ★ Beta 先验 α（冷启动兜底）
    beta       REAL,           -- ★ Beta 先验 β
    score_rate REAL,           -- 展示用（= 1 - wrong/attempts）
    level      TEXT,           -- weak | normal | strong（由 p_mastery 阈值定）
    updated_at TEXT,
    PRIMARY KEY (profile_id, kp)
);
```

**BKT-lite 参数与更新**（写死在 `analysis.py`，可配置）：

```
p_init = 0.30   p_learn = 0.15   p_slip = 0.10   p_guess = 0.20
level:  p_mastery < 0.40 → weak ;  < 0.75 → normal ;  else strong
```

> 为什么不用 LLM：[2403.14661](https://arxiv.org/abs/2403.14661) 显示微调 LLM 约等于 BKT、
> 不如专用 KT 模型。LLM 只负责把 `p_mastery` **翻译成人话**（Explainable KT）。
>
> **只对语义 kp 建模**（§2.3 的 `is_semantic`）：页号派生 kp 不进 `weak_points`。
> 否则 BKT 会对 `P04-xxx-2` 这种一次性标签建状态，永远学不出东西。

### 2.6 学情报告

```sql
CREATE TABLE IF NOT EXISTS reports (
    id         TEXT PRIMARY KEY,
    scope      TEXT,           -- personal（★ 单人自学：只有个人，没有班级）
    profile_id TEXT,
    course_id  TEXT,
    period     TEXT,           -- 'W03'（课程内相对周） | '2026-W47'（ISO 周，跨课程兜底）
    week_start TEXT,           -- ★ '2026-11-02' 真实日期（学生看不懂“第3周”是哪几天）
    week_end   TEXT,           -- ★ '2026-11-08'
    payload    TEXT,           -- JSON；数字由确定性计算，结论段由 LLM 写
    created_at TEXT
);
```

**周的算法：从课程生成那天算起（不是自然周）**

```python
def learning_week(created: date, today: date) -> tuple[int, date, date]:
    n = max(1, (today - created).days // 7 + 1)   # 锚点 = courses.created_at
    start = created + timedelta(days=(n - 1) * 7)
    return n, start, start + timedelta(days=6)

period = f"W{n:02d}"        # → "W03"
```

| 场景 | 结果 |
|---|---|
| 建课后 1 个月才开始学 | 第 1 周报告是“没学” —— **这是有用信息**，不抹掉 |
| 中断 2 个月后回来 | 直接跳到第 12 周（进度没推进，符合直觉） |
| 同时学两门课 | 各自算周，各自出报告 |
| `today < created_at`（时钟错乱） | clamp 到 `W01` |

> **为什么不用自然周（ISO）作为主路径**：单人自学没有对齐对象（没班级），
> 自然周会出现“休假两周 → 两个空白周报告”；而课程本身有周期
> （`course_builder` 需求里的 `weeks: 6`），“第 3 周 / 共 6 周”天然对齐。
>
> **ISO 周只在一种情况用**：跨课程的整体报告（“最近 7 天”类滑动窗口），
> `period` 写 `2026-W47`。字符串格式本身就区分两种口径，不需要额外字段。

**`payload` 的形状**（数字全部来自确定性计算，只有 `conclusion` 是 LLM 写的）：

```json
{
  "period": "W03",
  "week_range": "2026-11-02 ~ 2026-11-08",
  "study":  {"sessions": 6, "minutes": 142, "units_touched": 3, "qa_count": 18},
  "practice":{"assignments": 4, "questions": 26, "correct": 17,
              "partial": 5, "wrong": 4, "suspect": 0,
              "score_rate": 0.68},
  "weak_points": [
    {"kp": "unit2-vocab", "name": "词汇基础", "p_mastery": 0.31, "level": "weak", "attempts": 9},
    {"kp": "four-steps",  "name": "四步流程", "p_mastery": 0.52, "level": "normal", "attempts": 6}
  ],
  "trend": [{"week": "W02", "score_rate": 0.55}, {"week": "W03", "score_rate": 0.68}],
  "conclusion": "这周你把主要精力放在词汇上，正确率从 55% 升到 68%。『词汇基础』还没稳，建议先把错题重做一遍。"
}
```

**铁律**：`study` / `practice` / `weak_points` / `trend` 全部由 SQL + BKT 算；
`conclusion` 是 LLM 写的，且**必须引用上面的数字**（prompt 里把数字当事实块传进去）。
LLM 不可用 → `conclusion` 为空字符串，报告照常出。

### 2.7 答疑

```sql
CREATE TABLE IF NOT EXISTS qa_sessions (
    id              TEXT PRIMARY KEY,
    profile_id      TEXT,
    unit_id         TEXT,
    level           TEXT,      -- basic | advanced（Q-02）
    strategy_policy TEXT,      -- ★ auto | fixed:<strategy>（见 §4.4）
    created_at      TEXT,
    updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS qa_turns (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    qa_id     TEXT,
    ts        TEXT,
    role      TEXT,            -- student | assistant
    text      TEXT,
    reasoning TEXT,            -- Q-03 思维链（与正文分开）
    strategy  TEXT,            -- ★ hint|worked_example|socratic|simplify|encourage|give_answer|diagnose
    citations TEXT,            -- ★ JSON 引用的课件位置 [{slide,anchor,quote}]
    leak_guard TEXT,           -- ★ JSON {"blocked":bool,"reason":"","rewritten":bool}
    refs      TEXT,            -- JSON 溯源 / 同类题
    kind      TEXT             -- answer | trace | similar
);
```

### 2.8 第四层记忆：教学经验库（★ 新增）

```sql
CREATE TABLE IF NOT EXISTS pedagogy_experiences (
    id            TEXT PRIMARY KEY,
    scope         TEXT,        -- global | course | kp
    course_id     TEXT,
    kp            TEXT,
    situation     TEXT,        -- 抽象化的困境（"学生能背定义但不会代入数值"）
    strategy      TEXT,        -- 哪种策略有效
    outcome_delta REAL,        -- 效果增量（后续同 kp 得分变化）
    evidence_count INTEGER,
    source_qa_id  TEXT,
    created_at    TEXT
);
```

> 来源：[REAT](https://arxiv.org/abs/2609.29804) 的 Observer-Critic-Mentor 蒸馏。
> **跨会话/跨单元积累** —— 这是前三层记忆（本次对话 / 这个学生 / 这门课的知识）之外的新东西：
> **“这类困境该怎么教”**。冷启动为空，随使用积累；检索时按 `kp + situation` 相似度注入。
>
> ⚠️ 单人自学场景下它**不是“教研资产”**（没有别的学生可共享），
> 而是“这个学生在类似困境上，哪种讲法有效过”。机制不变，语义变了。

### 2.9 决策轨迹与校验记录（★ 新增）

```sql
CREATE TABLE IF NOT EXISTS agent_traces (
    id          TEXT PRIMARY KEY,
    ts          TEXT,
    profile_id  TEXT,
    mode        TEXT,          -- grader | tutor
    goal_type   TEXT,          -- grade | diagnose | practice | report
    goal_text   TEXT,
    steps       TEXT,          -- JSON [{reason,tool,args_digest,result_digest}]
    outcome     TEXT,          -- done | escalate | partial
    budget_used INTEGER,
    budget_max  INTEGER
);

CREATE TABLE IF NOT EXISTS verifier_runs (
    id           TEXT PRIMARY KEY,
    trace_id     TEXT,
    subject_kind TEXT,         -- submission | assignment | mistake | report
    subject_id   TEXT,
    verifier     TEXT,         -- 见 §4.2
    ok           INTEGER,
    why          TEXT,
    payload      TEXT,         -- JSON 原始观测
    ts           TEXT
);
```

### 2.10 `profiles` 扩展（解决 §6 两个缺口）

现有 `profiles` 只有 `id / name / created_at`。v2 追加三个**可空**字段（走 `ALTER`，非破坏性）：

```sql
-- 迁移分支：if current < 5: （新增列）
-- 单人自学：无 class_name（没有班级）、无角色字段（没有老师/学生之分）
ALTER TABLE profiles ADD COLUMN grade      TEXT;   -- 年级（如 "高一"）
ALTER TABLE profiles ADD COLUMN ability    TEXT;   -- basic | medium | advanced（可空）
```

**`ability` 为空时的推断公式**（写死在 `analysis.py`，确定性）：

```
ability = advanced  if mean(p_mastery over 有作答的 kp) >= 0.75
        = medium    if >= 0.40
        = basic     其他 / 无任何作答（冷启动）
```

> 这个推断只用于 **Q-02 选讲解深度**，不影响判分。学生手动设置了 `ability` 就以它为准。

---

## 3. HTTP 契约 v2（`/api/v1`）

> 相对 v1 的变化：新增概念图与质量标记两组；`submit` 响应改成逐要点/逐步骤；
> 答疑增加 `strategy` 与 `leak_guard`；新增 `/dev` 轨迹查询。

### 3.1 题库

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| `GET` | `/questions?unit_id=&kp=&type=&quality=&status=&limit=` | — | `[{id,unit_id,type,stem,kp,difficulty,score,source,status,quality_flag}]`（**不含答案**） |
| `POST` | `/questions/import` | `{items:[{type,stem,options?,answer?,answer_key?,intent?,rubric?,step_model?,kp?,difficulty?,score?}]}` | `{added,ids}` |
| `POST` | `/units/{unit_id}/questions` | `{types,count,difficulty,kp?}` | 教师未接 → `503` + 人话 |
| `GET` | `/questions/{id}/rubric` | — | `{intent,rubric,step_model}`（教师/教研看，学生不暴露） |
| `PATCH` | `/questions/{id}/quality` | `{flag:"ok"\|"suspect",note}` | `{ok:true}` —— **助教唯一的写题库权限** |
| `DELETE` | `/questions/{id}` | — | 软删 `source='deleted'` |

> `PATCH /quality` 的语义很窄：**只能标记"这题有问题"，不能改题**。
> 教师 Agent 下次出题时读 `quality_flag='suspect'` 的同类题作为负样本 —— 这就是 §9.7 的闭环。
>
> **`status` 归属教师侧**：助教侧的组卷/检索**只选 `status='available'` 且 `quality_flag != 'suspect'`**。
> 出题流程与状态机见 [`教师Agent出题接口设计.md`](教师Agent出题接口设计.md)。

### 3.2 概念图

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/kp-graph?course_id=&unit_id=` | `{nodes:[{id,name,difficulty,unit_id}], edges:[{src,dst,kind,inferred}]}` |
| `GET` | `/kp-graph/{kp}/prereq?depth=3` | 前置链（Q-04 溯源用） |
| `POST` | `/kp-graph/rebuild` | `{course_id}` → 从 `plan.json` 重建（幂等） |

### 3.3 作业与作答

> **作业从哪来（单人自学）**：学生**学完一个单元**，系统自动出题（教师 Agent，见
> [教师Agent出题接口设计.md](教师Agent出题接口设计.md) §6.4），然后在课后小结页给一个“练 N 道题”按钮。
> 所以 `POST /assignments` 的**典型调用方是前端点“练”**，不是老师布置。

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/assignments` | `{profile_id?,unit_id,question_ids?\|count?,title?}`；不传 `question_ids` 就按 §3.3.1 自动组卷 |
| `GET` | `/assignments?profile_id=&status=&unit_id=` | 列表 |
| `GET` | `/assignments/{id}` | 题目（**不含答案与 rubric**） |
| `POST` | `/assignments/{id}/submit` | `{answers:[{question_id,answer}]}` → 见下 |
| `POST` | `/assignments/{id}/regrade` | `{question_ids?}` → 新建 `regrade_of` 链，不覆盖历史 |
| `GET` | `/submissions?assignment_id=` | 列表（含 `point_hits` / `step_align`） |
| `GET` | `/submissions/{id}` | 单条全量（含 `verifier`） |

`submit` 响应（**v2：判分过程对前端透明**）：```json
{
  "assignment_id": "a_...", "status": "graded",
  "score": 7.5, "max_score": 10,
  "items": [
    {"question_id":"q1","type":"choice","verdict":"correct","score":2,"max_score":2,
     "point_hits":null,"step_align":null,"degraded":false},
    {"question_id":"q2","type":"short","verdict":"partial","score":3.5,"max_score":8,
     "point_hits":[
       {"point_id":"p1","hit":true,"evidence":"在叶绿体里进行的"},
       {"point_id":"p2","hit":false,"note":"只提到光反应"}],
     "step_align":null,"degraded":false},
    {"question_id":"q3","type":"calc","verdict":"partial","score":4,"max_score":10,
     "step_align":[
       {"step_id":"s1","status":"ok"},{"step_id":"s2","status":"ok"},
       {"step_id":"s3","status":"missing"},{"step_id":"s4","status":"wrong"}],
     "point_hits":null,"degraded":false},
    {"question_id":"q4","type":"short","verdict":"suspect","score":null,
     "verifier":[{"name":"unit_consistency","ok":false,
                  "why":"参考答案与课件第3页矛盾"}],
     "note":"这题参考答案疑似有误，已标记，暂不计入成绩"}
  ],
  "weak_points":[
    {"kp":"unit2-vocab","p_mastery":0.31,"level":"weak","score_rate":0.5}]
}
```

> `verdict="suspect"` 是 v2 新增的**第五种结论**：宁可判「不知道」，
> 也不给一个污染错题本的分数（§10.3 的「求助/拒绝」构件）。

#### 3.3.1 自动组卷规则（不传 `question_ids` 时）

组卷是**纯 SQL 选择**，不调 LLM。参数不传就取默认：

```
1. 过滤：WHERE unit_id=? AND status='available' AND quality_flag!='suspect'
2. 分层：按 difficulty 分三桶（easy / medium / hard）
3. 取数：默认 easy 40% / medium 40% / hard 20%；count 默认取该单元 available 题量（上限 12）
4. 排序：同 kp 的题不连续放（打散），避免连续三道考同一个点
5. 不足：某桶题不够 → 从其他桶补；仍不足 → 有多少给多少（不报错）
```

| 情况 | 行为 |
|---|---|
| 该单元 `available` 题为 0 | `400 bad_request`："这个单元还没有可练的题" |
| `count` 大于可用题量 | 取可用题量，响应带 `requested` / `served` 两个数 |
| 学生之前做过这批题 | **默认仍包含**（重复练是有意的）；前端可传 `exclude_done=true` 排掉已做对的 |

> **与教师侧题量公式（教师文档 §4.3）的区别**：
> 那个公式决定**出几道题**（生成时）；这里决定**练几道题**（组卷时）。
> 默认两者相等，但学生可以只练其中一部分（比如只练 `hard`）。

### 3.4 错题本 / 薄弱点 / 学情

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/profiles/{id}/mistakes?unit_id=&kp=&status=` | 按 `kp` 分组；带 `evidence_count` |
| `PATCH` | `/profiles/{id}/mistakes/{question_id}` | `{status}`；→ `mastered` 需过 `check_evidence` verifier |
| `GET` | `/profiles/{id}/weak-points?course_id=` | `[{kp,p_mastery,level,attempts,wrong,score_rate}]` |
| `POST` | `/profiles/{id}/weak-points/recompute` | 幂等重算（BKT 全量回放） |
| `POST` | `/reports` | `{course_id,period}`（scope 固定 `personal`，profile 取当前档案） |
| `GET` | `/reports?course_id=` | 列表（只有个人报告） |
| `GET` | `/reports/{id}` | `{id,scope,period,payload}` |

### 3.5 答疑

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| `GET` | `/qa/strategies` | — | `[{id,name,when,risk}]`（§4.4 的枚举） |
| `POST` | `/qa/sessions` | `{profile_id?,unit_id?,level?,strategy_policy?}` | `{qa_id,level,strategy_policy}` |
| `GET` | `/qa/sessions/{qa_id}` | — | `{qa_id,level,turns:[{role,text,reasoning,strategy,citations,leak_guard,refs,ts}]}` |
| `POST` | `/qa/sessions/{qa_id}/ask` | `{text,level?,want_cot?,question_id?,strategy?}` | 见下 |
| `POST` | `/qa/sessions/{qa_id}/strategy` | `{strategy}` | `{strategy}` |
| `GET` | `/qa/sessions/{qa_id}/similar?question_id=` | — | `[{id,type,stem,kp,difficulty}]`（Q-05） |

`ask` 响应：

```json
{
  "turn_id": 42,
  "strategy_used": "socratic",
  "answer": "你想想，如果 f'(1)=0，那这条线是平的还是斜的？",
  "reasoning": null,
  "citations": [{"slide":3,"anchor":"s03-sh01-p02","quote":"导数为 0 表示切线水平"}],
  "refs": {"kp_chain":["unit1-derivative","unit1-limit"],"root_cause":"unit1-limit"},
  "leak_guard": {"blocked":true,"reason":"学生直接索要答案，改为引导","rewritten":true},
  "degraded": false
}
```

**`leak_guard` 是硬规则，不是提示词**：输出前过一道确定性检查 ——
若 `strategy != "give_answer"` 且文本包含最终答案/完整解题步骤 → 拦下重写。
对应 [ACL 2026 答案泄漏鲁棒性](https://arxiv.org/abs/2604.18660)。

### 3.6 课上提问不动

> **一条补充契约**：`POST /sessions/{id}/end` 的 `recap` 加一个字段（向后兼容，不改现有字段）：
>
> ```json
> {"recap": {"...": "原有字段不变",
>            "practice": {"question_count": 7, "ready": true, "assignment_id": null}}}
> ```
>
> `practice=null` 表示这节课出不了题（课件未备/无 key），前端就不显示“练题”按钮。
> 生成题目是**异步**的：结束会话只负责**入队**，不阻塞 recap 返回。

`/ws/classroom/{session_id}` 的 `input` 帧与 `machine.py` 的 `ANSWERING` 相位**完全不变**。
助教答疑是课外独立通道。

### 3.7 /dev（`CLASSROOM_DEV=1` 才开）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/dev/agent-traces?profile_id=&mode=` | 决策轨迹（§2.9） |
| `GET` | `/dev/verifier-runs?subject_id=` | 校验记录 |
| `GET` | `/dev/experiences?kp=` | 教学经验库（观察蒸馏质量） |

---

## 4. 模块接口 v2

```
classroom/agents/
├─ teacher/
│  └─ source.py            QuestionSource 协议 + TeacherSource（S3，未建）
└─ assistant/
   ├─ _sql.py              ✅ S1  transaction 上下文（sqlite 单写者，§12.4）
   ├─ grading.py           ✅ S1  A-01 / A-02 / A-03
   ├─ verifiers.py         ✅ S1  10 个外部可判定纯函数（§10.3）
   ├─ analysis.py          ✅ S1  A-04 / A-05 / Q-04 + 学周
   ├─ kp_graph.py          ✅ S1  概念图构建 / 前置链
   ├─ qa.py                ⏳ S2  Q-01 / Q-02 / Q-03 / Q-06
   ├─ strategies.py        ⏳ S2  策略枚举与选择约束
   ├─ experiences.py       ⏳ S3  教学经验蒸馏与检索
   └─ sources.py           ⏳ S3  ImportedSource / DeckSource
```

> **实施时的偏差（已采纳）**：SQL 没有放进 `store/repo.py`，而是新建了同层的
> `store/repo_assistant.py`。理由：`repo.py` 已 21KB、护着 613 条课堂主线用例，
> 只服务「课程/单元/会话/进度」那条线；13 张助教表混进去会让它从“读得完”变成“只能搜”。
> 依赖方向不变（`app` → `store`），分层线也没变：
> **`repo_assistant.py` 只做单表/简单联表读写；跨表计算（BKT 回放、溯源、学周）在 `analysis.py`。**

### 4.1 判分（A-01 / A-02 / A-03）

```python
# ---------- A-01：客观题，纯函数，零 LLM ----------
def grade_objective(q: dict, answer: str) -> dict:
    """选择/判断/填空。返回 {score,max_score,verdict}。
    填空：先精确匹配 answer_key，再匹配 aliases，最后大小写/全半角归一。"""

# ---------- A-02：主观题，三段式（★ v2 核心改动）----------
def extract_points(q: dict, answer: str) -> list[dict]:
    """要点抽取：把学生答案压成 2~3 条候选要点（LLM）。
    输出只是"候选"，不是分数 —— 这是 AutoSCORE 的 Z。"""

def judge_point(point: dict, candidates: list[dict]) -> dict:
    """逐点判定：一个要点只问一次"学生表达里有没有这个意思"（LLM）。
    返回 {point_id,hit,confidence,evidence}。"""

def compose_score(point_hits: list[dict], rubric: list[dict]) -> dict:
    """★ 分数合成：纯函数、确定性、可单测。
    score = Σ(weight_i × hit_i) × max_score
    只要 hit 确定，分数就一定 —— 不允许 LLM 直接给总分。"""

async def grade_short(q: dict, answer: str, *, llm) -> dict:
    """串起三段：extract → judge(逐点) → compose。
    LLM 不可用 → 关键词/别名命中兜底 + degraded=1。"""

# ---------- A-03：步骤分，先对齐后解释（★ v2 核心改动）----------
def align_steps(step_model: dict, answer: str) -> list[dict]:
    """★ 结构化对齐，不用 LLM：按"目标关键词 + 表达式规范化"把学生行匹配到参考步骤。
    返回 status ∈ ok|wrong|missing|extra。
    TutorGym 显示 LLM 判步骤对错不如随机，所以这一步必须是确定性的。"""

def score_steps(step_align: list[dict], step_model: dict) -> dict:
    """★ 纯函数：ok 拿满、wrong 拿 0、missing 拿 0；extra 不扣分（鼓励多写）。"""

async def explain_steps(step_align: list[dict], q: dict, *, llm) -> str:
    """只有"部分正确"时才调 LLM，且只负责解释，不改分。"""

def grade_question(q: dict, answer: str) -> dict | Awaitable[dict]:
    """按 q['type'] 分派：objective 同步；short/calc 返回 awaitable。"""
```

### 4.2 校验器（★ 新增，替代 v1 的 `llm.verify`）

```python
# verifiers.py —— 全部纯函数，签名统一，无 LLM、无网络
Verifier = Callable[[dict, dict], dict]   # (result, state) -> {ok, why, payload}

VERIFIERS: dict[str, Verifier] = {
    # 判分
    "score_bounds":       ...,   # 0 ≤ score ≤ max_score；非 NaN
    "points_coverage":    ...,   # 每个 rubric 要点都有 hit 判定，无遗漏
    "step_monotonic":     ...,   # ok 步骤的分之和 ≤ 总分
    "unit_consistency":   ...,   # 参考答案与课件/plan.json 不矛盾（查引用）
    # 作业
    "kp_exists":          ...,   # kp 在 kp_nodes 里
    "questions_available":...,   # 题量够，且不含 quality_flag='suspect'
    # 错题
    "verdict_not_correct":...,   # 只对 partial/wrong 记错题
    # 掌握
    "evidence_sufficient":...,   # 至少 N 道同 kp 题连续正确才允许 mastered
    # 答疑
    "no_answer_leak":     ...,   # strategy != give_answer 时不得含最终答案
    "on_topic":           ...,   # 与当前单元/问题相关（关键词+引用命中）
}

def run_verifiers(names: list[str], result: dict, state: dict) -> dict:
    """跑一组校验；任一失败 → {ok:False, failed:[...]}。
    结果落 verifier_runs，并写进 submissions.verifier。"""
```

**四条使用铁律**（来自 §10.3）：

1. verifier 必须是**外部可判定**的（查库/纯函数），不能是「让模型再看看」。
2. 生成者与批评者分离：`judge_point` 与 `compose_score` 不同模型/不同 prompt。
3. 修订硬限 **≤ 2 轮**。
4. **`ok` 必须是可返回的正常结论** —— 校验通过就直接结束，不为了"多反思一轮"而重写。

### 4.3 分析（A-04 / A-05 / A-06 / Q-04）

```python
# analysis.py —— 全部同步，纯 sqlite + 纯函数
def record_mistake(conn, profile_id: str, question: dict, sub: dict) -> None:
    """A-04：verdict ∈ {partial,wrong} 才记；kp 取题目快照；evidence_count 归零。"""

def bkt_update(prior: float, correct: bool, *, params=BKT) -> float:
    """★ A-05 的核心：确定性 BKT 后验。同样的输入永远得到同样的 p_mastery。"""

def recompute_weak_points(conn, profile_id: str, *, course_id=None) -> list[dict]:
    """★ 全量回放 submissions（按时间序）→ BKT → 写 weak_points。幂等。"""

def prereq_chain(conn, kp: str, *, depth: int = 3) -> list[str]:
    """★ Q-04：沿 kp_edges 反向走 prerequisite，返回前置链。"""

def trace_root_cause(conn, profile_id: str, question_id: str) -> dict:
    """Q-04：题目 kp → 前置链 → 找链上 p_mastery 最低且 attempts>0 的那一环。"""

def build_report(conn, *, scope, profile_id, course_id, period) -> dict:
    """A-06：数字全部确定性计算；只有"结论段"由 LLM 写，且必须引用数字。"""
```

### 4.4 答疑（Q-01 / Q-02 / Q-03 / Q-06）

```python
# strategies.py —— 策略显式枚举（★ v2 改动）
STRATEGIES = {
    "diagnose":       "先问一两个问题定位卡在哪",
    "hint":           "给一句提示，不给步骤",
    "socratic":       "拆成引导性子问题，让学生自己说出下一步",
    "simplify":       "换更小的数字/更具体的例子重讲",
    "worked_example": "完整示范一道同类题（讲思路，不讲答案）",
    "encourage":      "接住情绪，给一个门槛更低的下一步",
    "give_answer":    "直接给答案（仅当学生已尝试 ≥2 次且明确要求）",
}

def allowed_strategies(state: dict) -> list[str]:
    """★ 约束而非自由发挥：
    - 未作答过 → 不给 give_answer
    - 本题已错过 ≥2 次 → 优先 socratic/simplify，禁止再重复 hint
    - 学生情绪负面 → 先 encourage
    """
```

```python
# qa.py
async def ask(conn, qa_id: str, text: str, *, level: str, want_cot: bool,
              question_id: str | None, strategy: str | None, llm) -> dict:
    """Q-01/02/03/06。
    流程：读最近 N 轮 + 学生状态 + 教学经验库
        → 选 strategy（在 allowed_strategies 里）
        → 生成（带 citations）
        → leak_guard 硬检查（no_answer_leak）
        → 落 qa_turns 两条
    """

def similar_questions(conn, question_id: str, *, limit: int = 3) -> list[dict]:
    """Q-05：同 kp + 同 type 优先；排除 quality_flag='suspect'；不足则退到同 kp。"""
```

### 4.5 教学经验（★ 新增）

```python
# experiences.py
def distill(conn, qa_id: str, *, llm) -> dict | None:
    """REAT 的 Observer-Critic-Mentor 简化为两步：
    Observer：这段对话发生了什么困境
    Critic：哪个策略起了作用（用后续得分变化当信号）
    → 写入 pedagogy_experiences（scope=global，跨单元/跨会话复用）
    """

def retrieve(conn, *, kp: str | None, situation: str, limit: int = 3) -> list[dict]:
    """按 kp 精确 + situation 相似度取经验，注入 prompt（最多 3 条，防污染）。"""
```

### 4.6 概念图

```python
# kp_graph.py
def rebuild(conn, *, course_id: str) -> dict:
    """从 plan.json 重建 nodes/edges（§2.3 的四条来源）。幂等。"""

def ensure_kp(conn, kp: str, *, name: str = "", course_id: str = "",
              unit_id: str = "") -> None:
    """题目入库时顺手补节点，避免 kp 悬空。"""
```

### 4.7 题源

```python
class QuestionSource(Protocol):
    name: str
    async def generate(self, *, unit_id: str, kp: list[str], types: list[str],
                       count: int, difficulty: str) -> list[dict]: ...
```

| 实现 | 何时 | 说明 |
|---|---|---|
| `ImportedSource` | ✅ 现在 | `POST /questions/import` |
| `DeckSource` | ✅ 现在 | 从 `kp` + `summary` 规则式生成占位题（非 LLM） |
| `TeacherSource` | ⏳ S3 | 教师 Agent；**出题流程按 §10.5：抽锚点 → 生成 → rubric 自检** |

### 4.8 Prompt 资产放哪

| 类型 | 位置 | 说明 |
|---|---|---|
| 要点抽取 / 逐点判定（A-02） | `agents/assistant/prompts.py` | 新增，与 `llm.py` 的 `prompt_*` 同风格（**函数**，不是 yaml） |
| 步骤解释（A-03） | 同上 | 只在“部分正确”时用 |
| 分层讲解（Q-02）/ 策略（Q-03/Q-06） | 同上 | 按 `level × strategy` 组合参数化 |
| 现有课上答疑（`prompt_answer` / `prompt_rephrase`） | `llm.py`（**不动**） | 课堂主线，与课外答疑共用 persona，不共用生命周期 |

> 为什么不放 `TeachingFlow/promptpack/`：那是**流水线**（S0~S5）的模板库；
> 课堂运行时的 prompt 一直在 `llm.py` 里以函数形式存在，助教沿用同一种写法。
>
> **与教师侧的关系**：教师侧 `agents/teacher/prompts.py`（生成题），助教侧 `agents/assistant/prompts.py`（判题/讲题），
> 两边互不 import —— 共享的只有 `questions` 表的数据契约，不是 prompt。

---

## 5. 五条设计决策（写进代码注释，别改）

| # | 决策 | 理由 |
|---|---|---|
| **D1** | **A-01 判分不用 LLM** | 选择/填空/判断是确定性映射。走 LLM 只会引入不确定性，还会在没有 key 时把一条本该 100% 正确的能力降级掉 |
| **D2** | **判分可重算，但历史不覆盖** | 重算写新行 `regrade_of=<旧 id>`，旧行保留。错题本/薄弱点随之 `recompute`（幂等）。**不许 UPDATE 覆盖历史**，否则学生看到分数变了却查不到原因 |
| **D3** | **答疑与课堂会话解耦** | 课堂 `ANSWERING` 有"回答完必须回主线"的硬约束；课外答疑不该被这个约束绑住。共用 prompt 资产，不共用生命周期 |
| **D4** | **分数只能由确定性代码算** | `compose_score` / `score_steps` / `bkt_update` 都是纯函数。LLM 只能输出"要点命中/步骤状态"这类**中间判断**，不能输出总分。这条挡掉 90% 的判分事故 |
| **D5** | **单人自学：无角色、无班级、无审核人** | 系统只有“学生自己”一个用户。所以：学情报告只做个人；题目审核不能靠人（见教师文档 D3）；任何需要“老师”参与的设计一律不做 |

---

## 6. 两个缺口：已关闭

> 两条都已定案，不再是"待定"：缺口① **永久不做**；缺口② 已按建议写进 §2.10。

> 这两条原本是"待定"，为了让接口能一次设计完整，**v2 已按建议方案写进 §2.10**。
> 如果你选 B，只需改字段，不影响其余设计。

### 缺口①：班级 —— **已关闭，不需要**

**产品定位是「单个学生自学」**：没有班级、没有老师、没有同学。所以：

- `profiles` **不加** `class_name`；
- `reports.scope` **只有** `personal`；
- A-06 只出**个人**学情报告，不存在的“班级报告”不做。

> 这条不是“暂缓”，是**永久不做**。如果将来要做班级，那是另一个产品形态（教师端），
> 应该新建 `classes` / `class_members` + 角色体系，而不是给 `profiles` 加字段。

### 缺口②：没有「学生水平」字段 → Q-02 分层讲解靠猜

`profiles` 只有 `name`。Q-02 要"按能力水平调整深度"，现在只能从 `weak_points` 反推。

- **A（v2 已采用）**：`profiles` 加 `grade TEXT`（年级）+ `ability TEXT`（basic/medium/advanced，可空）。
  空则按 `weak_points` 的 `p_mastery` 均值推断（§2.10 给了公式）。
- **B**：纯推断，不加字段。冷启动时只能给默认 `basic`。

---

## 7. 分阶段（与 §1 分级对应）

| 阶段 | 交付 | 依赖 |
|---|---|---|
| **S1** | v5 迁移（**13 表** + `profiles` 三列）+ 概念图重建 + A-01/A-02/A-03 判分（含 `verifiers.py`）+ A-04/A-05（BKT）+ 导入题 + 作业/作答/错题/薄弱点接口 | 无（全离线可测） |
| **S2** | `AssistantAgent` 循环 + `agent_traces` + `ScriptedLLM` 测试骨架；Q-01/02/03/06 答疑（含策略枚举与 `leak_guard`）+ Q-04 溯源 + Q-05 同类题 + A-06 学情报告 | 无 |
| **S3** | `pedagogy_experiences` 蒸馏与检索；`TeacherSource` 接教师 Agent，`POST /units/{id}/questions` 从 503 变 200 | 教师 Agent 出题 |
| **S4** | 长周期评测（多会话/多天）+ EQGBench 五维验收 | S1~S3 |

**验收口径（S1）**：手工导入 5 道题 → 建作业 → 交卷 → 判分 → 错题本出现 → 薄弱点算对，
全流程离线、无 key 也能跑。断言方式按 §9.9：**不变量 + 轨迹性质 + 反事实 + 降级 + 权限**，
不断言"输出等于 X"。

**验收口径（S2）**：同一句话、不同学生状态 → 工具序列不同；
学生索要答案 → `leak_guard.blocked=true`；
服务商不支持 tools → 退 JSON 约定仍能跑。

---

## 8. 为什么它是 Agent，而不是「会查库的对话 LLM」

### 8.1 四条判据（缺一条就退化成对话 LLM）

| # | 判据 | 对话 LLM | 助教 Agent |
|---|---|---|---|
| 1 | **工具面**：能改变环境，不只是输出文本 | 只输出文本 | 能落 `submissions` / `mistakes` / `assignments` |
| 2 | **自主循环**：自己决定调哪个工具、几轮 | 单轮问答 | 模型自己排「读状态 → 溯源 → 检索 → 推题 → 讲解」 |
| 3 | **跨会话记忆**：状态在库里，不在 messages 里 | 上下文窗口一关就忘 | `mistakes` / `weak_points` 长期存续 |
| 4 | **主动触发**：不等用户开口 | 必须有人问 | 交卷后自动跑「判分 → 归错 → 重算 → 推题」 |

**判据 2 是分水岭**：Agent 味不在「用了 LLM」，在「**LLM 决定下一步做什么**」。
硬编码 `判分 → 归错 → 报告` 三步走，那叫工作流，不叫 Agent。

### 8.2 诚实分级：12 条需求里只有一部分该 Agent 化

| 层 | 做法 | 对应需求 | 理由 |
|---|---|---|---|
| **L0 纯函数** | 确定性代码，无 LLM | A-01 客观题判分、A-04 归错、A-05 聚合 | 把确定性做成 Agent 是**退步**：慢、贵、不可复现 |
| **L1 工作流** | 固定步骤 + LLM 节点 | A-02 要点匹配、A-03 步骤分、A-06 报告渲染 | 步骤本身是确定的，只有中间一步需要判断 |
| **L2 Agent** | 工具面 + 循环 + 记忆 + 主动 | **答疑链（Q-01~Q-06）、错题溯源、判分复核、学情结论** | 需要「看情况决定下一步」 |

→ 所以 §3 的接口是**能力面**（每个能力一个端点，可被前端/工作流直接调），
而 §8 的 Runtime 是**决策面**（模型自己组合这些能力）。两者不冲突：
端点让能力可测、可回放；Runtime 让体验像助教而不是像搜索框。

### 8.3 骨架复用现有样板：`course_builder.py`

仓库里**已经有这个模式**，不新发明：

| 现有实现 | 位置 | 助教复用点 |
|---|---|---|
| `_TOOLS` 工具声明 | `course_builder.py:471` | 照抄结构，换工具集 |
| `_ask_model(..., tools=..., tool_choice="auto")` | `:400` | 直接复用 |
| 服务商不认 tools → 退化成 JSON 约定 | `:392 _worth_json_retry` / `:375 _TOOL_JSON_HINT` | 直接复用（**这是不崩的关键**） |
| `_apply_tool_reply` 执行工具调用 | `:834` | 换 `_dispatch_tool` |
| `_pending_tool` 挂起等人 | `:260` | 答疑里「要不要再练一组？」用它 |

### 8.4 工具面（助教 Agent 的"手脚"）

> **v2 修订**：工具表已对齐 §2 的 13 张表与 §4 的模块接口。

```python
# agents/assistant/tools.py
ASSISTANT_TOOLS = [
    # ---- 读：学生状态与知识底座 ----
    "get_student_state",        # 错题/薄弱点/进度/水平 → 一句话画像
    "get_submission_detail",    # 某次作答的 point_hits / step_align
    "search_questions",         # 题库检索（同 kp + 同 type，排除 suspect）
    "prereq_chain",             # ★ kp_edges 反向走前置链（替代 v1 的 trace_knowledge_chain）
    "read_unit_content",        # 本单元讲什么（outline / plan.json）
    "retrieve_experience",      # ★ 教学经验库检索（§2.8）
    "infer_intended_question",  # ★ 伪问题反向匹配：他以为在问什么

    # ---- 写：改变环境（有副作用，这是 Agent 的硬标志）----
    "grade_answer",             # 判分并落 submissions（走 verifiers）
    "record_mistake",           # 落错题本
    "assign_practice",          # 建作业（推同类题）
    "mark_mastered",            # 需过 evidence_sufficient 校验
    "flag_question_quality",    # ★ 唯一写题库的权限：只标 suspect + 理由

    # ---- 生成 ----
    "explain_with_level",       # 分层讲解（带 strategy 枚举）
]
```

**工具面隔离**（沿用《双脑三体方案设计》（`docs/双脑三体方案设计.md`）§0.4 铁律 3「权限靠工具面隔离，不靠提示词」）：

| Agent | 有 | 没有 |
|---|---|---|
| 助教 | 上表全部 | `write_questions` / `update_question` / `delete_question` |
| 教师 | `write_questions` 等 | 一切判分/错题/学情写入 |

> 注意：`flag_question_quality` 写的是 `quality_flag` 字段，**不是题目内容**。
> 它也不属于 `write_questions` —— 助教能"举报"题，不能"改题"。

判分 Agent 拿不到 `write_questions`，就算提示词被越狱也出不了题 —— 权限是结构性的。

### 8.5 一次真实的工具循环（Q-04 溯源）

学生问：**「这道题我为什么错了？」**

```
模型决定 → get_student_state(profile, question)
         ← 观察到：该生在 unit2-vocab 上 3 次作答全错
模型决定 → prereq_chain("unit2-vocab")
         ← 观察到：前置 kp = unit2-words（词汇基础），该生从未练过
模型决定 → search_questions(kp="unit2-words", type="fill", limit=3)
         ← 拿到 3 道基础题
模型决定 → assign_practice(profile, questions=3)
         ← 建了一条作业（**环境被改变了**）
模型决定 → explain_with_level(level="basic", root_cause="unit2-words")
         ← 输出讲解
模型结束
```

同一句话再问一次，**工具序列可能不同**（因为学生状态变了 / 已经有作业了）—— 这就是 Agent。
纯对话 LLM 只能给一段解释，改不了任何状态。

### 8.6 记忆四层（v2 修订）

| 层 | 存哪 | 作用 |
|---|---|---|
| 1 短期（本次对话） | `qa_turns` | Q-06 多轮追问 |
| 2 长期（这个学生） | `mistakes` / `weak_points` / `submissions` | 「这个学生一直卡在哪」 |
| 3 语义（知识底座） | `kp_nodes` / `kp_edges` / `plan.json` | 「这个知识点是什么、前置是谁」 |
| 4 **教学经验（跨会话）** | `pedagogy_experiences` | 「这个学生在类似困境上，哪种讲法有效过」（REAT） |

对话 LLM 只有第 1 层。助教的判断力主要来自 2~4 层 —— **库里的状态就是它的记忆**。
第 4 层是 v2 新增的：它不属于任何单个学生，是**教研资产**。

### 8.7 主动触发（最能体现 Agent 的一条）

交卷后**不需要学生开口**，后台跑一轮：

```
判分（L0） → 归错（L0） → 重算薄弱点（L0）
                              ↓
              发现某个 kp 从 normal 掉到 weak
                              ↓
        Agent 决定：search_questions → assign_practice
                              ↓
              前端收到 notify：「你在『词汇基础』上连续错了 3 次，
                                  给你挑了 3 道更基础的题，要做吗？」
```

这一步是**模型判断要不要推**，不是固定规则。规则版（`score_rate < 0.4` 就推）可以做兜底，
但默认走 Agent 决策 —— 这样它才不会变成「烦人的自动推送」。

### 8.8 怎么验证它真的是 Agent（验收标准）

| # | 检验 | 通过标准 |
|---|---|---|
| 1 | **工具轨迹可见** | 每次 `run` 落一条 `agent_traces`（或复用 `events`），能看到调了哪些工具、顺序、结果摘要 |
| 2 | **序列非固定** | 同一句话、不同学生状态 → 工具序列不同（写一条用例断言） |
| 3 | **无 tools 降级不崩** | 服务商不支持 tools → 退化 JSON 约定（复用 `_worth_json_retry`），再不行 → 规则兜底 |
| 4 | **无 key 降级不崩** | LLM 不可用 → A-01 照常、答疑回课件原文、`degraded=1` |
| 5 | **权限是结构性的** | 助教的工具白名单里断言没有 `write_questions` |

> 第 5 条对应一张新表（S2 加）：
> `agent_traces` / `verifier_runs` 已在 §2.9 定义，**S1 就建**（不是 S2）——
> 没有它们，Agent 与对话 LLM 在运维上**无法区分**，出问题只能靠猜。

---

## 9. 怎么才算「真正的 Agent」

> §8 的四条判据是**必要条件，不是充分条件**。工具面 + 循环 = **function calling**，
> 任何人写五个函数就能声称自己有 Agent。真正的分界线在下面这些地方。

### 9.1 先分清两个词：能力面 ≠ 自主性

| | 内容 | 谁提供 |
|---|---|---|
| **能力面** | 工具、循环、API | 工程（写出来就有） |
| **自主性** | 目标、校验、信念、求助、预算、轨迹 | **系统结构**（设计出来的） |

一句话：**工具让 Agent 能做，自主性让它知道自己该做什么、做完没有、做错了怎么办。**
工作流只有前者。

### 9.2 六个自主性构件（缺一个就掉一档）

| # | 构件 | 没有它会怎样 | 助教里的落点 |
|---|---|---|---|
| 1 | **目标 + 完成判据** | 循环变成「多调几次工具然后硬收尾」 | `goal={type:"diagnose", done_when:"找到根因并给出下一步"}`，模型自己返回 `done` |
| 2 | **自我校验（verify）** | 判错了也照发，错题本被污染 | 判分后自查：这个 0 分合理吗？参考答案本身有问题吗？ |
| 3 | **信念修正** | 学生永远「薄弱」（只累加不修正） | 新证据推翻旧结论：`weak → normal` 要有路径 |
| 4 | **求助 / 拒绝** | 硬编一个答案糊弄学生 | 「这题参考答案疑似有误，已标记」——**不判** |
| 5 | **预算自觉** | 一个「为什么错」调 40 次工具 | 步数/时间/token 上限，超了诚实交代而非假装完成 |
| 6 | **决策轨迹** | 出问题只能猜；学生问「为什么这么判」答不上 | `agent_traces`：每步的 reason + tool + 结果摘要 |

### 9.3 助教的四个真实决策点（证明它确实有判断空间）

没有决策点的 Agent 是工作流化了妆。助教至少有四处**可能走不同路**：

| # | 情境 | 可能的走法 | 取决于 |
|---|---|---|---|
| **D-a** | 学生说「我懂了」 | ①信他，放过 ②出 1 道检验题 ③换个说法再确认 | 历史：他上次说懂了结果错了 2 次 |
| **D-b** | 作答部分命中要点 | ①给部分分 ②判错 ③**给分但标记「表达问题」** | 是没理解还是没说清 —— 这决定该不该推同类题 |
| **D-c** | 问题超出本单元 | ①展开讲 ②卖关子「马上就讲」 ③明确说不涉及 | 与当前进度的距离（现有 `prompt_answer` 的 forward 分支就是这个） |
| **D-d** | 这题反复出问题 | ①照判 ②**回写「题目存疑」给教师 Agent** | 学生反复答错但反馈说“这题有问题”/ 与课件矛盾 |

**D-d 是最值钱的一条**：它把助教从「判分器」变成「会质疑题目的助教」。

### 9.4 三条反事实检验（怎么证明它不是工作流）

| # | 检验 | 工作流 | 真 Agent |
|---|---|---|---|
| 1 | **把 LLM 换成固定选择，还能跑通吗？** | 能 → LLM 只是装饰 | 不能 → 决策真依赖判断 |
| 2 | **删掉一个工具，它能不能绕？** | 崩 | 自己找替代路径（或明确报告做不到） |
| 3 | **给一个没预设过的目标**（「把他词汇补上来」） | 无对应流程 → 报错 | 自己分解成可执行步骤 |

第 1 条是照妖镜。**如果一个「Agent」把 LLM 换成 `if/else` 还能跑，那它本来就是工作流。**

### 9.5 结构：一个角色，两种模式

判分要**严格可复现**，答疑要**共情灵活** —— 两种性格硬塞进一套 prompt 会两头不讨好。
对外仍是一个「助教」，对内分 mode：

| | `mode=grader` | `mode=tutor` |
|---|---|---|
| 目标 | 判对、可复现 | 讲懂、跟得上 |
| 模型 | 稳（低温度、强模型） | 快（可流式） |
| 工具子集 | 只读 + 写判分 | 全量（含推题、建作业） |
| verify | **必跑**（判分后自查） | 可选（自检是否跑题） |
| 失败姿态 | 宁可不判，标存疑 | 宁可直接说不会 |

代码上是一个 `AssistantAgent` 类 + `mode` 参数，不是两个类 —— 共享记忆与工具面，只切约束。

### 9.6 `run()` 的形状（差别全在这段伪码里）

> ⚠️ **本节已被 §10.7 取代**（`llm.verify` 是反模式，见 §10.3）。保留在此只为对照「哪里写错了」。

```python
async def run(goal: Goal, ctx: Ctx) -> Outcome:
    state  = load_student_model(ctx.profile_id)      # 长期记忆
    scratch: list[Step] = []                         # 工作记忆（不是 messages）

    for _ in range(goal.budget.steps):
        plan = await llm.plan(goal, state, scratch, TOOLS[ctx.mode])

        if plan.done:                                # ← 它自己判断做完了
            return Outcome.done(plan.answer, scratch)
        if plan.needs_human:                         # ← 它知道自己不行
            return Outcome.escalate(plan.question, scratch)

        result = await dispatch(plan.tool, plan.args)      # 动
        scratch.append(Step(plan.reason, plan.tool, brief(result)))

        if plan.tool.writes:                         # 有副作用 → 必须核
            verdict = await llm.verify(goal, plan, result, state)
            if not verdict.ok:
                await rollback(result)               # 撤
                scratch.append(Step(verdict.why, "rollback", ""))

        state = load_student_model(ctx.profile_id)   # ← 重新读世界（不是缓存）

    return Outcome.partial(scratch)                  # ← 预算耗尽，诚实交代
```

四个关键点，工作流里一个都没有：

1. `plan.done` —— **模型**决定结束，不是代码数到第 N 步
2. `plan.needs_human` —— 有求助出口
3. `verify` + `rollback` —— 有副作用的动作可回退
4. `state` 每轮重读 —— 世界变了它知道

### 9.7 教师 ↔ 助教 要闭环，不能单向

现在的设计是「教师写题库 → 助教读」，那是 pipeline 不是 multi-agent。
真系统要有**反向信号**：

```
助教发现：学生反复错同一题且反馈“这题有问题” / 参考答案与讲义矛盾
   → 写 questions.quality_flag = 'suspect' + 理由
   → 教师 Agent 下次出题时读它：同类题换个问法、参考答案修正
```

这张 `quality_flag` 是助教**唯一的写题库权限**（只能标记，不能改题）——
既保持了工具面隔离，又让两个 Agent 形成闭环。

### 9.8 代价：必须承认的三件事

| 代价 | 说明 | 缓解 |
|---|---|---|
| **不确定性** | 同一输入可能不同路径 | 只在有真实决策点的地方 Agent 化；L0/L1 保底 |
| **成本与延迟** | 一次溯源可能 5~8 次调用 | 步数预算 + 小模型做 plan + 缓存 state |
| **测试文化要改** | 现有 613 条用例全是「输出等于 X」；Agent 无法这么断言 | 见 §9.9 |

### 9.9 测试范式转变（这条最容易被忽略，但会卡住实施）

现有测试是 `FakeLLM` + 「不变量断言」（`tests/test_machine.py` 开头就写着这个思路），
这套底子**正好可以接 Agent**，但要换断言对象：

| 旧断言 | 新断言 |
|---|---|
| `result == 期望` | **不变量**：总分 ≤ 满分；错题本只增不删；工具调用 ≤ 预算 |
| 固定输出 | **轨迹性质**：没调过 `get_student_state` 就不允许 `assign_practice` |
| — | **反事实**：换学生状态 → 工具序列不同 |
| — | **降级**：无 key / 无 tools / 工具抛错 → 不崩、`degraded=1` |
| — | **权限**：`grader` 模式下断言工具白名单里没有 `write_questions` |

配套：`FakeLLM` 要能**按脚本返回预设的工具序列**（`ScriptedLLM([...])`），
这样才能离线测 Agent 循环 —— 不花 token、不联网，和现有测试文化一致。

### 9.10 落地顺序：最小可行的「真 Agent」

不要一次把 12 条都做成 Agent。按「决策密度」从高到低：

| 步 | 做什么 | 为什么是它 |
|---|---|---|
| **1** | `AssistantAgent` 循环骨架 + `agent_traces` + `ScriptedLLM` 测试 | 没有骨架，后面全是散装函数 |
| **2** | `mode=tutor` 的答疑链（Q-01/02/03/06 + 决策点 D-c） | 决策点最密，效果最直观，不依赖题库 |
| **3** | `mode=grader` 判分 + **verify 自查** + 存疑回写（D-b/D-d） | 把「判分」从函数变成判断 |
| **4** | 错题溯源（D-4 链条）+ 主动推题 | 多步工具循环的真实场景 |
| **5** | 学情报告（结论段由 Agent 写，数据由 L0 算） | 最后一层 |

### 9.11 什么时候**不该**做 Agent

诚实说：这 12 条里，**至少 4 条做成 Agent 是错的**。

| 需求 | 该做什么 | 做成 Agent 的后果 |
|---|---|---|
| A-01 客观题判分 | 纯函数 | 变慢、变贵、不可复现、可能判错 |
| A-04 错题归类 | SQL 写入 | 同上，而且错题本会被幻觉污染 |
| A-05 薄弱点聚合 | SQL 聚合 | 同上 |
| A-06 数据部分 | 确定性计算 | 数字不能由 LLM 算 |

**判据：如果这一步「正确答案唯一且可验证」，就不要交给 Agent。**
Agent 只负责**判断**，不负责**计算**。

---

## 10. 论文调研：同类系统怎么做的，以及它修正了我们哪几处

> 调研目标不是列文献，而是**找出我们设计里站不住的地方**。下面每条都落到一个具体修改。
> 结论优先：**有 9 处要改**，见 §10.6。

### 10.1 自动判分（ASAG）——主流不是「让 LLM 打个分」

| 工作 | 架构 | 关键点 |
|---|---|---|
| **AutoSCORE**（AAAI, [2509.21910](https://arxiv.org/abs/2509.21910)） | 两个 Agent：**要点抽取**（输出结构化 JSON `Z`）→ **打分**（基于 `Z` + 原文 + rubric） | 证据抽取与分数判定**分离**，错误可隔离、路径可审计 |
| **GradeOpt**（[2410.02165](https://arxiv.org/abs/2410.02165)） | Grader / Reflector / Refiner 三 Agent | **优化评分标准，而不是重判答案**；用错误样本反推 rubric 改进，类比梯度下降 |
| **SteLLA**（[2501.09092](https://arxiv.org/abs/2501.09092)） | 把 rubric 拆成「评估问题 + gold answer」，RAG 支撑 | 逐要点独立提问，而不是一次性评 |
| **RUBRA**（CIACon 2025） | RAG + 动态生成 rubric + 语义相似度 | 可解释、公平、带反馈 |
| **Towards Human-Like Grading**（[2510.07912](https://arxiv.org/abs/2510.07912)） | 四路：要点匹配 / **伪问题反向匹配** / LLM 整体评价 / 文本相似度 → 深度融合 | 伪问题反向匹配能检测**审题错误** |

**三条硬结论：**

1. **判分 = 要点抽取 → 逐点判定 → 分数合成**，分数合成尽量确定性（加权求和）。
   → 直接否掉我 §4 里 `grade_short` 那类「一次性打分」的形状。
2. **伪问题反向匹配**是一个能落地的工具：从学生答案反推「他以为在问什么」，与原题比对。
   → 正好解决 §9 的决策点 **D-b**（是没理解还是没说清）。
3. GradeOpt 的「优化 rubric」就是 §9.7 里 `quality_flag` 反向信号的**论文版**：
   错误样本 → 反思 → 改进评分标准，而不是一遍遍重判同一份答案。

### 10.2 辅导 Agent 架构 —— 两个必须知道的负面结果

| 工作 | 结论 |
|---|---|
| **TutorGym**（[2505.01563](https://arxiv.org/abs/2505.01563)） | 把 agent 放进真实 ITS 界面测：**当前 LLM 判学生步骤对错不如随机**（none did better than chance at labeling incorrect actions），下一步动作正确率仅 **52–70%** |
| **TRAVER**（ACL 2025 Findings, [2502.13311](https://arxiv.org/abs/2502.13311)） | Trace-and-Verify：知识追踪估状态 + **逐轮验证**确保朝目标推进 —— 与 §9.6 的 `state` + `verify` 同构 |
| **EduClaw-Bench**（[2608.03206](https://arxiv.org/abs/2608.03206)） | 30 天长周期 + KT 驱动模拟学生。**辅导质量属于「基座模型 + agent harness 的合成」**；几乎没有组合能维持全程 |
| **REAT**（[2609.29804](https://arxiv.org/abs/2609.29804)） | Observer-Critic-Mentor 蒸馏**教学经验**为结构化库，实时检索注入 |
| **答案泄漏鲁棒性**（ACL 2026, [2604.18660](https://arxiv.org/abs/2604.18660)） | 学生会**对抗性地套答案**；多 agent 设计是防御手段之一 |
| **预测导师策略**（BEA 2025, [2507.06910](https://arxiv.org/abs/2507.06910)） | 即使 SOTA 也很难预测导师下一步策略；策略与学习成效强相关 |

**四条硬结论：**

1. **不要用 LLM 判步骤对错。** TutorGym 的随机水平是个警告：A-03 步骤分必须走**结构化匹配**
   （学生步骤 ↔ 参考步骤的显式对齐），LLM 只在「部分正确」时负责**解释**。
   → 这是我 §9.11 没写透的地方，A-03 需要单独定位。
2. **harness 是一等公民。** EduClaw-Bench 说明：换基座模型不如把工具/记忆/校验/预算做好。
3. **策略要显式枚举**，不要让模型自由发挥。参考 Socratic subquestions（EMNLP 2022, [2211.12835](https://arxiv.org/abs/2211.12835)）：
   引导性子问题比直接讲解有效，且**难度决定效果**。
4. **答案泄漏是产品红线**：助教默认 scaffolding，不给最终答案；必须有对抗测试（学生套答案 → 不许给）。

### 10.3 反思 / 校验模式 —— 我们 §9 的 `verify` 写错了

| 工作 | 关键点 |
|---|---|
| **Reflexion**（[2303.11366](https://arxiv.org/abs/2303.11366)） | Actor / Evaluator / Self-Reflection + episodic memory；**外部信号**触发 |
| **Self-Refine**（NeurIPS 2023） | 同一模型自评自改 |
| **Divide-Verify-Refine**（[2410.12207](https://arxiv.org/abs/2410.12207)） | 拆约束 → **工具验证** → 精修 + 经验库（dynamic few-shot） |

产业级总结（[deeplearning.ai](https://www.deeplearning.ai/the-batch/agentic-design-patterns-part-2-reflection)、[menuagentic](https://menuagentic.com/deep-dives/architectures-and-patterns/reflection-pattern/)）把话说得很硬：

> **"如果你指不出批评者参考的外部信号，就不要上反思环。"**
> 自评在无法验证的任务上会把**对的答案改成错的**（模型对着正确答案也能"找出"缺陷）。

配套四条工程约束：

- **verify 必须是外部可判定的**（测试/编译器/schema/工具返回值），不是「让模型再看看」
- **生成者与批评者要分离**（不同 prompt，最好不同模型）
- **修订轮数硬限 1~3**
- **「无需修改」必须是一等结论**（批评者能批准）

→ 我在 §9.6 写的 `await llm.verify(...)` **就是被点名的那个反模式**。必须改。

### 10.4 知识追踪 —— 薄弱点不能交给 LLM 算

| 工作 | 结论 |
|---|---|
| **Towards Modeling Learner Performance**（[2403.14661](https://arxiv.org/abs/2403.14661)） | 微调 LLM 约等于 BKT，**不如专用 KT 模型** |
| **Explainable Few-shot KT**（[2405.14391](https://arxiv.org/abs/2405.14391)） | 少量记录 + **自然语言解释** —— 适合冷启动 |
| **CIKT**（[2505.17705](https://arxiv.org/abs/2505.17705)） | Analyst（可解释画像）+ Predictor（预测）双向迭代 |
| **SINKT**（CIKM 2024）/ **L-HAKT**（AAAI 2026）/ **TransKT**（IJCAI 2025） | 都用 **LLM 建概念图（层级/前置/跨课）** 作为 KT 底座 |
| **TIKTOC**（LAK 2025, [2410.10829](https://arxiv.org/abs/2410.10829)） | 用**测试用例/细粒度**而非总分追踪知识 |

**三条硬结论：**

1. **薄弱点数值用确定性统计/贝叶斯，LLM 只负责解释。** 印证 §9.11。
2. **`kp` 不能是扁平标签数组**，要建成**概念图**（前置关系）。我们现在 `plan.json` 的 `kp` 是扁平字符串，
   而 `routes`（revisit 关系）是图的雏形 —— 可以当起点。
3. **追踪粒度要细**：`submissions.detail` 必须逐要点/逐步骤存，而不是只存总分 —— 这是做 KT 的前提。

### 10.5 出题（教师 Agent）—— 别一次性 prompt

| 工作 | 结论 |
|---|---|
| **EQGBench**（[2508.10005](https://arxiv.org/abs/2508.10005)） | 中文出题五维评估基准（900 样本，数理化），可直接当验收工具 |
| **EQPR**（[2506.00963](https://arxiv.org/abs/2506.00963)） | plan-evaluate-optimize + MCTS 自反思，让题目对齐教学目标 |
| **难度可控 MCQ**（[2510.19265](https://arxiv.org/abs/2510.19265)） | DPO 训难度控制；「生成难一点的题」不可靠，**难度要显式参数** |
| **从 slide 两步出题**（ECTEL 2024, [2407.20578](https://arxiv.org/abs/2407.20578)） | 先从幻灯片抽答案短语 → 再生成问题；简单有效 |

→ 教师 Agent 出题应当是 **抽知识点/答案锚点 → 生成题干与干扰项 → 用 rubric 自检** 三步，
而不是一个大 prompt。验收用 EQGBench 五维。

### 10.6 这些论文修正了我们哪 9 处（逐条落到文档）

| # | 原设计 | 改成 | 依据 |
|---|---|---|---|
| 1 | `grade_short` 一次性打分 | 要点抽取 → 逐点判定 → 确定性加权合成 | AutoSCORE / SteLLA |
| 2 | `llm.verify` 模型自评 | **外部可判定 verifier**：要点表 + 分数上下界 + 单位/符号检查 + 与课件一致性 | 反思模式四条约束 |
| 3 | A-03 步骤分交 LLM 判对错 | 结构化步骤对齐；LLM 只解释「部分正确」 | TutorGym（随机水平） |
| 4 | 薄弱点可能由 LLM 推断 | 确定性统计/贝叶斯；LLM 只写解释 | KT 论文 |
| 5 | `kp` 扁平标签数组 | 概念图（前置边），`routes` 做起点 | SINKT / L-HAKT / TransKT |
| 6 | 答疑策略自由发挥 | 显式枚举：`hint` / `worked_example` / `socratic` / `simplify` / `encourage` / `give_answer` | 预测导师策略 + Socratic QG |
| 7 | 未提答案泄漏 | **硬规则 + 对抗测试**（学生套答案不许给） | ACL 2026 答案泄漏 |
| 8 | 三层记忆 | 加**第四层：教学经验库**（跨会话积累，REAT） | REAT / Reflexion |
| 9 | 评测靠单轮用例 | 加**长周期评测**（多会话/多天）+ EQGBench 五维 | EduClaw-Bench |

### 10.7 修正后的 `run()`（与 §9.6 对比）

```python
for _ in range(goal.budget.steps):
    plan = await llm.plan(goal, state, scratch, TOOLS[mode])
    if plan.done:        return done(...)
    if plan.needs_human: return escalate(...)

    result = await dispatch(plan.tool, plan.args)
    scratch.append(Step(plan.reason, plan.tool, brief(result)))

    if plan.tool.writes:
        # ↓ 改：外部可判定，不是模型自评
        verdict = VERIFIERS[plan.tool](result, state, goal)   # 纯函数/查库
        if not verdict.ok:
            await rollback(result)
            scratch.append(Step(verdict.why, "rollback", ""))
            continue
        # ↓ 可选：批评者与生成者分离（不同 prompt/模型），最多 2 轮，能返回 "no_change"
        if verdict.needs_explanation:
            result = await critic.revise(plan, result, verdict, max_rounds=2)

    state = load_student_model(ctx.profile_id)
```

`VERIFIERS` 是**纯函数表**，每个都对应一个外部信号：

| 工具 | verifier | 信号 |
|---|---|---|
| `grade_answer` | `check_score_bounds` + `check_points_coverage` + `check_unit_consistency` | 分数 ∈ [0,满分]；每个要点有判定；与参考答案不矛盾 |
| `assign_practice` | `check_kp_exists` + `check_question_available` | kp 在概念图里；题够数 |
| `record_mistake` | `check_verdict_not_correct` | 只对错题记录 |
| `mark_mastered` | `check_evidence` | 至少 N 道同类题做对，否则拒绝 |

### 10.8 参考文献（按主题）

**判分**
- AutoSCORE: [arXiv 2509.21910](https://arxiv.org/abs/2509.21910) · GradeOpt: [2410.02165](https://arxiv.org/abs/2410.02165)
- SteLLA: [2501.09092](https://arxiv.org/abs/2501.09092) · Towards Human-Like Grading: [2510.07912](https://arxiv.org/abs/2510.07912)
- RUBRA (CIACon 2025) · LLMarking (L@S 2025)

**辅导 / ITS Agent**
- TutorGym: [2505.01563](https://arxiv.org/abs/2505.01563) · TRAVER: [2502.13311](https://arxiv.org/abs/2502.13311)
- EduClaw-Bench: [2608.03206](https://arxiv.org/abs/2608.03206) · REAT: [2609.29804](https://arxiv.org/abs/2609.29804)
- 答案泄漏: [2604.18660](https://arxiv.org/abs/2604.18660) · 导师策略预测: [2507.06910](https://arxiv.org/abs/2507.06910)
- EduAgent: [2404.07963](https://arxiv.org/abs/2404.07963) · PETITE: [2604.08931](https://arxiv.org/abs/2604.08931)

**反思 / 校验**
- Reflexion: [2303.11366](https://arxiv.org/abs/2303.11366) · Self-Refine (NeurIPS 2023) · DVR: [2410.12207](https://arxiv.org/abs/2410.12207)

**知识追踪**
- LLM-KT 基准: [2403.14661](https://arxiv.org/abs/2403.14661) · Explainable Few-shot KT: [2405.14391](https://arxiv.org/abs/2405.14391)
- CIKT: [2505.17705](https://arxiv.org/abs/2505.17705) · SINKT (CIKM 2024) · L-HAKT (AAAI 2026) · TransKT (IJCAI 2025) · TIKTOC: [2410.10829](https://arxiv.org/abs/2410.10829)

**出题**
- EQGBench: [2508.10005](https://arxiv.org/abs/2508.10005) · EQPR: [2506.00963](https://arxiv.org/abs/2506.00963)
- 难度可控 MCQ: [2510.19265](https://arxiv.org/abs/2510.19265) · 两步 slide 出题: [2407.20578](https://arxiv.org/abs/2407.20578)
- Socratic subquestions: [2211.12835](https://arxiv.org/abs/2211.12835)

---

## 11. 范围边界：这份文档只管助教 Agent

**是的，目前所有设计都只针对助教 Agent。** 教师 Agent 在这份文档里只是**接口占位**，
不包含它的实现设计。

### 11.1 覆盖与不覆盖

| 主题 | 本文档 | 说明 |
|---|---|---|
| 助教 Agent（判分/错题/薄弱点/学情/答疑） | ✅ 全覆盖 | §1~§10 |
| 概念图 `kp_nodes`/`kp_edges` | ✅ 覆盖 | 虽被教师用，但由助教侧建（`plan.json` 已有数据） |
| 题源接口 `QuestionSource` | ✅ 只定协议 | 三个实现里 `ImportedSource`/`DeckSource` 归助教；`TeacherSource` 归教师 |
| 题目质量回写 `quality_flag` | ✅ 覆盖 | 助教唯一写题库权限，闭环的一半 |
| **教师 Agent 出题实现** | ❌ 不在范围 | 抽锚点→生成→rubric 自检、难度控制、EQGBench 验收 |
| **教师 Agent 备课/讲课** | ❌ 不在范围 | 现有流水线（`flow.py` / `Agent-P` / 状态机）不改 |
| **班级/教师端 UI 与角色体系** | ❌ 不在范围 | **单人自学：永久不做**（§6 缺口①） |
| **前端页面（Vue）** | ❌ 不在范围 | 只定 HTTP/WS 契约 |

### 11.2 三处「跨边界」，必须知道

虽然以助教为主体，有三处会溢出到教师侧，不是纯助教的事：

| # | 溢出点 | 为什么 | 建议 |
|---|---|---|---|
| 1 | **概念图是教师的输入** | 教师出题要按 `kp` 节点与前置关系选题，否则出的题不对齐教学顺序 | 概念图归助教建、教师读，**归属写进教师文档** |
| 2 | **`quality_flag` 是教师的反馈信号** | 助教只能标"这题可疑"，改题必须由教师做 | 教师文档要写明"读到 suspect 怎么处理" |
| 3 | **`rubric` 是两边共用的契约** | 教师生成要点，助教按要点判分 —— 形状不一致就全错 | 建议**提到 `docs/` 顶层**当共享契约，而不是助教私有 |

### 11.3 建议：教师 Agent 另开一份文档

理由不是"文档太长"，而是**约束完全不同**：

| 维度 | 助教 Agent | 教师 Agent |
|---|---|---|
| 本质 | **判断**（对不对、差在哪、怎么教） | **生成**（造题、造课、造课件） |
| 失败代价 | 判错 → 错题本污染 | 题错 → 学生学到错的东西 |
| 验证方式 | verifier 纯函数（可判定） | rubric 自检 + 人工抽检（不可完全判定） |
| 关键论文 | AutoSCORE / TutorGym / KT | EQGBench / EQPR / 难度可控 QG |
| 现有代码 | 从零新建 | **已有**（`PromptTemplate/` + `PPT-Agent/` + `flow.py`） |

→ 建议下一步产出 `docs/教师Agent接口设计.md`，只写**出题**（备课/讲课归现有流水线），
并以本文档的 §2.2 `rubric` / §4.7 `QuestionSource` / `quality_flag` 为上游契约。

### 11.4 一句话

**助教 = 判断 + 反馈；教师 = 生成 + 改进。** 两者通过 `rubric`、`QuestionSource`、
`quality_flag` 三个窄接口相连，其余各自独立。

---

## 12. 接口规格补充（让 §3 可被直接实现）

> §3 给了"有什么接口"，本节给"接口的边界行为"。缺了这层，实现时每个人自己发明。

### 12.1 ID / 时间 / 排序约定

| 项 | 约定 | 沿用 |
|---|---|---|
| ID | `{prefix}-{uuid4().hex[:12]}` | `repo._new_id` |
| 前缀 | `q` 题 / `a` 作业 / `sub` 提交 / `qa` 答疑 / `rp` 报告 / `tr` 轨迹 / `vr` 校验 / `ex` 经验 | 新增 |
| 时间 | `datetime.now().isoformat(timespec="seconds")`，**本地时间，无时区** | `repo._now` |
| 排序 | 列表默认 `created_at DESC`；题库默认 `difficulty ASC, created_at ASC`（先易后难） | 新增 |
| 分页 | `limit`（默认 50，上限 200）+ `offset`；响应带 `total` | 新增 |

> 为什么沿用"本地时间无时区"：现有库里全是这个格式，混两种格式会让 `ORDER BY created_at` 出错。

### 12.2 错误码（全部走 `ApiError`）

| code | HTTP | 何时 | 学生看到的话 |
|---|---|---|---|
| `not_found` | 404 | 题/作业/会话/档案不存在 | 找不到这个作业 |
| `bad_request` | 400 | 语义不合法（如答案条数对不上题目） | 提交的答案和题目对不上 |
| `conflict` | 409 | 状态冲突（重复提交、已结束的作业） | 这份作业已经交过了 |
| `invalid` | 422 | 参数格式错（`errors.py` 自动） | 请求参数不对（字段）：... |
| `unavailable` | 503 | LLM 不可用且**该能力必须用 LLM** | 讲解服务暂时不可用，先看课件 |
| `internal` | 500 | 兜底 | 服务器内部错误：... |

**关键区分**：`unavailable` 只用于**真的没法降级**的地方。判分、错题、薄弱点**永远不返回 503**
（它们有确定性路径）。只有 `explain_with_level` / `extract_points` 这类纯生成能力才可能 503。

### 12.3 降级矩阵（每个接口都要有明确行为）

| 故障 | 判分 | 错题/薄弱点 | 答疑 | 学情报告 |
|---|---|---|---|---|
| 无 `DEEPSEEK_API_KEY` | 客观题照常；主观题 → 别名关键词命中 + `degraded=1` | 照常 | 回课件原文片段 + `degraded=1` | 只出数字，结论段写"未生成" |
| LLM 超时 | 同上 | 照常 | 同上 | 同上 |
| 服务商不支持 tools | 不影响（不用 tools） | 不影响 | 退 JSON 约定（复用 `_worth_json_retry`） | 不影响 |
| 题库为空 | `400`（"这个单元还没有题"） | 空列表 | 照常（答疑不依赖题库） | 空报告 |
| 概念图为空 | 不影响（判分只认 `questions.kp`） | `kp` 直存，边缺失只影响溯源 | 溯源降级为"同 kp 错题" | 按 kp 聚合 |
| `plan.json` 缺失 | 不影响 | 不影响 | 无 `citations` | 按单元聚合 |

> 铁律：**降级必须显式**（`degraded=1` + 人话 `note`），不许静默给一个看起来正常的错结果。

### 12.4 幂等与并发

| 接口 | 重复调用会怎样 | 做法 |
|---|---|---|
| `POST /assignments/{id}/submit` | 已 `graded` → `409 conflict` | 想重判走 `regrade`，不覆盖 |
| `POST /assignments/{id}/regrade` | 幂等：同参数再调返回同一批新行 | 以 `(assignment_id, question_id, regrade_of)` 去重 |
| `POST /profiles/{id}/weak-points/recompute` | 幂等（全量回放） | 先删该 profile 旧行再写，单事务 |
| `POST /kp-graph/rebuild` | 幂等 | `INSERT ... ON CONFLICT DO UPDATE` |
| `POST /qa/sessions/{id}/ask` | **不幂等**（会产生新 turn） | 前端用 `client_msg_id` 去重（可选，S2 再做） |
| `PATCH /questions/{id}/quality` | 幂等（同一 flag 覆盖） | 直接 UPDATE |

**并发**：sqlite 单写者。`submit` / `recompute` / `rebuild` 都用**单事务**包住"读状态→算→写"，
不允许跨事务分步（否则两人同时交卷会算出错的 `p_mastery`）。

### 12.5 前端最小字段集（避免前端再补一次请求）

| 页面 | 必须一次给全 |
|---|---|
| 作业列表 | `id, unit_id, title, status, question_count, score, max_score, created_at` |
| 交卷结果 | §3.3 的 `items[].point_hits/step_align` + `weak_points`（**不给答案全文**） |
| 错题本 | 按 `kp` 分组 + 每组 `p_mastery` + `count`（学生要看到"我哪块最差"） |
| 答疑 | `strategy_used` + `citations`（能点回课件那页）+ `leak_guard` |

### 12.6 安全与隔离

| 项 | 做法 |
|---|---|
| 档案隔离 | 所有 `profile_id` 相关接口**必须校验该 profile 存在**，否则 404 |
| 答案保密 | 学生可见接口（`GET /assignments/{id}`、`submit` 响应）**永不含 `answer_key` / `rubric` / `answer`** |
| 存疑题 | `verdict=suspect` 的题**不计入成绩、不进错题本** |
| `/dev/*` | 仅 `CLASSROOM_DEV=1`，否则 404（沿用现有 `deps.dev_enabled`） |
| 路径穿越 | 媒体类接口沿用 `units.py` 的单层文件名校验 |

### 12.7 测试契约（每个接口的必测场景）

沿用现有 `FakeLLM` / `ScriptedLLM` 与「不变量断言」文化（`tests/test_machine.py` 开头那句）。

| 模块 | 必测 |
|---|---|
| `grade_objective` | 正确/错误/空答/全角半角/同义别名/多答案 |
| `compose_score` | 全命中=满分；全不中=0；权重和≠1；缺要点 |
| `align_steps` | 全对/缺步/错步/多写/顺序乱/等价写法（`2x-2` vs `2(x-1)`） |
| `bkt_update` | 答对升/答错降/边界 0 和 1/参数极端值 |
| `recompute_weak_points` | 跑两次结果相同（幂等）；空历史；只有错题 |
| `verifiers` | 每个 verifier 一个正例一个反例 |
| `leak_guard` | 直接要答案被拦；`give_answer` 策略放行；答案藏在推理里 |
| `prereq_chain` | 无前置；环（防死循环）；depth 截断 |
| API | 未交卷重复提交 409；suspect 不进错题本；学生接口不含答案 |
| 降级 | 无 key 全链路不 500；tools 不支持仍能答疑 |

> 一句口径：**不断言"输出等于 X"，断言不变量、轨迹性质、反事实、降级、权限**（§9.9）。

---

## 13. 完成度自评

| 项 | 状态 |
|---|---|
| 12 条需求的可实现性分级（§1） | ✅ |
| 数据模型 13 表 + `profiles` 扩展（§2） | ✅ |
| HTTP 契约四组 + recap 扩展（§3） | ✅ |
| 自动组卷规则（§3.3.1） | ✅ |
| 模块接口 + 判分三段式 + verifiers + 策略枚举（§4） | ✅ |
| Prompt 资产位置（§4.8） | ✅ |
| 5 条设计决策（§5） | ✅ |
| 两个缺口已关闭（§6） | ✅ |
| 分阶段 S1~S4（§7） | ✅ |
| Agent 自主性论证 + 工具面 + 记忆四层（§8/§9） | ✅ |
| 论文依据与 9 处修正（§10） | ✅ |
| 范围边界（§11） | ✅ |
| 接口规格：错误码/降级/幂等/并发/安全/测试（§12） | ✅ |
| 具体 prompt 文本 | ❌ 实施时写（属代码） |
| 前端页面（Vue） | ❌ 不在范围（只定契约） |
| 班级 / 教师端 / 角色体系 | ❌ 永久不做（单人自学） |

### 13.1 三个实施前决定（已定）

| # | 问题 | 决定 | 理由 |
|---|---|---|---|
| 1 | `pedagogy_experiences` 蒸馏用哪个模型/频率？ | **小模型 + 攒够 20 条 `qa_turns` 或每天一次**；S3 先手动触发验证 | 蒸馏不在用户等待路径上，没理由用贵模型、也没理由实时跑 |
| 2 | A-06 报告的 `period` 怎么算周？ | **课程内相对周 `W03`**（锚点 = `courses.created_at`）；ISO 周只用于跨课程 | 单人自学没有班级对齐对象；课程本身有周期（`weeks: 6`）；避免空档周 |
| 3 | `assignments` 的 `exclude_done` 默认值 | **`false`**（包含做过的题） | 错题本来就要重做；间隔重复需要同题重现；否则学生永远看不到已做对的题 |

### 13.2 与教师文档的依赖

```
助教 S1 (v5 迁移)  ──►  教师 T-S1 (v6 迁移)
       │                        │
       └── 必须先做 ──────────────┘
```

**助教 S1 是基线**：它建 `questions` 表。教师 T-S1 只加 `question_jobs` / `question_reviews`。
反过来做会失败。

---

## 14. S1 实施记录（已完成）

### 14.1 交付清单

| 层 | 文件 | 行数 | 内容 |
|---|---|---|---|
| 迁移 | `store/schema.sql` | +230 | 13 张表 + 11 个索引 |
| 迁移 | `store/db.py` | +25 | `SCHEMA_VERSION 4→5`，`_add_column_if_missing` 幂等加列 |
| 仓储 | `store/repo_assistant.py` | 385 | 题库/作业/作答/答疑的单表读写 |
| 引擎 | `agents/assistant/grading.py` | 538 | A-01/A-02/A-03 |
| 引擎 | `agents/assistant/verifiers.py` | 343 | 10 个纯函数校验器 |
| 引擎 | `agents/assistant/analysis.py` | 377 | BKT / 错题 / 薄弱点 / 溯源 / 学周 |
| 引擎 | `agents/assistant/kp_graph.py` | 303 | 概念图 / 前置链 |
| 引擎 | `agents/assistant/_sql.py` | 36 | 事务上下文 |
| 路由 | `app/routes/questions.py` | 173 | 题库 |
| 路由 | `app/routes/assignments.py` | 306 | 作业 / 判分 / 重判 |
| 路由 | `app/routes/analysis.py` | 256 | 错题 / 薄弱点 / 概念图 / 溯源 |
| 测试 | `tests/test_assistant_*.py` | 1179 | **132 条**新用例 |

**测试基线**：`769 passed, 1 failed`（原 637 passed + 1 failed）。
新增 132 条全绿；那 1 条失败是**改动前就红的**
（`test_thinking.py` 的 `reasoning_effort`，与助教无关，已用 `git stash` 验证）。

### 14.2 实施中修掉的 4 个真 bug

| # | Bug | 怎么发现的 | 修法 |
|---|---|---|---|
| 1 | `rebuild` 在 `plan.json` 全缺时把手工建的 kp 节点删光 | 端到端跑完看 graph 是空的 | `units_read == 0` 时不动库，返回 `skipped` |
| 2 | `y=-1` 同时匹配 `f(1)=-1`（右值相同）→ "只写答案"被判满分 | 手测 A-03 | 对齐改**三趟匹配**：精确 → 包含 → 右值 |
| 3 | 判断题 `×`（错）匹配不上 —— `normalize()` 把 `×` 转成了 `*` | 单测红 | 拆开 `_WIDTH`（全角）与 `_MATH`（数学符号），判断题走前者 |
| 4 | `_as_list` 只留 dict，字符串数组被全过滤 → `kp_exists` 永远返回"题目没有 kp" | 单测红 | 新增 `_str_list` 专治字符串数组 |

### 14.3 实施中做的三个小决定

| # | 决定 | 理由 |
|---|---|---|
| 1 | `GET /questions` **默认排除** `suspect` | 学生侧不该看到"答案有误"的题；要看就显式 `quality=suspect` |
| 2 | 单字符标签（`y`）不参与 `wrong` 判定 | 太泛，容易误配；标成 `missing` 分数一样是 0，但不会撒谎 |
| 3 | `graded_by` 只留 `auto` / `llm` | 单人自学没有人工判分 |

### 14.4 未做（按计划留给后续）

| 项 | 阶段 |
|---|---|
| `qa.py` / `strategies.py`（答疑 + 策略枚举 + `leak_guard` 接入） | S2 |
| `AssistantAgent.run()` 循环 + `agent_traces` 落盘 | S2 |
| A-06 学情报告（`learning_week` 已就绪，报告组装未做） | S2 |
| `ImportedSource` / `DeckSource` / `TeacherSource` | S3 |
| `pedagogy_experiences` 蒸馏 | S3 |
| `POST /units/{id}/questions`（教师侧，当前未注册） | T-S1 |

---

## 15. S2 实施记录（已完成）

### 15.1 交付清单

| 层 | 文件 | 行数 | 内容 |
|---|---|---|---|
| 引擎 | `agents/assistant/strategies.py` | 148 | 7 种策略枚举 + `allowed_strategies` 约束 |
| 引擎 | `agents/assistant/prompts.py` | 226 | 6 个 prompt 函数（答疑/CoT/规划/报告/伪问题/改写） |
| 引擎 | `agents/assistant/qa.py` | 393 | Q-01/02/03/06 + `leak_guard` + Q-05 + 可解释性 |
| 引擎 | `agents/assistant/tools.py` | 285 | 11 个工具 + `MODE_TOOLS` 权限隔离 |
| 引擎 | `agents/assistant/agent.py` | 300 | `AssistantAgent.run()` 循环 + 预算 + verify + 回滚 + 轨迹 |
| 引擎 | `agents/assistant/report.py` | 235 | A-06 报告（数字确定性 + 结论段模型） |
| 仓储 | `store/repo_assistant.py` | +180 | 轨迹 / 报告 / 经验 / 按 kp 检索 |
| 依赖 | `app/deps.py` | +38 | `llm_for_chat()`（配置坏返回 None，不抛） |
| 路由 | `app/routes/qa.py` | 205 | 答疑 / 溯源 / 同类题 / 判分解释 |
| 路由 | `app/routes/reports.py` | 106 | 报告 / 当前周 |
| 测试 | `tests/test_assistant_{qa,agent,report}.py` | 900 | **70 条**新用例 |

**测试基线**：`839 passed, 1 failed`（S1 是 769）。S2 新增 70 条；
那 1 条失败仍是改动前就红的 `test_thinking.py`。

### 15.2 实施中修掉的 2 个真 bug

| # | Bug | 怎么发现的 | 修法 |
|---|---|---|---|
| 1 | 传了 `question_id`，模型仍反问"你说的是哪一道" —— prompt 里只有学生原话，没有题干与上次错点 | 真模型冒烟测试 | `qa.question_block()` 把题干 + 上次作答 + 没拿到的要点拼进上下文 |
| 2 | 报告直接读物化表 `weak_points`，没算过就静默显示"没有薄弱点" | 单测（先建 submissions 不重算） | 把 BKT 回放抽成纯函数 `analysis.replay()` / `compute_weak_points()`，报告用纯读版本 |

第 2 个是**假数据**类问题：不报错、不崩，但报告会撒谎。这类比崩溃更危险。

### 15.3 三个实现决定

| # | 决定 | 理由 |
|---|---|---|
| 1 | `ask()` 一次调用，`diagnose()` 才走循环 | 绝大多数问题不需要多步查状态。用 Agent 处理"导数是什么"是浪费 |
| 2 | 写工具**不自己 commit**，由 `run()` 包事务 | verify 失败要能整体回滚。工具自己 commit 就回滚不了 |
| 3 | `leak_guard` 拦下后**只重写一次**，再泄漏就用兜底话术 | 循环重写会烧 token 且可能越改越糟；宁可给一句保守的引导 |

### 15.4 与 §9 的对照（自主性构件逐条落地）

| 构件 | 落点 |
|---|---|
| 目标 + 完成判据 | `Goal(type, text, done_when)`；`plan.action == "done"` 由**模型**给 |
| 自我校验 | `_execute()` 对写工具跑 `verifiers`，失败 `rolled_back=True` |
| 信念修正 | 错题再错 → `status` 从 `mastered` 回 `open`，`evidence_count` 归零 |
| 求助 / 拒绝 | `action == "ask"` → `outcome="escalate"`（正常结果，非失败） |
| 预算自觉 | `max_steps`（默认 6）+ `MAX_SAME_TOOL`（防打转）；超了 `outcome="partial"` |
| 决策轨迹 | `agent_traces`：每步 `reason/tool/args/result/ok/rolled_back/verify` |

### 15.5 反事实检验的用例（§9.4）

| 检验 | 用例 |
|---|---|
| 换成固定选择还能跑吗？ | `test_different_state_yields_different_tool_sequence` —— 状态不同 → 序列不同 |
| 删掉工具能绕吗？ | `test_unknown_tool_does_not_crash` |
| 权限是结构性的 | `test_grader_mode_blocks_tutor_tools` / `test_agent_has_no_write_questions_permission` |
| verify 真能回滚 | `test_write_tool_verify_failure_rolls_back`（断言作业没被建出来） |

### 15.6 未做

| 项 | 阶段 |
|---|---|
| `pedagogy_experiences` 的蒸馏（表与读写已就绪） | S3 |
| `ImportedSource` / `DeckSource` / `TeacherSource` | S3 |
| `/dev/agent-traces`、`/dev/verifier-runs` 面板 | S3（数据已在库里） |
| 流式答疑（SSE） | 未排期（非流式已够用） |

---

## 16. S3 实施记录（已完成）

### 16.1 交付清单

| 层 | 文件 | 行数 | 内容 |
|---|---|---|---|
| 引擎 | `agents/assistant/experiences.py` | 289 | 教学经验蒸馏（Observer/Critic）+ 检索 |
| 引擎 | `agents/assistant/sources.py` | 275 | `ImportedSource` / `DeckSource` / `TeacherSource`（仅协议） |
| 仓储 | `store/repo_assistant.py` | +38 | `upsert_experience`（滑动平均 + 累加证据） |
| 路由 | `app/routes/dev.py` | +95 | 轨迹 / 校验 / 经验 / 蒸馏 / 占位题 |
| 测试 | `tests/test_assistant_experiences.py` | 380 | 31 条 |
| 测试 | `tests/test_assistant_dev.py` | 105 | 8 条 |

**测试基线**：`878 passed, 1 failed`（S2 是 839）。S3 新增 39 条；
那 1 条仍是改动前就红的 `test_thinking.py`。

### 16.2 蒸馏的设计（REAT 简化版）

```
Observer  → 从对话里认出困境（纯规则，7 类）
Critic    → 用「答疑后 24h 内同 kp 的得分变化」当效果信号
写入      → 同 (scope,kp,situation,strategy) upsert：证据累加 + 效果滑动平均
```

**三条"不蒸馏"规则**（都会让经验库变成噪声）：

| 情况 | 为什么 |
|---|---|
| 对话 < 4 轮 | 信息不够，归不出困境 |
| `observe()` 认不出困境 | 硬归到错类别 → 错的经验比没有经验更糟 |
| `samples == 0`（没有效果样本） | 不知道有没有用，就不记 |

**关键：效果信号来自 `submissions`，不是模型自评。** 这是 §10.3 的直接应用 ——
"我觉得这样讲他懂了"是剧场，得分变化才是证据。

### 16.3 题源的边界

| 实现 | 归属 | 状态 | 质量 |
|---|---|---|---|
| `ImportedSource` | 助教 | ✅ | 取决于导入的题库 |
| `DeckSource` | 助教 | ✅ | **故意很低**（判断题占位，只保证链路能跑） |
| `TeacherSource` | **教师** | ⏳ 仅协议，`generate()` 抛 `NotImplementedError` | — |

`DeckSource` 的生成规则：`summary` 原句 → 判断「对」；`本单元没有涉及「summary」` → 判断「错」。
正反交替，确定性，无模型。标 `source='deck'`，教师上线后可整体筛掉重出。

> **为什么保留 `TeacherSource` 这个空壳**：让 `QuestionSource` 抽象完整。
> 教师侧实现 `generate()` 后，助教侧只把 `POST /units/{id}/questions` 从 503 换掉，
> 其余一行都不用改。

### 16.4 dev 面板（4 个）

| 接口 | 用途 |
|---|---|
| `GET /dev/agent-traces` | 每步 `reason/tool/result/ok/rolled_back/verify` |
| `GET /dev/verifier-runs` | 哪些外部信号判过了、哪些判不过 |
| `GET /dev/experiences` | 观察蒸馏质量（是不是在攒有用的东西） |
| `POST /dev/experiences/distill` | 手动触发（按 §13.1：跑通后再接自动） |
| `POST /dev/units/{id}/bootstrap-questions` | 用 `DeckSource` 出占位题（仅联调） |

默认关时**全部 404**（与"路由不存在"完全一致），有用例守着。

### 16.5 三阶段的完整链路

```
教师出题（不归助教）─┐
导入题库 ────────────┼→ questions ─→ 组卷 ─→ 作答 ─→ 判分（纯函数）
DeckSource 占位题 ───┘                              ↓
                                           错题本 / 薄弱点（BKT）
                                                    ↓
                        答疑（策略枚举 + leak_guard）→ 教学经验库
                                                    ↓
                                        学情报告（课程内相对周）
```

### 16.6 助教 Agent 现在的完成度

| 需求 | 状态 |
|---|---|
| A-01 客观题判分 | ✅ S1 |
| A-02 主观题要点匹配 | ✅ S1（LLM 路径留 `extracted` 注入口） |
| A-03 步骤分评分 | ✅ S1（结构化对齐，不用 LLM） |
| A-04 错题归类 | ✅ S1 |
| A-05 薄弱点提取 | ✅ S1（BKT，确定性） |
| A-06 学情报告 | ✅ S2 |
| Q-01 实时问答 | ✅ S2 |
| Q-02 分层讲解 | ✅ S2 |
| Q-03 解题过程展示 | ✅ S2（CoT 拆分 reasoning/answer） |
| Q-04 错题溯源 | ✅ S2（Agent 循环 + 概念图前置链） |
| Q-05 同类题推送 | ✅ S2 |
| Q-06 多轮追问 | ✅ S2 |

**12 条全部落地。** 剩下的都是"接真模型调质量"，不是缺功能。

### 16.7 还差的（非功能）

| 项 | 说明 |
|---|---|
| A-02 的 LLM 路径 | `grade_short` 现在默认走规则兜底；要接 `extract_points_llm` + `judge_point_llm`（prompt 已就绪） |
| 蒸馏自动化 | 现在是 `/dev` 手动触发；按 §13.1 接"攒 20 条或每天一次" |
| 前端 | 不在范围（只定契约） |
| 流式答疑（SSE） | 未排期 |

---

## 17. A-02 LLM 路径（S3 补完）

### 17.1 先测后改：三组实测数据

**① 规则兜底 vs LLM（同一 rubric，6 样本）**

| 样本 | 规则 | LLM | 期望 |
|---|---|---|---|
| 照抄要点 | 10 | 10 | 10 ✅ |
| 同义改写 | **0** | **10** | 10 ✅ |
| 英文混用 | **5** | **10** | 10 ✅ |
| 只答一半 | **0** | **5** | 5 ✅ |
| 跑题 | 0 | 0 | 0 ✅ |

→ 规则兜底 4/6 判错，**确实必须修**。

**② 一条疑似误判，追查后是 flake**

首次实验里「只有光反应没有暗反应」被判 10/10（应为 5/10）。后续**复跑 8 次全部正确**，
且换 prompt 措辞也复现不出来。结论：单次采样不足以定论，不能据此加机制。

**③ 两个候选补丁都被否掉**

| 候选 | 实测 | 结论 |
|---|---|---|
| 确定性否定守卫（关键词 + 否定词窗口） | 6 例中漏判 2 例 | ❌ 失效：改写后的否定恰恰不含字面 key |
| 否定复核（对命中要点再调一次模型） | 5/5 全对，但 `denied` 从未为 true | ⏸ 纯保险，暂不做，留开关 |

→ 最终只做**一次批量判定**，成本 1 次调用/题。

### 17.2 交付

| 文件 | 改动 |
|---|---|
| `agents/assistant/prompts.py` | +`prompt_judge_points()`（措辞按实测固定，注释写明为什么不能加"不要求字面相同"） |
| `agents/assistant/grading.py` | +`judge_points_llm()` / `grade_short_async()` / `grade_question_async()` |
| `app/routes/assignments.py` | `submit` / `regrade` 改 async，注入 `deps.llm_for_chat()` |
| `tests/test_assistant_grading.py` | +12 条 |

**测试基线**：`890 passed, 1 failed`（S3 是 878）。

### 17.3 三条实现约束

| # | 约束 | 为什么 |
|---|---|---|
| 1 | 模型只返回 `{point_id, hit, evidence}`，**分数仍由 `compose_score` 算** | D4：LLM 只做中间判断 |
| 2 | 模型漏判某点 → **该点规则兜底**并标 `judged_by="rule_fallback"`，整体 `degraded=1` | 不默认给分也不默认判错 —— 那是我们无权做的判断 |
| 3 | 客观题 / 步骤题**永不调模型** | D1 + TutorGym（LLM 判步骤不如随机） |

### 17.4 真模型端到端验证

```
同义改写  规则 0.0/10 → LLM 10.0/10   要点 √√   degraded=False
只答一半  规则 0.0/10 → LLM  5.0/10   要点 √×   degraded=False
否定式    规则 0.0/10 → LLM  5.0/10   要点 √×   degraded=False
跑题      规则 0.0/10 → LLM  0.0/10   要点 ××   degraded=False
```

**4/4 正确**，含否定式（学生说"没有暗反应" → p2 判未命中）。

### 17.5 成本

| 项 | 值 |
|---|---|
| 每道主观题 | **1 次调用**（原计划 2 次，实测抽取步骤不必要） |
| 客观题 / 步骤题 | 0 次 |
| 无 key | 自动回落规则，`degraded=1`，接口 200 |

> 原设计有"抽取 → 判定"两步（AutoSCORE 的 `Z`）。实测直接在原文上判定，
> 模型会自己返回 `evidence` 片段 —— 抽取那一步只是多一次信息损失和一次调用。

---

## 18. 端到端验收（S1~S3 合并跑）

### 18.1 怎么跑

```powershell
cd TeachingFlow/classroom
python tools/acceptance_assistant.py              # 真模型，38 项
python tools/acceptance_assistant.py --offline    # 强制降级，验"没有 key 也不崩"
```

脚本用**仓库里的真实课件**（`第1单元_单一变量对照实验…`，21 个语义 kp、0 个页号派生），
走真实 HTTP 契约（`TestClient`），不 mock 业务层。

为什么是脚本不是 pytest：它要读真实 `decks/*/plan.json`、要调真模型、要打一张人看的表。
塞进测试套件会让每次 `pytest` 都联网。

### 18.2 结果

| 模式 | 通过 |
|---|---|
| 真模型 | **38/38** |
| 离线（无 key） | **38/38** |

### 18.3 覆盖的 11 组

| 组 | 断言的关键性质 |
|---|---|
| 1 概念图 | 从真实 `plan.json` 建出 21 节点；**页号派生 0 个**（过滤生效） |
| 2 题源 | `DeckSource` 出 6 道；主观题导入；**学生视图不含 answer/rubric** |
| 3 组卷 | 自动组卷；详情不含 rubric；题量 ≤ 12 |
| 4 判分 | A-01 判出结论；**A-02 同义改写判 10/10**；逐要点依据；重复交卷 409 |
| 5 错题/薄弱点 | 按 kp 分组；`p_mastery ∈ [0,1]`；level 合法；**重算幂等** |
| 6 溯源 | 给出 `root_cause` + 前置链（`experiment-flow ← variable-def ← independent-dependent`） |
| 7 答疑 | 有回答；**leak_guard 守住**；策略在枚举内；多轮 4 轮；策略可切 |
| 8 同类题 | 检索到 3 道 |
| 9 报告 | 相对周 `W03`；**练习量与实际交卷一致（4=4）**；得分率 0.875；结论段引用了数字 |
| 10 轨迹 | `/dev/agent-traces`、`/dev/verifier-runs` 可用 |
| 11 权限 | 无 `write_questions`；只能标可疑；判分模式拿不到推题 |

### 18.4 验收中发现并修掉的 1 个真问题

| 现象 | 根因 | 修法 |
|---|---|---|
| 答疑与报告结论**莫名降级**（`degraded=True`），而判分正常 | `AsyncOpenAI` 的底层 httpx 连接绑在创建/首次使用的事件循环上。`TestClient` 不进 `with` 时每个请求新建循环，复用旧客户端 → `Event loop is closed` | `deps.llm_for_chat()` 改成**按循环缓存**：循环变了就重建实例 |

这个坑的表现极具迷惑性：**"模型明明配好了却降级"**，而日志里只有一行
`答疑降级 err=LLMError: ... Event loop is closed`。生产（单个 uvicorn 循环）不会触发，
但任何"每请求一个 TestClient"的脚本/测试都会踩到。

> 顺带：验收脚本里"离线时 A-02 判 0 分"**不是缺陷**，是规则兜底的已知限制。
> 所以断言按模式分开写 —— 离线只要求"分数是数字 + `degraded` 标出"，不要求判得准。
> 不这么分的话，每次离线跑都报红，久了就没人看了。
