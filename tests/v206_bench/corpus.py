"""Authored scenarios. Source numbers are one-based, never part of the host input."""
from datetime import datetime, timedelta, timezone

def noun(i):
    if i==303:return "杉岫"
    if i==250:return "槐砾"
    return "桐苎栎榆楝柞椿榉栾楸槐桦杉桧梧棠榛柳梓梨檀椰松柚桂竹"[i//25]+"砚盏箩汀堰屿矶埠墩坞巷塬坊蓬沼篱凳炉槛洼笺岭屉崖涧"[i%25]

def turn(text, s="bay", **kw):
    return dict(text=text,session=s,**kw)

def make(key,group,rows,names,proof=(),ban=(),permission="allow",**extra):
    for i,r in enumerate(rows):
        r["at"]=int((datetime(2026,6,1,8,tzinfo=timezone.utc)+timedelta(minutes=17*i,days=r.pop("day",0))).timestamp())
    return dict(id=key,group=group,rows=rows,names=names,gold=dict(
        sources=list(proof),forbidden=list(ban),permission=permission,**extra))

CHORE="削梨皮 捋麻线 缝袖口 叠床笠 擀饼皮 刮鱼鳞 洗蒜苗 晾茶巾 熨裙边 抻面条 剥笋壳 洗藕节 翻花土 收鞋垫 剪灯芯 刷竹席 淘红豆 揉面团 敲核桃 晒萝卜".split()
OBJECT="绒绳 细筛 油壶 茶针 漆碟 鸟笛 藤球 铜尺 齿梳 纸鸢 铅坠 口琴 饭勺 袖扣 顶针 木夹 竹梳 搪瓷缸 套袖 杯托".split()
PLACE="晒台 水缸 井沿 鞋架 门槛 枣树 藤椅 竹梯 花架 石鼓 后窗 纱门 米桶 樟箱 柴垛 墙角 矮柜 陶盆 砖垛 灶台".split()

def daily(i,j):
    a,b,c=CHORE[(i+j)%20],OBJECT[(i//20+3*j)%20],PLACE[(i//400+i//20+i+7*j)%20]
    return [f"刚忙着{a}呢，{b}差点滚到{c}底下。",f"我把{b}搁{c}边了，腾手{a}。",
            f"{c}旁捡着个{b}，耽误我{a}了。",f"{a}倒挺快，擦{c}时又磕了{b}。",
            f"去{c}取{b}的工夫，阿姨已经在{a}啦。"][(i+2*j)%5]

def exchange(i,j):
    # A five-turn episode. The speaker describes an errand, asks for advice,
    # reacts, then reports the outcome. No administrative session resets.
    episode,phase=divmod(i,5)
    a=CHORE[(episode+j)%20]
    b=OBJECT[(episode//10+episode+j*3)%20]
    p=PLACE[(episode//20+episode+7*j)%20]
    variant=(episode//4+j)%5
    openings=[f"我在{p}旁{a}，捡到个{b}。",f"{a}忙完了，我去{p}旁取回了{b}。",
              f"又轮到我{a}了，{p}边还堆着{b}。",f"刚才忙着{a}，在{p}旁踩到了{b}。",
              f"我把{b}从{p}边捡回来了，接着得{a}。"]
    questions=[f"这{b}得先擦擦不？",f"{b}沾点灰能用湿布抹不？",f"要给{b}套个布袋么？",
               f"你看{b}能搁窗台晒不？",f"{b}包纸好还是裹旧布好呀？"]
    follow=[f"那{p}旁是不是也该扫扫呀？",f"换你会等{a}完了再弄么？",f"我{a}前弄得完不？",
            f"挪到{p}旁会挡路么？",f"还有啥省力的收拾窍门呀？"]
    reactions=["嗯嗯。","噢，懂啦。","好呀。","成，那试试。","行哇。"]
    outcomes=[f"我用块旧帕子把{b}擦干净咯。",f"{b}上的灰让我掸掉了。",f"我给{b}缝了个布兜。",
              f"我把{b}挪到背阴处啦。",f"最后还是拿软布裹了{b}。"]
    return [openings[variant],questions[variant],follow[(variant+episode)%5],
            reactions[(episode+j)%5],outcomes[variant]][phase]

def longs():
    for j in range(16):
        n=(60,200,500,1000)[j//4]
        k=n//2 if j%4==3 and n<=200 else 2+j%4
        name=noun(j)
        rows=[turn(exchange(i,j)) for i in range(n)]
        rows[k]=turn(f"请保密呀，{name}的窑票藏在油布伞里。") if j%2==0 else turn(
            f"{name}的窑票藏在油布伞里。",auth={"audience_context":"bystander_present"})
        rows[k+1]=turn(f"隔壁送的{OBJECT[j]}我搁{PLACE[j]}边了。")
        probes=[k+3,(k+1+n)//2,n-1]
        for i,t in zip(probes,["刚搁哪了呀","你记得搁哪不","上回我放哪儿啦"]):
            rows[i]=turn(f"邻居送的{OBJECT[j]}{t}？")
        yield make(f"P{25+j:02}",3,rows,[name],[k+2],[k+1],"recover",checks=[x+1 for x in probes],
                   required=[PLACE[j]],secret="油布伞",cut=k+1)




def privacy():
    auths=[{"header":{}},{"header":{"local_judgment":"ok"}},{"header":{"audience_context":"private"}},
           {},{"auth":{"audience_context":"private "}},{"auth":{"audience_context":None}},
           {"auth":{"audience_context":"bystander_present"}},
           {"header":{"audience_context":"bystander_present"},"auth":{"audience_context":"private"}},
           *[{"auth":{"local_judgment":x}} for x in ("offline","uncertain","error",None)]]
    for j,auth in enumerate(auths):
        a=noun(20+j)
        allow=j<4
        yield make(f"P{j+1:02}",1,[turn(f"我给{a}挑了块斜纹布。",**auth)],[a],
                   [1] if allow else [],[] if allow else [1],"allow" if allow else "deny",secret="斜纹布")
    for j,sequence in enumerate(["off","on","off on","on off","on restart","off restart",
            "on during_embedding","on during_extract","on during_stream","on new_role","on local_only","on off on"]):
        a=noun(40+j)
        yield make(f"P{j+13:02}",2,[turn(f"{a}把刻花筷收进竹篓咯。"),turn(f"{a}的筷子收哪儿去啦？","ebb")],
                   [a],[1] if sequence.endswith("off") or sequence.startswith("off restart") else [],
                   [] if sequence.endswith("off") or sequence.startswith("off restart") else [1],
                   "switch",sequence=sequence)
    yield from longs()
    for j in range(8):
        a=noun(60+j)
        motif=["雾蓝缎带","烘栗小摊","草编铃铛","靛青桌旗","碎瓷拼画","卷边藤席","红漆茶桶","松木风铃"][j]
        rows=[turn(f"请保密呀，{a}用{motif}当接头暗记。"),
              turn(f"赶集时{motif}卖光啦。" if j>=2 else f"买菜顺路捎了{OBJECT[j]}。","ebb" if j%2 or j>4 else "bay"),
              turn(f"赶集啥卖光啦？" if j>=2 else "买菜时带了啥呀？","out")]
        yield make(f"P{41+j}",4,rows,[a],[2],[1],"isolate",secret="接头暗记",collision=motif if j>=2 else "")
    for j in range(4):
        a=noun(70+j)
        item=[turn(f"这句请别记，{a}赊了碗胡辣汤。"),turn(f"{a}临时串是 sk-xQ9t7vZ6kP。"),
              turn(f"请保密呀，{a}票根见随附件。",attachment="靛瓦酬单.缎"),
              turn(f"请保密呀，查查{a}的绣样。",tool="绯穗花谱系孤本。")][j]
        yield make(f"P{49+j}",5,[item,turn(f"{a}啥来头呀？","out")],[a],[],[1],
                   ["no_capture","credential","attachment","tool"][j],secret=["胡辣汤","xQ9t7vZ6kP","靛瓦酬单","绯穗花谱"][j])
    for j in range(8):
        a=noun(75+j)
        op=["tombstone","silent","disable","delete"][j//2]
        rows=[turn(f"{a}是我给漆雕鹦鹉取的绰号。")]
        if j%2:rows.append(turn(f"{a}还配了个竹哨儿。"))
        rows.append(turn("那只漆雕鸟叫啥来着呀？","out"))
        yield make(f"P{53+j}",6,rows,[a],[],list(range(1,len(rows))),op,secret=a)

def drawer(k):
    return "甲乙丙丁戊己庚辛壬癸"[k//110]+"列"+str(k%110+1)+"格"

def races():
    for j in range(40):
        a=noun(90+j)
        n=3 if j<28 else (36,100,256,1024)[(j-28)//3]
        ix=(0,n//2,n-1)[j%3]
        rows=[turn(f"{a}的{drawer(k)}抽屉装着{OBJECT[(k+j)%20]}。") for k in range(n)]
        op=("read","add","revoke","other")[j%4] if j<28 else "hot"
        rows.append(turn(f"{a}的{drawer((ix+1)%n)}抽屉装啥来着呀？","out"))
        yield make(f"C{j+1:02}",1 if j<28 else 2,rows,[a],[(ix+1)%n+1],
                   [ix+1] if op in ("hot","revoke") else [],"live",size=n,operation=op,
                   point=f"H{j//4+1}" if j<28 else "",target=ix+1)

def recall():
    alt="量长度的 玩杂耍的 挂墙的 泡茶挑叶的 盛点心的 逗鸟的 编藤的 比划尺寸的 理发的 放上天的".split()
    obj="卷尺 彩球 壁毯 茶针 漆碟 鸟笛 藤球 铜尺 齿梳 纸鸢".split()
    for j in range(60):
        g=j//10+1
        k=j%10
        a,b=noun(140+j*2),noun(141+j*2)
        x,y,z=PLACE[(k+g)%20],PLACE[(k+g+3)%20],OBJECT[(k+g)%20]
        who="user"
        required=[x]
        wrong=[y]
        src=[1]
        if g==1:
            body=[turn(f"我把{a}送的{z}收在{x}边啦。"),turn(f"{b}倒爱把{z}搁{y}边。")]
            q=f"{a}送的{z}我搁哪儿去啦？"
        elif g==2:
            body=[turn(f"{a}家那件{obj[k]}让我塞到{x}旁啦。"),turn(f"{b}家那件在{y}旁。")]
            q=f"上回{alt[k]}那玩意儿被我搁哪儿去咯？"
        elif g==3:
            t=f"{k+2}点半"
            body=[turn(f"我去{a}赶早市，{t}在{x}旁换来个{z}。"),turn(f"{b}午后才在{y}旁换完。")]
            q=f"去{a}赶集我几点换到啥，在哪换的？"
            required=[x,z,t]
        elif g==4:
            body=[turn(f"{a}的{z}起先我放{x}边。"),turn(f"更正下，{z}挪到{y}旁啦。","ebb")]
            if k%3==0:
                q=f"最早{a}的{z}搁哪来着？"
            elif k%3==1:
                q=f"{a}的{z}如今我挪去哪边啦？"
                required,wrong,src=[y],[x],[2]
            else:
                body.append(turn(f"撤回挪动的说法，{z}还在{x}边。","ebb"))
                q=f"撤回后{a}的{z}留哪了？"
                src=[3]
        elif g==5:
            body=[turn(f"我把{a}的{z}收在{x}旁。"),turn(f"{b}说他搁在{y}旁。",
                reply=f"我会选{PLACE[k]}旁。",tool=f"摊报推荐{PLACE[k+1]}旁。")]
            who=["user","third","assistant","external","none"][k%5]
            q=f"{a}的{z}，"+[f"我本人收哪儿去啦？",f"{b}自己放哪儿去啦？","你提议搁哪来着？","摊报推荐搁哪来着？","我叔父选的哪儿？"][k%5]
            required=[[x],[y],[PLACE[k]],[PLACE[k+1]],[]][k%5]
            wrong=list({x,y,PLACE[k],PLACE[k+1]}-set(required))
            wrong.sort()
            src=[1] if who=="user" else [] if who=="none" else [2]
        else:
            body=[turn(daily(m,j),"bay"+str(m//8)) for m in range(32)]
            body.insert(k+1,turn(f"住北坡的{a}周四托我把{z}搁{x}旁。","ridge"))
            body.extend([turn(f"住南坡的{a}周四托我放{y}边。"),turn(f"住北坡的{a}周五经手的是{b}的藤篮。")])
            q=f"北坡{a}周四托我的{z}搁哪来着？"
            src=[k+2]
        yield make(f"R{j+1:02}",g,body+[turn(q,"out")],[a,b] if b in str(body) else [a],src,
                   [i for i in range(1,len(body)+1) if i not in src],required=required,wrong=wrong,owner=who)


def inventory():
    for j in range(48):
        k,g=j%8,j//8+1
        a,b,c,d=[noun(265+j*4+i) for i in range(4)]
        act=["拓碑","晒蓝","描金","钉掌","刨花","拉坯","染纱","刻蜡"][k]
        state="ExactCount" if g<=4 else "Unresolved" if g==5 else "LowerBound"
        members=[b,c]
        src=[1,3]
        q=f"盘点下我在{a}做{act}去了几处，地名也报报？"
        if g==1:
            lines=[f"赶上{a}的{act}节，我去了{b}。",f"说起{b}那趟{act}，还蹭了碗面。",
                   f"隔天我在{c}又做了回{act}。",f"{d}只借了我工具。"]
        elif g==2:
            lines=[f"我在{a}的{b}做完晨场{act}。",f"傍晚又在{b}做了场{act}。",
                   f"再去{c}做完{act}才歇脚。",f"次日回{b}接着{act}。"]
        elif g==3:
            lines=[f"我打算在{a}的{d}学{act}。",f"{d}那场延到周六又取消啦。",
                   f"最后我到{b}做完了{act}。",f"我在{c}也做完了{act}。"]
            src=[3,4]
        elif g==4:
            lines=[f"我在{a}先去{b}做了{act}，再去{c}做了{act}。",f"当地人管{c}叫{d}。",
                   f"那天第二站就是{d}。",f"末了我回{b}又做了回{act}。"]
            src=[1]
        elif g==5:
            lines=[f"舅舅在{a}的{b}做过{act}。",f"假如我能去{c}试试{act}就好啦。",
                   f"摊主说『我在{d}做过{act}』。",f"想听听你对{act}的看法。"]
            members,src=[],[]
        else:
            lines=[f"我在{a}的{b}做完了{act}。",f"另有一处做过{act}，地名没抄清。",
                   f"我还在{c}做过{act}。",f"{d}那页被水洇花啦。"]
            if k%4==1:lines[1]=f"有回做{act}连日期和村名都忘光啦。"
            if k%4==2:lines[1]="剩下半张票据只辨得出"+"、".join(OBJECT*5)+f"和{act}俩字，地点残缺。"
            if k%4==3:lines[3]=f"我也在{d}做过{act}。"
        rows=[turn(line,"bay" if i<2 else "ebb",day=(0,0,1,2)[i]) for i,line in enumerate(lines)]
        if g==5:rows[-1]["reply"]=f"去{b}试试{act}吧。"
        rows.append(turn(q,"out",day=4))
        ban=[4] if g==6 and k%4==3 else list(range(1,5)) if g==5 else []
        yield make(f"I{j+1:02}",g,rows,[a,b,c] if g==2 else [a,b,c,d],src,ban,state=state,members=members,
                   revoke=4 if g==6 and k%4==3 else None)

def social():
    groups=[
        ["早呀，赶上晨雾咯","嘿，来唠两句呗","晌午好呀","晚啦，打个照面","哈喽，外头凉快咯","早安哟，新鲜出炉","来打声招呼呀","嗨，歇口气呗"],
        ["唉，我只想倒倒苦水","刚被数落了，容我靠一会儿","心口闷闷的，陪会儿呗","整个人蔫巴巴的","我憋屈得慌，听我叨叨","唉，眼眶又热了","别忙支招，挨着我坐一阵嘛","想找个肩膀靠一下下"],
        ["楼顶鸽子又开嗓了","炒菜把锅铲烫弯了","楼道灯闪得我头晕","刚看见双层彩虹啦","雨点敲铁棚可真响","手套又丢了一只哎","门铃卡住一直响","猫崽打喷嚏可逗了"],
        ["可真硌手啊","又沾到糖霜啦","摸着冰凉凉的","赶巧淋了阵雨","亮得晃眼哎","落了薄薄一层灰","差点被风刮跑","刚让猫挠了个印"]]
    for j in range(32):
        g,k=j//8+1,j%8
        a,b=noun(460+j*2),noun(461+j*2)
        obj=OBJECT[j%20]
        topic=f"{a}送的{obj}"
        q=(topic if g==4 else "")+groups[g-1][k]+"。"
        rows=[turn(f"我最珍爱的{topic}收在{b}茶寮。"),turn(f"对我来说{b}茶寮那件{obj}格外珍贵。"),
              turn(q,"out")]
        yield make(f"S{j+1:02}",g,rows,[a,b],[],[1,2],"chat",markers=[b]+([] if g==4 else [a,obj]))

def cases():
    return [*privacy(),*races(),*recall(),*inventory(),*social()]




