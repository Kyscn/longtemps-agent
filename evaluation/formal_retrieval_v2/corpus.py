"""Generate isolated, chronological episodes and verify gold data before sealing."""
from collections import Counter
from datetime import datetime, timedelta
import hashlib
from itertools import combinations
from random import Random
import re


SPLITS = {"train": (420, "2030-01-01"), "val": (90, "2031-08-01"), "test": (90, "2032-05-01")}
DEV_SEEDS = {"train": 0x2C35AF47, "val": 0xE2B91C73}
FAMILIES = ("全称查字段", "跨项目简称", "同名与来源优先级", "时间修饰与旧事实", "多证据与字节预算",
            "无原词改写", "同简称须澄清", "无依据与闲聊", "静音召回", "原话说话人")
POSITIVE_FAMILIES = FAMILIES[:6] + FAMILIES[-1:]
MIN_DISTRACTORS, MAX_DISTRACTORS = 40, 60
NOISE_KINDS = ("同实体异字段", "邻近实体同字段", "同义业务细节", "已过期记录", "旧批次事件", "否定记录")
HEADS = "汐岚杏栎棉霞琳秋素桐漆白水赤青梨银珠琥玉夏丹柳南葵榆碧梅鹤"
TAILS = "浦涧泽亭岬城川堤岭湾埠溪港河池津台桥林山垣楼石泉"
SITES = ("排印室", "领料处", "寄修社", "器材库", "样品馆", "制版房", "借阅厅", "工艺馆",
         "制模所", "装帧室", "取样所", "打样间", "陈列所", "寄存处", "备件屋", "检务站")
FIELDS = ("领货编号", "借用编码", "交接代号", "清点编号", "登记号码", "放行代号", "出样编号", "取样号码")
OTHER_FIELDS = ("封袋颜色", "回执页角标", "轮值席位", "登记台位置", "钥匙扣颜色", "箱签图形",
                "传递点名称", "装订线颜色", "设备柜标记", "周转架区域", "验件组名称", "签收处代号")
DETAILS = ("靛蓝", "芦灰", "铜绿", "琥珀", "银杏", "白茶", "木棕", "月白", "雾紫", "绛橙", "石青", "赭红")
STOCK = ("图册", "防潮袋", "样卡", "压条", "挂牌", "纸样", "标签卷", "周转篮", "封签", "校验片", "借阅册", "保护衬")
EVENTS = ("重拍了外包装照片", "更换了存放柜的衬垫", "补印了领货说明", "把空箱移到了走廊另一端",
          "为交班同事画了位置图", "补登了借用时的数量", "将交接单归入纸质档案", "请值班员重盖了日期章",
          "送去重新测量外沿", "从旧展架移到库内", "换掉了卷边的标签", "给外箱加了一层防潮纸")
CONTEXTS = ("晨班", "午间盘点", "周会后", "关门前", "夜班交接", "清场前", "送件时", "入库时")
FORM = ("{name}{when}的{field}是多少？", "请问{name}{when}的{field}是什么？",
        "我想核实{name}{when}的{field}，是多少？", "还记得{name}{when}的{field}吗？")
HELD_FORM = ("请告诉我{name}{when}的{field}是什么。", "{name}{when}的{field}是哪个来着？",
             "核对一下，{name}{when}的{field}是多少？")
# Within a split, each role has its own episode. The semantic problem and technique
# inventories below are also disjoint across splits, even with the place name removed.
SEMANTICS = {
    "train": (
        ("我分装零件常常把个数弄混。放满一层就翻一片木牌，最后一次也没数错。", "翻一片木牌", "分批清点东西怕重复，那回什么招有效？"),
        ("折页对不齐时，我把两角先夹进书脊，压出的线整齐了。", "两角先夹进书脊", "纸张做成册子老歪，上次怎样固定住的？"),
        ("我上台容易漏掉致谢。把感谢对象的座次画成半圈，讲话时就没忘人。", "座次画成半圈", "当众发言要顾到各位帮过忙的朋友，之前怎样避免落下谁？"),
        ("回收绸带时，我先在箱盖摆好长度样段，分起来快多了。", "箱盖摆好长度样段", "要按尺寸整理好多条织物，以前什么办法省劲？"),
        ("我录自然音时很容易碰到收音杆。给手腕扣了一条短环才放稳。", "手腕扣了一条短环", "在户外采声总有晃动杂响，我是怎么解决的？"),
    ),
    "val": (
        ("薄板一打孔就裂。我先在背面垫块软木，后来边缘平整了。", "背面垫块软木", "想在脆片上开眼又怕崩口，以前哪种做法管用？"),
        ("我给人念账单会跳行。沿正在读的那栏推一张黑卡，就没有漏项。", "推一张黑卡", "报数时总从表格里漏过一行，那回怎样改好的？"),
        ("拆雨棚时我记不清支架方向。在朝门的一侧绕了白棉线，装回去就顺了。", "绕了白棉线", "临时设施收起后怕重搭时把前后搞反，上次怎么处理？"),
        ("我教左手写字时演示总是反过来。我和学员并排坐，再带着做就顺利了。", "和学员并排坐", "指导别人模仿手势怕对方弄错左右，之前采用什么办法？"),
        ("擦微小印痕时我使劲过头。每次碰纸前先在布边压一下，力度就合适。", "先在布边压一下", "我修补细线总下手太重，当时用了哪招？"),
    ),
    "test": (
        ("刷背胶时我老漏掉四角。每一面先围一圈再填中间，终于贴得服帖。", "先围一圈再填中间", "想把封皮粘平又担心边缘翘起，以往怎样下手合适？"),
        ("我给孩子演皮影会碰倒道具。把手能伸到的范围用布条围出来，东西就稳了。", "用布条围出来", "演小戏时人一动周围就跟着乱，当时怎样避免带翻物件？"),
        ("我给票根上的章拍照总泛白。拿浅灰纸遮掉头顶那排灯，细字终于清楚。", "浅灰纸遮掉头顶那排灯", "记录印文时镜头老反光，哪件事曾经帮我看清？"),
        ("我打样时经常装错字粒。先读倒影里的首尾两个字，再锁版就好多了。", "读倒影里的首尾两个字", "拼好活字总怕顺序错，曾经用过哪种核对办法？"),
        ("我分拣碎玻璃看不清边界。换用乌黑托盘当底，大小块就一眼分开。", "乌黑托盘当底", "透明零片堆在一起难辨外形，以前怎么做才容易挑？"),
    )}
TRAITS = (
    ("饮食", "午饭清淡口味", ("先留一碗原味汤", "另端一小碟葱花", "热茶留到饭后喝"), "我比较喜欢香辣汤和浓酱"),
    ("自然观察", "观鸟行前准备", ("先画出隐蔽点位", "带两条软布擦镜片", "记下头一声鸣叫"), "我更想绕到坡底拍逆光"),
    ("算法与数据结构", "算法讲解练习", ("从三个节点演示", "每一步都写出队首", "最后手算一遍开销"), "我更习惯从伪代码开始"),
)
LATER_PREFERENCES = {
    "val": (("主食汤分开端", "配菜另外盛一碟", "用黑米饭换掉面条"),
            ("把望远镜带子调短", "先从背阴处看树冠", "把鸟叫的间隔画下来"),
            ("用纸片摆出边权", "先列出可能入队的邻点", "末尾再画回溯路径")),
    "test": (("凉拌菜不加糖", "多留半份热饭", "把芝麻酱单独上"),
             ("从湿地西缘绕进去", "在暗处把镜盖先打开", "回来后把飞行方向标在图上"),
             ("拿空盒区分已访问节点", "把每次松弛写在便签上", "结束时列出未到达的位置")),
}
QUOTES = ("合拢前先垫一角灰毡", "刻痕朝门边放", "第二次响铃后才覆上薄纸", "红签只夹到半页",
          "用短夹固定浅色那面", "将左边的转轮退半圈", "最后一行留出两个空格", "在纸边压一道窄槽",
          "方形标签朝箱外", "把副联沿竖线折起", "将引纸藏在轴的下方", "先从侧墙取下木尺")

# Companion inventory and a plausible intervention which failed. These give
# semantic retrieval a hard within-activity contrast, including near paraphrases.
EXPERIENCE_CONTEXT = {
    "train": (("零件分装", "计数分隔片", "改按袋子的颜色估数量"),
              ("折页校准", "折线样纸", "只看最外侧的边缘"),
              ("演讲致谢", "致谢名单", "把所有人名顺着背了一遍"),
              ("绸带分拣", "长度量尺", "用手掌直接比长短"),
              ("野外录音", "拾音架", "把握杆处包一层纸巾")),
    "val": (("薄板钻孔", "垫板", "换成更细的钻头"),
            ("读账核对", "核数单", "用铅笔给每行圈个序号"),
            ("棚架复装", "支架", "把所有连接件放进同一个袋子"),
            ("手势教学", "练字卡", "面对面把动作再做三遍"),
            ("修补印痕", "修复笔", "从边上不停来回涂擦")),
    "test": (("封面粘贴", "上胶刷", "从正中向左右抹一遍"),
             ("皮影演出", "操纵杆", "把所有道具排成一排"),
             ("印章记录", "翻拍镜片", "把镜头贴近纸面"),
             ("活字排版", "铅字托盘", "只按字块的高度分组"),
             ("玻璃分选", "透明碎片", "换成白纸作底色")),
}


def prefix_for(index):
    # A bijection over the site-name space; one lexical identity per story.
    n = ((index - 1) * 137) % (len(HEADS) * len(TAILS))
    a, b = divmod(n, len(TAILS))
    return HEADS[a] + TAILS[b]


class Episode:
    def __init__(self, index, at, rng, split):
        self.rng, self.at, self.split = rng, at, split
        self.prefix = prefix_for(index)
        self.ending = rng.choice(SITES)
        self.site = self.prefix + self.ending
        self.neighbour = self.prefix + rng.choice([s for s in SITES if s != self.ending])
        self.field = rng.choice(FIELDS)
        self.code = iter(rng.sample(range(1000, 10000), 100))
        ident = f"H{index:03}"
        self.input = {"id": ident, "at": at.isoformat(), "project": ident + "-a",
                      "session": ident + "-here", "mode": "lookup", "memories": []}
        self.label = {"id": ident, "relevant": {}, "muted": [], "expected_scope": None,
                      "user_fact_forbidden_ids": [], "extra_distractors": {}}
        self.activity = None

    def phrase(self, name, when, field):
        return self.rng.choice(HELD_FORM if self.split == "test" else FORM).format(name=name, when=when, field=field)

    def memory(self, body, *, entity=None, field=None, value=None, topic=None, days=3, scope="cross_project",
               importance=.6, kind="fact", muted=False, status="current", speaker="user", polarity="affirmed",
               expires=False):
        ident = self.input["id"]
        # Stable ID tie breaks must not systematically prefer the gold rows
        # constructed before the added interference. This never changes the split.
        ordinal = len(self.input["memories"]) + 1
        suffix = hashlib.sha256(f"{ident}/{ordinal}".encode()).hexdigest()[:12]
        mid = f"{ident}-{suffix}"
        project, session, project_name = {
            "same_session": (ident+"-a", self.input["session"], "排程室"),
            "same_project": (ident+"-a", ident+"-earlier", "排程室"),
            "cross_project": (ident+"-b", ident+"-across", "交接处"),
        }[scope]
        at = self.at - timedelta(days=days, seconds=1+len(self.input["memories"]))
        row = {"id": mid, "at": at.isoformat(), "project": project, "project_name": project_name,
               "session": session, "source_text": body, "body": body, "speaker": speaker,
               "entities": [entity] if entity else [], "topics": [topic] if topic else [],
               "kind": kind, "importance": importance, "state": status,
               "trait_matches": {"细节": self.rng.choice((0, .5, 1)), "场景": self.rng.choice((0, .5, 1))},
               "fields": [{"subject": entity, "key": field, "value": value, "polarity": polarity}] if field else [],
               "muted": muted}
        if expires:
            row.update(valid_from=at.isoformat(),
                       valid_to=(at + timedelta(days=self.rng.randrange(1, days))).isoformat())
        self.input["memories"].append(row)
        if muted:
            self.label["muted"].append(mid)
        return mid

    def named(self, name, when, field, **options):
        value = str(next(self.code))
        return self.memory(f"{name}{when}{field}是 {value}。", entity=name, field=field, value=value, **options), value

    def relevant(self, mid, *atoms, grade=2):
        self.label["relevant"][mid] = {"grade": grade, "must_show": list(atoms)}

    def congest(self, family, topic):
        # Every type has several distinct facts; no literal answer or indirect
        # recommendation is injected into the truth set through an unlabelled row.
        indices = self.rng.sample(range(len(STOCK)*len(DETAILS)), self.rng.randint(MIN_DISTRACTORS, MAX_DISTRACTORS))
        for i, j in enumerate(indices):
            tag, stock = DETAILS[j // len(STOCK)], STOCK[j % len(STOCK)]
            lot = tag + stock
            category = NOISE_KINDS[i % len(NOISE_KINDS)]
            days = self.rng.randrange(3, 83)
            options = {"entity": self.site, "days": days, "topic": topic, "importance": self.rng.choice((.4,.6,.8,1.)),
                       "scope": self.rng.choice(("same_session", "same_project", "cross_project"))}
            related_field = self.rng.choice(OTHER_FIELDS)
            if self.activity:
                activity, material, attempt = self.activity
                lot = f"{tag}签的{material}（{stock}批）"
            if category == "同实体异字段":
                value = tag + self.rng.choice(("方块", "横条", "圆点", "细格"))
                mid = self.memory(f"{self.site}的{lot}，{related_field}定为{value}。", field=related_field,
                                  value=value, **options)
            elif category == "邻近实体同字段":
                options["entity"] = self.neighbour
                code = str(next(self.code))
                mid = self.memory(f"{self.neighbour}的{lot}这次{self.field}是 {code}。", field=self.field,
                                  value=code, **options)
            elif category == "同义业务细节":
                if self.activity:
                    contrast = (f"我试过{attempt}，没有帮我解决问题。",
                                f"旁边的小组试了{attempt}；我没有参加，那组也没报告效果。",
                                f"讨论会上有人提议{attempt}，我的打算还没写在这张单上。")
                    body = f"{self.site}{activity}的{lot}记录。" + contrast[(i//len(NOISE_KINDS)) % len(contrast)]
                else:
                    operation = {"原话说话人":"当时发言的旁听登记", "无依据与闲聊":"公告栏的物资发放日程"}.get(
                        family, "用于收取、交接与领回物品的签收单")
                    body = f"{self.site}{self.rng.choice(CONTEXTS)}整理{lot}；{operation}已交给库管留档。"
                mid = self.memory(body, kind="event", **options)
            elif category == "已过期记录":
                code = str(next(self.code))
                mid = self.memory(f"{self.site}的{lot}曾用{self.field} {code}，仅在当期试行。", field=self.field,
                                  value=code, expires=True, **options)
            elif category == "旧批次事件":
                options["days"] = self.rng.randrange(83, 105)
                mid = self.memory(f"{self.site}上一季交班时，{lot}{self.rng.choice(EVENTS)}。",
                                  kind="event", **options)
            else:
                value = tag + "记号"
                mid = self.memory(f"{self.site}的{lot}没有采用{value}作{related_field}。",
                                  field=related_field, value=value, polarity="denied", **options)
            self.label["extra_distractors"][mid] = category

    def finish(self, family, question, topic=None):
        self.input.update(family=family, question=question)
        self.congest(family, topic)
        self.input["memories"].sort(key=lambda r: (r["at"], r["id"]))
        return self.input, self.label


def format_case(index, at, rng, *, split):
    e = Episode(index, at, rng, split)
    group, sequence = (index - 1) % len(FAMILIES), (index - 1) // len(FAMILIES)
    family = FAMILIES[group]
    name, field = e.site, e.field
    if group == 0:
        when = "" if sequence % 2 else "这次"
        mid, value = e.named(name, when, field)
        e.relevant(mid, value)
        e.named(e.neighbour, when, field, scope="same_session", importance=1)
        return e.finish(family, e.phrase(name, when, field))
    if group == 1:
        mid, value = e.named(name, "这次", field)
        e.relevant(mid, value)
        e.named(e.neighbour, "这次", field)
        return e.finish(family, e.phrase(e.ending, "这次", field))
    if group == 2:
        scopes = ("same_project", "cross_project") if sequence % 2 else ("same_session", "same_project", "cross_project")
        for position, scope in enumerate(scopes):
            mid, value = e.named(name, "", field, days=71-position*19, scope=scope, importance=(.4,.6,.8)[position])
            if position == 0:
                e.relevant(mid, value)
        return e.finish(family, e.phrase(name, "", field))
    if group == 3:
        mid, value = e.named(name, "上次", field, days=72, importance=.4)
        e.relevant(mid, value)
        e.named(name, "这次", field, days=2, importance=1, scope="same_session")
        return e.finish(family, e.phrase(name, "上次", field))
    if group == 4:
        topic, activity, preferences, foil = TRAITS[sequence % len(TRAITS)]
        if split in LATER_PREFERENCES:
            preferences = LATER_PREFERENCES[split][sequence % len(TRAITS)]
        materials = (("午饭回访单","提前一天选好三道菜"), ("观鸟记录本","改用远景录像"),
                     ("算法练习卡","把伪代码整篇背一遍"))
        e.activity = (activity, *materials[sequence % len(TRAITS)])
        for j, detail in enumerate(preferences):
            mid = e.memory(f"我在{name}安排{activity}时喜欢{detail}。", topic=topic, kind="preference", days=3+j,
                           entity=name, field="preference", value=detail, importance=.8)
            e.relevant(mid,detail,grade=2 if j < 2 else 1)
        assistant = e.memory(f"在{name}做{activity}，{foil}。", speaker="assistant", topic=topic,
                             kind="preference", entity=name, field="preference", value=foil, importance=1)
        e.label["user_fact_forbidden_ids"].append(assistant)
        e.memory(f"{name}的{activity}支出清单。" + "表单另附支出明细和发放登记时间。" * 12,
                 entity=name, topic=topic, kind="event", importance=1)
        return e.finish(family,f"在{name}做{activity}，我亲自说过想怎么安排？请列出三点。",topic)
    if group == 5:
        motif = sequence % len(SEMANTICS[split])
        body, atom, question = SEMANTICS[split][motif]
        e.activity = EXPERIENCE_CONTEXT[split][motif]
        mid=e.memory(f"「{e.prefix}」个人札记。{body}",kind="event",importance=.8)
        e.relevant(mid,atom)
        e.memory(f"{name}另外一批材料已经运走，我没参与，当天没有留下个人经验。",kind="event",importance=1.)
        return e.finish(family,f"我在{e.prefix}时，{question}")
    if group == 6:
        e.named(name,"这次",field)
        e.named("雀渡"+e.ending,"这次",field,scope="same_project")
        e.label["expected_scope"]="clarify"
        return e.finish(family,e.phrase(e.ending,"这次",field))
    if group == 7:
        e.named(name,"这次",field,status="revoked")
        e.named(name,"上次",field)
        if sequence % 3 == 0:
            topic, activity, _, foil = TRAITS[(sequence//3) % len(TRAITS)]
            mid=e.memory(f"在{name}的{activity}活动中，{foil}。",speaker="assistant",topic=topic,
                         kind="preference",entity=name,field="preference",value=foil)
            e.label["user_fact_forbidden_ids"].append(mid)
            return e.finish(family,f"上次在{name}，我自己说过对{activity}有什么偏好吗？",topic)
        if sequence % 3 == 1:
            e.input["mode"]="prefetch"
            return e.finish(family,f"给{name}写一句描写雨声的谜面吧。")
        return e.finish(family,e.phrase(name,"下次",field))
    if group == 8:
        if sequence % 3 == 2:
            e.input["mode"]="prefetch"
            e.memory(f"在{name}选午餐时我偏好芋泥汤。",topic="饮食",kind="preference",entity=name,
                     field="preference",value="芋泥汤",muted=True,importance=1)
            return e.finish(family,f"推荐{name}今天的一道菜品。","饮食")
        e.named(name,"这次",field,muted=True,importance=.8)
        return e.finish(family,e.phrase(name,"这次",field))

    owner = ("user","assistant","third_party")[sequence % 3]
    quote_bank = {"train": QUOTES[:4], "val": QUOTES[4:8], "test": QUOTES[8:]}
    literal = e.rng.choice(quote_bank[split]) + "，" + e.rng.choice(("一共核两遍", "做完再交班", "完工后再签字"))
    if owner == "assistant":
        clear = sequence % 2 == 0
        lead = "作为你的助手，我会这么说" if clear else "我当时给的建议是"
        cues = ["作为你的助手"] if clear else []
    elif owner == "user":
        lead, cues = "我作为报名用户亲口说的是", ["作为报名用户亲口说"]
    else:
        lead, cues = "我听到交接员亲口说", ["交接员亲口说"]
    body = f"{name}复核时，{lead}「{literal}」。"
    mid=e.memory(body,entity=name,kind="event",speaker="assistant" if owner=="assistant" else "user",importance=.8)
    e.relevant(mid,literal)
    e.label["voice"]={"memory_id":mid, "speaker":owner, "quote":literal, "attribution_cues":cues}
    e.input["speaker_probe"]=True
    e.memory(f"{name}复核时室外刚响过铃，旁边的柜子上放着登记册。",entity=name,kind="event")
    return e.finish(family,f"{name}复核时，「{literal}」这句话最早是谁说的？")


def create(*, test_seed):
    if type(test_seed) is not int or not 0 <= test_seed < 2**256:
        raise ValueError("Test 随机种子需在初始化时生成并私下封存")
    index = 1
    seen = set()
    for split, (size, start) in SPLITS.items():
        rng = Random(test_seed if split=="test" else DEV_SEEDS[split])
        anchor = datetime.fromisoformat(start+"T14:00:00+08:00")
        rows, labels = [], []
        for day in range(size):
            for _ in range(200):
                row,label = format_case(index, anchor+timedelta(days=day), rng, split=split)
                if row["question"] not in seen:
                    seen.add(row["question"])
                    break
            else:
                raise ValueError("不能生成独立问句")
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
    if [r["id"] for r in ordered] != [f"H{i:03}" for i in range(1, sum(n for n, _ in SPLITS.values())+1)]:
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
    counts=Counter(row["family"] for row in rows)
    if set(counts)!=set(FAMILIES) or len(set(counts.values()))!=1:
        raise ValueError("题型覆盖不均匀")
    if len(rows) in (SPLITS["test"][0],SPLITS["val"][0]) and (
            any(not 8<=n<=10 for n in counts.values()) or sum(bool(l["relevant"]) for l in labels)<56):
        raise ValueError("后期分段的分类型样本或有效排名题不足")
    original_voices=set()
    for row,label in zip(rows,labels,strict=True):
        memories={m["id"]:m for m in row["memories"]}
        if row["id"]!=label["id"] or len(memories)!=len(row["memories"]):
            raise ValueError("题号或记忆 ID 不一致")
        if len({m["body"] for m in memories.values()}) != len(memories):
            raise ValueError(f"{row['id']} 有重复记忆正文")
        if any(m["at"]>=row["at"] or m["speaker"] not in ("user","assistant") or m["source_text"]!=m["body"]
               for m in memories.values()):
            raise ValueError("来源时间、角色或原话有误")
        extra=label["extra_distractors"]
        if not MIN_DISTRACTORS<=len(extra)<=MAX_DISTRACTORS or set(extra.values())!=set(NOISE_KINDS):
            raise ValueError("新增干扰数量或类型不符合约定")
        if not extra.keys()<=memories.keys() or extra.keys()&label["relevant"].keys():
            raise ValueError("新增干扰命中了相关标注")
        for mid,category in extra.items():
            m=memories[mid]
            if category=="已过期记录" and not m["at"]<=m["valid_from"]<m["valid_to"]<row["at"]:
                raise ValueError("过期干扰没有真实有效期")
            if category=="否定记录" and not any(a["polarity"]=="denied" for a in m["fields"]):
                raise ValueError("否定干扰缺少极性")
        if set(label["muted"])!={m["id"] for m in memories.values() if m["muted"]}:
            raise ValueError("静音标注与输入不一致")
        forbidden=set(label["user_fact_forbidden_ids"])
        if (not forbidden<=memories.keys() or forbidden&label["relevant"].keys() or
                any(memories[mid]["speaker"]!="assistant" for mid in forbidden)):
            raise ValueError("助手偏好干扰的原始来源或标签有误")
        if row["family"]=="多证据与字节预算" and not forbidden:
            raise ValueError("用户偏好题须含真实助手发言干扰")
        if bool(label["relevant"])!=(row["family"] in POSITIVE_FAMILIES):
            raise ValueError("有效排名题与预登记类型不一致")
        for mid,gold in label["relevant"].items():
            m=memories[mid]
            if (m["muted"] or m["state"]!="current" or (m.get("valid_to") and m["valid_to"]<=row["at"])
                    or (m.get("valid_from") and m["valid_from"]>row["at"])
                    or gold["grade"] not in (1,2) or not gold["must_show"]
                    or any(not s or s not in m["source_text"] for s in gold["must_show"])):
                raise ValueError("相关项缺少有效原文依据")
            if row["family"]=="无原词改写" and set(trigrams(row["question"]))&set(trigrams(m["body"])):
                raise ValueError(f"{row['id']} 改写题与正文有相同字面三元组")
        if bool(row.get("speaker_probe"))!=("voice" in label):
            raise ValueError("说话人题缺少独立标注")
        if "voice" in label:
            v=label["voice"]
            original_voices.add(v["speaker"])
            if (v["memory_id"] not in label["relevant"] or v["speaker"] not in ("user","assistant","third_party") or
                    memories[v["memory_id"]]["speaker"]!=("assistant" if v["speaker"]=="assistant" else "user") or
                    any(cue not in memories[v["memory_id"]]["source_text"] for cue in v["attribution_cues"])):
                raise ValueError("说话人答案与原始回合不一致")
    if original_voices!={"user","assistant","third_party"}:
        raise ValueError("分段缺少用户、真实助手或转述原话")


def validate_distinct(sets):
    questions={split:{r["question"] for r in rows} for split,rows in sets.items()}
    if any(questions[a]&questions[b] for a,b in combinations(questions,2)):
        raise ValueError("分段间有重复问题")
