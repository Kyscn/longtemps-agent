# Longtemps v2.0.0 · Design highlights / 设计要点

Supporting technical record · 辅助技术记录

**Trace a claim / 追溯说法**  
Start with a proof ID, inspect the authorized span and compare speaker, source domain and quote offsets. A tool result can describe a third party. 从证明编号回到获准原文，核对说话人、来源和引文范围。外部帖子的作者与当前用户必须分开。

**Inspect a miss / 分析漏召**  
The main SQLite schema is 13, the derived index is 1 and the cosine floor is 0.55. B021 cleared the floor but failed object binding. 主库版本 13，索引版本 1。B021 相似度超过 0.55，仍因对象绑定未通过而缺少可交付依据。

**Inspect a reply / 检查交付**  
Compare the requested fields, the outbound evidence and the final text. A matching evidence block can yield different answers. 对照所问字段、出站证据和最终回复。三模型收到相同的证据，给出的天数却不同。

[Implementation map / 模块职责](ARCHITECTURE.md) · [Host budgets / 宿主预算](INTEGRATION.md) · [Cases / 案例](EVALUATION.md)
