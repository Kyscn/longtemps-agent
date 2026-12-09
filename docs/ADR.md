# Phase B 架构决策记录

适用版本为 `dsh-persona-memory 0.6.0-rc.7`。下列实现锚点均相对于本文件。公开基准记录实现与目标之间的差距。第九条描述后续路线，尚未实施的选项均标明为规划。

## ADR-001　SQLite 真值源与异步 Markdown 投影

**背景**　前台交互、后台整理和导出可能并发，进程也可能在数据库提交与写文件之间退出。

**决策**　文件数据库启用 WAL。写事务凭角色当前 `expected_epoch` 提交，`operations` 保存 `op_id`、请求摘要和回执。业务版本与待导出的工作一起提交，发布者领取带租约的任务，把快照投影到角色目录。

**放弃的替代方案**　让 Markdown 和 SQLite 分别接受业务写入会产生双主冲突。把文件发布塞进聊天事务会让文件占用阻塞前台。

**代码锚点**　[事务、幂等和导出租约](../persona_memory/store/api.py) · [事务表与导出表](../persona_memory/store/migrations/001_initial.sql) · [RPC 回执](../persona_memory/app/service.py) · [投影发布](../persona_memory/workspaces/api.py) · [文件原子替换](../persona_memory/workspaces/disk.py)。

**硬不变量**　同一角色的同一请求重放返回已有回执。复用操作号但改变内容会发生冲突，过期快照不能覆盖新版本。恢复过程根据数据库版本和导出任务继续。

## ADR-002　双网、边界编码与两跳可见性

**背景**　活跃记忆与归档记忆共享关系，改期、静音、归档或删除会改变能够追踪的路径。

**决策**　`memory_nodes` 绑定角色、记忆及存储区，`memory_links` 存有向边。`vis_code` 的 0 至 4 依次表示禁用、活跃、影子、影子回忆、归档内部。`edge_code` 用低四位存关系类型、其后三位存边界，其余高位存标志。迁移 009 为两个端点建立级联外键。普通检索按角色与可见性最多扩散两跳，并在经过每个节点前重新检查资格。

**放弃的替代方案**　仅在最终拼接文本时隐藏中转节点，仍会暴露经过它产生的候选。完全相信缓存边状态也不能覆盖随后发生的撤回。

**代码锚点**　[建图迁移](../persona_memory/store/migrations/007_memory_network.sql) · [级联迁移](../persona_memory/store/migrations/009_network_cascade.sql) · [边编码与可见性](../persona_memory/store/network.py) · [逐跳检查](../persona_memory/store/api.py) · [关系分数融合](../persona_memory/retrieval/relevance.py)。

**硬不变量**　失效中转不能继续扩散，删除端点时清理相连的边。v3 同时核查其他普通候选入口及最终交付，图路径被截断本身不足以证明全链路静音。

## ADR-003　后台整理工作台与可追溯校验

**背景**　同一句话可以描述本人、共同参与人或第三方。依靠亲属、公司字样决定主语，会把领属短语误判为第三方。

**决策**　整理任务提供本轮情境、允许使用的事件和候选目标。后台查阅情绪、整理评分和检索策展三份手册，给出结构化提案。校验器再核对归属枚举、原句、属性值、计划角色和证据，写入时记录整理器版本、模型与手册摘要。

**放弃的替代方案**　按亲属或公司词表猜测主语，以及只凭模型自述确认归属，都无法将结论追溯到原句。日期、字段形状和逐字引用仍需要确定性的检查。

**代码锚点**　[情境组装](../persona_memory/app/situation.py) · [任务与溯源](../persona_memory/app/jobs.py) · [字段与归属](../persona_memory/consolidation/fields.py) · [原文校验](../persona_memory/consolidation/grounding.py) · [情绪手册](../persona_memory/skills/affect.md) · [整理评分手册](../persona_memory/skills/consolidation_scoring.md) · [检索策展手册](../persona_memory/skills/retrieval_curation.md)。

**硬不变量**　第三方姓名必须由引文支持，第三方或归属不确定的提案不能成为用户的活跃计划。模型无法指定提交版本和最后确认时间。

## ADR-004　三步流水线与本地隐私路由

**背景**　问候、大段材料和追问往事需要的计算量不同。敏感内容对后台模型的可选范围另有约束。

**决策**　短问候等走快路读取 `hot_memory_snapshots`，需找依据时走慢路，按需取候选、扩散、排序，回复完成后由后台整理。一般任务可配置强模型。启用全本地、进入彩蛋会话或命中敏感材料时选择已核验的本地模型，并在发送前再次检查路由。

**放弃的替代方案**　每轮同步重整全库增加延迟。若受限任务缺少本地模型，回退到云端会破坏隐私约定。

**代码锚点**　[快慢路](../persona_memory/app/router.py) · [回合准备与提交](../persona_memory/app/conversation.py) · [热快照](../persona_memory/app/hot_memory.py) · [快照表](../persona_memory/store/migrations/008_phase_b_foundation.sql) · [后台调度与发出前检查](../dsh/src/host/plugin.ts) · [模型选择与敏感检测](../dsh/src/host/privacy.ts) · [彩蛋入口](../dsh/src/host/egg.ts)。

**硬不变量**　本插件的 `/egg`、全本地模式和识别为密钥的内容禁止发往云端。本地模型不可用时请求受阻，模型名称、提供方及回环地址共同参与本地性判断。

## ADR-005　按事件衰减的情绪

**背景**　来自不同事件的同种情绪可能并存。仅保存最后一个标签会丢失来源，也容易让旧冲突占据无关对话。

**决策**　每次感受按 `event_ref` 识别，旧记录可回退到 `ref`。保留强度、时间和独立半衰期，结合有引文支持的人设节奏与调节策略计算衰减。同一事件的化解单独登记。前台按当前问题决定是否提供原因。

**放弃的替代方案**　使用全角色统一的情绪倒计时，或每次回复自动复述旧事，都会抹去独立事件之间的区别。

**代码锚点**　[事件与衰减公式](../persona_memory/app/mood_dynamics.py) · [状态刷新](../persona_memory/app/inner_life.py) · [来源证据](../persona_memory/app/mood_evidence.py) · [交付原因与语气](../dsh/src/host/expression.ts)。

**硬不变量**　来源与时间跟随原事件。旧感受可以影响语气，原因只在可见、有证据且能装入本轮预算时交付。没有相应依据的私人往事不能借情绪获得事实地位。

## ADR-006　前台表达权、单份指引与 600 字节材料

**背景**　将长期规则反复写进角色区和本轮区会挤占上下文。用户话语、记忆、附件和摘录都可能含有形似宿主控制结构的文本。

**决策**　系统组装按角色状态安放单份表达指引，前台负责角色口吻。`safeMaterialText` 中和换行、保留分节名和指定控制标签，附件表格由渲染器恢复经过验证的行边界。`expressionContext` 与 `expressionQuery` 共享本轮材料预算。

**放弃的替代方案**　把外部文本原样拼入系统区，或为每一段材料重复注入完整规则，都会混淆材料与控制边界。用固定模板回答全部对话也会挤掉角色的表达空间。

**代码锚点**　[系统提示组装](../dsh/src/host/plugin.ts) · [清洗、打包和增量查询](../dsh/src/host/expression.ts) · [公开条目序列化](../persona_memory/retrieval/material.py)。

**硬不变量**　以 UTF-8 实际字节计量，动态材料上限为 600。已核实的原值与说话人应可核对。这个额度专指本轮材料，角色设定和宿主固定提示另有生命周期。

## ADR-007　关怀记录的私域和即时撤回

**背景**　危机信号需要在下一轮获得关注，也需要保护其隐私。戏言、引文和历史转述可能包含相似字词。

**决策**　`crisis_guard.py` 对有宿主事件见证的主线输入做窄规则识别，私域表 `care_records` 保存级别和固定摘要。热快照仅携带活动标记、级别、记录标识。抽取队列排除标为关怀来源的回合。用户可通过回复依据静音、取消静音或标错。流式号码过滤在交付前按句处理未核实联系方式。

**放弃的替代方案**　把危机原话写成普通记忆会让后续无关提问检索到它。让模型根据未知地区猜测热线号码也缺少依据。

**代码锚点**　[识别与状态同步](../persona_memory/app/crisis_guard.py) · [私域表](../persona_memory/store/migrations/008_phase_b_foundation.sql) · [抽取排除](../persona_memory/app/jobs.py) · [回复依据](../persona_memory/app/reply_basis.py) · [流式号码过滤](../dsh/src/host/protocol-text.ts)。

**硬不变量**　当前关怀归属角色和用户。静音后同步清除可交付的提醒，下一轮快慢路均重新核对。来源不能进入常规检索与抽取，原始聊天记录与关怀提示分别保有自己的保存语义。

## ADR-008　冻结 v2 与独立的一次性 v3

**背景**　已经用于验收的试卷不能通过反复开封维持成绩可比性。新能力需要独立且在时间上靠后的试卷。

**决策**　v2 永久冻结，仅沿用公开的 420 道训练题、90 道验证题及既有公开结果。v3 使用全新时间切分与独立目录，开发卷公开，留出卷由当前用户 DPAPI 密封。正式开启先排他建锁，再校验、解密与计分。

**放弃的替代方案**　覆盖 v2 的题目或评分器会破坏历史比较。将留出数据明文放在仓库，或在评分结束后才建锁，都允许无痕重复查看。

**代码锚点**　[v2 冻结入口](../evaluation/formal_retrieval_v2/run.py) · [v3 封存入口](../evaluation/formal_retrieval_v3_holdout/run.py) · [v3 评测协议](../evaluation/formal_retrieval_v3_holdout/评测协议_v3.md) · [门禁单测](../evaluation/formal_retrieval_v3_holdout/test_v3_gates.py)。

**硬不变量**　开发运行只核对留出密文指纹。正式锁一经创建，即使进程失败也继续保留。该版交付以正式目录无锁、无解密记录为条件，首次正式开启另需主人批准。

## ADR-009　通用基线与模型专精路线

**背景**　存储、归属、预算与隐私协议需要跨模型保持稳定。具体推理服务能提供的加速与约束能力各异。

**决策**　现阶段通过模型发送接口、隐私路由和带模型标识的本地向量空间维持通用基线。后续规划在推理适配层评估 Prefix/KV Cache、思考预算和 Guided JSON/GBNF，具备证据后再选择特定开源模型的轻量 LoRA 适配器。这些选项均未随 rc.7 实施。

**放弃的替代方案**　修改模型内部源码或把专用语法引入业务存储，会扩大回归面并妨碍切回通用部署。

**代码锚点**　[现有模型发送接口](../dsh/src/host/models.ts) · [现有隐私路由](../dsh/src/host/privacy.ts) · [当前向量模型空间](../persona_memory/retrieval/local_embedding.py)。

**硬不变量**　保留通用模型路径，禁止修改上游模型内部源码。规划中的缓存必须隔离角色、用户与隐私上下文，任何专精方案仍需通过同一套检索与护栏评测。
