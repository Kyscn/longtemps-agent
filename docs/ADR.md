# Longtemps v2.0.0 · Architecture decisions / 架构决策

Supporting record · 辅助技术记录。 [Architecture](ARCHITECTURE.md) · [Evidence and limits](EVALUATION.md)

| Decision / 决策 | Reason / 理由 | Cost / 代价 |
|---|---|---|
| Separate raw spans and events / 原文与事件分表 | Quote offsets make attribution inspectable. 可回查说话人和原文。 | Deletion must traverse dependent records. 删除涉及相关事件。 |
| Separate validity and recording time / 双时态 | A late report can describe an earlier fact. 补录不改变发生日期。 | Conflicting states need explicit resolution. 冲突状态需裁决。 |
| Keep a derived index / 派生索引 | Short authorization snapshots allow encoding outside the write transaction. 编码期间不用长期持有写事务。 | Recheck permission before publication. 发布前需再次验权。 |
| Constrain evidence by field / 按字段交付 | A known opening time cannot establish a demonstration venue. 开门时间无法证明演示地点。 | Partial answers still require output checks. 局部命中仍有补写风险。 |
| Retain both scores / 双口径并列 | Readers can inspect how four partial decisions affect the result. 可复核四题口径影响。 | Neither score measures general answer accuracy. 两者都不能代表通用答题准确率。 |
