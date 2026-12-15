# Longtemps v2.0.0 · Integration / 接入

## 1 · Standalone Python / 独立使用

Use Python 3.11+ with SQLite FTS5. Set `PYTHONDONTWRITEBYTECODE=1` and run `python -B -X utf8 examples/quickstart.py` from the source root. [The example](../examples/quickstart.py) needs no API key. It uses a temporary database and supplied extraction results to demonstrate standalone hot memory and core retrieval. It does not exercise the full DSH ledger or streaming delivery checks. For a real integration, derive `audience_context` and `local_judgment` from trusted host state on each request. Never let the model declare them or hard-code blanket permission. The snippet below checks service readiness.

使用 Python 3.11 及以上版本和支持 FTS5 的 SQLite。在源码根目录按上述命令运行，无需密钥。示例使用临时库和预置提取结果，仅演示独立热记忆与核心检索，未覆盖 DSH 完整账本和流式护栏。实际接入时，每次请求的听众范围与本地判断都必须由可信宿主状态决定，严禁由模型声明或全局硬编码放行。下方代码可单独检查服务是否就绪。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from persona_memory.app.service import Service

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    service = Service(root / "demo.sqlite3", root / "roles")
    try:
        reply = service.handle({
            "type": "request", "contract": "1.0", "request_id": "demo",
            "method": "health", "context": {}, "payload": {}
        })
        assert reply["ok"] and reply["result"]["ready"]
    finally:
        service.close()
```

Use the example’s `_rpc` helper as a reference for `Service.handle` envelopes and error handling. Check the reply before treating a call as committed. Main schema `user_version=13`.

参考示例的 `_rpc` 构造请求并处理错误。只有成功回执才能作为提交依据。主库架构版本为 13。

## 2 · Ledger host / 账本宿主

| Step / 步骤 | Contract / 契约 |
|---|---|
| Identity / 身份 | Bind `role_id`, `session_id`, `turn_id`, origin, audience and local judgment. Use distinct event references per speaker. 宿主绑定身份和听众，为不同说话人分配独立事件引用。 |
| Read / 读取 | Check `ledger.privacy` before `ledger.prepare_cue`. Supply `text` and the user event reference. Check mode, evidence status and `proof_ids`. Respect silence, missing fields and external labels. 先查权限，再取线索。静音、缺项和外部来源标记都要保留。 |
| Record / 记录 | `turn.append` takes `op_id`, user and assistant event references, texts and `completed_at`. Use `ledger.ingest_turn` for authorized source spans and `ledger.record_external_tool` for separate external material. 重试同一操作复用编号和内容，账本原文与工具材料分别写入。 |
| Extract / 整理 | `job.prepare` with `purpose=extract` yields work when available. Have a worker produce structured output. Submit `op_id`, `job_id` and `output` to `job.complete`. Check accepted results and source anchors. 后台取得任务并生成结构化结果，提交后核查被接受的条目及引文。 |
| Refresh / 刷新 | Schedule `ledger.sync_index` outside the foreground. Revalidate before publishing or delivering. 后台同步索引，发布和交付前复核授权。 |

**Permission rules / 授权规则** · The effective audience is private only if all supplied inputs agree. For local judgment, `error` takes precedence over `offline`, then `uncertain`, then `ok`. Invalid values fail closed. Managed requests bind a runtime ID and global, role, session and turn generations. Discard a stale result even when the transport reported success.

听众判断取严格交集。缺失或冲突不能扩大权限。受管请求须匹配运行实例及全局、角色、会话、回合四级代次。传输成功也要丢弃失效结果。参见[授权实现](../dsh/src/host/runtime-authority.ts)与[账本接口](../persona_memory/ledger/rpc.py)。

<a id="embeddings"></a>

### Local embeddings / 本地向量

Default `hybrid` can contact Ollama at `127.0.0.1:11434` for `qwen3-embedding:0.6b`. For optional integration, make that model available in your local Ollama installation and verify its name in `ollama list`. Unavailable embeddings can fall back to lexical matching. Set `PERSONA_MEMORY_RETRIEVAL_ARM=lexical` before constructing the Python service to select lexical retrieval. This setting does not disable every host startup operation.

默认混合检索会尝试连接本机服务。可选集成时在本地 Ollama 安装对应模型，用 `ollama list` 核对名称。服务不可用时可以回退到词法匹配。在实例化服务前设置上述环境变量可选择词法路径。宿主另有预热及同步调用，该设置不能当作全局断网开关。

## 3 · DSH adapter / 专属行为

[The adapter](../dsh/src/host/plugin.ts) requests 500 UTF-8 bytes for ordinary cues, 260 during active care and 600 for inventories. Explicit forced recall defaults to 600. The elastic limit is 1,500 bytes. The host separately checks material size, evidence ownership and delivery state.

普通线索预算 500 字节，关怀状态 260 字节，盘点 600 字节，强制召回默认 600 字节，弹性上限 1,500 字节。不能据此推断整个提示词的大小。

The DSH entry enables ledger recall by default. Protected streams may be buffered, rewritten or blocked. Session flush coordinates pending work. Role and setting changes invalidate stale tickets. Disposal cancels work and closes clients.

DSH 入口默认启用账本召回。受保护的流可以缓冲、改写或阻断。会话刷新协调未完成任务，角色和设置变化会使旧凭据失效，卸载运行实例时取消任务并关闭客户端。[安装与校验](../dsh/README.md)
