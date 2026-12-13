# kb_curation —— 人工补充源

> 底座（`cn:` 前缀）覆盖不到的章节、或需要人工细化的内容，放这里。
> 每个 `.json` 一个学科/一本册。构建时自动合并，前缀 `cur:`。

---

## 为什么需要这个目录

`python tools/build_kb.py` 每次**全量重写** `cn:` 开头的行。手工补的知识点如果直接写进数据库，
下一次重建就被冲掉了。

所以人工内容：
- 放在这个目录（git 里，可 diff、可审计、可回滚）
- 前缀用 `cur:`（与底座 `cn:` 分开）
- 构建时合并，**和底座一样可全量重建**

---

## 格式

```json
{
  "source": "人教版《道德与法治》九年级下册（教材目录，2026-12 录入）",
  "subject_family": "humanities",
  "node_type": "concept",
  "nodes": [
    {
      "id": "df9b_u1",
      "name": "我们共同的世界",
      "definition": "……",
      "source_ref": "教材：九下 第一单元｜课标 cds-2022:…（印刷页 N）",
      "importance_level": "了解",
      "mastery_criteria": ["能说出……", "能比较……"]
    }
  ],
  "edges": [
    { "src": "df9b_u1", "dst": "cn:cnd_xxx", "kind": "prerequisite",
      "strength": "hard", "source_ref": "教材目录顺序" }
  ]
}
```

### 字段规则

| 字段 | 必填 | 说明 |
|---|---|---|
| `nodes[].id` | 建议 | 短 id；入库时自动加 `cur:` 前缀。不填就用 `文件名_序号` |
| `nodes[].name` | **必填** | 空名的会被跳过 |
| `nodes[].definition` | 建议 | 定义或学习目标 |
| `nodes[].source_ref` | **强烈建议** | 教材册次 + 单元/章 + 课标条目。**没有出处的知识点等于回到“模型编的”** |
| `nodes[].importance_level` | 可选 | `掌握` / `理解` / `了解`（人工标，此时**是**有依据的） |
| `nodes[].mastery_criteria` | 可选 | 字符串数组 |
| `edges[].src` / `dst` | 必填 | 可以是 `cur:` 或 `cn:` 的 id；两端必须存在，否则该边被丢弃并计数 |
| `edges[].strength` | 建议 | `hard` / `soft`（默认 `soft`） |

---

## 三条纪律

1. **每条必须有 `source_ref`**。人工补充最容易变成“我觉得应该是这样”——加上教材出处就没这个问题。
2. **不给不存在的节点连边**。构建时会丢弃并报数（`端点缺失丢弃 N`），但别浪费这一步。
3. **一个文件一本册**。方便核对、方便单独回滚。

---

## 校验

构建后看 `reports/kb_build.md` 的「人工补充源」一节：

```
- 文件：道法九下.json
- 节点 15 / 边 12（端点缺失丢弃 0，重复 id 跳过 0）
```

端点缺失 > 0 就说明 `edges` 里写错了 id。
