# Longtemps v3 · 前瞻记忆

**换一个模型，接着昨天的故事。**

这份研究预览把一段对话的原话和一条面向未来的便签分开保存。便签帮读手找到入口，原话留作核验。即使关掉服务再重新打开，仍能从便签追溯到原句。

## 先试一次

在解压后的目录用 Windows PowerShell 和 Python 3.12 及以上版本运行（已在 Python 3.14 上完成全量复验）。仅依赖标准库，不需要模型、账号或 API 密钥。

```powershell
python -B -X utf8 -I -S demo.py
```

示例在临时库中写下「下次出门，提醒我带上蓝色笔记本。」，关闭服务，再打开同一个库。你会看到一条前瞻便签和它指向的原话。运行结束后临时库自动清理。也可以改 [demo.py](demo.py) 里的示例句再试。

默认使用 [模拟模型](runtime/rt/models.py)。示例里的写手只给原句加上「回查」前缀。服务重开、存储与溯源都实际执行。示例不发送提醒，也没有测试真实模型的理解能力。

## 复验

在解压目录运行下列命令。第一条检查 11 组行为，第二条在独立副本里复核行为、故障、变异和审计记录。测试只使用本机回环通信及临时存储。直接运行验收脚本时请保留参数，勿在 runtime 内新建数据库或缓存文件。

```powershell
python -B -X utf8 -I -S runtime/run_runtime.py verify
python -B -X utf8 -I -S runtime/run_runtime.py reproduce
```

- [运行时服务](runtime/rt/service.py) 提供角色加载、对话、查看记忆、来源追溯、更正与撤权、切换模型六种操作。
- [接口契约](runtime/contracts/runtime/api_v1.json) 给出输入、返回值和错误格式。[完整复验说明](runtime/runs/offline/reproducibility.md) 列出各项测试和覆盖边界。
- 此处的删除检查覆盖受管数据库和索引，无法证明备份、客户端副本或磁盘未分配空间已擦除。
- 这是独立的离线开发者样例。现有 v2 用户可继续使用原插件。本包没有日用客户端、线上服务或真实模型接入。
- 公开副本使用两个通用测试角色，重新生成了文件校验清单。RT.1 为运行时编号，3.2.0 是内部引擎版本。验收表 G00 指上游独立审查，本包不自签该项。

## English

Longtemps v3 is an offline research preview of prospective memory. A note points to a source record so a future reader can check what was actually said. Use the commands above with Python 3.12+ on Windows (verified on Python 3.14). The first example writes a note, restarts the service, and traces the stored note back to the original sentence. The temporary store is removed on exit.

The model is a scripted stand-in. Storage, access checks and provenance use the real runtime. This package includes no live model connector, scheduled notifications or chat UI. The tests use the standard library, local SQLite databases and loopback HTTP. The public copy uses generic role fixtures and its own integrity manifest.

[MIT License](LICENSE)
