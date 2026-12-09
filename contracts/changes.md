# 接口对齐记录

2026-12-01 · 协议 1.0

- 0.4.0 的 `egg.library` 允许当前彩蛋按项目或原词查阅同一角色和用户的对话、存封及资料文件。每次读取重新核对会话和出处。彩蛋新消息不参与整理。
- `job.status` 给出已整理、待整理、长期条目和待导出文件数量。宿主启动及恢复启用时会接续未完成的回合。`turn.prepare.followup` 仅建议当前可以问起的计划，完成回复后才登记实际回访。
- `reply.basis` 由设置通道按会话和宿主回复标识重新核对来源，支持标记记错和停止主动提起。`lab.replay` 在独立临时库重放固定七天，通过后可在浏览器保存对照结果。

- `role.manage` 由宿主设置面板的所有者通道调用。角色切换绑定会话归属，备份包含该角色的设置、文件与数据库。删除须带上第一次确认时签发的凭证和对应角色名。
- `turn.prepare` 的 `related_memory` 为当前话题已核验的关联。宿主传入 `with_inner_state` 时取得 `emotion_text` 和可选的 `emotion_job`。宿主用记忆模型判断，再通过 `emotion.propose` 提交本回合观察，情绪仅在对话完成后持久化。
- `emotion_causes` 为每项当前情绪提供原因、可核实的用户原话及来源。情绪文件链接到已导出的原回合，后台整理出与该原因相符的活跃长期记忆后附上链接。换对话追问原因时，可以从同一角色的来源复述原话。
- 普通角色回合在完成时复核情绪。有明确触发时 `emotion_job` 可先产生本轮临时判断，其他回合使用 `emotion_review_job`。宿主在 `turn.append.emotion_review` 提交任务标识和最终判断，与回合一并落盘。每项感受的 `decay` 独立记录人设和最高意志的权重与减半时间。相反的新感受优先，复核与查询不会重置原话时间。
- `attachment.capture` 核对本条 DSH 用户消息绑定的附件对象，`attachment.annotate` 记录识别方法和批注。后台整理模型可在当前角色的已领取任务内调用 `job.files` 查找或读取资料，再通过 `job.complete` 提交带来源与版本的工作笔记。

- 主线的 `turn.prepare` 增加布尔字段 `roleplay_active`。已发布的初始人设有可见文字时，宿主在本轮系统消息中写入角色身份。同一字段为假时保留宿主原有身份，每轮约定仍可单独生效。

- 主线在核对发言时间或查到唯一编号后，`turn.prepare` 会附上 `verified_answer`。时间记录的 `date`、`time`、`project`、`summary` 分别表示用户当地发言日期、时间、来源项目和有证据支持的内容。`status` 区分找到、仅在其他时段找到、仅能证明聊过、证据不足和需要澄清。编号查询的 `strict` 表示用户明确要求只返回值。`memory.query` 复用同一轮的时间核对结果。

- T00 提供 `persona_memory.app.Service(db, workspace, clock=None)`、`service.handle(envelope)`、`service.close()`。clock 是返回带时区 datetime 或 ISO 字符串的零参数函数。标准输入输出沿用公共 JSON，字符编码 UTF-8。协议中的 context 专供持有子进程管道的可信宿主使用。
- T07 在用户事件到达时先调 turn.prepare，绑定当前消息。按同一引用重试不刷新查询预算。完成公开回合后调用 turn.append。T00 从已登记事件核对原句与来源。job.prepare / job.complete / maintenance.run 使用 origin=worker。recall.prepare / recall.complete 由宿主在 main 上调用。工具不可自行设置 context。
- T02 role_snapshot(ctx) 返回 epoch 及按主键索引的控制记录。records(ctx, collection) 供受信调度使用，scan_active 分页。候选为 {memory, score, matched_fields}。T02 用 rpc_receipt、ChangeSet 的可选 request_hash、rpc_result 供 T00 做跨重启操作重试。
- T02/T06 共用 T06 纯函数 relative_path(object_kind, object_id, value) 计算导出相对路径。snapshot_for_export 包含 value, revision, current_revision, obsolete, previous_paths。多步移动的最新任务须回收之前的途经路径。T06 在本组接口建议中登记最终形状。
- T08 的权限复核与 T02 的私有范围同步记录在两组的接口建议。已登记的真实用户事件是授权来源。普通查询不尝试访问存封。
- 正常容量 1000/900。小库演示传 Service(...,small_library=True)，使用 12/9。T03、T05 按同一语义处理持续规则：全局称呼等每轮约定 topics、applicable_topics 均为空，具体话题约定两处均给真实话题键。空范围的每轮约定须以用户明确长期要求作依据。
- T00、T02、T07 增加 SQLite 迁移 `002_host_events.sql`，登记宿主回合绑定和完成状态。服务端核验角色、会话、来源、回合和用户事件引用。旧轮重放不能重新申请授权。CLI 对每行独立解码，错误行之后可继续收发请求。协议版本仍为 1.0。
- T00、T03、T05、T07 通过 `clarification.presented` 回传已显示的 `question_ref` 和 `visible_event_ref`。服务核对实际公开答复、问句文本和事件归属，再允许随后的用户选择指向该问句。后台 `job.complete` 对无效提案可返回简短的 `error.diagnostic`，供宿主要求模型修正证据引用。
- T00、T04、T07、T08 按模式共享当前回合的条目和 token 预算。独立深度任务在同一轮复用已准备的同一任务，以 `scoped_archive` 与 `approved_context` 标明获准存封原文和已选活跃材料。正式发送器消费服务核定的来源和可公开属性，主线只接收投影后的 `public_answer`。
- T00、T06、T07、T08 在彩蛋的 `turn.prepare` 响应中附加 `egg_job`。用户在彩蛋内另行授权读取某件存封旧事时，`recall_available` 通知宿主启动独立回忆。彩蛋续聊从当前彩蛋的 `egg_session_id` 加载近八轮和更早的摘要。上述字段按对应模式返回，普通查询及原有公开结果形状兼容。
- T00、T02 为带 `op_id` 的 `maintenance.run` 接入 `Store.reserve_maintenance(ctx, op_id, request_hash)`，在 SQLite 事务中登记操作标识和初始待发布文件。`Store.unfinished_exports(role_id)` 同时返回待发布和仍在租约中的任务。已提交的回滚或容量步骤在重试时复用；固定集合全部确认后保存原始 RPC 回执，`published` 为该集合完成数。无 `op_id` 的例行维护仍返回本次发布数。开发初期缺少请求哈希的老式回滚收据只能返回冲突。
