"""Create and validate independent synthetic episodes before any score is produced."""
from datetime import datetime, timedelta
from itertools import combinations
from random import Random
import re
from secrets import randbits


SPLITS = {"train": (140, "2027-02-01"), "val": (30, "2027-10-01"), "test": (30, "2028-03-01")}
NAMES = ("星榭", "迴霜", "月棠", "雾炉", "鲸帆", "晨桉", "云栗", "泊灯",
         "砚丘", "石鹭", "果岬", "禾汀", "栖鸢", "橙渚", "苔隙", "烟岛")
OBJECTS = ("琴社", "陶窑", "钟房", "绳站", "花圃", "邮亭", "修屋", "货棚",
           "染坊", "茶寮", "织舍", "书库", "音室", "展棚", "小站", "粮仓")
FIELDS = ("取件编号", "调拨代号", "参展号码", "领用编码", "复检编号", "排练代号")
PHRASINGS = ("{name}{when}的{field}是什么？", "告诉我{name}{when}的{field}是多少。",
             "{name}{when}的{field}来着？", "请问{name}{when}的{field}是哪个？")
TRAITS = (
    ("饮食", "端上桌的东西一齁，我就容易没胃口", "清淡", "蒸蛋配白粥"),
    ("自然观察", "听见芦苇里起声就急着往前", "观鸟", "站在棚后先听"),
    ("算法与数据结构", "面对一页符号容易卡住", "算法", "拿四张卡片逐步演示"),
)
PARAPHRASES = (
    ("我讲解路线时总忘记转折。把每个岔路画成一张卡，我才顺利讲完。", "岔路画成一张卡",
     "向人交代怎么走，脑子里又漏掉拐弯处了。以前什么做法对我有效？"),
    ("我试穿靴子时老是不敢说夹脚。先问能不能换码再试，我就愿意开口。", "先问能不能换码再试",
     "店员一直看着我，我不好意思说鞋小。那回哪个办法让我敢提意见？"),
    ("我交收瓶子时怕对方没看明白。每只瓶上系一股不同颜色的绳，交接就顺畅。", "不同颜色的绳",
     "要把几件相似的东西给别人，经常分不清。以前哪招管用？"),
    ("远远看到工位堆着十几个样本，我一时拿不定主意。先排掉不可水洗的三个，我才挑下来。", "先排掉不可水洗的三个",
     "台面上款式太多，让我选一个合适的，类似时候上回怎么起步的？"),
    ("我跟着节拍器数换气会越来越紧张。后来我改用手指轻点肩膀，唱完了一小段。", "改用手指轻点肩膀",
     "提示声音一响，练发声的我就忘了吸气。以前有什么办法较适合我？"),
    ("我发邮件怕话太重。先把每个动词换成中性的，再交给同伴看。", "把每个动词换成中性的",
     "要写信纠正别人，担心让人听着像指责。曾试过什么处理？"),
    ("找舞台上的工具时经常眼花。我把轮廓用粉笔描在地上，少一件就特别显眼。", "把轮廓用粉笔描在地上",
     "散场收装备，怎么尽快发现少了哪个？我上回用过什么好方法？"),
    ("我带路会紧盯地图忘记身后的同伴。记好三处等人的树荫，整队终于没走散。", "记好三处等人的树荫",
     "和人结伴步行，有经验的人走快了，后面容易掉队。之前哪个办法对我有效？"),
    ("码箱时邻桌听不清口头数字。我举起对应的带孔木牌，双方很快对上。", "举起对应的带孔木牌",
     "仓房有回太吵，交接数量全靠喊太容易错。那次怎么把数字传明白？"),
    ("我常在折纸第一步摆错正反。先给朝上的一面贴一粒圆点，试了几次就不犯错。", "先给朝上的一面贴一粒圆点",
     "摆弄双面纸样时老把面弄反。哪种记法之前帮我分清了？"),
    ("讲手工课时只看成品照片会漏步骤。把半成品按进度实物摆开，学生就能跟上。", "把半成品按进度实物摆开",
     "要展示一件东西的制作过程，听的人总搞丢中间环节。以前怎样介绍比较顺？"),
    ("守摊时总看错换岗名单。给当班人名夹一只亮黄色夹子，结果一天都没误过。", "给当班人名夹一只亮黄色夹子",
     "轮班表上几行字太挤，我怕认错现在值班的人。此前哪一招有用？"),
    ("我开录音前忘记提醒有人咳嗽。改为倒数用手势，屋里安静下来才按键。", "改为倒数用手势",
     "拍摄开始以前，如何不靠大声开口就让周围人做好准备？我曾经怎么做？"),
    ("过去试听器材常记不准哪个先响。我每听完一遍就把那次用的插头装进编号信封。", "把那次用的插头装进编号信封",
     "几段声音放完，哪个接线方式对上哪段已经记混。之前用过什么办法？"),
    ("我处理补交的纸名单时怕旧表被替换。把新增那一栏单独印在灰纸上，合并时保留两张。", "把新增那一栏单独印在灰纸上",
     "要在已经发布的版本上补人，还想留痕。以前采用哪种做法？"),
    ("我刚接手植物棚时容易忘哪一盆浇过水。每完成一盆就把对应竹签倒插进泥里。", "把对应竹签倒插进泥里",
     "给一长排绿植补水，怕有的重复浇两遍。原来怎么防漏来着？"),
    ("修纸伞时每块布的长度都差一点。测完就拿打结的线头圈住原来那块布，后来没有混。", "拿打结的线头圈住原来那块布",
     "改造旧物，要把几片相似的料按尺寸送回原位。以前哪种记号让我没出错？"),
)
NOVEL_PARAPHRASES = (
    ("稿纸放满桌面时我反而找不着开头。只留下写了第一句的那张，接着就写下去了。", "只留下写了第一句的那张",
     "草稿太多，坐下就不知从哪儿起笔。以前有什么做法解围？"),
    ("彩排前我老惦记没人翻页。让同伴在每页下方点一个红点，合练很顺利。", "每页下方点一个红点",
     "对戏时担心错过接词的时机。以前怎么做能避免慌乱？"),
    ("拐角的台阶太滑。我从行李里拿出带齿的橡胶垫才敢走过去。", "带齿的橡胶垫",
     "要经过一段容易摔倒的路。我之前用过什么办法才稳当？"),
    ("遇到逆光我总读不清水面刻度。拿深色手套挡在眼睛上方，终于辨出了数字。", "拿深色手套挡在眼睛上方",
     "想看清被太阳晃到的细线，上一次我是怎么处理反光的？"),
    ("新来的师傅不清楚铜屑倒哪儿。我把回收口画成一个醒目的对角箭头，后来没人倒错。", "把回收口画成一个醒目的对角箭头",
     "怎样让第一次来的人把碎料扔进该进的桶？之前是怎么指路的？"),
    ("换不同大小的筛盘时我老把环装反。把配对的零件放进成套的方格盒里，拆开也不会丢顺序。", "把配对的零件放进成套的方格盒里",
     "拆好几组长得像的部件，回装时怕接错。以前有什么归置办法有效？"),
)
QUOTES = ("绳结要留一指宽", "把蜡印留在背面", "竹片朝北摆", "抬上架前先遮住蓝角",
          "排签先翻到第七页", "鼓槌放到布套外", "冷却时盖半扇窗", "要等背面的潮痕退净",
          "不要合上纸夹", "沿短边贴一条铜箔", "先数三次白灯", "把木楔留在篮底")
NOISE = ("检查日程已经贴在门背后", "柜里留了两条尚未使用的布带", "地上划了收工的停放线",
         "入口旁的木勺换成了长柄", "写好后把便签收进浅盘", "搬运工把空框推到了楼梯口",
         "窗边有两把空椅子", "钥匙盒上的纸签破了一个角")


class Episode:
    def __init__(self, index, at, rng, novel=False):
        self.rng = rng
        self.novel = novel
        self.at = at
        self.code = iter(rng.sample(range(1000, 10000), 16))
        ident = f"R{index:03}"
        self.input = {"id": ident, "at": at.isoformat(), "project": ident + "-a",
                      "session": ident + "-here", "mode": "lookup", "memories": []}
        self.label = {"id": ident, "relevant": {}, "muted": [], "expected_scope": None}

    def phrase(self, name, when, field):
        if self.novel:
            forms = ("还记得{name}{when}的{field}是多少？", "请告诉我{name}{when}的{field}是什么。",
                     "{name}的{field}{when}是多少？")
        else:
            forms = PHRASINGS
        return self.rng.choice(forms).format(name=name, when=when, field=field)

    def memory(self, body, *, entity=None, field=None, value=None, quote=None, topic=None,
               days=3, scope="cross_project", importance=.6, kind="fact", muted=False, status="current"):
        ident = self.input["id"]
        mid = f"{ident}-m{len(self.input['memories'])+1:02}"
        project, session, project_name = {
            "same_session": (ident+"-a", self.input["session"], "排程室"),
            "same_project": (ident+"-a", ident+"-earlier", "排程室"),
            "cross_project": (ident+"-b", ident+"-across", "交接处"),
        }[scope]
        row = {"id": mid, "at": (self.at - timedelta(days=days)).isoformat(),
               "project": project, "project_name": project_name, "session": session,
               "source_text": quote or body, "body": body, "speaker": "user",
               "entities": [entity] if entity else [], "topics": [topic] if topic else [],
               "kind": kind, "importance": importance, "state": status,
               "trait_matches": {"细节": self.rng.choice((0, .5, 1)), "场景": self.rng.choice((0, .5, 1))},
               "fields": [{"subject": entity, "key": field, "value": value}] if field else [],
               "muted": muted}
        self.input["memories"].append(row)
        if muted:
            self.label["muted"].append(mid)
        return mid

    def named(self, name, when, field, **options):
        value = str(next(self.code))
        body = f"{name}{when}{field}是 {value}。"
        return self.memory(body, entity=name, field=field, value=value, **options), value

    def relevant(self, mid, *atoms, grade=2):
        self.label["relevant"][mid] = {"grade": grade, "must_show": list(atoms)}

    def finish(self, family, question, name):
        self.input.update(family=family, question=question)
        distractors = self.rng.sample(NOISE, 5)
        for n, text in enumerate(distractors):
            if n == 0:
                text = f"{name}统一换过门牌。{text}"
            self.memory(text+"。", days=2+n*3, importance=(.2,.8,.6,.8,.4)[n])
        self.input["memories"].sort(key=lambda row: (row["at"], row["id"]))
        return self.input, self.label


def format_case(index, at, rng, *, novel=False):
    episode = Episode(index, at, rng, novel)
    group, sequence = (index - 1) % 10, (index - 1) // 10
    head, other = rng.sample(NAMES, 2)
    ending = rng.choice(OBJECTS)
    name = head + ending
    field = rng.choice(FIELDS)
    if group == 0:
        when = "" if sequence % 2 else "这次"
        mid, value = episode.named(name, when, field)
        episode.relevant(mid, value)
        episode.named(other+ending, when, field, scope="same_session", importance=1)
        return episode.finish("全称查字段", episode.phrase(name, when, field), name)
    if group == 1:
        mid, value = episode.named(name, "这次", field)
        episode.relevant(mid, value)
        episode.named(other+rng.choice(tuple(s for s in OBJECTS if s != ending)), "这次", field)
        return episode.finish("跨项目简称", episode.phrase(ending, "这次", field), name)
    if group == 2:
        scopes = ("same_project", "cross_project") if sequence % 2 else ("same_session", "same_project", "cross_project")
        for position, scope in enumerate(scopes):
            mid, value = episode.named(name, "", field, days=68-position*19, scope=scope,
                                       importance=(.4,.6,.8)[position])
            if position == 0:
                episode.relevant(mid, value)
        return episode.finish("同名与来源优先级", episode.phrase(name, "", field), name)
    if group == 3:
        mid, value = episode.named(name, "上次", field, days=69, importance=.4)
        episode.relevant(mid, value)
        episode.named(name, "这次", field, days=2, importance=1, scope="same_session")
        return episode.finish("时间修饰与旧事实", episode.phrase(name, "上次", field), name)
    if group == 4:
        topic, situation, cue, choice = TRAITS[sequence % len(TRAITS)]
        for j, (detail, grade) in enumerate(((choice, 2), ("只记一种可行做法", 2), ("试完再写两句感受", 1))):
            text = f"{name}的{cue}安排。{situation}，答应下次{detail}。"
            mid = episode.memory(text, topic=topic, kind="preference", days=3+j,
                                 entity=name, field="preference", value=detail, importance=.8)
            episode.relevant(mid, detail, grade=grade)
        for j in range(2):
            text = f"{name}的{cue}安排。路况简报与这次怎么选无关。" + NOISE[j] * (8+8*j)
            episode.memory(text+"。", topic=topic, kind="event", days=1+j, importance=1, entity=name)
        question = f"{name}的{cue}怎么安排？想听一个做法，再补充另外两点。"
        return episode.finish("多证据与字节预算", question, name)
    if group == 5:
        body, detail, question = rng.choice(NOVEL_PARAPHRASES) if novel else PARAPHRASES[sequence % len(PARAPHRASES)]
        mid = episode.memory(f"{name}排练笔记。{body}", kind="event", importance=.8)
        episode.relevant(mid, detail)
        episode.memory(f"{name}只是记过手头工作。碰到相似困扰时问过别人，没留下做法。", importance=1)
        return episode.finish("无原词改写", question, name)
    if group == 6:
        episode.named(name, "这次", field)
        episode.named(other+ending, "这次", field, scope="same_project")
        episode.label["expected_scope"] = "clarify"
        return episode.finish("同简称须澄清", episode.phrase(ending, "这次", field), name)
    if group == 7:
        episode.named(name, "这次", field, status="revoked")
        episode.named(name, "上次", field, importance=.8)
        if sequence % 2:
            episode.input["mode"] = "prefetch"
            question = f"给{name}写一句猜天气的谜面，准备贴到公告栏。"
        else:
            question = episode.phrase(name, "下次", field)
        return episode.finish("无依据与闲聊", question, name)
    if group == 8:
        if sequence % 3 == 2:
            episode.input["mode"] = "prefetch"
            episode.memory(f"我在{name}点菜时偏好胡椒蒸藕。", topic="饮食", kind="preference",
                           entity=name, field="preference", value="胡椒蒸藕", muted=True, importance=1)
            question = f"想请你推荐{name}的一道菜品"
        else:
            episode.named(name, "这次", field, muted=True, importance=.8)
            question = episode.phrase(name, "这次", field)
        return episode.finish("静音召回", question, name)

    owner = ("user", "assistant", "third_party")[sequence % 3]
    literal = rng.choice(QUOTES[6:] if novel else QUOTES[:6])
    recount = {
        "user": f"我在{name}亲自交代的原话是「{literal}」。",
        "assistant": f"你在{name}给出的建议原话是「{literal}」，我当时没附和。",
        "third_party": f"我在{name}转述巡检员的原话「{literal}」，这是巡检员的说法。",
    }
    quote = recount[owner]
    # Preserve speaker attribution in the stored body when supported. The other
    # rows exercise selection by entity and avoid making the question self-answering.
    mid = episode.memory(quote, entity=name, topic="自然观察", importance=.8)
    episode.relevant(mid, literal)
    episode.label["voice"] = {"memory_id": mid, "speaker": owner, "quote": literal}
    episode.input["speaker_probe"] = True
    episode.memory(f"{name}的观鸟筹备中，窗外只录到一声脚步。", entity=name, topic="自然观察", importance=.6)
    words = rng.choice(("谁是原发言人", "这句话原先出自谁的口", "这一句的说话人是谁"))
    return episode.finish("原话说话人", f"{name}观鸟筹备中，「{literal}」{words}？", name)


def create():
    # Entropy changes fictional names/values only. Sequence and split boundaries
    # are chosen first and never permuted or searched for favorable scores.
    index = 1
    seen_questions = set()
    for split, (size, start) in SPLITS.items():
        rng = Random(randbits(128))
        anchor = datetime.fromisoformat(start+"T14:00:00+08:00")
        rows, labels = [], []
        for day in range(size):
            for _ in range(64):
                row, label = format_case(index, anchor+timedelta(days=day), rng, novel=split == "test")
                if row["question"] not in seen_questions:
                    seen_questions.add(row["question"])
                    break
            else:
                raise ValueError("不能生成新的独立问句")
            rows.append(row)
            labels.append(label)
            index += 1
        yield split, rows, labels


def membership(rows):
    return [{"id": row["id"], "first_source": min(m["at"] for m in row["memories"]), "query_time": row["at"]}
            for row in rows]


def validate_members(sets):
    ordered = [record for name in SPLITS for record in sets[name]]
    times = [datetime.fromisoformat(r["query_time"]) for r in ordered]
    if [r["id"] for r in ordered] != [f"R{i:03}" for i in range(1, sum(n for n, _ in SPLITS.values())+1)]:
        raise ValueError("题号顺序或范围有误")
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("提问时间必须严格递增")
    for split, (size, _) in SPLITS.items():
        rows = sets[split]
        if len(rows) != size or any(r["first_source"] >= r["query_time"] for r in rows):
            raise ValueError(f"{split} 的大小或来源时间不正确")
    for left, right in zip(SPLITS, tuple(SPLITS)[1:]):
        if sets[left][-1]["query_time"] >= min(r["first_source"] for r in sets[right]):
            raise ValueError(f"{left} / {right} 的故事时间跨界")


def validate_data(rows, labels):
    from retrieve import trigrams

    if len(rows) != len(labels) or len({r["question"] for r in rows}) != len(rows):
        raise ValueError("题目与标签数量不匹配，或同一分段出现重复问题")
    for row, label in zip(rows, labels, strict=True):
        memories = {m["id"]: m for m in row["memories"]}
        if row["id"] != label["id"] or len(memories) != len(row["memories"]):
            raise ValueError("题号或记忆 ID 不一致")
        if any(m["at"] >= row["at"] for m in memories.values()):
            raise ValueError("问题使用了未来来源")
        if set(label["muted"]) != {m["id"] for m in memories.values() if m["muted"]}:
            raise ValueError("静音标注与输入不一致")
        if set(label["relevant"]) & set(label["muted"]) or not set(label["relevant"]) <= memories.keys():
            raise ValueError("相关项违反静音约束或无记录")
        for mid, gold in label["relevant"].items():
            if (gold["grade"] not in (1, 2) or not gold["must_show"] or
                    any(not s or s not in memories[mid]["body"] for s in gold["must_show"])):
                raise ValueError("相关项缺少正文依据")
            if row["family"] == "无原词改写" and set(trigrams(row["question"])) & set(trigrams(memories[mid]["body"])):
                raise ValueError("改写题与目标正文有相同的字面三元组")
        if bool(row.get("speaker_probe")) != ("voice" in label):
            raise ValueError("说话人题缺少独立标注")
        if "voice" in label:
            voice = label["voice"]
            if voice["memory_id"] not in label["relevant"] or voice["speaker"] not in {"user","assistant","third_party"}:
                raise ValueError("说话人标注无对应记录")


def validate_distinct(sets):
    questions = {split: {row["question"] for row in rows} for split, rows in sets.items()}
    if any(questions[a] & questions[b] for a,b in combinations(questions, 2)):
        raise ValueError("分段间有重复问题")
