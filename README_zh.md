# Longtemps v3 · 面向对话智能体的前瞻记忆

**换一个模型，接着昨天的故事。**

[下载 v3 源码包](https://github.com/Kyscn/longtemps-agent/releases/download/v3-research-preview/Longtemps-v3-Research-Preview.zip) · [浏览源码](https://github.com/Kyscn/longtemps-agent/tree/research/v3) · [发行说明](https://github.com/Kyscn/longtemps-agent/releases/tag/v3-research-preview) · [English](README.md)

昨天你说过「下次出门，提醒我带上蓝色笔记本。」今天你只说「我出门了」。这句话没提到笔记本，模型怎么找回昨天的约定？

Longtemps 保存原话，也让写手为未来留下一条线索，例如「用户准备出门时，回查出门要带的东西」。这就是**前瞻记忆**。即使换了模型，只要新会话有权读取这段对话，读手仍能沿着线索找回当时的原话。

## 运行示例

**Windows · Python 3.12+ · 仅用标准库 · 无需 API 密钥**

本仓库的默认分支 `main` 保留 v2 和 DSH 插件。v3 源码在 [`research/v3`](https://github.com/Kyscn/longtemps-agent/tree/research/v3) 分支。解压 [v3 源码包](https://github.com/Kyscn/longtemps-agent/releases/download/v3-research-preview/Longtemps-v3-Research-Preview.zip)，在含有 [`demo.py`](https://github.com/Kyscn/longtemps-agent/blob/research/v3/demo.py) 的目录打开 PowerShell。

```powershell
python -B -X utf8 -I -S demo.py
```

示例把蓝色笔记本的约定写进临时 SQLite 库，关闭服务，再打开同一个库。新会话沿着前瞻记忆找回原话，逐字核对后清理临时库，显示 `PASS`。

可以把 `demo.py` 中的 `SENTENCE` 换成你自己的话再试一次。

[模拟写手](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/models.py)只在原句前加上「回查」前缀。示例验证的是存储、重开和溯源。读手也由脚本模拟，不会自行理解「我出门了」或发送提醒。

<details>
<summary>用 Git 获取 v3 并运行示例</summary>

```powershell
git clone --single-branch --branch research/v3 https://github.com/Kyscn/longtemps-agent.git longtemps-v3
cd longtemps-v3
python -B -X utf8 -I -S demo.py
```

</details>

## 从前瞻记忆回到原话

| 问题 | v3 如何处理 |
|---|---|
| 模型写的线索能当成用户说过的话吗？ | [引擎](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/engine/ledger_views.py)只允许原始记录和用户确认的决定作为用户事实的依据。 |
| 这条回复引用了什么？ | [来源追溯](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/inspector.py)把回复中标明来源的文字片段与模型仅看过的材料分开列出。引文是否支持结论仍需判断。 |
| 换模型时会留下什么？ | [模型切换](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/service.py)保留本地记忆库，清空旧模型上下文并签发新会话。[切换测试](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/tests/faults.py)检查禁止外发的记录在模拟云端会话里是否仍不可见。 |

[接口契约](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/contracts/runtime/api_v1.json)涵盖角色加载、对话、查看记忆、来源追溯、更正与撤权、切换模型。接入时可对照[运行时服务](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/service.py)与[读写提示词](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/contracts/prompts/v3_prompts.json)。

## 离线复验

在运行示例的同一目录执行。保留 `runtime/` 下的原始文件和换行格式，校验清单会核对文件字节。

```powershell
python -B -X utf8 -I -S runtime/run_runtime.py verify
python -B -X utf8 -I -S runtime/run_runtime.py reproduce
```

`verify` 执行 11 组行为检查。`reproduce` 在独立副本中复验，并核对[故障注入](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/fault_injection_results.json)、[变异测试](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/mutation_results.json)和 [SQLite 审计](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/audit.json)记录。详细步骤见[复验说明](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/reproducibility.md)。

## v2 与 DSH 插件

v3 提供独立的离线研究运行时。需要 DSH 插件、原有接入说明或 v2 评测结果，可查看 [v2.0.0 文档](https://github.com/Kyscn/longtemps-agent/blob/v2.0.0/README_zh.md)和[插件下载页](https://github.com/Kyscn/longtemps-agent/releases/tag/v2.0.0)。

[MIT 许可证](LICENSE)
