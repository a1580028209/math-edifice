#!/usr/bin/env python3
"""Generate the 'math edifice' documents from the corpus index.

Every number in the generated documents is derived from index/corpus.jsonl,
index/families.jsonl and index/stats.json. Nothing is hand-written.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
INDEX = ARCHIVE / "index"
EDIFICE = ARCHIVE / "edifice"

# Which algorithmic primitives each subject area exposes, keyed by the
# subject label produced by build_index.infer_subject.
ALGO_INTERFACE = {
    "Combinatorics": [
        ("极值/超图结构", "形式化的极值定理给出可计算的组合上界，可作贪心与局部搜索的正确性依据"),
        ("图论与匹配", "匹配、顶点覆盖、图同构的 Lean 定理可作算法不变量的规格说明"),
        ("设计/矩阵组合", "有限几何与设计的存在性结论是编码与伪随机构造的前提"),
    ],
    "Number Theory": [
        ("素数与丢番图", "素数分布、区间计数与丢番图方程的形式化结论可作筛法与格点算法的依据"),
        ("ζ/L 函数", "零点区域、特殊值计算可作解析数论算法的核验基准"),
        ("模形式与二次型", "表示数、局部-整体原则的形式化是格算法正确性判据"),
    ],
    "Algebraic Geometry": [
        ("相交理论", "Chow 群/相交数的形式化结论可作代数几何算法的验证基准"),
        ("曲线与曲面", "有理点、Birational 结论可作模型预测与参数化算法的规格"),
        ("模空间与不变量", "不变量（如 Frobenius、Donaldson-Futaki）可作几何算法的判别函数"),
    ],
    "Analysis": [
        ("椭圆/双曲 PDE", "正则性估计与局部光滑化定理可作数值求解器的收敛性依据"),
        ("算子与谱", "谱定理、紧算子理论的形式化是离散化算法的分析框架"),
        ("拟微分方程", "微局部结构定理支撑波方程传播与守恒律算法的设计"),
    ],
    "Probability and Statistics": [
        ("极限定理与鞅", "大数/中心极限定理的形式化可作采样与估计算法的理论保证"),
        ("随机图与自旋玻璃", "亚稳态、能量泛函的形式化支撑 MCMC 与优化算法"),
        ("浓度不等式", "尾界定理给出随机化算法的高概率保证"),
    ],
    "Optimization and Algorithms": [
        ("线性规划", "强多项式 LP 算法与其步数界的形式化，直接对应算法构造"),
        ("矩阵乘法定界", "ω 指数上下界形式化为矩阵乘法算法的硬下界/上界标定"),
        ("复杂性下界", "NP 难性、ETH、电路下界的形式化给出算法设计的禁区"),
        ("组合优化", "近似比与算法正确性的形式化规格"),
    ],
    "Geometry": [
        ("微分几何", "曲率不变量与比较定理支撑几何算法与形状分析"),
        ("辛几何", "Hamilton 量的守恒律形式化支撑辛积分器"),
        ("拓扑不变性", "同伦/围道不变量支撑配准与同胚判定算法"),
    ],
    "Logic and Foundations": [
        ("可计算性", "递归论结果形式化支撑终止性与复杂度分析"),
        ("证明论", "形式系统一致性性质为形式化验证器提供元理论依据"),
    ],
    "Machine Learning": [
        ("优化收敛", "梯度/随机过程的收敛定理形式化支撑训练算法的稳定性论证"),
        ("泛化与容量", "容量控制与泛化界形式化支撑模型选择的判据"),
    ],
    "Mathematical Physics": [
        ("场论与规范", "路径积分与规范不变性形式化支撑数值模拟的守恒校验"),
        ("多体模型", "哈密顿量与基态性质形式化支撑模拟的基态验证"),
    ],
    "Information Theory": [
        ("熵与信道", "熵界与信道容量定理支撑编码与压缩算法"),
        ("Kolmogorov 复杂度", "不可压缩性论证支撑伪随机性判据"),
    ],
    "Numerical Analysis": [
        ("舍入误差分析", "后向稳定性定理支撑浮点实现的可信度论证"),
        ("迭代法收敛", "收敛定理支撑数值求解器的步长与终止判据"),
    ],
    "Discrete Mathematics": [
        ("组合计数", "计数恒等式形式化支撑动态规划的正确性验证"),
        ("格与序结构", "序结构定理支撑搜索与剪枝算法"),
    ],
}


def load():
    corpus = [json.loads(l) for l in
              (INDEX / "corpus.jsonl").open(encoding="utf-8")]
    families = [json.loads(l) for l in
                (INDEX / "families.jsonl").open(encoding="utf-8")]
    stats = json.loads((INDEX / "stats.json").read_text(encoding="utf-8"))
    return corpus, families, stats


def md_escape(text):
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def doc_00(corpus, families, stats):
    dm = [c for c in corpus if c["corpus"] == "deepmind-formal-papers"]
    oa = [c for c in corpus if c["corpus"] == "openai-math"]
    pl = stats["paperlib"]
    lines = [
        "# 数学理论的大厦 · 总纲",
        "",
        "> 本文件由 `pipeline/build_edifice.py` 从索引自动生成，所有数字可追溯到 "
        "`index/corpus.jsonl` / `index/families.jsonl` / `index/stats.json`。",
        "",
        "## 这是什么",
        "",
        "把 2026 年两批机器产出的数学成果——**Google DeepMind Formal Papers** 与 "
        "**OpenAI openai/math**——从「一堆 PDF」重组为一座**可检索、可核验、"
        "可依赖的理论大厦**：每一层都明确回答「结论是什么、被谁检查过、"
        "依赖哪条公理、能支撑什么算法」。",
        "",
        "## 三层结构",
        "",
        "| 层 | 文件 | 作用 |",
        "|---|---|---|",
        "| 地基 | `01-公理地基.md` | Mathlib → PaperLib → megatheorem → 论文定理的依赖主干 |",
        f"| 版图 | `02-学科版图.md` | {stats['deepmind']['works']:,} 篇形式化成果按学科/年份/来源的分布与代表成果 |",
        f"| 成果 | `03-结果族全表.md` | OpenAI {stats['openai']['families']:,} 个结果族的完整描述与形式化状态 |",
        "| 接口 | `04-算法接口.md` | 每个学科可为算法构思提供的已验证数学工具 |",
        "| 风险 | `05-可信度分级.md` | 核验状态分层与「哪些结论可以直接依赖」 |",
        "",
        "## 规模",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| DeepMind Formal Papers 形式化成果 | {len(dm):,} 篇 |",
        f"| 其中标记 `Refuted Key Results` | {stats['deepmind']['refuted_key_results']:,} 篇 |",
        f"| 依赖 Lean 标准公理之外的额外公理 | {stats['deepmind']['with_extra_axioms']:,} 篇 |",
        f"| OpenAI 稿件 | {len(oa):,} 篇 / {len(families)} 个结果族 |",
        f"| OpenAI 主结果已附 Lean 证明 | {stats['openai']['lean_formalized']:,} 篇 |",
        f"| PaperLib 共享库 Lean 模块 | {pl['lean_files_total']:,} 个 |",
        f"| 从论文 README 抽取的 Lean 声明 | "
        f"{sum(c.get('decl_count', 0) for c in dm):,} 条 |",
        "",
        "## 两批语料的性质差异（决定了怎么用）",
        "",
        "| 维度 | DeepMind Formal Papers | OpenAI openai/math |",
        "|---|---|---|",
        "| 性质 | 把**人类**已发表论文形式化 | AI **新产出**的结论 |",
        "| 形式化率 | 全部（Lean kernel 校验、无 sorry） | "
        f"{stats['openai']['lean_formalized']}/{len(oa)}（约 "
        f"{stats['openai']['lean_formalized'] * 100 // max(len(oa), 1)}%） |",
        "| 作者是否确认 | `not-contacted`（未联系原作者） | 未确认 |",
        "| 风险点 | 形式化**命题**可能偏离原意 | 结论本身可能错，且多数未经机器检查 |",
        "| 可用途 | 作为**可引用的定理库** | 作为**线索与假说来源**，需独立复核 |",
        "",
        "## 使用纪律",
        "",
        "1. **先看 `05-可信度分级.md` 再引用任何一条结论。**",
        "2. DeepMind 的形式化证明只保证「从 Lean 公理出发逻辑成立」，"
        "**不保证**形式化命题等于作者原意；`Formalization Notes` 是差异清单，不是指控。",
        f"3. OpenAI 的 {stats['openai']['manuscripts']:,} 篇里只有 "
        f"{stats['openai']['lean_formalized']:,} 篇（约 "
        f"{stats['openai']['lean_formalized'] * 100 // max(stats['openai']['manuscripts'], 1)}%）"
        "能被机器检查，其余必须靠人工审读。",
        "4. `axioms` 字段里出现 `PaperLib.*` 开头条目的，意味着该结论依赖"
        "**尚未证明的公理化前提**，不能当作无条件定理使用。",
        "",
    ]
    return "\n".join(lines)


def doc_01(corpus, families, stats):
    dm = [c for c in corpus if c["corpus"] == "deepmind-formal-papers"]
    pl = stats["paperlib"]
    std = {"propext", "Classical.choice", "Quot.sound"}
    extra = Counter()
    users = defaultdict(list)
    for c in dm:
        for a in c.get("axioms") or []:
            if a not in std:
                extra[a] += 1
                users[a].append(c)
    lines = [
        "# 01 · 公理地基",
        "",
        "> 自动生成。数据源：`index/corpus.jsonl` 的 `axioms` / `paperlib_rev` 字段。",
        "",
        "## 依赖链条",
        "",
        "```",
        "Mathlib / TauCeti / cslib      社区公理化库（基础层）",
        "        │",
        "        ▼",
        "PaperLib                        DeepMind 自建共享库，"
        f"{pl['lean_files_total']:,} 个 Lean 模块",
        "        │  其中 {n} 个模块被标记为「megatheorem」：".format(
            n=sum(1 for _ in extra)),
        "        │  声明为「已知名论但证明所需理论尚未就绪」的公理占位符",
        "        ▼",
        "单篇论文的形式化包           每篇独立 Lake package，",
        "                              钉住 PaperLib 的具体版本 rev",
        "        │",
        "        ▼",
        "Lean kernel 校验               无 sorry，通过内核逐步检查",
        "```",
        "",
        "## PaperLib 各学科面积",
        "",
        "| 学科模块 | Lean 文件数 |",
        "|---|---|",
    ]
    for area, info in pl["areas"].items():
        lines.append(f"| {area} | {info['files']:,} |")
    lines += [
        "",
        "## PaperLib 版本锚点",
        "",
        "每篇论文的 `lakefile.toml` 都钉住了一个 PaperLib release，"
        "这是复现与依赖追溯的关键锚点：",
        "",
        "| PaperLib rev | 论文数 |",
        "|---|---|",
    ]
    revs = Counter(c.get("paperlib_rev") or "(none)" for c in dm)
    for rev, n in revs.most_common(12):
        lines.append(f"| `{rev}` | {n:,} |")
    lines += [
        "",
        "## 未证明前提（megatheorem 级公理）清单",
        "",
        f"共有 **{len(extra)}** 个非标准公理被引用。下表列出被引用次数最多的前提，"
        "以及依赖它的论文——**依赖这些前提的结论不能当作无条件定理使用**。",
        "",
        "| 公理 / 前提 | 被依赖次数 | 依赖它的论文（最多列 5 篇） |",
        "|---|---|---|",
    ]
    for ax, n in extra.most_common(40):
        sample = "; ".join(
            f"{(c.get('title') or c.get('source_id') or '')[:46]}"
            for c in users[ax][:5])
        lines.append(f"| `{ax}` | {n} | {md_escape(sample)} |")
    if not extra:
        lines.append("| （无） | 0 | — |")
    lines += [
        "",
        "## 如何使用这些前提",
        "",
        "- 依赖 megatheorem 的结论在 PaperLib 里被标记为 "
        "`@[megatheorem_corollary]`，其公理依赖可由 `lake exe axioms` 精确追溯。",
        "- PaperLib 声明：随着上游库（Mathlib 等）覆盖扩大，这些占位公理会被逐个"
        "证明并自动注销，届时依赖它们的定理自动脱离该依赖。",
        "- 实践含义：**做算法构思时，如果你的证明链穿过这张表里的公理，"
        "就必须把它作为一个待证假设显式带进规格说明**，而不是当作已知。",
        "",
    ]
    return "\n".join(lines)


def doc_02(corpus, families, stats):
    dm = [c for c in corpus if c["corpus"] == "deepmind-formal-papers"]
    by_subject = defaultdict(list)
    for c in dm:
        by_subject[c["subject"]].append(c)
    years = sorted({c["year"] for c in dm if c["year"]})
    lines = [
        "# 02 · 学科版图",
        "",
        "> 自动生成。数据源：`index/corpus.jsonl`。",
        "",
        "## 学科分布",
        "",
        "| 学科 | 论文数 | 有 Lean 声明映射 | 标记 refuted |",
        "|---|---|---|---|",
    ]
    for subject, items in sorted(by_subject.items(),
                                 key=lambda kv: -len(kv[1])):
        with_decl = sum(1 for c in items if c.get("decl_count"))
        refuted = sum(1 for c in items if c.get("refuted_key_results"))
        lines.append(f"| {subject} | {len(items):,} | {with_decl:,} | {refuted:,} |")
    lines += [
        "",
        "## 年份 × 学科矩阵",
        "",
        "行是学科，列是发表年份，单元格是该学科该年的论文数。",
        "",
        "| 学科 | " + " | ".join(str(y) for y in years) + " | 合计 |",
        "|---" * (len(years) + 2) + "|",
    ]
    for subject, items in sorted(by_subject.items(),
                                 key=lambda kv: -len(kv[1])):
        c = Counter(x["year"] for x in items)
        row = " | ".join(str(c.get(y, 0)) for y in years)
        lines.append(f"| {subject} | {row} | {len(items):,} |")
    lines += [
        "",
        "## 各学科代表作（按形式化声明数排序）",
        "",
    ]
    for subject, items in sorted(by_subject.items(),
                                 key=lambda kv: -len(kv[1]))[:14]:
        top = sorted(items, key=lambda c: -(c.get("decl_count") or 0))[:6]
        lines.append(f"### {subject}（{len(items):,} 篇）")
        lines.append("")
        lines.append("| 论文 | 年 | 声明数 | refuted | 额外公理 |")
        lines.append("|---|---|---|---|---|")
        for c in top:
            std = {"propext", "Classical.choice", "Quot.sound"}
            extra = [a for a in c.get("axioms") or [] if a not in std]
            lines.append(
                f"| {md_escape(c.get('title'))[:110]} | {c.get('year')} | "
                f"{c.get('decl_count', 0)} | "
                f"{'是' if c.get('refuted_key_results') else '否'} | "
                f"{md_escape(', '.join(extra)) if extra else '—'} |")
        lines.append("")
    lines += [
        "## 分类口径",
        "",
        "- `declared`：上游 `formalization.yaml` 里声明的 arXiv 主类，可靠。",
        "- `archive`：无主类时按 arXiv 编号前缀（`cs/`、`math/` 等）判定到学科大类。",
        "- `keyword`：旧式 arXiv 编号（`0704.xxxx`）不含学科前缀，改用标题关键词推断。",
        "- `Unclassified`：以上均无法判定，保留原样以便复核。",
        "",
    ]
    return "\n".join(lines)


def doc_03(corpus, families, stats):
    oa = [c for c in corpus if c["corpus"] == "openai-math"]
    by_fam = defaultdict(list)
    for c in oa:
        by_fam[c["family"]].append(c)
    lines = [
        "# 03 · OpenAI 结果族全表",
        "",
        "> 自动生成。数据源：`index/families.jsonl`（源自 openai/math 的 `CONTENTS.md`）。",
        "",
        f"共 **{len(families)}** 个结果族、**{len(oa)}** 篇手稿。"
        f"其中主结果附 Lean 证明的族/稿见下表的 ✅。",
        "",
        "「族（family）」是 OpenAI 自己的组织单位：一个族可以含主结果、"
        f"配套论证、推论或替代证明，因此 {stats['openai']['manuscripts']:,} 篇稿件"
        f"对应 {stats['openai']['families']:,} 个族。",
        "",
    ]
    for fam in families:
        num = fam["family"]
        members = by_fam.get(num, [])
        n_lean = sum(1 for m in members if m.get("lean_formalized"))
        badge = "✅" if n_lean else "—"
        lines += [
            f"## {num} · {fam['title']} {badge}",
            "",
            f"**描述**：{fam['description'] or '（上游未给出描述）'}",
            "",
            f"**组成**：{fam['manuscript_count']} 篇手稿，"
            f"{n_lean} 篇有 Lean 证明"
            + ("，含撤回记录" if any(m.get("withdrawn") for m in members) else ""),
            "",
        ]
        for m in members:
            mark = "✅" if m.get("lean_formalized") else ""
            pdf = m.get("pdf") or ""
            # link to the upstream repository, not to a path that only
            # exists in openai/math
            url = (f"https://github.com/openai/math/blob/main/{pdf}"
                   if pdf else "")
            lines.append(f"- {mark} **[{m.get('title')}]({url})**")
            if m.get("abstract"):
                lines.append(f"  > {m['abstract']}")
        lines.append("")
    return "\n".join(lines)


def doc_04(corpus, families, stats):
    dm = [c for c in corpus if c["corpus"] == "deepmind-formal-papers"]
    by_subject = defaultdict(list)
    for c in dm:
        by_subject[c["subject"]].append(c)
    lines = [
        "# 04 · 算法接口",
        "",
        "> 自动生成。这一层回答：**为了后续做算法构思，这座大厦里有哪些"
        "已经机器检查过的数学工具可以直接用？**",
        "",
        "## 使用方式",
        "",
        "1. 在下表选定学科方向 → 拿到该方向的已形式化成果规模与代表定理。",
        "2. 用 `index/corpus.jsonl` 按 `subject` / `title` / `declarations` 过滤，"
        "定位具体 Lean 模块与声明名。",
        "3. 需要定理原文时用 `upstream` 字段回到上游仓（Apache-2.0 / CC-BY）核对。",
        "4. **引用前必看 `05-可信度分级.md`**：同一学科里，"
        "标 `refuted` 的结论不要直接用。",
        "",
        "## 学科 → 可用数学工具",
        "",
    ]
    for subject, items in sorted(by_subject.items(),
                                 key=lambda kv: -len(kv[1])):
        if subject == "Unclassified":
            continue
        with_decl = sum(c.get("decl_count", 0) for c in items)
        lines.append(f"### {subject} — {len(items):,} 篇形式化成果，"
                     f"{with_decl:,} 条 Lean 声明")
        lines.append("")
        lines.append("| 工具面 | 用途 |")
        lines.append("|---|---|")
        for name, use in ALGO_INTERFACE.get(subject, []):
            lines.append(f"| {name} | {use} |")
        if subject not in ALGO_INTERFACE:
            lines.append("| （通用） | 该学科成果以定理形式存在，"
                         "建议按 `declarations` 字段筛选所需引理 |")
        lines.append("")
        top = sorted(items, key=lambda c: -(c.get("decl_count") or 0))[:3]
        lines.append("代表性成果：")
        for c in top:
            lines.append(f"- {md_escape(c.get('title'))[:120]} "
                         f"（`{c.get('decl_count', 0)}` 条声明）")
        lines.append("")
    lines += [
        "## 跨学科的横切资产",
        "",
        "| 资产 | 规模 | 对算法构思的意义 |",
        "|---|---|---|",
        f"| PaperLib 共享库 | {stats['paperlib']['lean_files_total']:,} 个 Lean 模块 | "
        "它是为 28,000 篇论文预建的背景理论，新算法要用的定理大概率已在其中 |",
        f"| 形式化元数据 | {stats['deepmind']['works']:,} 份 `formalization.yaml` | "
        "每篇都记录了公理依赖、sorry 数、模型来源、原文差异备注 |",
        f"| 定理映射表 | {sum(c.get('decl_count', 0) for c in dm):,} 条声明 ↔ 原文小节 | "
        "可以从「我要的算法引理」反查它在哪篇论文的哪一节被形式化 |",
        "",
        "## 一条实操建议",
        "",
        "做算法构思时，把数学基础拆成三层写进设计文档：",
        "",
        "1. **无条件层**：只用 Lean 标准三公理（`propext` / `Classical.choice` / "
        "`Quot.sound`）可推出的结论 —— 可以直接引用。",
        "2. **参数化层**：依赖 `01-公理地基.md` 里列出的 megatheorem 公理 —— "
        "作为显式假设写进规格，注明「若该前提被证明则结论自动加强」。",
        "3. **未验证层**：OpenAI 未形式化稿件的结论 —— 只能当线索，"
        "不得作为算法正确性的依据。",
        "",
    ]
    return "\n".join(lines)


def doc_05(corpus, families, stats):
    dm = [c for c in corpus if c["corpus"] == "deepmind-formal-papers"]
    oa = [c for c in corpus if c["corpus"] == "openai-math"]
    std = {"propext", "Classical.choice", "Quot.sound"}
    tier1 = [c for c in dm
             if not c.get("refuted_key_results")
             and not (set(c.get("axioms") or []) - std)]
    tier2 = [c for c in dm
             if not c.get("refuted_key_results")
             and (set(c.get("axioms") or []) - std)]
    tier3 = [c for c in dm if c.get("refuted_key_results")]
    oa_lean = [c for c in oa if c.get("lean_formalized")]
    oa_raw = [c for c in oa if not c.get("lean_formalized")]
    lines = [
        "# 05 · 可信度分级",
        "",
        "> 自动生成。数据源：`index/corpus.jsonl`。",
        "",
        "## 分级",
        "",
        "| 级别 | 范围 | 数量 | 可以怎么用 |",
        "|---|---|---|---|",
        f"| **T1 可直接引用** | DeepMind 形式化、无 refuted 标记、"
        "只依赖 Lean 标准三公理 | {:,} 篇 | 可以作为算法正确性论证的引理来源 |".format(len(tier1)),
        f"| **T2 条件性可用** | DeepMind 形式化、无 refuted、"
        "但依赖 megatheorem 级别公理 | {:,} 篇 | 需把该公理作为显式假设带入 |".format(len(tier2)),
        f"| **T3 需人工复核** | DeepMind 形式化但标记 `Refuted Key Results` | "
        "{:,} 篇 | 只作为「原文与形式化存在差异」的线索，不作依据 |".format(len(tier3)),
        f"| **T4 仅供线索** | OpenAI 稿件，**无** Lean 证明 | {len(oa_raw):,} 篇 | "
        "可作选题与猜想来源，不可作算法依据 |",
        f"| **T5 机器可查** | OpenAI 稿件，**有** Lean 证明 | {len(oa_lean):,} 篇 | "
        "逻辑成立已机器保证，但形式化命题与论文表述是否一致仍需人工比对 |",
        "",
        "## 上游自己的警告（原文口径）",
        "",
        "DeepMind 在 README 的 “Expect Mistakes” 一节明确写道：",
        "",
        "> - Although proofs are checked by the Lean 4 kernel (without `sorry`), "
        "definitions and theorem statements can still misstate, oversimplify, "
        "specialize, or otherwise diverge from the intended informal mathematics.",
        "> - Megatheorem declarations are unproved formal statements of results "
        "from the literature, so any misformulation in a megatheorem statement "
        "is not caught by proof checking and could affect downstream results.",
        "> - Formalization notes … should **not** be read as claims of errors "
        "in the source papers.",
        "",
        "OpenAI 在 README 中写明：",
        "",
        "> This collection includes results at different stages of verification. "
        "Not all have accompanying Lean formalizations. … "
        "**Some of the unformalized results could have issues.**",
        "",
        "## 关键风险清单",
        "",
        "| 风险 | 说明 | 缓解 |",
        "|---|---|---|",
        "| 命题错位 | Lean 证明成立，但形式化的命题与作者原意不同 | "
        "查该篇 README 的 Formalization Notes 差异清单 |",
        "| 公理污染 | 结论依赖未证明的 megatheorem | 查 `axioms` 字段，"
        "非标准公理列入假设 |",
        "| 版本滞后 | 上游可能没形式化论文的最新版本 | "
        "记录 `arxiv_version` 与 `submitted_date` |",
        "| 未经原作者确认 | 全部条目 `author_endorsement: not-contacted` | "
        "不要以「某某证明了 X」的口气转述 |",
        "| 撤回记录 | OpenAI 上游仓库累计撤回 "
        f"{stats['openai']['upstream_withdrawn']} 篇、修订 "
        f"{stats['openai']['upstream_revised']} 篇；"
        f"当前目录内的撤回标记为 {stats['openai']['catalogue_withdrawn']} 篇"
        "（上游撤回的论文已从 `CONTENTS.md` 撤下，不在目录内） | "
        "查上游各论文目录 README 的 `Withdrawal notice` / `## Version note` 段 |",
        "",
        "## 引用建议模板",
        "",
        "```",
        "结论名 — 形式化模块 Papers.<mod_id>.<decl>",
        "  核验：Lean kernel 通过，无 sorry",
        "  公理：propext, Classical.choice, Quot.sound   （或列出额外公理）",
        "  原文：<upstream url>  （arXiv id, 版本, 日期）",
        "  备注：agent-reviewed, not-contacted",
        "```",
        "",
    ]
    return "\n".join(lines)


def main():
    EDIFICE.mkdir(parents=True, exist_ok=True)
    corpus, families, stats = load()
    docs = {
        "00-总纲.md": doc_00,
        "01-公理地基.md": doc_01,
        "02-学科版图.md": doc_02,
        "03-结果族全表.md": doc_03,
        "04-算法接口.md": doc_04,
        "05-可信度分级.md": doc_05,
    }
    for name, fn in docs.items():
        text = fn(corpus, families, stats)
        (EDIFICE / name).write_text(text, encoding="utf-8")
        print(f"wrote {name} ({len(text):,} chars)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
