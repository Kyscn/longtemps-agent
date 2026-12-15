# Longtemps v2.0.0 · Privacy and control / 隐私与控制

The packaged plugin normally uses `<DSH_HOME>/persona-memory/`. DSH home defaults to `~/.dsh/`. Source deployments and a default-home installation with an existing legacy database can use `~/.persona-memory/`. Explicit `dataDir`, `PERSONA_MEMORY_DATA` or inherited settings can override these defaults. Check [path selection](../dsh/src/host/deployment.ts) before backup or removal.

插件通常在 `<DSH_HOME>/persona-memory/` 保存数据库、角色文件与设置。默认宿主目录为 `~/.dsh/`。源码部署或默认宿主下已存在旧库时可能使用 `~/.persona-memory/`。显式配置、环境变量与继承设置优先。备份或移除前核实实际目录。

| DSH control / 宿主入口 | Effect and boundary / 效果与边界 |
|---|---|
| Privacy mode / 隐私模式 | Applies across roles. Pauses memory and background work. Only the current input goes to a trusted local model. If none is available, the protected request is blocked. 全角色暂停记忆与后台任务，当轮仅交给可信本地模型，缺少可用模型时阻断。 |
| Local models only / 仅使用本地模型 | Applies to the selected role. Local memory can remain active. The plugin blocks host tools on this path. 当前角色仍可使用本机记忆，阻止宿主工具。 |
| Automatic extraction / 自动整理 | Pausing automatic work allows manual processing of saved turns. 关闭自动整理仍可手动处理已保存聊天，不会删除历史。 |
| Mute / 静音 | Hide an item from chat retrieval or stop proactive reminders for a plan. The underlying record can remain. 隐藏检索条目与“以后别主动提”分别管理，原记录可以保留。 |
| Role deletion / 删除角色 | The danger section offers backup and deletion with two confirmations and a name check. The selected role’s files, settings and memory are removed. 危险操作区提供备份，删除需二次确认及角色名校验，既有备份单独管理。 |

### Engine operations / 引擎操作

`ledger.forget_entity` supports `silent`, `disable` and `tombstone`. Silence restricts disclosure. Disabling revokes use of matched sources. The default tombstone mode removes matching source spans and dependent events, retains governance markers and invalidates related retrieval data. Review entity names and aliases because an affected turn can contain several facts. These are RPC operations. The DSH panel does not expose a separate button for each mode.

底层接口可按实体及别名限制披露、停用来源或执行删除。默认删除按命中原文回合处理，相关事件随之移除，治理标记保留，关联检索数据失效。同一回合可能包含多条事实。界面没有逐一对应每种底层操作的按钮。

Revocation changes authorization for subsequent reads, commits and deliveries in the governed path. It cannot retract copies already sent to third-party model providers. Check the host’s own history, exports, backups and provider retention separately. Uninstalling or updating the plugin leaves the local data directory in place.

撤权会改变受管路径的读取、提交和交付权限。**已发给第三方模型服务商的请求副本无法通过本地撤权从第三方服务器撤回。** 宿主聊天记录、导出文件、备份与服务商留存需分别处理。卸载或更新插件会保留本地数据目录。应用层删除也不等于存储介质安全擦除。
