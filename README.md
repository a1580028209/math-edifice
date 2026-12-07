# math-edifice · 数学理论的大厦

> 把 2026 年两批机器产出的数学成果——**Google DeepMind Formal Papers**（约 24,000 篇已发表论文的 Lean 4 形式化）与 **OpenAI openai/math**（736 篇 AI 新结论 / 376 个结果族）——从「一堆 PDF」重组为一座**可检索、可核验、可依赖**的理论大厦。

每一层都明确回答四个问题：**结论是什么、被谁检查过、依赖哪条公理、能支撑什么算法。**

---

## 规模

| 指标 | 数值 |
|---|---|
| DeepMind Formal Papers 形式化成果 | **24,223** 篇 |
| ↳ 标记 `Refuted Key Results` | 861 篇 |
| ↳ 依赖 Lean 标准三公理之外的额外公理 | 34 篇 |
| ↳ 从论文 README 抽取的 Lean 声明映射 | **1,125,418** 条 |
| OpenAI 稿件 | **736** 篇 / **376** 个结果族 |
| ↳ 主结果已附 Lean 证明 | 185 篇 |
| PaperLib 共享库 Lean 模块 | **84,018** 个 |
| ↳ 其中的 theorem / lemma | **2,395,237** / **267,494** 条 |

## 两批语料的性质不同，用法也不同

| 维度 | DeepMind Formal Papers | OpenAI openai/math |
|---|---|---|
| 性质 | 把**人类**已发表论文形式化 | AI **新产出**的结论 |
| 形式化率 | 全部（Lean kernel 校验、无 `sorry`） | 约 25% |
| 作者是否确认 | `not-contacted`（未联系原作者） | 未确认 |
| 风险点 | 形式化**命题**可能偏离原意 | 结论本身可能错，且多数未经机器检查 |
| **可以怎么用** | 作为**可引用的定理库** | 作为**线索与假说来源**，需独立复核 |

---

## 目录结构

```
edifice/                 大厦本体（自动生成，全部数字可追溯）
├── 00-总纲.md            规模、结构、使用纪律
├── 01-公理地基.md        Mathlib → PaperLib → megatheorem → 论文定理的依赖主干
├── 02-学科版图.md        学科 × 年份矩阵 + 各学科代表成果
├── 03-结果族全表.md      OpenAI 376 个结果族的完整描述与形式化状态
├── 04-算法接口.md        每个学科可为算法构思提供的已验证数学工具
├── 05-可信度分级.md      T1–T5 五级分层与「哪些结论可以直接依赖」
├── 06-计算库总览.md      计算机科学计算库总览
├── 07-计算库使用手册.md  计算库查询手册
├── 08-界标目录.md        264,568 条可读数值界的组织方式
├── 09-算法规格.md        10,596 条算法规格的字段与读法
├── 10-AI知识库总览.md    AI / 机器学习知识库总览
├── 11-AI知识库使用手册.md AI 知识库查询手册
├── 12-概念图谱.md        跨论文概念图谱（共享概念 = 方向成熟度）
├── 13-形式化勘误与反例.md 形式化推翻原文的目录（AI 侧核心资产）
└── 14-AI数学基座.md      PaperLib 的 AI 数学底座

index/                   结构化索引
├── corpus/              按年份分片（25 个），共 24,959 条记录
├── corpus.jsonl.gz      整包 gzip（16.6 MB），一次性下载用
├── families.jsonl       376 个结果族
├── stats.json           聚合统计
├── subjects.csv         学科汇总表
├── cs/                  计算机科学计算库（下游派生物）
│   ├── cs-corpus.jsonl.gz     CS/TCS 语料切片（10,177 篇）
│   ├── bounds.jsonl.gz        界标目录（264,568 条可读数值界）
│   ├── algorithms.jsonl.gz    算法规格（10,596 条：论文段落 ↔ Lean 模块 ↔ 声明）
│   ├── stats.json             计算库统计（唯一数字来源）
│   └── subjects.csv           计算库学科分布
└── ai/                  AI / 机器学习知识库（下游派生物）
    ├── ai-corpus.jsonl.gz     AI/ML 语料切片（3,434 篇）
    ├── concepts.jsonl.gz      跨论文概念图谱（11,817 个概念）
    ├── units.jsonl.gz         知识单元（11,997 条形式化勘误 / 反例 / 修正）
    ├── substrate.jsonl.gz     PaperLib AI 数学基座（8 个领域）
    ├── stats.json             知识库统计（唯一数字来源）
    └── tasks.csv              AI 任务分类分布

`edifice/06`–`09` 是计算机科学计算库的四篇文档，`edifice/10`–`14` 是 AI 知识库的五篇文档。

upstream/
└── upstream_manifest.json   44 个上游仓的 commit SHA 锚点与路径计数

pipeline/                全流程可复现脚本
├── fetch_upstream.py        抓取上游（blobless clone + sparse checkout，带重试）
├── fetch_metadata_retry.py  元数据补拉（单独重试某个仓）
├── build_index.py           统一索引构建
├── build_edifice.py         大厦文档生成
├── build_cs_library.py      计算机科学计算库构建（切片/界标/算法规格/Lean 匹配/统计/文档）
├── verify_library.py        计算库一致性校验（逐条界标回查原文）
├── csq.py                   计算库查询 CLI（离线）
├── build_ai_library.py      AI 知识库构建（切片/概念图谱/知识单元/Lean 回验/基座/统计/文档）
├── verify_ai_library.py     AI 知识库一致性校验（逐单元回查原文 + 逐声明回验）
├── aiq.py                   AI 知识库查询 CLI（离线）
├── assemble_repo.py         仓库装配（分片 + manifest）
├── setup_repo.py            创建 GitHub 公共仓（凭据走系统 credential helper）
└── finalize_archive.py      本地归档收尾（清单 + 已发布仓的完整 clone）
```

---

## 索引字段说明

`index/corpus/part-<year>.jsonl` 每行一条记录：

| 字段 | 含义 |
|---|---|
| `corpus` | `deepmind-formal-papers` 或 `openai-math` |
| `title` / `authors` / `year` | 论文基本信息 |
| `arxiv_id` / `arxiv_class` / `subject` / `subject_source` | 分类（`subject_source` 为判定依据：`declared`/`archive`/`keyword`/`kind`） |
| `axioms` | 该结论依赖的公理。出现 `PaperLib.*` 开头条目 ⇒ 依赖**尚未证明**的前提 |
| `sorry_count` / `sorry_in_definitions` | Lean 占位符计数（上游声明为 0） |
| `paperlib_rev` | 钉住的 PaperLib release，用于复现与依赖追溯 |
| `refuted_key_results` | 该篇是否标记了「关键结论被推翻」章节 |
| `modules` / `declarations` / `overview` | 从论文 README 抽出的模块、Lean 声明名、核心结论条目 |
| `declarations` 中的标识符 | 可直接在对应 Lean 包里 `grep` 定位 |
| `source_refs` | 同一张表里**不是**声明的条目（`main.tex:166-226`、`(c1)`、`20`、`Θ'` 等原文行号引用、纯数字、LaTeX），原样保留以便回查 |
| `upstream` | 回到上游仓的链接（Apache-2.0 / CC-BY） |
| `lean_formalized` / `note` / `withdrawn` | 仅 OpenAI 语料：是否形式化、版本备注、是否撤回 |

---

## 使用示例

```bash
# 取 2026 年的全部形式化成果
python -c "import json;[print(json.dumps(r,ensure_ascii=False)) for r in map(json.loads,open('index/corpus/part-2026.jsonl',encoding='utf-8'))]"

# 找出所有依赖未证明公理的结论
python -c "
import json,glob
std={'propext','Classical.choice','Quot.sound'}
for f in glob.glob('index/corpus/part-*.jsonl'):
    for l in open(f,encoding='utf-8'):
        r=json.loads(l)
        extra=[a for a in r.get('axioms') or [] if a not in std]
        if extra: print(r['title'][:70],'|',extra)
"

# 查某个定理的 Lean 声明
grep -r "your_declaration_name" index/corpus/ | head
```

---

## 复现

```bash
git clone --depth 1 https://github.com/<owner>/math-edifice.git
cd math-edifice
python pipeline/fetch_upstream.py --stage trees      # 44 个上游仓的 blobless clone
python pipeline/fetch_upstream.py --stage metadata   # 拉取元数据 blob
python pipeline/build_index.py                       # 生成 index/
python pipeline/build_edifice.py                     # 生成 edifice/
python pipeline/assemble_repo.py                     # 装配仓库
```

抓取策略与本机网络实测结论见 `pipeline/fetch_upstream.py` 顶部注释：
**blobless clone + sparse checkout 是本机唯一可靠的大批量传输方式**；codeload tarball 不支持 Range 续传，断点续传会静默产出截断文件。

> **路径覆盖**：`pipeline/` 下所有脚本的归档根默认是 `E:\数学大厦`，可用环境变量
> `MATH_EDIFICE_ARCHIVE` 覆盖（仓库 slug 用 `MATH_EDIFICE_REPO` 覆盖，默认
> `a1580028209/math-edifice`）。在别的机器上复现时先设好这两个变量，脚本就会
> 从你指定的归档根读写，而不会去动 `E:\`：
>
> ```bash
> export MATH_EDIFICE_ARCHIVE=/path/to/archive   # Windows: $env:MATH_EDIFICE_ARCHIVE="D:\archive"
> python pipeline/build_index.py
> ```
>
> 不设这两个变量时行为与本机完全一致（仍默认 `E:\数学大厦`）。

---

## 计算机科学计算库（下游派生物）

在大厦之上另建了一套**面向计算机科学的本地计算库**：把两批语料里的 CS 部分抽成机器可读的索引，核心资产是**界标目录**与**算法规格**。

| 指标 | 数值 |
|---|---|
| CS/TCS 语料切片 | **10,177** 篇（`cs.*` 7,631 + `math.OC`/`math.DS` 2,389 + OpenAI 算法味稿件 157） |
| 界标目录 | **264,568** 条，覆盖 9,310 篇论文 |
| ↳ 其中对上了 Lean 机器校验陈述 | **101,254** 条 |
| 算法规格 | **10,596** 条，覆盖 3,925 篇论文 |

界标目录的每一条都带**源文件 + 行号 + 原始文本**，可逐条回查原文；`pipeline/verify_library.py` 对全部条目做同源窗口匹配校验。

| tier | 界标条目数 | 含义（与 `edifice/05-可信度分级.md` 口径一致） |
|---|---|---|
| **T1** | 252,198 | 可直接引用 |
| **T2** | 134 | 条件性可用（依赖额外公理） |
| **T3** | 12,186 | 需人工复核（refuted 标记） |
| **T4** | 31 | 仅供线索（OpenAI 无 Lean） |
| **T5** | 19 | 机器可查（OpenAI 有 Lean） |

详见 `edifice/06-计算库总览.md` 起四篇文档；查询工具见 `pipeline/csq.py`。

```bash
# 界标目录总览
python pipeline/csq.py stats

# 查界标 / 查算法规格
python pipeline/csq.py bound "sample complexity" --limit 10
python pipeline/csq.py algo "matrix multiplication"
```

---

## AI / 机器学习知识库（下游派生物）

计算库是**论文中心**的（每篇论文抽出数值界与算法规格）。AI 知识库刻意采用**概念中心**的架构：一个做 AI 的人要回答的不是"论文 X 第 3 节那个不等式是什么"，而是"收敛性被多少篇论文各自形式化过""哪些论文的**形式化结论和原文对不上**""新结论能架在哪些已有数学定理上"。

| 指标 | 数值 |
|---|---|
| AI/ML 语料切片 | **3,434** 篇（cs.LG 等主类 2,053 + cs.SY/cs.DS/cs.CC 相邻类 1,355 + OpenAI AI 稿件 26） |
| 概念图谱 | **11,817** 个概念，其中 **742** 个被 ≥2 篇论文共享 |
| 知识单元 | **11,997** 条，来自 2,520 篇论文 |
| ↳ 形式化反例 / 修正声明 | **6,371** / **1,416** 条 |
| 单元引用的 Lean 名字 | **47,034** 个 |
| ↳ 论文自身 `.lean` 中存在 | **44,012** 个 |
| ↳ PaperLib 中存在 | **822** 个 |
| ↳ 无法验证（Mathlib / Lean 内核未随归档分发 / 散文误匹配） | **2,200** 个 |
| PaperLib AI 数学基座 | **8** 个领域、**38,845** 个 Lean 文件、**1,161,675** 条 theorem/lemma |

**知识单元是 AI 库最有价值的资产**：在 AI 论文里，形式化经常**推翻原文**（原文的量词过宽、下标错位、不等式方向反了），上游把这些差异写进每篇 README 的 `Formalization Notes` 段，本库把它解析成带**源文件 + 行号 + Lean 声明名**的结构化单元，可逐条回查。

`pipeline/verify_ai_library.py` 用**第二套独立解析器**重新推导每个单元的锚点行，再逐条打开原文与 `.lean` 源文件复核：11,997 条单元、44,012 个 Lean 名字，**全部通过**。

```bash
# 知识库总览
python pipeline/aiq.py stats

# 查概念图谱 / 形式化反例 / 某个 Lean 声明
python pipeline/aiq.py concept Convergence
python pipeline/aiq.py cex "sample complexity" --limit 10
python pipeline/aiq.py decl varianceRiskContrib_le

# 回到原文那一行，重看抽取依据
python pipeline/aiq.py verify <unit-id>
```

详见 `edifice/10-AI知识库总览.md` 起五篇文档。

> **口径提醒**：单元内容来自上游 README 的 `Formalization Notes` 段，不是重新做数学证明；上游写错、上游漏写，上游就会错。`Formalization Notes` 是**差异清单，不是指控**。T1–T5 沿用 `edifice/05-可信度分级.md` 的论文级语义，`lean_verified` 是与之无关的独立布尔字段。

---

- 本仓库的**索引、统计与文档**由 `pipeline/` 生成，采用 Apache-2.0。
- **上游论文与形式化代码的版权归各自作者/机构**：DeepMind Formal Papers 为 Apache-2.0 且仅收录许可宽松（CC BY / CC0 / MIT / Apache）作品，OpenAI openai/math 为 Apache-2.0。本仓库**只存元数据与索引，不再分发论文正文**；需要原文请走上游链接。
- **唯一的引文例外**：`index/cs/bounds.jsonl.gz` 中，对上 Lean 陈述的界标会附带该陈述的短引文（最长 400 字符，均值约 170）及其声明名与文件路径，用于让读者能把断言核回上游 Lean 源码。这属于短引用，不是形式化代码的分发；上游 Lean 源码本身仍只在上游仓。
- 所有条目均标记 `author_endorsement: not-contacted`：**未经原作者确认**，引用时请说明这一点。

---

## 使用纪律（重要）

1. **先读 `edifice/05-可信度分级.md` 再引用任何结论。**
2. DeepMind 的 Lean 证明只保证「从公理出发逻辑成立」，**不保证**形式化命题等于作者原意；`Formalization Notes` 是差异清单，**不是指控**。
3. OpenAI 736 篇中只有约四分之一能被机器检查，其余必须人工审读。
4. `axioms` 里出现 `PaperLib.*` 公理的结论，不能当作无条件定理使用。

---

*Built 2026-12-07 · 上游快照锚点见 `upstream/upstream_manifest.json`*
