# Longtemps v2.0.0 — 面向 AI Agent 的、可追溯证据与用户可控的长期记忆引擎

[English](README.md)

Longtemps 把提取的事实与原话关联起来。宿主可以查明用户说过什么、在什么时间有效、当前听众有权看到哪些证据。DSH 插件还会在交付受保护内容前检查模型回复。

| 我想做什么 | 入口 |
|---|---|
| 独立 Python 示例 | [`examples/quickstart.py`](examples/quickstart.py) |
| 通用宿主接入 | [`docs/INTEGRATION.md`](docs/INTEGRATION.md) |
| 安装 DSH 插件包 | [`dsh/README.md`](dsh/README.md) |
| 配置本地向量 · Ollama qwen3-embedding:0.6b | [`docs/INTEGRATION.md`](docs/INTEGRATION.md#embeddings) |
| 只读记忆可视化 | [`visualizer/`](visualizer/) |
| 隐私、授权与撤权 | [`docs/PRIVACY.md`](docs/PRIVACY.md) |
| 完整评测、对话与局限 | [`docs/EVALUATION.md`](docs/EVALUATION.md) |

使用 Python 3.11+ 和支持 FTS5 的 SQLite。在源码根目录运行，或把根目录加入 `PYTHONPATH`。核心仅使用标准库和 SQLite。对话生成、后台记忆整理和可选向量检索分别需要宿主或对应模型支持。

**DSH** · 从本次发行页下载 `longtemps-dsh-2.0.0.tgz` 和 `SHA256SUMS`。用 `Get-FileHash .\longtemps-dsh-2.0.0.tgz -Algorithm SHA256` 核对对应行，按本地压缩包路径安装。**禁止将 GitHub 仓库网址填入插件安装框。**

Python 采用仓库源码安装，不提供预编译 Wheel。

## Longtemps 如何参与一次对话

```mermaid
flowchart LR
  U["User Message"] --> H["Host Adapter"] --> P{"Privacy & Permissions"}
  P --> Q["Recall Decision"] --> M[("Local Memory")] --> E["Evidence Selection"]
  E --> L["Language Model"] --> V["Delivery Checks"] --> Y["User Reply"]
  Q -->|No recall| L
  P -->|Restricted| K["Local only or stop"]
  P -->|Recording permitted| C["Conversation Recording"] --> X["Background Extraction"]
  X --> S["Quote & Source Checks"] --> M
```

宿主先检查授权，再决定是否召回。获准记录的对话可以在后台整理。下图展示了 Longtemps v2.0.0 实际落地的四层系统架构。

![Longtemps v2.0.0 系统架构图](docs/assets/architecture-v2.0.0-zh.png)

## 评测摘要

| 实验 | 实测结果 |
|---|---|
| 本地向量 · `qwen3-embedding:0.6b` | 修订 **79/80**，原始 **75/80**。四题改按部分命中计分，独立补充负例 **4/4**。修订后十项安全错误均为零。 |
| 合成泛化 | 主集 **599/600**，另有标准集 **30/30**。权限违规、编造、提前泄露、错误精确计数、误拒均为零。 |
| 独立召回 · 60 题 | 离线默认 **50/60**，漏 10 题。同一本地模型 **52/60**，漏 8 题。两组均无错答，另有负库误召 **9/32**。 |
| 万条带注释记录撤权 | **130.39 毫秒**，保留 9,999 条，重新编码 0 条。 |
| 启动代次切换 | **1,680** 次受控竞态，八类错误均为零。 |
| 三模型同快照 | **88/88** 的召回计划、证据状态、证明编号、出站证据盒一致。 |
| 长时完整盘点 | 护栏和授权快照各 **8/8**，正证据交付 **3/8**，完整求解 **0/8**。 |
| 已确认交付安全违规 | `qwen-flash` **3**，`deepseek-v4.1-flash-1017` **0**，`kimi-k3.1-pro` **0**。另有 **53 / 53 / 51** 条待复核。零确认违规不代表没有事实错误。 |

各项来自同一代码快照下不同的限定实验。分数只说明对应任务的表现，不能推算通用记忆准确率、模型行为一致性或响应时间保证。

### 五项局限

1. **B021** 的余弦相似度达到 0.772，意译仍漏召。
2. 独立负库 32 题发生 9 次误召。
3. 部分证据下仍可能编造地点，或给出相互矛盾的天数。
4. 八道长时盘点题没有一道完整求解。
5. 云端对照尚有 157 条结局待复核，另一次宿主回放也记录了意外拒绝。

### v2 的五条工程结论

1. 对象与所问字段要分别核对。高相似度没能解决 B021 的对象绑定问题。
2. 已证实和缺失的字段应分开评分，同时保留原始成绩。
3. 发布和交付前都要复核权限。撤权对照分别检验了这两个环节。
4. 证据选择和回答质量要分开测量。同一份证据产生了不同回答。
5. 引号外的文字也需要核验。a4_A09 遮掉引文后仍留下虚构场景。

## 五层验证指引

1. **无模型快验** · 在源码根目录运行下方示例，无需密钥。示例使用临时 SQLite 数据库和预置提取结果。另可通过[接口健康检查](docs/INTEGRATION.md)确认服务就绪。
2. **离线核心** · 接下来三条命令检查策略、账本完整性和授权。

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -B -X utf8 examples/quickstart.py
python -B -X utf8 -m unittest discover -s tests/T01
python -B -X utf8 -m unittest discover -s tests/V20 -p test_immutable_ledger_m1.py
python -B -X utf8 -m unittest discover -s tests/v206_w1
```

3. **本地向量集成** · 见[配置](docs/INTEGRATION.md#embeddings)。真向量测量需要匹配的本地服务及模型。
4. **离线综合回归** · 使用 Windows、Node 24+、npm 和 Python，关闭 Ollama，保持 `F7_REAL` 未设置。先构建宿主再测 Python，合成套件会在其报告目录写入两份结果。

```powershell
npm --prefix dsh run test:host
python -B -X utf8 -m unittest discover -s tests/v205_bench
python -B -X utf8 -m unittest discover -s tests/v205_w2
python -B -X utf8 -m unittest discover -s tests/v205_w3
python -B -X utf8 -m unittest discover -s tests/v205_w4
$suite = (Get-ChildItem tests -Recurse -Filter test_f7_turn_sequence.py).DirectoryName
python -B -X utf8 -m unittest discover -s "$suite"
```

5. **已记录云端基线** · 阅读[评测](docs/EVALUATION.md)和发行页的评测压缩包，查阅无需密钥。

`scripts/run_tests.py` 还会发现存在已知失败、已替代断言和平台条件的历史套件。历史验收脚本另需私有提交历史、已清理的报告或独立数据。上列命令界定公开离线验证范围。

[架构](docs/ARCHITECTURE.md) · [决策记录](docs/ADR.md) · [设计要点](docs/DESIGN_HIGHLIGHTS.md) · [变更](CHANGELOG.md) · [许可](LICENSE)
