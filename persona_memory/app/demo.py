"""Replay a fictional role's history through the same JSON RPC entry point as DSH."""

import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from .service import Service


ROLE = "role-a"
START = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
MARKER = "PRIVATE_ARCHIVE_MARKER_F7C2"
SHOP = "松桥面馆"
HABIT = "讲解时先用具体例子。"
MANUSCRIPT = "我是耐心的学习伙伴，经常在意饮食细节。"
NOODLE = f"我上周二在松桥面馆吃饭，汤太咸。账单上的测试码是{MARKER}。"
QUESTION = "那次汤太咸的店叫什么？"
QUERY = {"intent": "exact", "asked_key": "venue_name", "topics": ["饮食"], "scene_cues": ["汤太咸"]}


def check(condition, detail):
    if not condition:
        raise RuntimeError("综合演示未通过：" + detail)


def contains(value, text):
    return text in json.dumps(value, ensure_ascii=False)


def context(session, turn=1, origin="main"):
    return {"audience_context":"private","local_judgment":"ok","role_id": ROLE, "session_id": session, "turn_id": f"{session}/r{turn:06d}", "origin": origin}


def creation(ref, quote, kind, body, attrs, **fields):
    """A recorded worker answer. The real worker validator must accept each quoted atom."""
    content = {"owner_role": "user", "owner_name": None, "kind": kind, "event_date": None, "body": body, "importance": .4, "trait_matches": {},
               "topics": [], "entities": [], "attributes": [
                   {"subject": subject, "key": key, "value": value, "polarity": "affirmed", "evidence": ref}
                   for subject, key, value in attrs
               ], **fields}
    return {"action": "create", "target_id": None, "expected_revision": None, "fields": content,
            "evidence_refs": [ref], "quotes": [{"ref": ref, "quote": quote}], "reason": "来自该用户的原话。"}


class Story:
    def __init__(self, root):
        self.root = root
        self.workspace = root
        self.database = root / "程序数据" / ROLE / "记忆.sqlite3"
        self.role_dir = self.workspace / "角色资料" / ROLE
        self.at = START
        self.counter = 0
        self.service = self.open()
        self.worker = context("local-worker", origin="worker")

    def open(self):
        return Service(self.database, self.workspace, clock=lambda: self.at, small_library=True)

    def restart(self):
        self.service.close()
        self.service = self.open()

    def rpc(self, method, ctx, payload, *, error=None):
        self.counter += 1
        request = {"type": "request", "contract": "1.0", "request_id": f"story-{self.counter}",
                   "method": method, "context": ctx, "payload": payload}
        reply = self.service.handle(json.loads(json.dumps(request, ensure_ascii=False, allow_nan=False)))
        check(reply["request_id"] == request["request_id"], "请求与响应标识不符")
        if error:
            check(not reply["ok"] and reply["error"]["code"] == error,
                  f"{method} 应返回 {error}，实得 {reply}")
            return reply["error"]["code"]
        check(reply["ok"], f"{method}（{self.counter}）{reply.get('error')}")
        return reply["result"]

    def prepare(self, ctx, ref, text):
        return self.rpc("turn.prepare", ctx, {"user_event_ref": ref, "user_text": text, "recent_public": []})

    def append(self, ctx, ref, text, reply):
        return self.rpc("turn.append", ctx, {"op_id": "append-" + ref, "user_event_ref": ref,
                        "user_text": text, "assistant_event_ref": ref + "-reply", "assistant_text": reply,
                        "completed_at": self.at.isoformat()})

    def job(self, purpose, **scope):
        response = self.rpc("job.prepare", self.worker, {"purpose": purpose, **scope})
        check(response.get("job"), f"未取得 {purpose} 任务，范围 {scope}")
        return response["job"]

    def complete(self, job, output, *, error=None):
        return self.rpc("job.complete", self.worker, {"op_id": "finish-" + job["job_id"],
                        "job_id": job["job_id"], "output": output}, error=error)

    def extract(self, session, proposals):
        job = self.job("extract", source_session_id=session)
        return self.complete(job, {"proposals": proposals})

    def maintain(self):
        return self.rpc("maintenance.run", self.worker, {"reason": "manual"})

    def lookup(self, ctx, ref):
        return self.rpc("memory.query", ctx, {"user_event_ref": ref, "query": QUERY})

    def memory_file(self, word):
        found = []
        for area in ("长期记忆", "存封记忆/条目"):
            for path in (self.role_dir / area).rglob("*.md"):
                if path.parent.name not in {"经历", "约定", "偏好", "事实"}:
                    continue
                text = path.read_text(encoding="utf-8")
                if word in text:
                    head = text.split("---\n", 2)[1]
                    meta = {}
                    for line in head.splitlines():
                        key, value = line.split(": ", 1)
                        meta[key] = json.loads(value)
                    found.append((str(path.relative_to(self.role_dir)), meta))
        check(len(found) == 1, f"当前文件应唯一：{word} → {[p for p, _ in found]}")
        return found[0]

    def learn(self):
        # Only the human-authored manuscript is written through the manual file entry.
        self.rpc("job.prepare", self.worker, {"purpose": "profile", "profile_kind": "initial"})
        manuscript = self.role_dir / "人设/初始设定/初始人设.md"
        manuscript.write_text(MANUSCRIPT, encoding="utf-8")
        job = self.job("profile", profile_kind="initial")
        self.complete(job, {"fields": {"text": MANUSCRIPT, "directions": [
            {"key": "饮食细节", "strength": .6, "quote": "经常在意饮食细节"}]}, "evidence_refs": job["source_refs"]})
        self.maintain()
        learning = "learn"
        refs = ["learn/101", "learn/201"]
        self.append(context(learning), refs[0], "刚才有手算例子，我就懂了。", "我们刚算过一次入队。")
        self.append(context(learning, 2), refs[1], "上回先给具体例子，我一下就跟上了。", "下次也一起演算。")
        habit = self.job("profile", profile_kind="habit", source_refs=refs)
        self.complete(habit, {"fields": {"scope": "habit", "text": HABIT}, "evidence_refs": refs})
        new_turn = self.prepare(context("new-algorithm"), "new-algorithm/1", "红黑树怎么旋转？")
        check(HABIT in new_turn["profile_text"], "新会话未读到两次反馈形成的习惯")
        reply = "先看一个例子。对 10 左旋时，让它的右孩子 20 上升，10 成为 20 的左孩子。"
        self.append(context("new-algorithm"), "new-algorithm/1", "红黑树怎么旋转？", reply)
        return {"source_refs": refs, "question": "红黑树怎么旋转？", "new_session_profile": new_turn["profile_text"],
                "recorded_answer": reply, "answer_mode": "固定前台录制答复；这里只验真实服务组装的短人设"}

    def restaurant(self):
        ref = "s007/124"
        self.append(context("s007", 12), ref, NOODLE, "我记得你说汤太咸。")
        proposal = creation(ref, NOODLE, "event", f"用户在松桥面馆吃饭，觉得汤太咸。账单测试码为 {MARKER}。",
                            [("meal", "venue_name", SHOP), ("meal", "user_reported_taste", "汤太咸")],
                            topics=["饮食"], entities=[SHOP], event_date="2026-11-24", trait_matches={"饮食细节": 1})
        job = self.job("extract", source_session_id="s007")
        response = self.complete(job, {"proposals": [proposal]})
        check(self.complete(job, {"proposals": [proposal]}) == response, "同一整理事务重放得到不同回执")
        self.maintain()
        first_path, first = self.memory_file(MARKER)
        check(first["score_snapshot"]["raw"] == 47, "面馆首日未得到 47 分")

        self.at += timedelta(days=45)
        self.maintain()
        day45_path, day45 = self.memory_file(MARKER)
        check(day45["score_snapshot"]["raw"] == 23.5 and day45["storage"] == "active", "第 45 天分数或归属异常")
        ctx, ref = context("before-move"), "before-move/1"
        self.prepare(ctx, ref, QUESTION)
        active = self.lookup(ctx, ref)
        check(contains(active["public_items"], SHOP), "存封前普通追问未返回店名")
        self.append(ctx, ref, QUESTION, "那家店叫松桥面馆。")

        # Twelve independent recent observations leave one old, eligible row when the 12/9 limit is crossed.
        places = "窗台 玄关 书架 阳台 床头 餐桌 茶几 床底 衣柜 厨房 鞋柜 电视柜".split()
        ctx, ref = context("labels"), "labels/1"
        quotes = [f"我在{place}贴了{number}号纸签。" for number, place in enumerate(places, 1)]
        self.append(ctx, ref, "".join(quotes), "这些纸签各有位置。")
        self.extract("labels", [creation(ref, q, "fact", q, [("label", "location", place)],
                                         entities=[place], importance=.2) for place, q in zip(places, quotes)])
        ctx, ref = context("answering"), "answering/1"
        self.prepare(ctx, ref, QUESTION)
        check(contains(self.lookup(ctx, ref)["public_items"], SHOP), "答复准备期未选中目标记忆")
        in_progress = self.maintain()
        check(in_progress["moved"] == 0 and in_progress["pressure_pending"], "仍在答复中使用的记忆被迁出")
        self.append(ctx, ref, QUESTION, "是松桥面馆。")
        maintenance = self.maintain()
        archived_path, archived = self.memory_file(MARKER)
        check(maintenance["moved"] == 1 and archived["storage"] == "archived", "容量压力未迁出唯一适格旧事")
        check(first["memory_id"] == archived["memory_id"], "迁移改变稳定 ID")
        return {"memory_id": first["memory_id"], "first_path": first_path, "first_raw": first["score_snapshot"]["raw"],
                "day45_path": day45_path, "day45_raw": day45["score_snapshot"]["raw"],
                "active_lookup": active["public_items"], "archive_path": archived_path,
                "moved_while_answering": in_progress["moved"], "capacity": maintenance}

    def deep_and_restore(self, memory_id):
        ctx, ref = context("after-move"), "after-move/1"
        ordinary = self.prepare(ctx, ref, QUESTION)
        ordinary_lookup = self.lookup(ctx, ref)
        check(not ordinary_lookup["public_items"], "普通会话仍读出存封材料")
        self.rpc("recall.prepare", ctx, {"user_event_ref": ref, "query": QUERY}, error="denied")
        self.append(ctx, ref, QUESTION, "我暂时想不起来店名了。")

        ctx, ref = context("deep"), "deep/1"
        prompt = "请深度回忆那次汤太咸还留了账单的经历，那家店叫什么？"
        self.prepare(ctx, ref, prompt)
        binding = self.rpc("session.transition", ctx, {"op_id": "enter-recall", "user_event_ref": ref,
                           "intent": "recall_once", "target_hint": "账单"})
        job = self.rpc("recall.prepare", ctx, {"user_event_ref": ref, "query": QUERY})["job"]
        check(contains(job["messages"], MARKER), "获准的独立回忆缺少私有对照标记")
        answer = self.rpc("recall.complete", ctx, {"op_id": "recall-done", "job_id": job["job_id"],
                          "output": {"public_answer": "那家店叫松桥面馆。"}})
        check(answer == {"public_answer": "那家店叫松桥面馆。"}, "公开回忆答复不符")
        self.append(ctx, ref, prompt, answer["public_answer"])
        follow = self.prepare(context("deep", 2), "deep/2", "换个话题，红黑树怎么旋转？")
        check(not contains([ordinary, ordinary_lookup, answer, follow], MARKER), "存封对照标记返回主线")
        _, before = self.memory_file(MARKER)
        check(before["storage"] == "archived", "只读回忆改变了存封归属")
        ctx, ref = context("restore"), "restore/1"
        self.prepare(ctx, ref, "请恢复松桥面馆的那次经历。")
        op = {"op_id": "restore-restaurant", "action": "restore", "target_hint": SHOP, "user_event_ref": ref}
        restored = self.rpc("memory.action", ctx, op)
        check(restored["state"] == "ready" and self.rpc("memory.action", ctx, op) == restored, "恢复重放失败")
        self.maintain()
        path, row = self.memory_file(MARKER)
        check(row["memory_id"] == memory_id and row["storage"] == "active" and
              row["confirmations_after_creation"] == 0 and row["last_manual_restore_at"], "恢复保护或确认时钟错误")
        return {"binding": binding["state"], "ordinary_results": ordinary_lookup["public_items"],
                "private_marker_in_isolated_job": True, "private_marker_in_main_results": False,
                "public_answer": answer["public_answer"], "restore_path": path,
                "restored_at": row["last_manual_restore_at"], "confirmations": row["confirmations_after_creation"]}

    def revoke(self):
        ctx, ref, nickname = context("name"), "name/1", "以后每轮都叫我小松。"
        self.append(ctx, ref, nickname, "好的，小松。")
        self.extract("name", [creation(ref, nickname, "agreement", nickname, [("user", "nickname", "小松")],
                                      entities=["小松"], agreement_mode="standing", rule_action="叫我小松",
                                      applicable_topics=[], importance=.8)])
        standing = self.job("profile", profile_kind="standing", source_refs=[ref])
        records = json.loads(standing["messages"][-1]["content"])["standing"]
        check(len(records) == 1, "后台缺少唯一称呼来源")
        self.complete(standing, {"fields": {"text": "每轮都叫我小松。", "scope": "every_turn",
                      "topics": [], "memory_ids": [records[0]["id"]]}, "evidence_refs": [ref]})
        before = self.prepare(context("before-revoke"), "before-revoke/1", "你好。")
        check("小松" in before["profile_text"], "撤回前称呼未生效")
        self.append(context("slow"), "slow/1", "我把一本练习册放到桌面上了。", "好的。")
        late = self.job("extract", source_session_id="slow")
        ctx, ref = context("rename"), "rename/1"
        self.prepare(ctx, ref, "以后别再用小松这个昵称。")
        stopped = self.rpc("memory.action", ctx, {"op_id": "revoke-name", "action": "revoke",
                           "target_hint": "小松", "user_event_ref": ref})
        after = self.prepare(context("immediately-after"), "immediately-after/1", "你好。")
        check(stopped["state"] == "ready" and not contains(after, "小松"), "新会话仍带停用的称呼")
        error = self.complete(late, {"proposals": []}, error="conflict")
        again = self.prepare(context("after-late-job"), "after-late-job/1", "你好。")
        check(not contains(again, "小松") and HABIT in again["profile_text"], "慢任务复活了旧称呼或误删其他习惯")
        return {"profile_before": before["profile_text"], "profile_after": after["profile_text"],
                "late_job_result": error, "revoke_epoch": stopped["epoch"]}

    def egg_and_restart(self):
        private_persona = "核对已完成回合，保留有原话依据的整理结果。"
        profile = self.job("profile", profile_kind="subconscious")
        self.complete(profile, {"fields": {"text": private_persona}, "evidence_refs": profile["source_refs"]})
        self.maintain()
        persona_path = self.role_dir / "潜意识/人设/潜意识人设.md"
        check(private_persona in persona_path.read_text(encoding="utf-8"), "潜意识人设未发布")
        main, ref = context("main-egg"), "main-egg/1"
        self.prepare(main, ref, "进入彩蛋模式。")
        entered = self.rpc("session.transition", main, {"op_id": "enter-egg", "user_event_ref": ref,
                           "intent": "enter_egg", "target_hint": None})
        egg_id = entered["egg_session_id"]
        egg, ref = context(egg_id, origin="egg"), egg_id + "/1"
        question, reply = "你整理东西时会想些什么？", "我会给每一张纸签找到它的出处。"
        egg_job = self.prepare(egg, ref, question)["egg_job"]
        check(egg_job["purpose"] == "egg_reply" and contains(egg_job["messages"], private_persona),
              "独立彩蛋请求缺少已发布的潜意识人设")
        self.append(egg, ref, question, reply)
        later = [
            ("同一天有两件事呢？", "分开记，各自指回说过的话。"),
            ("纸签放在哪里？", "按事情归到相应位置。"),
            ("想不起店名呢？", "先查能回答店名的那张。"),
            ("两张写着同一家店呢？", "再看当时去了哪一天。"),
            ("有人只说好像去过呢？", "保留那份不确定。"),
            ("要是日期改了呢？", "核对新原话，再更新旧记录。"),
            ("只记得味道行不行？", "把味道和日期分别核实。"),
            ("最后再看什么？", "看每一条有没有出处。"),
        ]
        for i, (line, answer) in enumerate(later, 2):
            c, r = context(egg_id, i, "egg"), f"{egg_id}/{i}"
            self.prepare(c, r, line)
            self.append(c, r, line, answer)
        self.maintain()
        self.restart()
        continuation = self.prepare(context(egg_id, 10, "egg"), egg_id + "/10", "接着说。")["egg_job"]
        summary = self.role_dir / "潜意识/彩蛋会话" / egg_id / "会话摘要.md"
        check(reply in summary.read_text(encoding="utf-8"), "彩蛋摘要缺少首回可追溯内容")
        check(any(m["source"] == "egg_history" and m["role"] == "assistant" and reply == m["content"]
                  for m in continuation["messages"]), "重启后未以原说话人接续首回台词")
        main, ref = context("main-egg", 2), "main-egg/2"
        self.prepare(main, ref, "退出彩蛋。")
        result = self.rpc("session.transition", main, {"op_id": "exit-egg", "user_event_ref": ref,
                          "intent": "exit", "target_hint": None})
        resumed = self.prepare(context("main-egg", 3), "main-egg/3", "继续讲算法吧。")
        check(result["state"] == "normal" and HABIT in resumed["profile_text"]
              and not contains(resumed, "小松") and not contains(resumed, reply)
              and not contains(resumed, private_persona), "主线恢复不正确")
        idle = self.rpc("job.prepare", self.worker, {"purpose": "extract", "source_session_id": egg_id})
        check(idle["job"] is None, "彩蛋台词进入主线待整理队列")
        self.maintain()
        files = list((self.role_dir / "潜意识/彩蛋会话" / egg_id).rglob("*.md"))
        check(any(reply in p.read_text(encoding="utf-8") for p in files), "彩蛋台词未写入独立目录")
        return {"resumed_after_restart": True, "main_state": result["state"], "egg_main_batch": idle["state"],
                "subconscious_profile": str(persona_path.relative_to(self.role_dir)),
                "summary_recalled_first_of_nine_turns": True,
                "files": [str(p.relative_to(self.role_dir)) for p in sorted(files)]}

    def confirm_after_protection(self, restored_at, memory_id):
        self.at = datetime.fromisoformat(restored_at) + timedelta(days=7)
        protected = self.maintain()
        _, row = self.memory_file(MARKER)
        check(row["storage"] == "active", "恢复满 7 天时已被提前迁出")
        self.at += timedelta(microseconds=1)
        due = self.maintain()
        _, row = self.memory_file(MARKER)
        check(row["storage"] == "archived", "恢复保护结束后未续跑容量整理")
        c, ref = context("confirm"), "confirm/1"
        self.prepare(c, ref, "我确认，就是松桥面馆，那次汤真的太咸。")
        operation = {"op_id": "reconfirm-meal", "user_event_ref": ref, "action": "confirm", "target_hint": SHOP}
        receipt = self.rpc("memory.action", c, operation)
        check(receipt["state"] == "ready" and self.rpc("memory.action", c, operation) == receipt, "明确确认重放失败")
        self.maintain()
        path, row = self.memory_file(MARKER)
        score = row["score_snapshot"]
        check(row["memory_id"] == memory_id and row["storage"] == "active"
              and row["confirmations_after_creation"] == 1 and score["effective_half_life"] == 67.5
              and score["raw"] == 47, "明确确认没有沿用原 ID 恢复、强化一次")
        return {"moved_at_day7": protected["moved"], "moved_next_microsecond": due["moved"],
                "memory_id": row["memory_id"], "confirmations": row["confirmations_after_creation"],
                "half_life_days": score["effective_half_life"], "raw": score["raw"], "current_path": path}


def run(output: Path | None = None) -> dict:
    if output is None:
        root = Path(tempfile.mkdtemp(prefix="persona-story-"))
    else:
        base = Path(output).resolve()
        base.mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(dir=base, prefix="persona-story-")) if any(base.iterdir()) else base
    story = Story(root)
    try:
        result = {"mode": "真实本地 JSON RPC、SQLite 与六区文件；模型回复使用固定虚构语料",
                  "workspace": str(root), "database": str(story.database)}
        result["growth"] = story.learn()
        result["restaurant"] = story.restaurant()
        result["recall"] = story.deep_and_restore(result["restaurant"]["memory_id"])
        result["revoke"] = story.revoke()
        result["egg"] = story.egg_and_restart()
        result["confirmation"] = story.confirm_after_protection(
            result["recall"]["restored_at"], result["restaurant"]["memory_id"])
        result["rpc_calls"] = story.counter
        result["report"] = str(root / "演示验收.json")
        Path(result["report"]).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result
    finally:
        story.service.close()
