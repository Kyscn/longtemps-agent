from .common import change, instant, require, stable_id


def _repair_identity(s,c,p,snap):
    """Publish a missing identity from the exact manuscript used for the current version."""
    from persona_memory.persona.common import Plan
    from persona_memory.persona.identity import identity_excerpt, with_identity_excerpt
    from persona_memory.persona.render import stage_profile
    from .jobs import initial_evidence
    current = snap["profiles"].get("current", {})
    ref = current.get("initial_ref")
    if (not ref or "identity_quote" in current or current.get("status", "current") != "current"
            or ref in current.get("revoked_refs", ())):
        return None, {}
    source = initial_evidence(s,c)
    if not source or source["ref"] != ref or source["source_hash"] != current.get("source_hash"):
        return None, {}
    quote = identity_excerpt(source["text"])
    suppressed = current.get("suppressed_initial_clauses", {}).get(ref, [])
    if not quote or any(quote in clause or clause in quote for clause in suppressed):
        return None, {}
    plan = Plan(snap, stable_id("profile-identity", ref, current["revision"], snap["epoch"]))
    stage_profile(plan, snap, {**current, "identity_quote":quote,
                  "initial_text":with_identity_excerpt(current["initial_text"], quote)}, c["at"])
    return plan.finish(), {}


def _clear_initial(s,c,p,snap):
    from persona_memory.persona.common import Plan
    from persona_memory.persona.render import stage_profile
    from persona_memory.workspaces.api import read_initial
    require(not read_initial(s.workspace,c["role_id"])["text"].strip(), "手稿已有新内容", "conflict")
    current = snap["profiles"].get("current", {})
    if not current.get("initial_ref"):
        return None, {}
    plan = Plan(snap, stable_id("clear-initial", current["revision"], snap["epoch"]))
    stage_profile(plan,snap,{**current,"initial_ref":None,"source_hash":"","initial_text":"",
                           "identity_quote":"","blocked_growth_terms":[]},c["at"])
    return plan.finish(), {}


def _activate(s,c,p,snap):
    from persona_memory.policy.api import score
    from persona_memory.persona.api import publish_profile
    from .jobs import initial_evidence
    pending = snap["policies"].get("pending",{})
    if pending.get("status") != "pending":
        return None, {}
    version = pending["policy_version"]
    initial = initial_evidence(s,c)
    if not initial or initial["ref"] != pending.get("initial",{}).get("initial_ref"):
        return None, {}
    snap["evidence"][initial["ref"]] = initial
    for m in s.store.for_rescore(c,version):
        if not (m.get("user_record") or m.get("assistant_record")):
            snap["memories"][m["memory_id"]] = m
    recalc = {}
    for key,row in snap["memories"].items():
        m = {**row,"trait_matches":{k:v for k,v in row["trait_matches"].items()
                                     if k in pending["directions"]}}
        recalc[key] = {**m,"score":score(m,pending,c["at"])}
    snap["recalculation"] = {"complete":True,"expected_epoch":snap["epoch"],
                             "policy_version":version,"rows":recalc}
    cs = publish_profile({"profile_kind":"activate_policy","version":version,
                          "op_id":stable_id("activate",version,snap["epoch"]),
                          "expected_epoch":snap["epoch"]},[],snap)
    return cs, {}


def _rollback(s,c,p,snap):
    from persona_memory.persona.api import publish_profile
    cs = publish_profile({"profile_kind":"rollback","version":p.get("version"),
                         "expected_epoch":snap["epoch"],"op_id":p["op_id"]},[],snap)
    return cs, {}


def _capacity(s,c,p,snap):
    from persona_memory.consolidation.graylist import expired
    from persona_memory.policy.api import plan_archive, score
    from persona_memory.persona.api import plan_action
    from persona_memory.workspaces.layout import relative_path
    policy = snap["policy"]
    old_pressure = snap["batches"].get("capacity",{})
    # Capacity is per role. Foreground snapshots intentionally omit other users' attachments.
    rows = list(s.store.records(c,"memories",curated=True).values()) if c.get("origin")=="worker" else list(snap["memories"].values())
    with s.lock:
        in_use = {item["memory_id"] for (role,_,_),state in s.events.items()
                  if role==c["role_id"] and not state.get("finished") for item in state["seen"]}
    correcting = {key for q in snap["clarifications"].values() if q.get("requested_action")=="correct"
                  and q.get("status") in ("pending","asked") and instant(q["expires_at"])>instant(c["at"])
                  for key in q.get("candidate_revisions",{})}
    scored_rows = [{**m,"in_use":m["memory_id"] in in_use,
                    "being_corrected":m["memory_id"] in correcting} for m in rows]
    plan = plan_archive(scored_rows,policy,c["at"],old_pressure.get("pressure_state",old_pressure.get("pressure_pending",False)))
    moving = set(plan["move_ids"])
    changes, exports = [], []
    for m in rows:
        key = m["memory_id"]
        ttl_due = expired(m, c["at"])
        if ttl_due:
            m = {**m, "graylist":{**m["graylist"], "state":"expired", "updated_at":c["at"], "reason":"ttl_expired"}}
        if (key not in moving and m.get("attachment") and
                m["attachment"].get("source_user")!=c.get("user_id","local-user")):
            continue
        scored = score(m,policy,c["at"])
        if not scored.get("current") and not ttl_due:
            continue
        prev = m.get("score",{})
        if not ttl_due and key not in moving and all(prev.get(k) == scored[k] for k in ("tier","archive_candidate")):
            continue
        row = {**m,"score":scored,"score_as_of":c["at"]}
        if key in moving:
            old = relative_path("memory",key,m)
            row.update(storage="archived",archived_at=c["at"],archive_reason="容量整理",
                       original_relative_path=old)
            mig = stable_id("move",key,m["revision"])
            changes.append(change("migrations",mig,{"memory_id":key,"at":c["at"],"old_relative_path":old,
                                  "new_relative_path":relative_path("memory",key,row),"reason":"容量整理"}))
            exports.append({"object_kind":"migration","object_id":mig})
        changes.append(change("memories",key,row))
        exports.append({"object_kind":"memory","object_id":key})
    pressure = {k:plan[k] for k in ("pressure_pending","pressure_state","next_check_at") if k in plan}
    if any(old_pressure.get(k) != v for k,v in pressure.items()):
        changes.append(change("batches","capacity",pressure))
    for key,row in snap["clarifications"].items():
        if row.get("status") in ("asked","pending") and instant(row["expires_at"]) <= instant(c["at"]):
            decision = plan_action({"action":"clarification_expire","op_id":"expire-"+key,
                                    "question_ref":key},snap,c["at"])
            if decision["changeset"]:
                changes.extend(decision["changeset"]["changes"])
                exports.extend(decision["changeset"]["export_keys"])
    result = {"moved":len(moving), "pressure_pending":plan["pressure_pending"],
              "next_check_at":plan.get("next_check_at")}
    cs = {"op_id":stable_id("maintenance",snap["epoch"],c["at"]),"expected_epoch":snap["epoch"],
          "changes":changes,"export_keys":exports} if changes else None
    return cs,result


def _stage(s,c,p,name,build,snap):
    """Commit a stage and its counts together; only subsequent stages need a fresh snapshot."""
    op = p.get("op_id")
    key = stable_id("maintenance-step",op,name) if op else None
    if key:
        prior = s.store.rpc_receipt(c,key,c["request_hash"])
        if prior:
            return prior
    changeset,result = build(s,c,p,snap)
    if not changeset and (not key or name == "identity"):
        return {"export_job_ids":[],"rpc_result":result}
    cs = dict(changeset or {"changes":[],"expected_epoch":snap["epoch"]})
    cs.update(request_hash=c["request_hash"],rpc_result=result)
    if key:
        cs["op_id"] = key
    try:
        return s.store.commit(c,cs)
    except ValueError as exc:
        # Two service instances may race to perform the same stage.
        if key and getattr(exc,"code",None)=="conflict":
            prior = s.store.rpc_receipt(c,key,c["request_hash"])
            if prior:
                return prior
        raise


def run(s,c,p):
    from .conversation import profile_snapshot
    from .inner_life import refresh_saved
    op = p.get("op_id")
    rollback = p.get("reason")=="rollback_profile"
    if rollback:
        require(op, "回滚操作需要 op_id")
    jobs = set()
    if op:
        reservation = s.store.reserve_maintenance(c,op,c["request_hash"])
        if not reservation.get("in_progress"):
            refresh_saved(s,c["role_id"])
            return dict(reservation["rpc_result"])
        jobs.update(reservation["initial_exports"])
    if p.get("reason") == "clear_initial":
        stages = [("clear-initial",_clear_initial)]
    elif p.get("reason") == "repair_identity":
        stages = [("identity",_repair_identity)]
    else:
        stages = [("activate",_activate)]
        if rollback:
            stages.append(("rollback",_rollback))
        stages.extend([("identity",_repair_identity), ("capacity",_capacity)])
    snap = profile_snapshot(s,c,s.snapshot(c))
    for name,build in stages:
        receipt = _stage(s,c,p,name,build,snap)
        jobs.update(receipt["export_job_ids"])
        if name != "capacity" and receipt.get("revisions"):
            snap = profile_snapshot(s,c,s.snapshot(c))
    if s.retrieval_arm=="hybrid":
        s.embedding.backfill(s.store,c,batch_size=8,max_docs=32)
    result = dict(receipt["rpc_result"])
    if not op:
        return {**result,"published":s.export(c["role_id"])}
    # Count this operation's fixed queue, including work already acknowledged before a crash.
    if jobs.intersection(s.store.unfinished_exports(c["role_id"])):
        s.export(c["role_id"])
        require(not jobs.intersection(s.store.unfinished_exports(c["role_id"])),
                "文件任务仍在发布，可稍后重试", "unavailable")
    else:
        refresh_saved(s,c["role_id"])
    result["published"] = len(jobs)
    return s.commit(c,op,s.snapshot(c),[],result=result)
