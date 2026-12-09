# Longtemps

> *"Longtemps, je me suis couché de bonne heure."* —— 马塞尔·普鲁斯特《追忆似水年华》

[English](./README.md) | **简体中文**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/Python%20%E4%BE%9D%E8%B5%96-0%20(%E7%BA%AF%E6%A0%87%E5%87%86%E5%BA%93%20%2B%20SQLite%20WAL)-2EA043)](#30-%E7%A7%92%E5%BF%AB%E9%80%9F%E4%B8%8A%E6%89%8B)
[![Tests: 1001 Passing](https://img.shields.io/badge/%E8%87%AA%E5%8A%A8%E5%8C%96%E6%B5%8B%E8%AF%95-1001%20%E9%80%9A%E8%BF%87%20(799%20Py%20%2B%20189%20Node%20%2B%2013%20Bench)-2EA043)](#%E8%87%AA%E5%8A%A8%E5%8C%96%E6%B5%8B%E8%AF%95%E4%B8%8E%E9%AA%8C%E8%AF%81)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)

**Longtemps** 是一套面向 AI Agent 的**事实锚定型选择性长期记忆与人设引擎**。核心引擎完全基于 Python 3.11+ 标准库与 SQLite WAL 构建（**0 外部 Python 运行时依赖**），在严格字节预算（**600 字节 UTF-8 主记忆盒** + **按作用域门控的热记忆尾挂**）下，为对话式 Agent 提供跨会话长期记忆、三色灰名单治理、物理安全优先护航与可解释召回，而不是把冗长的原始聊天记录无脑塞进上下文。

仓库内置首个官方宿主适配器 **DeepSeek Harness (DSH)** 插件（[`dsh/`](./dsh/)），以及一套零外部依赖、严格只读的**极简记忆网可视化挂件**（[`visualizer/`](./visualizer/)）。

---

## 核心设计目标

传统 Agent 记忆方案往往陷入两个极端：要么把几十万 Token 的历史全文塞进窗口（成本高、噪声大），要么放任大模型自由改写摘要（跑上几周就积累大量细微幻觉）。Longtemps 通过四条工程红线解决这两个问题：

1. **事实锚定写入（拒绝幻觉记忆）**
   后台整理提出的每条记忆提案，都必须通过确定性原话引文核验（严格对齐已提交的用户原话）。缺乏证据的臆造、提示词注入陷阱或越界提案会在入库前被直接拦截或降级。
2. **严格字节预算 + 热记忆作用域门控**
   前台主召回将经过校验的证据精准压缩进 **600 字节 UTF-8 主盒**（0 二次截断、0 字符级静默回退）。热记忆三席尾挂严格区分**物理安全 / 过敏禁忌**（始终优先护航）与**长期互动约定**（仅在话题、动作对象、历史时间线或同会话公开前文命中时入场，并在 **≤ 300 B** 内完整保留禁令条款与文字二次确认例外）。
3. **三色灰名单与「记错了」回归保护**
   记忆分布在活跃区、归档区与影子区，配合 **绿 / 黄 / 红** 三色灰名单、语义关系边（`SUPERSEDES` / `ELABORATES` / `SAME_EPISODE` / `CAUSES` / `RELATES_TO` / `CONFLICTS`）以及可解释的 `reply.basis` 依据面板。当用户反馈「记错了」时，引擎精确归因并记录私有回归用例，绝不误伤无辜记忆卡。
4. **本地优先、零依赖 SQLite WAL 架构**
   全部状态持久化于单一可迁移的 SQLite WAL 文件（`PRAGMA user_version = 11`），内置幂等 RPC 回执、跨角色 / 跨项目 / 私密通道（`/egg`）隔离，并支持可选的插件式向量检索。

---

## 系统架构

```mermaid
flowchart LR
    U["用户本轮输入"] --> R["前台路由 (快路 / 慢路 / 私密彩蛋)"]
    R --> Q["双通道检索: BM25 + 可选向量 + 2 跳语义图扩散"]
    Q --> G["安全与隔离防线 (静音 / 红卡 / 跨项目 / 已取代)"]
    G --> B["600B UTF-8 主记忆盒"]
    R --> H["热记忆尾挂作用域门控 (安全优先 + 约定按需入场)"]
    B --> A["宿主适配器 / Agent 回复 (如 DSH)"]
    H --> A
    A --> W["后台整理 Worker"]
    W --> V["确定性引文校验器 + 灰名单策略"]
    V --> DB["SQLite WAL + 语义网络 (memory_links)"]
    DB --> Q
    DB -. "单向只读隔离快照" .-> VIS["本地记忆网可视化挂件"]
```

> **想把 Longtemps 接进自己的 Agent 框架，或深入查看三项核心机制？**
> - **[最小宿主接入契约（`docs/INTEGRATION.md`）](./docs/INTEGRATION.md)** — 明确列出 4 个最小 RPC 边界、约 35 行零依赖可运行 Python 接入骨架，以及 MCP / LangGraph 挂载要点。
> - **[核心机制深度拆解（`docs/DESIGN_HIGHLIGHTS.md`）](./docs/DESIGN_HIGHLIGHTS.md)** — 拆解写入时确定性引述门控、作用域热尾门控与三色灰名单的设计取舍与源码锚点。

---

## 30 秒快速上手

无需任何 API Key，无需安装第三方 Python 包，纯标准库开箱即跑：

```bash
git clone https://github.com/Kyscn/longtemps-agent.git
cd longtemps-agent

# 运行端到端演示：写入事实锚定记忆 -> 验证无关闲聊零打扰 -> 触发约定保留完整例外 -> 600B 主盒精准召回
python examples/quickstart.py
```

想立刻在浏览器里可视化查看刚才生成的记忆网络？

```bash
python examples/quickstart.py --keep-db ./quickstart_memory.sqlite3
python visualizer/server.py --db ./quickstart_memory.sqlite3
```

打开 `http://127.0.0.1:18765` 即可查看节点、语义连线与检索轨迹。

也可以零配置直接启动**极简记忆网可视化挂件（演示模式）**，体验 18 节点全机制沙盘、4 步检索轨迹回放、三色灰名单与约定双环标记：

```bash
python visualizer/server.py
```

![Longtemps 只读记忆网可视化挂件 — 4 步检索轨迹与 600B 主盒预算](./docs/assets/visualizer-demo.png)

### 在 DeepSeek Harness (DSH) 中安装插件

> **请勿直接把 GitHub 仓库链接粘贴到 DSH 的插件安装框中。** 仓库根目录是 Python 引擎（`pyproject.toml`）而非 DSH 组合包清单，直接填 Git 仓库地址会提示「没有声明组合包」。
>
> 正确安装方式：前往 [GitHub Releases](https://github.com/Kyscn/longtemps-agent/releases) 下载 **`longtemps-dsh-1.0.1.tgz`**（或在 `dsh/` 目录执行 `npm run package` 自行构建），在 DSH 左侧「插件 → 添加插件」中选择该 `.tgz` 安装启用，随后从左侧栏 **「更多 → 人设与记忆」** 打开宽屏面板。

---

## 实测基准与验收数据

以下所有数据均来自 `Longtemps v1.0`（`0.6.0-rc.27`）落盘核验记录，我们如实区分冻结库检索评测（`extract=0`）与真实宿主端到端提取评测（`extract=1`）。

### 1. 60 天四厂商交叉盲评陪伴基准（`C3`，真实 `extract=1`）

跨 60 天、**51 会话 / 356 回合 / 134 条账本事实 / 10 类共 79 题**，全程运行**真实宿主记忆整理（`extract=1`）**与 4 个因果检查点，并在 Kimi / DeepSeek / GLM / GPT 四家模型间做到**零自判**（Qwen-Flash 盲答 + DeepSeek-Flash 盲评）：

| 版本里程碑 | 79 题三臂盲评成绩 (Longtemps / 全卡 / 全文) | 输入压缩 / 尾挂门控实测 | 落地绿卡长期约定 | 高后果事项召回 | 抗注入陷阱 |
| --- | --- | --- | --- | --- | --- |
| `0.6.0-rc.23` | `18 / 27 / 76` | — | `0` | `0 / 11` | — |
| `0.6.0-rc.25` | `30 / 37 / 74` | 相对全文压缩 `96.27%`（`26.8×`） | `0` | `3 / 11` | `29 / 30` |
| `0.6.0-rc.26` | **`32 / 37 / 73`**（对比全卡 McNemar **`p = 0.473`**） | 相对全文压缩 **`96.27%`（`26.8×`）** | **`9`** | **`6 / 11`** | **`29 / 30`** |
| **`v1.0`（`0.6.0-rc.27`）** | *冻结回放，无新盲答*：与 `rc.26` 相比 **`79/79`** 主盒逐字节一致 | 消除 **`38 / 38`** 次无关尾挂广播（后两篇尾挂 **`10,752 B → 188 B`**；命中代拟请求时 **`296 B`** 完整保住禁令与二次确认例外） | **`9`** | **`6 / 11`** | **`29 / 30`** |

> **核心结论**：在高达 **26.8 倍的输入 Token 压缩比**下，Longtemps 与「把全部已提取记忆卡一股脑塞进上下文」相比**无统计学显著差距**（`32/79` vs `37/79`，McNemar `p = 0.473`），同时 `rc.27` 彻底清除了 38 次作用域外的无关提醒。
>
> **评测边界说明**：`C3` 是项目自建的 60 天合成陪伴基准（通过四厂商零自判与冻结检查点降低偏差），专门用于验证真实宿主 `extract=1`、跨会话改口、反注入与长期约定作用域门控；它**不是**第三方公开排行榜，与下方的 `PerLTQA` / `LongMemEval` 以及 `v1.0.1` 新增的仓库内可复现 [`benchmarks/`](./benchmarks/) 评测套互为补充，而非替代关系。

### `v1.0.1` 更新要点与 `LongMemEval-S` 探针诚实披露

- **英文句界保留偏移切分修复**：修复 `grounding.py` / `projection.py` 中英文句号未切分导致「前半句自述被后半句尾问连带误拒」的问题（完整保护小数、版本号、域名、常见缩写与反问/假设防线），并补充 `consolidation_scoring.md` 双语摘录指引。
- **独立可复现 `benchmarks/` 评测套**：新增三臂 `LongMemEval-S` 评测脚本（[`benchmarks/README.md`](./benchmarks/README.md)），内置双时钟统一可见性、协议签名断点续跑账本、精确向量缓存复用与 13 项离线烟测。
- **DSH 插件界面焕新**：将入口从窄「设置」弹窗移至左侧栏 **「更多 → 人设与记忆」** 宽屏画布（`1120px`），拓宽人设编辑区，用全新的 **「记忆网」** 启动与状态页替换旧版记忆测试台（严格白名单校验 `127.0.0.1` / `localhost` 并支持一键复制启动命令）。
- **透明的已知短板（已排入 `v1.1`）**：在 `v1.0.1` 的 `LongMemEval-S` 探针中，Longtemps 在 6 道含金证据的题目上实现了 **10/10（100%）金证据会话召回**，但盲答准确率仍受限于前台片段切窗算法（`material.py` 中 `literal_window` 的左偏与平票锚句截断），而非 600 B 预算本身（4 道截断错题中有 3 个主盒未满 570 B）。修复切窗对齐与广度打包已作为 `v1.1` 的头号任务。

### 2. 公开基准（`PerLTQA + LongMemEval-EN/ZH`，`extract=0` 检索与交付层评测）

在 216 份冻结记忆库上严格限定 **600 字节 UTF-8 主盒**（`extract=0`，专门隔离并检验检索、图扩散、重排与预算打包能力）：

| 指标 | 演进 / 实测结果 |
| --- | --- |
| 130 题严格盲评（`rc.8 → rc.11 → rc.12 → rc.15 → rc.16 → rc.18`） | **`38 → 42 → 55 → 73 → 82 → 88 / 130 (67.69%)`** |
| 165 题宏观来源 Recall@4（`v1.0` / `0.6.0-rc.27`） | **`238 / 275 (86.55%)`** |
| `v1.0`（`0.6.0-rc.27`）证据保留 | **`88 / 88`** 原判通过题完整保留选卡与证据；`0` 次二次截断；`0` 次字符级回退；B1-EN 英文保持率 `100%` |

### 3. 永久封存双盲锁与开发回归集

两套一次性盲测集在单次跑完后即永久封存，从未用于调参：

| 评测集 | 实测结果 |
| --- | --- |
| 封存 `v2` 盲测集（90 题，一次性） | R@4 **`93.65%`**，NDCG **`92.99%`**，无目标误召 **`0/27`**，澄清 **`9/9`**，张冠李戴 `0` |
| 封存 `v3` Holdout（一次性） | **`8/8`** 安全红线 = **`0` 泄漏**，R@4 **`100.00%`**，NDCG@4 **`98.54%`** |
| `v1.0`（`0.6.0-rc.27`）`v2` Dev / Val 回归 | Dev **`294 / 294`**，Val **`61 / 63`（`96.83%`）**，NDCG **`0.9587`**，字符回退 `0` |

---

## 自动化测试与验证

全量测试均可在本地零费用运行（0 次外部付费云模型调用）：

```bash
# 自动先编译 dsh/dist（需 Node >= 24），再运行全部 13 组共 799 项 Python 测试（纯标准库 unittest）
python -B scripts/run_tests.py

# 一次性运行全部 799 项 Python + 189 项 Node 宿主适配与隔离测试（共 988 项核心测试）
python -B scripts/run_tests.py --with-node

# 运行独立评测套的离线烟测（13 项，零云端调用）
python -B -m unittest discover -s benchmarks -p "test_*.py"
```

> **完整复现 `1,001 / 1,001`（`799 Py + 189 Node + 13 Bench`，0 失败、0 跳过）的前置环境说明：**
> - **Python 3.11+ 与 Node.js >= 24**：无额外本地运行时即可直接编译 `dsh/dist/` 并通过核心套件（Python `796 / 799`、Node `188 / 189`、评测烟测 `13 / 13`；`scripts/run_tests.py` 会分别如实汇报通过、失败与跳过数）。
> - **本机 Ollama（`qwen3-embedding:0.6b`）**：覆盖 3 项本地向量检索集成测试，接入后 Python 套件可达 `799 / 799`。
> - **DeepSeek Harness (DSH) 运行时 SDK**：覆盖 `dsh/tests/isolation/official.test.mjs` 中的 1 项官方宿主集成测试，未安装时会自动跳过，安装后 Node 套件可达 `189 / 189`（零跳过）。

---

## 目录结构

```text
longtemps-agent/
├── persona_memory/      # 核心记忆与人设引擎（纯 Python 3.11+ 标准库 + SQLite WAL，0 外部依赖）
│   ├── app/             # JSON-RPC 服务入口、对话路由、热记忆尾挂门控、回归捕获
│   ├── consolidation/   # 记忆整理 Schema、引文核验器、词典与策略校验
│   ├── persona/         # 动态人设演化与手稿发布
│   ├── policy/          # 高危安全、灰名单与访问控制原语
│   ├── retrieval/       # BM25、可选向量、2 跳图扩散与 600B UTF-8 精选器
│   ├── sessions/        # 会话流转与私密通道隔离
│   ├── store/           # SQLite WAL 存储层、Schema 迁移（v1..v11）与语义边表
│   └── workspaces/      # 可迁移角色目录与日志布局
├── dsh/                 # 官方 DeepSeek Harness (DSH) 宿主插件适配层（TypeScript + Node 测试）
├── visualizer/          # 严格只读的本地记忆网可视化挂件（零 CDN HTML/SVG + Python 服务）
├── benchmarks/          # 可复现三臂 LongMemEval-S 评测套件与离线烟测
├── examples/            # 30 秒零 API Key 快速上手脚本（`quickstart.py`）
├── tests/               # 799 项 Python 自动化测试
├── evaluation/          # 本地回放与门控审计工具
├── docs/                # 架构与接入文档（`ADR.md`、`INTEGRATION.md`、`DESIGN_HIGHLIGHTS.md`）
└── contracts/           # 接口对齐记录（`changes.md`）
```

---

## 路线图

- **`v1.0.0`**：事实锚定选择性长期记忆核心引擎（`0.6.0-rc.27`）、热记忆尾挂作用域门控、三色灰名单、DSH 宿主插件与只读记忆网可视化挂件。
- **`v1.0.1`（当前版本）**：英文句界保留偏移切分修复、独立可复现 `benchmarks/` 评测套、DSH 左侧栏「更多」宽屏界面与「记忆网」入口页、1,001 项自动化测试。
- **`v1.1`**：零云端 500 题 `LongMemEval-S` 与中文 `C3` 截断诊断基线、`literal_window` 切窗对齐与广度打包（`M2`）修复，以及校准后的多语种主盒预算实验。
- **`v1.2+`**：深度人格演化、事实锚定周期性反思与长周期情绪连续性。

---

## 交流与联系

- **讨论与建议**：[GitHub Discussions](https://github.com/Kyscn/longtemps-agent/discussions)
- **问题反馈**：[GitHub Issues](https://github.com/Kyscn/longtemps-agent/issues)
- **联系邮箱**：`kyscn0710@163.com`

---

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源。
