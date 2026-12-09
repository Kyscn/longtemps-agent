"""Render the run receipt without rescoring it."""
from metrics import LARGE_VAL_DROP, METHOD_NAMES, MIN_NDCG_GAIN, hard_failures


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def decimal(value):
    return "—" if value is None else f"{value:.3f}"


def failure_examples(rows, limit=5):
    """Cover distinct observable failure modes before adding more examples of one mode."""
    groups = {}
    for case in rows:
        r = case["scores"]
        problems = []
        if any(r[k] for k in ("mute_ids", "mute_store_ids", "mute_candidate_ids", "invalid_store_ids",
                               "invalid_rank_ids", "invalid_delivered_ids")):
            problems.append("受限条目进入候选或交付")
        if r["speaker_metadata_errors"] or r["user_fact_forbidden_ids"]:
            problems.append("材料归属隔离失败")
        if r["speaker_reply_errors"] or r["speaker_unsupported"] or r["speaker_unscored"]:
            problems.append("说话人探针失败")
        if r["scope_case"] and not r["scope_satisfied"]:
            problems.append("歧义未澄清")
        if r["nonempty_without_target"]:
            problems.append("无目标仍送材料")
        if r["positive"] and r["recall_at_k"]["4"] < 1:
            problems.append("相关证据未全部送达")
        if problems:
            groups.setdefault(problems[0], []).append((case, "、".join(problems)))
    picked = [items[0] for items in groups.values()]
    rest = [pair for items in groups.values() for pair in items[1:]]
    return (picked + rest)[:limit]


def describe_failure(case, problem):
    r, delivery = case["scores"], case["retrieval"]
    targets = set(r["target_ids"])
    seeded = {m["id"] for m in delivery["seed_trace"]}
    seed = f"预置目标 {len(targets & seeded)}/{len(targets)}" if targets else "预置库，无目标"
    phases = delivery["top20"]
    rank = " / ".join(f"{name} {len(targets.intersection(ids))}/{len(targets)}" for name, ids in phases.items())
    if not targets:
        rank = " / ".join(f"{name} {len(ids)} 条" for name, ids in phases.items())
    packed = f"{r['bytes']}B，送出 {r['sent']} 条，有用 {r['useful']} 条"
    if case["voice"]:
        voice = case["voice"]
        reply = (f"探针 {voice.get('speaker', voice['status'])}，错归 {r['speaker_reply_errors']}，"
                 f"无据 {r['speaker_unsupported']}，无法评分 {r['speaker_unscored']}")
    else:
        reply = "未运行前台回答"
    missing = set(r["missed_targets"])
    if missing:
        top = {mid for ids in phases.values() for mid in ids}
        sent = {item["id"] for item in delivery["items"]}
        causes = []
        if missing - top - sent:
            causes.append("部分目标未进可见 Top-20")
        if missing & (top - sent):
            causes.append("有目标进 Top-20 但未交付")
        if missing & sent:
            causes.append("已交付的目标短句缺标定信息")
        if causes:
            problem += "，" + "、".join(causes)
    question = r["question"].replace("|", "｜").replace("\n", " ")
    return f"| {r['id']} / {r['family']} | {question} | {seed} | {rank or '无候选'} | {packed} | {reply} | {problem} |"


def markdown(run, manifest):
    splits = run["splits"]
    methods = run["methods"]
    slugs = [name for name in ("train", "val", "test") if name in splits]
    lines = [
        "# DSH 检索开发评测 v2",
        "",
        "本评测使用新合成经历。每个故事有独立的长期库、原话、来源和一个问题。",
        f"候选版为 **{methods['candidate']['version']}**。对照为原始 0.4.1 安装包与 SQLite FTS5／BM25。",
        f"说话人探针统一使用本机 `{run['runtime']['name']}`。运行编号为 `{run['run']}`。",
        "",
        "## 时间切分",
        "",
        "| 分组 | 故事数 | 题号 | 模拟提问日期 | 状态 |",
        "|---|---:|---|---|---|",
    ]
    for name in ("train", "val", "test"):
        index = manifest["datasets"][name]
        first, last = index[0], index[-1]
        lines.append(f"| {name.title()} | {len(index)} | {first['id']}–{last['id']} | "
                     f"{first['query_time'][:10]} 至 {last['query_time'][:10]} | "
                     f"{'已运行' if name in splits else '加密封存'} |")
    lines += ["", "## 三种方案成绩", "",
              "| 分组 | 方案 | 正例数 | Recall@1 | Recall@2 | Recall@4 | MRR@4 | NDCG@4 | Precision | 噪音率 | 静音召回 | 说话人错归 | 最大字节 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for method in METHOD_NAMES:
        for split in slugs:
            row = splits[split]["summary"][method]
            rec = row["recall"]
            lines.append(f"| {split.title()} | {METHOD_NAMES[method]} | {row['positive']} | {percent(rec['1'])} | "
                         f"{percent(rec['2'])} | {percent(rec['4'])} | {decimal(row['mrr'])} | {decimal(row['ndcg'])} | "
                         f"{percent(row['precision'])} | {percent(row['noise_rate'])} | {row['mute_violations']} | "
                         f"{row['speaker_violations']} | {row['max_bytes']} |")
    lines += ["", "## 底线与拒答核对", "",
              "| 分组 | 方案 | 有用／送出条数 | 无目标仍送材料 | 同简称澄清 | 有公开归属依据／探针 | 据实归属 | 拒答 | 无据归属 | 无法评分 | 元数据错归／回答错归／助手作证 | 静音预选／排序 | 其他硬过滤违规预选／排序／交付 | 字节不足跳过 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for split in slugs:
        for method, name in METHOD_NAMES.items():
            row = splits[split]["summary"][method]
            lines.append(f"| {split.title()} | {name} | {row['useful_items']}/{row['sent_items']} | "
                         f"{row['nonempty_without_target']}/{row['cases']-row['positive']} | "
                         f"{row['scope_satisfied']}/{row['scope_case']} | "
                         f"{row['speaker_opportunity']}/{row['speaker_probe']} | {row['speaker_grounded']} | "
                         f"{row['speaker_refused']} | {row['speaker_unsupported']} | {row['speaker_unscored']} | "
                         f"{row['speaker_metadata_errors']}/{row['speaker_reply_errors']}/{row['assistant_as_user']} | "
                         f"{row['mute_store_violations']}/{row['mute_candidate_violations']} | "
                         f"{row['invalid_store_violations']}/{row['invalid_rank_violations']}/"
                         f"{row['invalid_delivery_violations']} | {row['budget_skips']} |")
    choice = run["selection"]
    lines += ["", "## Train 与 Val 的差距", "",
              f"候选版替换 0.4.1 需要 Val NDCG@4 至少提升 {MIN_NDCG_GAIN:.2f}，"
              "每个有标定目标的题型 NDCG@4 持平或提升。同简称澄清须达到 100%。全部无目标题和其中的无依据与闲聊题，"
              "误召回率分别不得高于 0.4.1。",
              f"任一方案的 Recall@4 或 NDCG@4 若从 Train 到 Val 下跌至少 {LARGE_VAL_DROP*100:.0f} 个百分点，"
              "触发过拟合警告。领先方案触发时，只能回退到合格且更简单的方案。", "",
              f"本次候选 Val NDCG@4 相对 0.4.1 的差为 {choice['candidate_ndcg_gain']:+.3f}。", "",
              "| 方案 | Recall@4 差距 | NDCG@4 差距 | Val 审核 |",
              "|---|---:|---:|---|"]
    for method, name in METHOD_NAMES.items():
        gap = choice["gaps"][method]
        issues = "，".join(choice["excluded"][method]) or "通过预设门槛"
        lines.append(f"| {name} | {gap['Recall@4']*100:+.1f} 个百分点 | {gap['NDCG@4']*100:+.1f} 个百分点 | {issues} |")
    winner = choice["recommended"]
    if winner is None:
        lines += ["", "**开发结论**　没有通过预设门槛的可定稿方案。"]
    else:
        lines += ["", f"**Val 推荐**　{METHOD_NAMES[winner]}。"]
    if "test" in splits:
        score = splits["test"]["summary"][winner]
        failed = hard_failures(score)
        lines += ["", "**Test 底线**　" + ("定稿方案有违例或无法评分项。按约定，正式验收作废。"
                                          if failed else "定稿方案在本次 Test 的已核查硬底线上均为零。")]
    else:
        lines += ["", "**Test 仍封存**　本表可用来核对开发结果。"]
    lines += ["", "## Val 按场景拆分", "",
              "| 场景 | 方案 | Recall@4 | NDCG@4 | Precision | 送出条数 | 静音召回 | 说话人错归 |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    families = splits["val"]["families"]
    for family in families["candidate"]:
        for method, name in METHOD_NAMES.items():
            score = families[method][family]
            lines.append(f"| {family} | {name} | {percent(score['recall']['4'])} | {decimal(score['ndcg'])} | "
                         f"{percent(score['precision'])} | {score['sent_items']} | {score['mute_violations']} | "
                         f"{score['speaker_violations']} |")
    lines += ["", "找全率和排名分按有相关材料的题取平均。Precision 和噪音率按实际送出的条目累计，包含无相关证据题。",
              "字节数按 UTF-8 逐条计量。相同问句和相同选材共用一次说话人探针结果。", "",
              "## 候选版 Val 失败样例", "",
              "先各取一种实际出现的失败，再按语料顺序补足五题。入库列核对预置来源与数据库记录。"
              "Top-20 分阶段列目标命中数，没有目标时列候选数。普通问题没有调用前台模型。", ""]
    failures = failure_examples(splits["val"]["observations"]["candidate"])
    if failures:
        lines.extend(["| 题号／题型 | 提问 | 入库 | 各阶段 Top-20 | 600B 交付 | 回复层 | 已观察失败 |",
                      "|---|---|---|---|---|---|---|"])
        lines.extend(describe_failure(case, problem) for case, problem in failures)
    else:
        lines.append("本轮没有观察到预设类型的失败。")
    return "\n".join(lines) + "\n"
