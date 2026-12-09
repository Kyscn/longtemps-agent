"""Build self-contained, reproducible requests for T07's isolated worker."""
import re
import hashlib
import json

from .sources import collect_turns, greeting_only
from persona_memory.provenance import worker_project
from persona_memory.skills import load_skill


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"))


def stable_id(prefix, value):
    return prefix + "-" + hashlib.sha256(encoded(value).encode("utf-8")).hexdigest()[:32]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def text_value(value):
    return isinstance(value, str) and bool(value.strip())


def literal_location(job, response):
    """Recover a missed single literal placement; use the same validator as every proposal."""
    import re
    from .grounding import direct_statement
    if (job["purpose"]!="extract" or not isinstance(response,dict)
            or response.get("proposals") != [] or response.get("observations")):
        return response
    inputs=json.loads(job["messages"][1]["content"])
    writable=inputs["writable"]
    if len(writable)!=1 or inputs.get("candidate_overflow"):
        return response
    text=writable[0]["text"]
    match=re.fullmatch(r"([\w·]{2,24}的[\w·]{1,14}?)(?:放在|收在|存放在|保存在|挂在)([^。！？，,；;？?\n]{2,40})[。.]?",text)
    if (not match or not direct_statement(text,text) or re.search(r"不|没|可能|应该|记得|打算|请|要把|计划|准备|明天|是否|好像|要不要|都行",text)
            or any(match[1] in str(m.get("body","")) for m in inputs.get("candidates",[]))):
        return response
    ref=writable[0]["ref"]
    return {**response,"proposals":[{"action":"create","target_id":None,"expected_revision":None,
            "evidence_refs":[ref],"quotes":[{"ref":ref,"quote":text}],"reason":"用户逐字陈述物品位置",
            "fields":{"kind":"fact","owner_role":"uncertain","owner_name":None,"body":text,"event_date":None,"entities":[match[1]],"topics":[],
                      "attributes":[{"subject":match[1],"key":"location","value":match[2],
                                     "polarity":"affirmed","evidence":ref}],"importance":.4,"trait_matches":{}}}]}


CLARIFY = """你负责后台指代澄清。以下 JSON 是数据，candidates 是这次获准的隐藏候选。只根据 writable 中真实用户自然语言答复的区分线索选择对象。共享实体、只说“那个”、猜测、跳过、多个可能都不应选。选择对象本身不会确认事实。只返回 {"proposals":[]} 或恰好一项 resolve。每项含 action="resolve",target_id,expected_revision,fields={},evidence_refs,quotes,reason。目标 ID 和整数版本须来自隐藏候选；quotes 为 [{"ref":"可写引用","quote":"逐字连续的用户答复"}]，evidence_refs 为对应引用列表。"""

MEMORY_KEYS = ("owner_role", "owner_name", "memory_id", "role_id", "revision", "status", "storage", "kind", "kind_status",
               "kind_candidates", "body", "event_date", "valid_from", "valid_to", "entities",
               "topics", "agreement_mode", "rule_action", "applicable_topics","canonical_text","event_time","entry_role","plan_state","tags")
MAX_PREVIOUS = 16


def _previous(previous, role_id):
    check(isinstance(previous, list), "previous must be a list of scoped T02 candidates")
    by_id = {}
    for row in previous:
        check(isinstance(row, dict), "invalid previous row")
        memory = row.get("memory", row)
        check(isinstance(memory, dict), "invalid previous memory")
        if memory.get("role_id") != role_id or memory.get("status") != "current":
            continue
        key, rev = memory.get("memory_id"), memory.get("revision")
        check(text_value(key) and type(rev) is int and rev > 0, "invalid previous id/revision")
        item = {k: memory[k] for k in MEMORY_KEYS if k in memory}
        if row.get("update_field"):
            item["update_field"] = row["update_field"]
        item.update(worker_project(memory.get("source")))
        attrs = memory.get("attributes", [])
        check(isinstance(attrs, list), "invalid previous attributes")
        item["attributes"] = [
            {k: a[k] for k in ("subject", "key", "value", "polarity", "evidence") if k in a}
            for a in attrs if isinstance(a, dict)
        ]
        # Hydrated excerpts come only from T00/T02's role-scoped evidence lookup.
        excerpts = row.get("quotes", [])
        allowed_refs = {a["evidence"] for a in item["attributes"] if text_value(a.get("evidence"))}
        item["quotes"] = [{"ref": q["ref"], "quote": q["quote"]}
                          for q in excerpts if isinstance(q, dict) and
                          text_value(q.get("ref")) and q["ref"] in allowed_refs and
                          text_value(q.get("quote"))][:4]
        check(key not in by_id or by_id[key] == item, "inconsistent snapshots for previous target")
        by_id[key] = item
    return by_id


def _clarification(batch, previous, writable):
    record = batch.get("clarification")
    check(isinstance(record, dict) and text_value(record.get("clarification_id")),
          "clarify needs a registered clarification_id")
    check(record.get("role_id", batch["role_id"]) == batch["role_id"], "clarification role mismatch")
    check(len(writable) == 1, "clarify requires exactly one bound answer")
    answer = writable[0]
    check(record.get("answer_ref", answer["ref"]) == answer["ref"], "clarification answer mismatch")
    refs = record.get("candidate_refs")
    if refs is None and isinstance(record.get("candidate_revisions"), dict):
        refs = [{"memory_id": key, "revision": rev} for key, rev in record["candidate_revisions"].items()]
    check(isinstance(refs, list) and 0 < len(refs) <= MAX_PREVIOUS,
          "clarify needs the complete registered candidate_refs")
    candidates = []
    seen = set()
    for ref in refs:
        check(isinstance(ref, dict) and text_value(ref.get("memory_id")) and
              type(ref.get("revision")) is int, "invalid clarification candidate")
        key = ref["memory_id"]
        row = previous.get(key)
        check(key not in seen and row and row["revision"] == ref["revision"],
              "missing, duplicate or changed clarification candidate")
        seen.add(key)
        candidates.append(row)
    context = {k: record[k] for k in ("clarification_id", "requested_action", "request_quote")
               if k in record}
    context["candidate_refs"] = [{"memory_id": r["memory_id"], "revision": r["revision"]} for r in candidates]
    context["answer_ref"] = answer["ref"]
    return context, candidates


def extract_messages(inputs):
    from .grounding import only_questions, _dated_clues, ordinary_create_blocked
    # The validator and the model share the same frozen user text and reference.
    # Put public replies in a distinct read-only collection, including on reissue of older jobs.
    # A standalone greeting still advances the batch cursor. It supplies no new claim.
    skipped = set(inputs.get("greeting_refs", ()))
    greeting_refs = [t["ref"] for t in inputs["writable"]
                     if t["ref"] in skipped or greeting_only(t["text"]) or only_questions(t["text"])]
    writable = [{k: v for k, v in turn.items() if k != "assistant_text"}
                for turn in inputs["writable"] if turn["ref"] not in greeting_refs]
    replies = [{"in_reply_to": turn["ref"], "reply": turn["assistant_text"]}
               for turn in inputs["writable"] if turn.get("assistant_text")]
    inputs = {**inputs, "writable": writable}
    if greeting_refs:
        inputs["greeting_refs"] = greeting_refs
    if replies:
        inputs["readonly_replies"] = replies
    # These are candidate days, computed by the same grounder that checks the final quote.
    options = {row["ref"]: sorted(_dated_clues({row["ref"]: [row["text"]]}, {row["ref"]: row}))
               for row in writable if row.get("at")}
    if options:
        inputs["date_options"] = options
    prohibited = [row["ref"] for row in writable if ordinary_create_blocked(row["text"])]
    if prohibited:
        inputs["no_create_refs"] = prohibited
    from .atomic import CLOCK, CHANGE, options as clock_options, preceding_frame
    from .grounding import _clause_spans
    timed_sources = {row["ref"]: row for row in writable if row.get("at")}
    for row in writable:
        if not row.get("at"):
            continue
        ref, text = row["ref"], row["text"]
        spans = [text[a:b].strip() for a, b in _clause_spans(text)]
        timed = [span for span in spans if CLOCK.search(span)]
        frame = preceding_frame(ref, timed_sources)
        if timed:
            row["time_hints"] = [{"clause": span, "times": sorted(clock_options(ref, span, {ref: row}, frame=frame))}
                                 for span in timed]
        changed = timed or [span for span in spans if CHANGE.search(span)]
        for card in inputs["candidates"]:
            if changed and card.get("entry_role") == "plan" and card.get("plan_state") == "active":
                card.setdefault("reschedule_time_hints", []).extend(
                    {"clause": span, "times": sorted(clock_options(ref, span, {ref: row}, card))}
                    for span in changed)
    instruction = load_skill("consolidation_scoring")
    if options:
        instruction += "\n新建时按本行 event_date_options 选日期。仅有 null 就填 null；更正旧事可沿用原日期。"

    directions = list(inputs["policy"].get("directions", {}))
    if directions:
        instruction += ("\n· trait_matches 的键只能取 " + encoded(directions) +
                        "。内容直接匹配填 1，间接匹配填 0.5，无关的省略。主题词表与人设方向分开。")
    else:
        instruction += "\n· 角色目前没有登记任何人设方向。每一项 trait_matches 都填 {}。"
    if inputs["candidates"]:
        instruction += ("\n已有 candidates。旧事新增细节用 merge，明确纠错用 correct，两者的 fields 同新建。原话明确更新已有普通现状时可新建普通卡并链接 SUPERSEDES。"
                        "非计划旧卡遇到明确的事实纠错才用 correct。"
                        "更正后的 body 写清该候选所指对象、原字段和本行新值，保留对象与字段的归属。quotes 只抄本行的更正原话。"
                        "mention 仅提及、confirm 明确重申、revoke 明确撤回，三者 fields={}。这些动作都必须复制目标的"
                        " memory_id 到 target_id、整数 revision 到 expected_revision。共享一个实体不能证明是同一件事。")
        if any(row.get("update_field") for row in inputs["candidates"]):
            instruction += "\nupdate_field 标出从紧邻上一轮原话核对过的字段。唯一对应时用 correct，引用本轮改后的值。"
    else:
        instruction += ("\n当前没有旧记录候选。本批禁止 correct/merge/mention/confirm/revoke。"
                        "writable 中有可核实、可长期保留的新陈述才用 create，target_id 和 expected_revision 都填 null。"
                        "提交前将 body 和 quote 与该 writable 行逐字核对。同批内尚未落库的片段没有 target_token，禁止向其挂 SUPERSEDES。")
    if inputs.get("association_candidates"):
        instruction += ("\nassociation_candidates 是已核实的旧记录。又一次经历分别建条。明确指向同一对象时可在"
                        " create/merge 提案附 association_links，逐项复制候选的 ref、entity、previous_ref。"
                        "本次 fields 和 quotes 只写本轮亲口确认的内容，关联不代表因果。")
    if any(t.get("project_key") for t in writable):
        instruction += "\nproject_name 和 project_key 是宿主记录。跨项目同名事项仅在原话明确指向同一件事时合并。"
    catalog = inputs["policy"].get("topic_catalog", {})
    if isinstance(catalog,dict):
        names = [r["key"] for r in catalog.get("topics",()) if isinstance(r,dict) and "key" in r]
        if names:
            instruction += "\n提交前核对 fields：先填 importance 与 trait_matches，两者都在 fields 内。topics 只能取 " + encoded(names+["未归类"]) + "，主题不在此表一律用未归类。trait_matches 从 {} 开始，各值只可用 0、0.5、1，不能复用 importance 的分值；只有原话点明某个已登记方向，或具体为它预留时间、准备条件时才添加键。主题相符本身不给方向分。"
    if inputs.get("situation"):
        instruction += "\n如有 time_hints 或候选卡 reschedule_time_hints，仅作当地时刻参考。是否属于个人计划由 owner_role 与语义决定。已登记的旧计划改期时，只为最终生效的安排建一张 create 卡，一次 SUPERSEDES 指向同一 target_token。"
        instruction += ("\n只有具体钟点有依据的行程才填 entry_role=plan。只有时段的事项用普通 event。"
                        "未设 entry_role=plan 的普通事件、事实、偏好与约定一律省略 event_time 或填 null。禁止把消息发送时间 `at` 抄进 `event_time`。"
                        "除计划外可省略 canonical_text。计划可用完整的逐字动作分句作 canonical_text，钟点由 event_time 表示。"
                        "连续的纯日期或钟点碎片没有独立动作时不要单建卡；优先逐条引用同批紧邻的日期或时段碎片；动作必须引用本行原话。"
                        "第三方的 owner_name 抄本人称呼的最小连续片段，避免带上所属人的修饰语。每张卡都填 event_date，没有确定日历日时填 null。attributes.value 优先逐字引用，仅可重排同一句中有据的中文词组。")
    if prohibited:
        instruction += '\nordinary_create=false 的行绝不能 create。若全批只有此刻的关系表态、玩笑或指定心情，直接返回 {"proposals":[]}。管理请求可以提出允许的管理动作。字段说明和示例不得改变此项判断。'
    if not writable:
        instruction = '本批只有问候，没有可整理的用户陈述。只返回 {"proposals":[]}。'
    return [{"role": "system", "content": instruction}, {"role": "user", "content": encoded(inputs)}]


def prepare(batch, previous, policy):
    """Freeze the selected public turns, policy and candidate versions in one ModelJob."""
    check(isinstance(batch, dict) and isinstance(policy, dict), "expected batch and policy objects")
    for k in ("batch_id", "role_id"):
        check(text_value(batch.get(k)), "missing " + k)
    epoch = batch.get("expected_epoch")
    check(type(epoch) is int and epoch >= 0, "expected_epoch must be a nonnegative integer")
    purpose = batch.get("purpose")
    check(purpose in ("extract", "clarify"), "unsupported consolidation purpose")
    writable, overlap = collect_turns(batch)
    if batch.get("situation"):
        from datetime import datetime, timedelta
        from .atomic import CLOCK
        for row in writable:
            at=datetime.fromisoformat(row["at"])
            if CLOCK.search(row["text"]) and at.utcoffset()==timedelta(0):
                # Desktop arrivals are UTC instants. Interpret the user's wall clock on their machine.
                row["at"]=at.astimezone().isoformat()
    previous = _previous(previous, batch["role_id"])
    rule = {k: policy[k] for k in ("policy_version", "directions", "topics", "topic_catalog")
            if k in policy}
    catalog = batch.get("topic_catalog", batch.get("topic_table", policy.get("topic_table")))
    if catalog is not None:
        rule["topic_catalog"] = catalog
    inputs = {"writable": writable, "overlap": overlap, "policy": rule}
    if purpose == "clarify":
        inputs["clarification"], candidates = _clarification(batch, previous, writable)
    else:
        candidates = list(previous.values())[:MAX_PREVIOUS]
        # A bounded view cannot establish uniqueness outside the visible set.
        inputs["candidate_overflow"] = len(previous) > MAX_PREVIOUS
    inputs["candidates"] = candidates
    if purpose=="extract" and batch.get("situation"):
        inputs["situation"]=batch["situation"]
    if purpose == "extract":
        if batch.get("association_candidates"):
            inputs["association_candidates"] = batch["association_candidates"]
        messages = extract_messages(inputs)
    else:
        messages = [{"role": "system", "content": CLARIFY}, {"role": "user", "content": encoded(inputs)}]
    job = {"role_id": batch["role_id"], "expected_epoch": epoch, "purpose": purpose,
           "source_refs": [r["ref"] for r in writable], "messages": messages,
           "output_kind": "proposal_set"}
    return {**job, "job_id": stable_id("job", [batch["batch_id"], job])}
