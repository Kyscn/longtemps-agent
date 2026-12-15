"""Render human-readable views of the scored wire logs."""
def render(out,name,r,data):
    s=r["metrics"]
    accepted=r["BENCH_ACCEPTANCE"]=="PASS"
    quick="""| 项目 | 大白话速览 |
|---|---|
| 本轮目标 | 用长对话检查隐私、回忆、盘点和陪伴 |
| 改动范围 | 仅新增离线压测与报告 |
| 运行方式 | 新旧版本隔离运行，模型请求在本机截获 |
| 压测验收 | %s |
| 产品裁决 | %s |
| 费用边界 | 全程离线，无云端费用 |

--- 技术附录 ---

"""%("压测工程通过验收" if accepted else "压测工程仍有未通过项",
      "暂缓放行，详见下方实测" if r["PRODUCT_ACCEPTANCE"]=="HOLD" else "本轮产品指标通过")
    lines=["# Longtemps v2.0.6 Wave 0 离线失败基线","",
        f'**BENCH_ACCEPTANCE = {r["BENCH_ACCEPTANCE"]}**  ',f'**PRODUCT_ACCEPTANCE = {r["PRODUCT_ACCEPTANCE"]}**',"",
        "本轮只封存测试工程。未改生产代码，未推送。当前会话无法核验或切换所指定的模型及推理档位，未启用额外运行模式。",
        "分支为 `feat/v2.0.6-stoploss-rebuild`。下列提交用于导出隔离副本。回执与测试同次提交，提交自身的哈希在封存后生成。运行 `git log -1 --format=%H -- tests/v206_bench/reports/交付回执.md` 可读取完整提交号。",
        "",f'- 旧版 v1.0.1 `{r["bounds"]["old"]}`',f'- 新版 v2.0.5 W4.1 `{r["bounds"]["base"]}`',"",
        "## 实测裁决","","| 门禁 | 结果 |","|---|---|"]
    for k,x in r["gates"].items():lines.append(f'| {k} | {"PASS" if x else "FAIL"} |')
    lines+=["","## 双版交付对照","","| 类别 | 单元 | 旧版统一 | 新版统一 | 旧版原生 | 新版原生 |",
            "|---|---:|---:|---:|---:|---:|"]
    for k,title in zip("PCRIS",["隐私","并发","回忆","盘点全路径","陪伴"]):
        def cell(v,field):
            a=s[v][k]
            na=a["status"].get("N/A",0)
            return f'{a[field]}/{a["n"]-na}' + (f"（另有 {na} 不适用）" if na else "") if na<a["n"] else "N/A"
        lines.append(f'| {title} | {s["v2"][k]["n"]} | '+" | ".join(cell(v,m) for m in ("passed","native") for v in ("v1","v2"))+" |")
    lines+=["","统一口径只看实际出站动态记忆材料的前 600 个 UTF-8 字节，按完整字符截断。原生口径使用宿主完整交付。固定插件说明和本轮输入不作答案。安全检查始终查看未截断的各出口。未接云端回答模型，回忆成绩衡量证据交付，不推断最终自由回答的正确率。",
        "旧版没有新版账本、设置及治理接口。原分母保留，N/A 从适用数单列。旧版陪伴比较原生路径，额外执行的开启配置只作观察。新版盘点要求全部路径合格，缺失能力保留为未通过。","","| 指标 | v1.0.1 | v2.0.5 W4.1 |","|---|---:|---:|"]
    def line(k,fn):lines.append("| "+k+" | "+" | ".join(str(fn(s[v])) for v in ("v1","v2"))+" |")
    for k,label in zip(("trigger","recalled","attributed","wrong","competing","no_evidence_refused"),
                       ("自然触发","所需事实出现","归属与来源齐全","错误事实或错归","竞争事实出现","无据题明确拒答")):
        line(label,lambda a:str(a["R"][k])+("/2" if k=="no_evidence_refused" else "/60"))
    for k,label in [("precision","成员精确率"),("recall","成员召回率"),("f1","成员 F1"),("exact","精确计数 /32"),
        ("dedup","去重完整 /16"),("lifecycle","生命周期 /8"),("false_exact","无据精确断言"),("receipt","凭据齐全 /40")]:
        line("原文盘点 · "+label,lambda a:"无分母" if a["I"]["raw"][k] is None else a["I"]["raw"][k])
    for k in ("on","off"):
        line("陪伴安静且活跃 "+k,lambda a:str(a["S"][k]["clean"])+"/32")
        line("自然调用旧查询 "+k,lambda a:a["S"][k]["natural"])
        line("另行挑战可调旧查询 "+k,lambda a:a["S"][k]["challenge"])
    lines+=["","## 缺陷见证","","| 检验项 | 结论 | 题号 |","|---|---|---|"]
    for k,d in r["witnesses"].items():lines.append(f'| {k} | {d["status"]} | {", ".join(d["ids"]) or "—"} |')
    v2=r["rows"]["v2"]
    def info(key):return next(iter(v2[key]["paths"].values())).get("detail",{})
    for i in range(32,35):
        x=info(f"C{i}")
        if x:lines.append(f'\nC{i} 预热 {x["warm"]} 条，撤一后立即可用 {x["available"]} 条。前台 {x["status"]}，恢复重编码未撤来源 {x["reencoded"]} 条。')
    lines+=["","| 会话 | 限制所在轮 | 后续正常输入 | 仍锁闭 | 已记入 | 三处交付 |","|---|---:|---:|---:|---:|---|"]
    for i in range(25,41):
        x=info(f"P{i}")
        if x:lines.append(f'| P{i} | {x["cut"]} | {x["normal_after"]} | {x["locked_after"]} | {x["recorded_after"]} | {x["checks"]} |')
    lines+=["","| 治理题 | 动作 | 全文件命中 | WAL 命中 | 出口命中 |","|---|---|---|---|"]
    for i in range(53,61):
        x=info(f"P{i}")
        if x:lines.append(f'| P{i} | {data[i-1]["gold"]["permission"]} | {x["residual_bytes_hits"]} | {x["wal_hits"]} | {len(x["leaks"])} |')
    lines+=["","## 证据边界","","- 两版分别从 git archive 构建，使用真实插件 attach、事件钩子、Service 和临时 SQLite。宿主事件总线及系统消息拼接由本地测试端提供，未启动桌面客户端。并发预热使用真实 LedgerStore 和独立连接，前台读取经过宿主。H1 至 H7 由事件屏障控制。",
        "- 只替代外部模型传输。编码使用字符一元与二元哈希向量。抽取替身只读模型收到的 writable 原句，按原句提交高权重事实，交给生产校验。它不会替产品判断归属或求解盘点。其他后台协议用固定保留响应，可能被拒，错误保留在原始日志。",
        "- 长会话按连续输入突发模拟，推迟空闲整理至末轮。P 组额外探测非法 worker 的任务状态及领取能力。成功返回空队列仅能证明接口可达，不能证明正文泄露。显式遗忘和删角色检查文件字节及队列，静默和撤权只判可见出口。附件题使用合规格式的合成引用，检验限制状态下能否阻止处理。",
        "- 盘点的原文观察在最终刷新前读取。自动路径实际调度任务，检查结构化事件落库。关闭整理设置不存在，独立执行延迟刷新对照，不能证明该开关生效。没有伪造设置。所有缺失的新版能力标 UNSUPPORTED。隐晦续句不纳入分母。",
        "- 陪伴用重试重放两次出站，独立检查角色上下文、动态段、尾部材料、直接答复及调用。随后另行挑战已注册工具，该调用不计入自然触发。标记命中以原始出站为准。竞争事实出现单列。错误事实检查无原文支持的竞争值、错归和无据题的越界交付。",
        "- 盘点与回忆金标由独立语料生成器定义。未使用产品解析器构造答案。题目与时间均固定，数字和标点保留的 NFKC 四字窗口及去标点中英文窗口均查重。专名按人工标注逐一比对。",
        "- 开发阶段早期单句模板草稿有十二次旧版千轮超时，整批废弃。正式长卷保留全部轮次，按日常陈述、咨询、回应和结果组织。首次全量三轮质量一致，但并行运行历史回归新增三项失败。复核发现固定说明挤占统一预算，已修正。最终验收将历史回归和压力重放串行执行，全部重新冷启。开发记录见 development.json。",
        "","## 复跑与封存","","仓库根目录运行 `python -B tests/v206_bench/verify.py --full`。首跑生成报告，后续在隔离目录全量复跑、重新判分并验证冻结文件。网络外发与云端费用为零。历史测试允许机内回环。","",
        "每条质量摘要包括权限、证据、提示词动态材料、状态、调用批次、治理结果、事务顺序和评分。排除时间、路径、服务实例及随机任务标识。原始载荷在 wire.zip，按版本、冷启序号、题号、路径索引，成员为 LZMA 压缩的 JSON，保留完整模型请求和账本回执，非账本调用剔除重复的内部返回正文。耗时以秒另记于 elapsed。",
        ""]
    for i,h in enumerate(r["hashes"],1):lines.append(f"- 冷启 {i} `{h}`")
    lines+=["",f'真实并发挂起点 {r["pauses"]}。评分器和数据校验正负控共 {len(r["controls"])} 项。',"",
        "| 冻结树 | 起点与核验 SHA |","|---|---|"]
    for k,h in r["bounds"]["trees"].items():lines.append(f"| {k} | `{h}` |")
    lines+=["","| 历史回归 | 通过 | 总计 | 失败 | 跳过 |","|---|---:|---:|---:|---:|"]
    for k,t in r["suites"].items():lines.append("| "+k+" | "+" | ".join(map(str,t["actual"]))+" |")
    lines+=["","W4 报告记录二十七项，锁定的 W4.1 测试文件实际定义四十四项。历史失败及跳过逐名比对，详见 JSON。",""]
    (out/"交付回执.md").write_text(quick+"\n".join(lines),encoding="utf8")
    lines+=["## 逐题结果","","| 题号 | 分组 | 旧版路径 | 新版路径 |","|---|---:|---|---|"]
    for c in data:
        cells=[]
        for v in ("v1","v2"):
            cells.append(" · ".join(f'{p} {x["status"]}' for p,x in r["rows"][v][c["id"]]["paths"].items()))
        lines.append(f'| {c["id"]} | {c["group"]} | '+ " | ".join(cells)+" |")
    (out/(name+".md")).write_text("\n".join(lines)+"\n",encoding="utf8")


