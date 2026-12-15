> **Do not paste the GitHub repository URL into DSH. 禁止将 GitHub 仓库网址填入 DSH 插件安装框。**
>
> Download `longtemps-dsh-2.0.0.tgz` and `SHA256SUMS` from [GitHub Releases](https://github.com/Kyscn/longtemps-agent/releases/tag/v2.0.0). 从发行页下载这两个文件，先校验再安装。

# Longtemps v2.0.0 · DSH

Node ≥ 24 · Python ≥ 3.11 with SQLite FTS5 · DSH manifest ≥ 0.2.2-rc.5 · Tested host 0.3.0-rc.2. The declared minimum does not establish coverage of every compatible build.

需要 Node 24 以上（含）、Python 3.11 以上（含）和 SQLite FTS5。清单声明 DSH 最低 0.2.2-rc.5，验证宿主为 0.3.0-rc.2。其他构建未逐一验证。

1. Compare the digest below with the archive line in `SHA256SUMS`. Stop on any mismatch. 在下载目录执行命令，逐位核对对应行，不一致时停止安装。

   ```powershell
   Get-FileHash .\longtemps-dsh-2.0.0.tgz -Algorithm SHA256
   Get-Content .\SHA256SUMS
   ```

2. Open Plugins → Add plugin. Enter the full local path to the `.tgz`, enable it and reload if prompted. 打开“插件 → 添加插件”，输入本地压缩包完整路径，启用后按提示重新加载。
3. Open Persona and Memory, select a role, check model routing and save. 在“人设与记忆”选择角色，检查模型配置并保存。Use the isolated seven-day replay for a fictional walkthrough. 可用“记忆测试”中的七天回放体验虚构数据。

Optional vectors use Ollama `qwen3-embedding:0.6b` at `127.0.0.1:11434`. Default `hybrid` can fall back to lexical matching. See [lexical configuration](../docs/INTEGRATION.md#embeddings). 默认混合检索会尝试本机服务，可回退或配置 `lexical`。向量模型不负责对话生成。

Uninstall keeps local data. 卸载保留数据目录。See [privacy and storage / 隐私与存储](../docs/PRIVACY.md).
