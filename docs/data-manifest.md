# 数据清单（data-manifest）

> **数据本体不进 git**（体积大 + 第三方许可限制）。本文件记录来源、许可、校验值，
> 保证任何人 clone 仓库后能自行下载并验证一致。
> 配套脚本：`tools/fetch_data.py`

---

## 一、当前已获取

| 文件 | 大小 | sha256（前16位） | 来源 | 许可 |
|---|---|---|---|---|
| `data/k12kgraph/math.json` | 2.2 MB | `00ed25179bb4ad09` | HF `lhpku20010120/K12-KGraph` → `K12-KGraph/subject_specific_KG/math.json` | 见仓库 `LICENSE`（GitHub 标记 `NOASSERTION`，**未确认可再分发**） |
| `data/cn-taxonomy/`（v2026.11.27） | 30 MB | — | `github.com/xiaoyang111222/cn-math-taxonomy` Release `v2026.11.27` | **CC BY-NC 4.0**（署名 + 非商业） |
| └ `data/topics.json` | 4.0 MB | `2ce7712008ac987e` | 同上 | 同上 |
| └ `dependencies.json` | 1.3 MB | `6bda15891144cb00` | 同上 | 同上 |
| 原始包 `cn-math-taxonomy-data-v2026.11.27.zip` | 5.2 MB | `4f2db5a4aac219ce` | 同上 | 同上 |

### K12-KGraph 四科（补充源，`k12:` 前缀）

| 文件 | 大小 | sha256（前16位） | 知识点数 |
|---|---|---|---|
| `data/k12kgraph/math.json` | 2.2 MB | `00ed25179bb4ad09` | 1,898 |
| `data/k12kgraph/physics.json` | 1.9 MB | `2108bcb685554ecb` | 1,351 |
| `data/k12kgraph/chemistry.json` | 4.6 MB | `6441ec8e247f8535` | 2,753 |
| `data/k12kgraph/biology.json` | 2.7 MB | `c775d68709aaca2c` | 1,936 |

下载命令：

```bash
for s in math physics chemistry biology; do
  curl -L -o data/k12kgraph/$s.json \
    "https://hf-mirror.com/datasets/lhpku20010120/K12-KGraph/resolve/main/K12-KGraph/subject_specific_KG/$s.json"
done
```

> 为什么要有第二个来源：单个底座粒度不均 —— cn-taxonomy 物理是「一小节 1 个知识点」
> （八上一册 29 个），K12-KGraph 同一册有 160 个。同名重叠只有 89 条，互补性强。

### 下载命令（可复制）

```bash
mkdir -p data/k12kgraph data/cn-taxonomy

# 1) K12-KGraph 数学
curl -L -o data/k12kgraph/math.json \
  "https://hf-mirror.com/datasets/lhpku20010120/K12-KGraph/resolve/main/K12-KGraph/subject_specific_KG/math.json"

# 2) cn-math-taxonomy（下完解压）
curl -L -o data/cn-taxonomy.zip \
  "https://github.com/xiaoyang111222/cn-math-taxonomy/releases/download/v2026.11.27/cn-math-taxonomy-data-v2026.11.27.zip"
python -c "import zipfile; zipfile.ZipFile('data/cn-taxonomy.zip').extractall('data/cn-taxonomy')"
```

### 网络提示

| 域名 | 状态（实测） |
|---|---|
| `hf-mirror.com` | ✅ 可用 |
| `github.com` | ✅ 可用（`api.github.com` 也可用） |
| `huggingface.co` | ❌ 不可用，必须走 `hf-mirror.com` |
| `raw.githubusercontent.com` | ❌ 不可用 |
| `ghproxy.net` | ❌ 不可用 |

---

## 二、许可结论（写进报告用）

| 底座 | 许可 | 能做什么 | 不能做什么 |
|---|---|---|---|
| **cn-math-taxonomy** | CC BY-NC 4.0 | 大创 / 答辩 / 论文 / 非商业教学使用；需**署名** | 商业使用；需保留许可声明 |
| **K12-KGraph** | 自定义（`NOASSERTION`） | 需**先读 `LICENSE` 原文**再决定 | 未确认可再分发，**暂按“只读使用、不再分发”处理** |
| 教材 PDF（国家智慧教育平台） | 版权 | 阅读、校内教学、内部抽取知识点 | 再分发、公开转载 |

**统一口径**：所有第三方数据**只在本地使用**，不进 git；对外只报“来源 + 许可 + 统计口径”。

---

## 三、待获取（按施工单顺序）

| 文件 | 来源 | 用途 | 优先级 |
|---|---|---|---|
| `data/k12kgraph/{physics,chemistry,biology}.json` | HF 同仓库 | 理科溯源补全 | 中 |
| `data/edukg/chinese.json` | `edukg.cn` / `THU-KEG/EDUKG` | 语文初中 11 本 | 高 |
| `data/ckgg/` | `github.com/nju-websoft/CKGG` | 高中地理 | 中 |
| `data/cefrj/` | `openlanguageprofiles/olp-en-cefrj` | 英语分级 | 中 |
| `data/xes3g5m/` | `github.com/ai4ed/XES3G5M` | BKT 参数拟合 | 低（P2 才用） |
| `data/asag2024/` | HF `YORICHTSUGISHIKUNI/ASAG2024` | 判分一致率 | 低（P2 才用） |

---

## 四、校验方法

```bash
python - <<'EOF'
import hashlib, pathlib
for p in ["data/k12kgraph/math.json", "data/cn-taxonomy/data/topics.json"]:
    h = hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
    print(p, h[:16])
EOF
```

对不上就是版本不一致 —— **三个人必须用同一版数据**，否则指标无法横向比较。
