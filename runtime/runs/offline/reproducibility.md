# Longtemps v3 (RT.1) 离线复验

从解压后的包根目录开始，在 Windows PowerShell 和 Python 3.12 及以上版本环境中运行以下命令（已在 Python 3.14 上完成全量复验）。无需安装包。请保持 runtime 目录只读，不要把日用库建在 runtime 目录中。

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
Set-Location -LiteralPath './runtime'
$before = (Get-FileHash -LiteralPath 'runs/offline/交付清单.json' -Algorithm SHA256).Hash
foreach ($mode in 'verify','faults','mutate','reproduce','audit','manifest') {
    python -B -X utf8 -I -S run_runtime.py $mode
    if ($LASTEXITCODE -ne 0) { throw $mode }
}
python -B -X utf8 -I -S run_runtime.py
if ($LASTEXITCODE -ne 1) { throw 'default_must_fail' }
if ($before -ne (Get-FileHash -LiteralPath 'runs/offline/交付清单.json' -Algorithm SHA256).Hash) { throw 'drift' }
```

## 边界与回归复验

- P1-01 在 tests/contract.py 的 public_boundaries 中将指定 GitHub 网址、43 个汉字和 HTTP 网址分别作为原话、模拟回复及声明依据，核对便签和后续间接曝光。网址只作字符串使用。盘符及随机令牌必须触发 UNSAFE_OUTPUT。正则仅对这两处规则局部启用 ASCII 匹配。
- P2-01 在 tests/transport.py 的 isolated_replay 中通过线程事件控制 SDK 成功返回与 HTTP 写缓存之间的时序。另一线程推进世界时钟，初次请求仍须拿到原始响应，重放须拒绝且不能再次推理。另测视图版本未变的正常重放。
- P2-02 使用冻结契约和本地 HTTP 双重检查空句柄。取消错误由测试替身注入 SDK 返回值，在回环 HTTP 层验证 409。用 44 个 ASCII 字符的合法完整回复切出独立的 43 字符片段，检验摘录拦截。
- P2-03 在 tests/faults.py 的 erasure 中确认 reply_canary_357 等四类标记在删除前存在，再对全部数据库原始字节计数。结果见 fault_injection_results.json 的 F10.detail.marker_hits 和 audit.json 的 erasure.marker_hits。

## 复验方法

- verify 运行 11 组行为检查，含真实回环请求、SDK 响应契约、关闭记忆临时库销毁、跨实例重开、长输入与无效凭证。faults 使用三个刻意退出的子进程、线程屏障和真实引擎库，逐项比较 fault_injection_results.json。
- mutate 在内存中一次替换一个函数，所有破坏性样本限于临时合成库。M01 在读取边界等长篡改副本字节。M23 和 M29 分别在临时数据库模拟不可变保护失效和曝光边丢失。仅指定编号的行为断言触发才算检出。意外异常、超时、漏检、错号均使验证失败。良性对照逐项重跑未变异场景。
- reproduce 将整棵工程复制到全新临时目录，由独立 Python 进程重跑 verify、故障、变异及审计，逐字节比对确定性 JSON、清单及完整文件树。随机句柄、会话凭证及 SQLite 物理布局不参与跨次比较。临时空间仅核验本次创建的目录，退出后检查目录已删除。没有枚举或清理无关临时文件。
- audit 独立以 ?mode=ro 和 PRAGMA query_only=ON 打开 authority.db、generation-0.db、runtime.db。三库 integrity_check 均为 ok，foreign_key_check 均为空。运行时表结构及物理文件中用户和回复哨兵命中 0。另建间接曝光样本，经 erase 后核查 1 条原话、1 条回复、2 条便签，存活回执 0，剩余索引代数 1，目标内容命中 0。详见 audit.json。
- manifest 逐字节复算上游、文件树和回执正文，检查目录、链接数、缓存及摘要。所有模式都比较运行前后的工程树。无参数或非法模式返回 1。

## 门禁索引

| 编号 | 判据及对应验证 |
|---|---|
| G00 | 上游独立复核项，公开副本不自签 |
| G01 | provenance 清单固定摘要、18 文件与引擎目录、3.2.0 / 32 |
| G02 | 四文件消费、开库模式、角色和作用域及策略绑定、跨实例重开 |
| G03 | 六动作三查询，SDK 契约与回环 HTTP 请求 |
| G04 | 成对历史、操作回执匹配、最终 begin_read 授权、UTF-8 裁剪 |
| G05 | 单步单词检索、声明依据、码点边界与片段 |
| G06 | 交付确认、权限变更后中止、F01–F03 |
| G07 | 关闭记忆零旧近文、零个人写入、独立适配器与临时库销毁 |
| G08 | 只读检查器、格式与版本、直接和派生来源、曝光及两类空态 |
| G09 | 即时可见便签、未开放区段、两地午夜及重提解除 |
| G10 | 更正、候选确认、撤权、限制、双阶段删除及版本冲突 |
| G11 | 读端、写端、历史、视图、追溯与重放缓存权限失效 |
| G12 | 删除闭包、索引、物理字节、回执及无正文日志，见 F10 |
| G13 | 换模屏障、身份失配拒绝、旧会话与上下文、目的地权限 |
| G14 | 单库租约、背压、抢占、排队及八类写端状态 |
| G15 | 回环、Host、Origin、Bearer、幂等、no-store、日志及路径 |
| G16 | F01–F10 逐项故障注入 |
| G17 | 独立只读 SQLite 审计、36 项恶性变异及 10 项良性对照 |
| G18 | 独立副本复验、临时空间退出清理与目录卫生 |

## 接入约定

受信宿主以 RuntimeService(root) 管理库目录，LocalServer(service) 仅绑定 127.0.0.1 的随机端口。宿主在进程内取得 server.token 与 server.server_port，负责本地安全交接和关闭服务。命令行只做复验。API 字段以 api_contract_v1.json 为准。SDK 返回字典，HTTP 对应错误状态码和同形 JSON。幂等键按进程及请求体生效，重启后不保留，权限撤销和时钟推进可令重放失效。轮次操作标识由持久化 turn_id 和固定后缀推导。后台结果请按 turn_id 轮询，执行更正前使用最新 view_epoch。

查看主体行为可读 tests/scenarios.py、tests/faults.py、tests/transport.py、tests/contract.py 和 tests/mutations.py。只读查询模板与权限复核在 rt/inspector.py。
