"""Expand attachment lifecycle changes inside the store's existing write transaction."""
from ..app.common import stable_id
from .common import require


def expand(store,db,ctx,changes,exports):
    items={(i["collection"],i["key"]):dict(i) for i in changes}
    require(len(items)==len(changes),"事务中存在重复写键")
    role=ctx["role_id"]
    def update(key,values,owner):
        record=store._current(db,role,"memories",key)
        require(record and record.get("attachment",{}).get("source_user")==owner,"附件分组归属不符","denied")
        edit=items.get(("memories",key),{})
        items["memories",key]={**edit,"collection":"memories","key":key,
                              "operation":edit.get("operation","upsert"),
                              "value":{**record,**edit.get("value",{}),**values}}
        target={"object_kind":"memory","object_id":key}
        if target not in exports:
            exports.append(target)

    def family(target,*,capacity_archive=False):
        if not target.startswith("media-"):
            return None, ()
        row=store._current(db,role,"memories",target)
        if not row or not row.get("attachment"):
            return None, ()
        require(capacity_archive or row["attachment"].get("source_user")==ctx.get("user_id","local-user"),
                "无权修改这份附件","denied")
        parent=row if not row.get("parent_id") else store._current(db,role,"memories",row["parent_id"])
        if parent is None:
            return row,(target,)
        return row,(parent["memory_id"],*parent.get("chunk_ids",()))

    def capacity_move(item,previous,value):
        if (ctx.get("origin")!="worker" or item["operation"]!="upsert" or
                previous.get("storage")!="active" or value.get("storage")!="archived" or
                previous.get("status")!="current" or value.get("status",previous["status"])!="current"):
            return False
        # A capacity move has a migration receipt in the same transaction, produced
        # by maintenance._capacity for this exact revision. The incoming record is a full row.
        key=item["key"]
        migration=items.get(("migrations",stable_id("move",key,previous["revision"])),{}).get("value",{})
        allowed={"storage","archived_at","archive_reason","original_relative_path","archive_month","score","score_as_of"}
        unchanged=all(previous.get(field)==value.get(field) for field in (previous.keys()|value.keys())-allowed)
        return (unchanged and value.get("archive_reason")=="容量整理" and migration.get("reason")=="容量整理" and
                migration.get("memory_id")==key and migration.get("at")==value.get("archived_at")==ctx.get("at"))

    for item in changes:
        value=item.get("value",{})
        if item["collection"]=="feedback" and ("wrong" in value or "mute" in value):
            row,keys=family(value.get("target",""))
            if row is None:
                continue
            user=value["user_id"]
            require(user==row["attachment"]["source_user"],"反馈归属不符","denied")
            before=store._current(db,role,"feedback",item["key"]) or {}
            flags=[f for f in ("wrong","mute") if bool(value.get(f))!=bool(before.get(f))]
            for k in keys:
                fk=stable_id("feedback",user,k)
                sibling=store._current(db,role,"feedback",fk) or {}
                current={**sibling,"user_id":user,"target":k}
                for flag in flags:
                    desired=bool(value[flag])
                    if bool(current.get(flag))!=desired:
                        current[flag]=desired
                        current[flag+"_version"]=sibling.get(flag+"_version",0)+1
                if k==value["target"]:
                    current=value
                elif flags:
                    items["feedback",fk]={"collection":"feedback","key":fk,"operation":"upsert","value":current}
                if flags:
                    update(k,{"attachment_hidden":bool(current.get("mute") or current.get("wrong"))},user)
        elif item["collection"]=="memories" and item["key"].startswith("media-"):
            previous=store._current(db,role,"memories",item["key"])
            if not previous or not previous.get("attachment"):
                continue
            state={f:value.get(f,previous.get(f)) for f in ("status","storage")}
            if item["operation"]=="retire":
                state["status"]="revoked"
            owner=previous["attachment"].get("source_user")
            foreign=owner!=ctx.get("user_id","local-user")
            permitted=foreign and capacity_move(item,previous,value)
            require(not foreign or permitted,"无权修改这份附件","denied")
            if all(previous.get(f)==v for f,v in state.items()):
                continue
            _,keys=family(item["key"],capacity_archive=permitted)
            state.update({f:value[f] for f in ("archived_at","archive_month","last_manual_restore_at") if f in value})
            for k in keys:
                update(k,state,owner)
    return list(items.values())
