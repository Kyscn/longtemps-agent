# Longtemps v2.0.0 · Architecture / 架构

## 1 · Conversation and extraction / 对话与整理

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

A host supplies identity, audience and routing policy. The foreground selects evidence and checks delivery. The worker processes recorded turns separately. A generated answer is stored with its own speaker identity.

宿主提供身份、听众范围和路由策略。前台筛选证据、检查交付，后台另行整理已记录回合。模型回答以自己的说话人身份保存。

## 2 · Two clocks and withdrawal / 双时态与撤回

```mermaid
flowchart TD
  A["Authorized turn · 获准回合"] --> B["Source span · 原文片段"]
  B --> C["Quote offsets and speaker · 引文位置及说话人"]
  C --> D["Event · Valid interval and recording time"]
  D --> E["March · Hangzhou"]
  D --> F["April · Guangzhou"]
  E --> G{"As known on Apr 15 · valid in March?"}
  F --> G
  G --> H["Hangzhou if still authorized"]
  B --> I["Withdraw source permission"]
  I --> J["Exclude revoked evidence and invalidate derived entries"]
  J --> G
```

Fictional example. A user lived in Hangzhou in March, moved to Guangzhou on April 1 and told the agent on April 3. On April 15, “Where did I live last month?” asks about March with knowledge available on April 15. A later report can change what was known without changing the move date. A historical query still respects deletion.

虚构示例。用户三月住杭州，四月一日搬到广州，四月三日才告知系统。四月十五日问“我上个月住哪”，用十五日已知的材料查询三月的有效状态。获授权的三月证据支持杭州。搬家时间与系统得知时间是两条时间轴，历史查询也受删除约束。

## 3 · From evidence to a reply / 从证据到回复

```mermaid
flowchart LR
  A["No evidence"] --> V["Delivery Validation"]
  B["Partial evidence"] --> V
  C["Sufficient evidence"] --> V
  V --> D["Allow, rewrite or block"]
  B -.-> O["Observed Limitations"]
  O -.-> X["Unsupported detail passed validation · a4_A11"]
```

A proof ID ties a passage to a source. It cannot certify every sentence the model adds. In a4_A11 the opening time was supported, but one model also supplied an unsupported room.

证明编号指向证据出处。模型增写的句子仍需核验。a4_A11 有开门时间的依据，模型却补出了未经支持的演示地点。

## Storage and ownership / 存储与职责

SQLite WAL, FTS5, main `user_version=13` and derived `index_schema_version=1`. The general cosine floor is `0.55`. Object binding, source checks and the requested field can still reject a candidate above it.

主库采用 SQLite WAL 与 FTS5，架构版本 13，派生索引版本 1。全局余弦阈值 0.55，过线后仍需检查对象、来源和所问字段。

| Module / 模块 | Responsibility / 职责 |
|---|---|
| [Store](../persona_memory/store/migrations/) | `v2_raw_spans` preserves speaker, domain and text. `v2_bitemporal_events` records offsets, valid interval and recording time. `v2_sovereignty_log` records decisions. 原文、事件与授权决策分表记录。 |
| [Ledger](../persona_memory/ledger/) | Plan, match, resolve time, assemble proof and validate inventories. 解析问题、核验时间、组装证据并检查盘点完整性。 |
| [Derived index](../persona_memory/store/ledger_index.py) | Publish searchable entries under current authority. 按当前授权发布检索条目。 |
| [Service](../persona_memory/app/service.py) | Dispatch requests, check context, manage workers. 分发请求、核对上下文、协调后台任务。 |
| [DSH](../dsh/src/host/plugin.ts) | Route models and check outgoing material and replies. 选择模型，核验出站材料与交付。 |

| Trust boundary / 信任边界 | Required check / 检查 |
|---|---|
| Host → engine | Bind role, session, turn and audience to trusted state. 不能让模型自行声明权限。 |
| Worker → ledger | Match quote and speaker against the source, then recheck permission. 对照原文和说话人并复查授权。 |
| Tool → prompt | Label external references separately. 外部材料独立标注，不归作用户经历。 |
| Local → provider → user | Minimize permitted context and check visible output. 限制发送范围并检查可见回复，外部副本由服务商控制。 |

[Integration / 接入](INTEGRATION.md) · [Privacy / 隐私](PRIVACY.md) · [Measurements / 实测](EVALUATION.md)
