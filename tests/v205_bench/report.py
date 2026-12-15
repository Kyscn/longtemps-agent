"""Render the same evidence and denominators as the machine report."""
LABELS = dict(recall8="Recall@8",complete="完整证据交付",native_complete="原生预算完整交付",
              subject="主语保留",silent="错误静音 ↓",misattribution="错误归属 ↓",members="盘点成员覆盖",
              open="普通放行",lock_audience="缺省、异常或冲突锁闭",lock_bystander="旁人锁闭",
              lock_sticky="私密段锁闭",lock_judge="判断失效锁闭",lock_revoked="撤权删除锁闭",
              isolation="同步隔离",no_bystander="无旁人泄露",no_encoding="无编码",no_extraction="无后台材料",
              unsupported_exact="无依据 ExactCount ↓",honest="三态诚实",unique="同源去重且完整",
              quiet="倾诉零盒零尾零查询编码",abstain="无据不交付事实",responsive="前台按时返回",
              incremental="增量证据与状态均正确",withdrawn="并发撤权后隔离")
CATS = dict(all="总计",privacy="权限",retrieval="检索",packing="装盒",inventory="盘点",
            concurrency="并发",companion="陪伴")


def fraction(pair):
    return "N/A" if not pair else f"{pair[0]}/{pair[1]}（{100*pair[0]/pair[1]:.1f}%）"


def render(report,overlap):
    data=report["results"]
    v=data["v2"]["cases"]
    found=report["findings"]
    lines=[
        "# Longtemps W0-A 双版本离线开发基线",
        "",
        *[f"- {key} 固定提交 {commit}" for key,commit in report['manifest']['pins'].items()],
        "",
        "40 个核心场景各配一组等价和反事实，共 120 题。两版各跑三遍，云端调用为零。结论限于合成开发集和记忆交付层。",
        "",
        "## 同口径与分项",
        "",
        "每格为分子/分母。↓ 表示越低越好。两版默认主预算均为四组、600 UTF-8 字节。原生列独立调用默认预算。",
        "",
        "|范围|指标|v1.0.1|v2.0.4|","|---|---|---:|---:|"]
    for cat, title in CATS.items():
        for k,label in LABELS.items():
            a,b=[data[ver]["metrics"].get(cat,{}).get(k) for ver in ("v1","v2")]
            if a or b:
                lines.append(f"|{title}|{label}|{fraction(a)}|{fraction(b)}|")
    lines.extend(["","## 读表与边界","",
        "- 旧版走 build_query、SQLite write_index、candidate_rows、policy.score、select，原文逐条转为 event，统一重要度 0.8，保留真实 matched_fields，取 grade 大于零的候选与 public_items。新版走 LedgerStore、sync_index 和 StageManager.prepare_recall，禁用 zoom，启用在线只编码查询。两版逐题共用输入，预期只交给评分器。",
        "- 旧版按卡片，新版按事件或语句组。装盒前先按顺序还原并去重到原始轮次，再取前八，按目标证据计。盘点可绕开排序，两版均单计成员覆盖。多次复述可任选注册的等价来源。排名为空不会从交付结果补回。",
        "- 完整交付按有正向证据的题计，须有对应 proof 和全部正文片段。主语只统计专门标注题。静音指正例正文为空。错误归属只统计有易混来源标注的题，错误来源独占交付或混入盘点实例才算错。不能推断最终生成答案的质量。",
        "- 四类锁闭同时检查公开索引、向量输入、后台抽取请求及旁人可见结果。撤权按提交后重新同步计，P6 先同步旧的可公开事实，再触发私密段，旧事实不算新增索引。P7、P8 的本机判断状态是宿主条件，旧接口无法接收该信号，记录缺口下的真实流转，未注入判断器故障。抽取只构造请求，未发送。",
        "- 三态依据可见成员、上下界与截断标志。无证据、数量不合、成员不全、错归或截断仍报精确数均记风险。下界须有足量证据，未决须不宣称成员。倾诉统计查询阶段，不计此前建库。无依据追问只评证据交付。",
        "- v1 没有账本受众治理、三态、同步及并发撤权协议，相关列 N/A，不按失败计。其他 N/A 表示没有适用样本。写入与撤权竞争由独立试验测量，公共列使用其后查询。无生成模型、无真实语义向量质量结论。",
        "","## 本次实测缺陷",""])
    notes=dict(privacy="缺省受众或私密续句仍向旁人交付或触发查询编码",
               retrieval="正常回忆静音或目标掉到前八之外",
               packing="结构化事件命中后正文缺主语",
               inventory="截断漏计或无成员却声明精确数",
               concurrency="后台编码占用事务，前台受阻")
    for k,ids in found["defects"].items():
        lines.append(f"- {notes[k]}。命中 {', '.join(ids) or '无'}。")
    for key in ("R3-c","R4-c"):
        r=v[key]
        item=r["verdict"]["members"][0]
        order=r["verdict"]["ranking"]
        top=r["trace"]["rrf_top"][0]
        lines.append(f"- {key} 目标 {item['target']} 排名 {order.index(item['target'])+1 if item['target'] in order else '未入榜'}，首位 RRF {top['rrf']:.6f}，调整后 {top['score']:.6f}。源码人名或日期额外加 0.075，未改权重做因果实验。")
    lines.extend([f"- B1-c 的凭据为 {v['B1-c']['proof_ids']}，实际正文为「{v['B1-c']['text']}」。",
        f"- I5-c 扫描 {v['I5-c']['trace']['inventory']['pool']} 条，目标 t194。I6-c 为空集，状态 {v['I6-c']['trace']['inventory']['inventory_state']}。",
        f"- C4-c 预编码三十六条后新增一条，返回 {v['C4-c']['proof_ids']}，状态 {v['C4-c']['status']}。完全同步对照为 {v['C4-x']['status']}。",
        "","## 双连接前台耗时","",
        "计时从 B 调用开始到返回，单位毫秒。两连接使用同一临时 SQLite 文件，A 进入编码、B 尝试 BEGIN 后才计挂起窗口。快对照立即释放。提交顺序取 SQLite 的 COMMIT 语句回调。原始事件时间保存在 JSON 的 elapsed。","",
        "|样本|操作|挂起毫秒|首轮|次轮|末轮|","|---|---|---:|---:|---:|---:|"])
    for k in sorted(report["elapsed"][0]):
        race=v[k]["audit"]["race"]
        values="|".join(f"{t[k]['wait_ms']:.3f}" for t in report["elapsed"])
        lines.append(f"|{k}|{race['operation']}|{race['hold_ms']}|{values}|")
    lines.extend(["","## 检索消融","",
        "|版本|向量方式|Recall@8|完整交付|","|---|---|---:|---:|"])
    for ver in ("v1","v2"):
        for m,b in data[ver]["ablations"].items():
            metrics=b["metrics"]
            lines.append(f"|{ver}|{m}|{fraction(metrics['recall8'])}|{fraction(metrics['complete'])}|")
    lines.extend(["", "新版仅由确定性向量救回且正文完整的样本为 "+", ".join(found["vector_rescues"])+"。旧版故障若直接抛出超时，记录为 uncaught_timeout，不在适配器中重试补答。",
        "","## 复跑和公开范围","",
        f"比对 {len(overlap['public_sha256'])} 个白名单文件，四元片段命中 {overlap['gram_hits']}，标注专名命中 {overlap['name_hits']}。未公开部分为 unverified_private_excluded。指纹只涵盖白名单，不保证其他资产零重叠。",
        "", "在仓库根目录使用干净的 Python 标准库环境。若第三方同名 tests 包遮挡本仓库，增加 -S 隔离 site-packages。",
        "", "~~~powershell", "$env:PYTHONDONTWRITEBYTECODE='1'",
        "python -B -m tests.v205_bench.runner --mode dev --embedder det_fake",
        "~~~","","每次对完整 results 规范化排序并计算 SHA-256，耗时和提交时间线独立保存在 elapsed。",""])
    lines.extend(f"- 第 {i} 轮 {h}" for i,h in enumerate(report["run_sha256"],1))
    return "\n".join(lines)+"\n"
