# 学习记录向量检索实施方案与实现说明

> 更新日期：2026-11-25。状态：后端接入代码已实现，真实 embedding 检索效果与本机完整验收结果尚待补充。
> 本文说明已落地的数据、代码和维护流程；没有在本文中把模拟向量测试或数据库写入成功当作真实语义效果通过。

## 1. 目标与实现边界

学生学完一节课后，报告、学习记录、统计和学科摘要存入 SQLite。生成 PPT 前通过向量索引寻找相关历史，再核实正式来源并冻结选中文字，避免只靠知识点名称完全相等筛选。

此前测试中，《氯气与水的反应》的“次氯酸的性质”与新课的“次氯酸的性质：弱酸性、强氧化性、漂白性”未能精确匹配。本模块也用于寻找《卤族元素》真实讲解中与氯气反应相关的内容。语义相关仅表示可供选材，不能据此推断学生掌握程度；是否召回某种隐性联系要以真实模型评估确认。

保留全部已有业务规则：首节及后续 PPT 均手动生成；大纲和教学设计固定；成功 PPT 不主动重新生成；脚本失败复用成功 PPT 和原画像快照；回放不形成新课堂、不更新学习统计。

## 2. 组件与目录

| 组件 | 已实现职责 | 正式来源／存放位置 |
| --- | --- | --- |
| SQLite | 账号、画像、报告、记录、统计、任务与画像快照；新增索引任务和片段目录 | 默认 backend/data/mat.sqlite，schema3 |
| Chroma | 可重建的本地语义索引；显式 cosine 距离、版本化 collection、用户和学科过滤 | 默认 backend/storage/vector_index/ |
| 本地中文模型 | token 分段、查询及片段编码；CPU 推理、归一化向量 | 默认 backend/storage/models/bge-small-zh-v1.5/ |
| 现有教学与 PPT 引擎 | 读取最终文字快照完成 PPT 和脚本准备 | 既有任务与产物目录 |

默认模型为 `BAAI/bge-small-zh-v1.5`，revision 固定为 `7999e1d3359715c523056ef9478215996d62a620`。运行期仅加载本地文件，并校验 `mat-model.json` 中的模型名称和 revision；不执行远程模型代码，不自动联网下载，不调用 DeepSeek 聊天接口生成 embedding。

首次通过维护工具下载模型。常规启动后台预热并复用模型，账号和报告等基础服务不等待模型加载完成。模型不可用时检索按明确原因降级，学习事实继续保存。

本地索引目录有进程独占锁；统一后端保持单 worker，PPT 子进程不访问索引。对同一目录执行补录或查询维护前应先停止正在使用它的后端；工具结束后再常规启动。

## 3. 课后增量索引

```mermaid
flowchart LR
    A[课堂自然完成] --> B[SQLite 保存报告、记录、统计和索引任务]
    B --> C[通知完成，报告可查看]
    B --> D[后台读取真实来源并分段]
    D --> E[本地 embedding]
    E --> F[Chroma 幂等写入]
    F --> G[SQLite 标记 ready]
```

`ClassroomRuntime._complete()` 在保存真实记录的事务中登记索引任务，模型计算和向量写入在提交之后执行。重复完成不累计第二次学习统计，也不产生同内容版本的重复任务。暂停、断线、保存并离开和回放不新增已完成课堂索引。

启动后，后台服务恢复中断的 running 任务并发现已有学习记录；有效 ready 索引直接复用，不每次全量重算。后台每批处理最多 10 条任务，失败次数小于 3 时自动重试；维护补录和生成前补录可重新尝试失败记录。索引失败不回滚报告、不隐藏正式记录。

## 4. 实际分段内容

| 类型 | 来源与边界 |
| --- | --- |
| overview | 课堂名称、学科、记录知识点、实际主题及摘要 |
| narration | 完整归档中的真实老师 transcript 或教学 segment；无归档文本时兼容报告 transcript |
| qa | 报告和记录里的已验证问答；旧事件仅在单个待答输入且存在明确 answer/rephrase 段时保守重建 |
| question | 实际学生输入；多个问题排队导致配对不明确时独立保存，不伪造对应答案 |
| reexplain | 真实重讲段及其来源，不凭次数虚构“薄弱知识”结论 |

片段带学科和课堂标题上下文，按 tokenizer 计算，默认每段最多 320 token；保留全文尾部，不把长报告交给模型默认截断。原始正文不丢弃；完整内容重复出现时去重，音频 base64、系统通知和账号邮箱不进入索引。

问答历史不局限于运行器最后 10 条内存上下文。事件来源保留 durable `classroom_events.seq` 范围；报告或记录来源保留字段和问答位置，拆分片段再记录 part。旧事件没有明确 qid 时不猜测多个待答问题之间的对应关系。

## 5. 生成前检索和冻结

```mermaid
flowchart LR
    A[手动生成请求] --> B[只读固定设计、基础画像和允许的历史集合]
    B --> C[构造目标内容查询]
    C --> D[当前学生相关学科语义检索]
    D --> E[SQLite 回查与筛选]
    E --> F[短事务保存不可变快照及生成任务]
    F --> G[PPT 与脚本共用文字快照]
```

`start_ppt()` 先在一致性只读上下文中固定请求时点、基础画像版本、固定设计和当时已存在的已完成记录集合，再异步检索。模型推理、Chroma 等待及补录不在 SQLite 写事务中；最终短事务重查账号归属、已有成功产物和活动任务。同一学生同一小节的请求串行协调，仍保留数据库活动任务唯一约束。

查询使用小节标题、知识点、前置知识及可用教学目标／摘要；按 token 拆分长查询，最多 8 段，并为 BGE 查询指令预留空间。查询范围限定当前用户、规范化的相关学科和请求时允许的记录 ID，可跨同一学生的不同课程，不先截取最近 10 节再检索。

默认每次查询取 20 个候选，cosine 距离不高于 0.38，合并后最多保留 5 个片段，每节已完成课堂最多 2 个片段。距离越小越相近；阈值是可调整初始配置，不代表已对全部学科校准。当前没有额外聊天模型重排，也没有付费 embedding API。

候选回查 SQLite，检查用户归属、自然完成状态、来源哈希、索引版本和 ready 状态；语义命中不再用知识点名称相等二次淘汰。最终画像包含真实片段、记录摘要及按课堂去重的局部统计，记录最多 10 条，总文字预算约 6000 字符。全局学习统计仍从 learning_stats 读取，不用检索局部统计替代。

快照保存选中文字、来源记录 ID，并在 selection_policy_json 保存检索方法、模型 revision、索引版本、距离、来源定位、允许的记录范围、请求时点和降级信息。实际 PPT 的 S4 提示词、脚本准备和课堂背景沿用同一快照；后续记录、偏好或索引变化不回写旧快照。

## 6. 失败、超时和缺失

正常默认检索时间预算为 30 秒，包含必要的模型就绪等待和允许记录补索引。超时无法强制终止已经开始的本地推理，但请求可以继续按降级策略处理；后台仍按串行资源访问，关闭时排队释放索引。

| 情况 | 行为与记录 |
| --- | --- |
| 无已完成历史 | 使用基础画像，记录 no_completed_history |
| 检索正常但未命中门槛内相关片段 | 不强塞 top-k，记录 no_relevant_match |
| 显式关闭检索／离线教学测试 | 使用 SQLite 知识点受限匹配，fallback 为 retrieval_disabled |
| 模型、索引或进程锁异常 | 使用 SQLite 受限匹配，记录 embedding_or_index_error 与内部异常类型 |
| 时间预算耗尽 | 使用 SQLite 受限匹配，记录 query_timeout |

SQLite 降级仍可能漏掉隐性联系；提示与快照应说明检索不可用，不能将故障描述成“学生没有学习记录”。补录恢复只影响之后的新请求，不重新生成成功 PPT。源记录失效或内容版本变化时，回查拒绝旧片段；当前不提供学生删除记录或管理向量库的接口，旧版本索引的物理清理另行维护。

## 7. schema3 实体与索引版本

迁移入口为 [database.py](app/database.py)，DDL 为 [retrieval/schema.py](app/retrieval/schema.py)。schema1 升级前保留原 before-teaching-v2 备份；schema2 升级前新增 before-retrieval-v3 备份。用户、记录、报告和旧快照原样保留，旧匿名课堂库不会自动迁入。

| 实体 | 实际字段 | 约束 |
| --- | --- | --- |
| learning_index_jobs | id、owner_user_id、record_id、source_hash、index_version、status、attempts、last_error、created_at、updated_at | 关联 users 和 learning_records；(record_id,source_hash,index_version) 唯一；状态 pending/running/ready/failed |
| learning_chunks | id、index_job_id、owner_user_id、record_id、session_id、kind、source_locator_json、text、content_hash、index_version、ordinal、created_at | 关联任务、学生、记录和课堂；(index_job_id,ordinal) 唯一；kind 和 JSON 有约束 |

索引版本由模型名称、revision、归一化、cosine 距离和分段规则签名确定。Chroma collection 名含版本签名，文档 ID 根据任务与序号稳定计算，upsert 支持失败重试。更换模型 revision 或分段规则会产生新版本，不能混用向量。

Chroma 存向量、片段文本及 owner_user_id、subject、record_id、index_job_id 元数据；完整来源定位、课堂和课程关联在 SQLite 中核验。ready 任务若发现向量缺失，补录时会重建，SQLite 和 Chroma 不依赖不存在的跨库事务。

## 8. 配置和维护命令

在仓库根目录、使用与后端相同的 Python 环境执行。安装依赖后只需首次下载一次模型：

```powershell
python -m pip install -r backend/requirements.txt
python -X utf8 -m backend.tools.learning_index download
```

该下载工具准备本地模型并写入版本清单；常规启动只使用本地文件。网络或模型下载失败不会删除已有业务记录。

维护时先停止使用同一向量目录的后端，再执行：

```powershell
python -X utf8 -m backend.tools.learning_index backfill
python -X utf8 -m backend.tools.learning_index query --unit-id "un-实际小节ID"
```

backfill 补录已有已完成记录；重复执行复用有效索引。query 根据目标小节确定账号与设计，只做检索诊断，不生成 PPT、不创建或改写生成快照；该命令是本机维护工具，没有开放为公共 API。完成维护后执行 `python app.py --reload` 常规启动。

| 环境变量 | 默认／用途 |
| --- | --- |
| MAT_RETRIEVAL_ENABLED | true；MAT_TEACHING_OFFLINE=true 时停用 |
| MAT_EMBEDDING_MODEL | BAAI/bge-small-zh-v1.5 |
| MAT_EMBEDDING_REVISION | 7999e1d3359715c523056ef9478215996d62a620 |
| MAT_EMBEDDING_PATH | `<MAT_STORAGE_PATH>/models/bge-small-zh-v1.5`，必须有匹配的 mat-model.json |
| MAT_VECTOR_PATH | `<MAT_STORAGE_PATH>/vector_index` |
| MAT_RETRIEVAL_TIMEOUT | 30 秒，合法配置范围 1～60 |
| MAT_RETRIEVAL_MAX_DISTANCE | 0.38，cosine 距离上限，范围 0～2 |
| MAT_RETRIEVAL_CANDIDATES | 20，范围 1～100 |
| MAT_RETRIEVAL_MAX_CHUNKS | 5，范围 1～10；每课堂仍最多 2 个片段 |

测试直接构造 Settings 时默认关闭检索，避免普通账号／课堂测试意外加载模型。真实语义评估需要显式启用、隔离的 SQLite／Chroma 目录及真实本地模型。

## 9. 代码入口与验收边界

| 位置 | 职责 |
| --- | --- |
| [embeddings.py](app/retrieval/embeddings.py) | 本地 CPU 模型、版本清单校验、归一化编码、512 token 硬限制 |
| [chunks.py](app/retrieval/chunks.py) | 来源整理、学科规范化、320 token 分段、哈希和来源定位 |
| [index.py](app/retrieval/index.py) | 进程独占锁、持久化 Chroma、cosine 查询和版本化 collection |
| [service.py](app/retrieval/service.py) | 捕获允许来源、任务登记、补录恢复、异步检索、回查、预算和降级 |
| [teaching_runtime.py](app/teaching_runtime.py) | 自然完成时登记索引任务，不重复累计学习事实 |
| [teaching.py](app/teaching.py) | 请求时上下文、生成前检索和不可变快照 |
| [main.py](app/main.py) | 后台检索服务生命周期 |
| [维护工具](tools/learning_index.py) | 首次下载、历史补录和按小节诊断 |

HTTP 请求体和课堂 WebSocket 协议保持不变，前端不直接访问 Chroma。当前准备响应没有新增检索明细字段；查证依据在任务关联快照、输入文件和日志中。

以下仍是验收要求，实际通过情况以测试输出和真实模型证据补记：

- 不同名称的相同知识可召回；《卤族元素》相关内容能进入目标课程候选，明显无关反例不强行入选。
- 用户隔离、来源失效拒绝、启动恢复、失败重试和幂等写入得到验证。
- 超长讲解尾部保留；存档早期问答不因内存最后 10 条限制丢失；歧义排队输入不被误配答案。
- 请求之后新增记录或修改资料不影响原快照；脚本重试不重新检索。
- 检索出的正确学习记录和片段实际进入 S4 提示词，不能只确认索引里有数据。
- 真实模型检索评估与可控向量的业务回归分别记录，不能互相替代。

## 10. 关联资料

- [账号与画像需求](../docs/requirement/01-student-account-and-profile.md)、[课件与脚本需求](../docs/requirement/03-courseware-and-script-generation.md)、[课堂与报告需求](../docs/requirement/04-classroom-teaching-and-interaction.md)。
- [API 契约](../docs/backend/01-api-design.md)、[数据库设计](../docs/backend/02-database-design.md)、[后端指南](../docs/backend/README.md)。
- 技术依据：Chroma [本地客户端](https://cookbook.chromadb.dev/core/clients/)、[同目录并发限制](https://cookbook.chromadb.dev/core/system_constraints/)、[元数据过滤](https://docs.trychroma.com/docs/querying-collections/metadata-filtering)；BAAI [模型说明](https://huggingface.co/BAAI/bge-small-zh-v1.5)。

## 11. 本次验收记录（2026-11-25）

- 已安装并验证 Chroma 1.5.9、sentence-transformers 5.7.0；本机运行 PyTorch 2.15.0 CPU 与 transformers 5.24.1，固定版本中文模型已下载。
- 启用真实模型评估的后端全套测试：745 passed。覆盖实际 Chroma 持久化和进程锁、迁移备份、分段尾部、账号隔离、幂等恢复、超时、请求时点冻结及 PPT／脚本输入。仅有现存 anyio pytest 插件弃用提示。
- 真实 BGE 评估中，目标“氯气与碱的反应”召回“次氯酸的性质”和“卤族元素及其性质”的相关实际内容样例，排除了同学科酯化反应和其他用户的记录。这是小规模验收集，不代表全部学科和隐性关联均已验证。
- 对当前学生的已有记录补录成功：1 条学习记录、8 个片段。以《氯气与碱的反应》检索，命中上一节《氯气与水的反应》，选中概览和真实讲解 2 个片段。
- 在业务库的隔离副本中验证真实检索到快照及 S4 背景文本：1 条来源记录、2 个片段，模型背景 JSON 为 1913 字符；相关学习统计按课堂去重，PPT 和脚本复用同一背景的业务测试通过。此验证没有调用付费 PPT／教学模型，也没有覆盖既有成功课件。
- 对迁移前后账号、基本画像、课程、设计、历史快照、准备作业、会话、报告、学习记录及统计计算哈希，全部保持一致；正式业务库仅升级 schema3 并新增检索辅助数据，升级前自动备份。
- 冷启动验证发现首次加载超出初拟 12 秒预算，已将默认请求检索预算校准为 30 秒，并将模型 CPU 线程限制为最多 4 个。常规启动后台预热，超时降级规则保留；后续可继续按本机延迟调整。

普通回归不要求下载模型，真实语义测试为显式启用：

```powershell
# 仓库根目录；模型目录为默认路径时
$env:MAT_EVAL_EMBEDDING_PATH = "$PWD/backend/storage/models/bge-small-zh-v1.5"
python -m pytest backend/tests/test_retrieval_semantic.py -q
```

临时证据保存在被 Git 忽略的 `.work/retrieval-evaluation/`，包含实际查询、隔离快照输入和 S4 背景文本；其中可能包含学习资料，不作为公开示例提交。已有成功 PPT 继续使用原快照，之后手动准备尚未生成的小节才使用新检索链路。
