from .common import change, require


def pending_question(snap,c):
    from persona_memory.persona.clarify import offer_clarification
    offered = offer_clarification(snap,c["at"])
    return (offered["question_ref"],offered["question"]) if offered else None


def rescore(changes,policy,at):
    from persona_memory.policy.api import score
    for write in changes:
        if write["collection"] != "memories":
            continue
        row = write["value"]
        row.update(score=score(row,policy,at),score_as_of=at,policy_version=policy["policy_version"])


def transact(s,c,snap,e,act):
    from persona_memory.persona.api import plan_action
    from .conversation import evidence
    if act["action"] in ("answer","clarification_answer"):
        # 由 T03 从隐藏候选消歧。模型工具没有选择私有目标 ID 的权限。
        require(False,"请通过后台澄清任务处理","denied")
    if act["action"] == "clarification_presented":
        key = act["visible_event_ref"]
        snap["visible_events"] = {key:{**c,"ref":key,"visible":True,"speaker":"assistant",
            "question_ref":act["question_ref"],"text":act["visible_text"]}}
    plan = plan_action(act,snap,c["at"])
    cs = plan["changeset"] or {}
    changes = list(cs.get("changes",[]))
    rescore(changes,snap["policy"],c["at"])
    from persona_memory.workspaces.layout import relative_path
    for w in changes:
        if w["collection"]=="migrations":
            migration = w["value"]
            key = migration["memory_id"]
            after = next(v["value"] for v in changes if v["collection"]=="memories" and v["key"]==key)
            migration.update(old_relative_path=relative_path("memory",key,snap["memories"][key]),
                             new_relative_path=relative_path("memory",key,after))
    if changes and e["ref"] not in s.store.records(c,"evidence"):
        changes.insert(0,change("evidence",e["ref"],evidence(c,e)))
    result = {"state":plan["state"],"question":plan["question"],"epoch":0}
    for w in changes:
        if result["question"] and w["collection"]=="clarifications":
            result["question_ref"] = w["key"]
            e["question_ref"] = w["key"]
    outcome=s.commit(c,act["op_id"],snap,changes,checks=cs.get("preconditions",[]),
                    refs=cs.get("evidence_refs",[]),exports=cs.get("export_keys",[]),result=result)
    if any(w["collection"]=="memories" and w["key"].startswith("media-") for w in changes):
        s.export(c["role_id"])
    return outcome
