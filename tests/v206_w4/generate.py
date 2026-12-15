"""Independent gold generation. No application modules and no fixture names."""
from random import Random


def generate():
    rng=Random(623917)
    def word(n):
        return "".join(chr(rng.randrange(0x7900,0x83ff)) for _ in range(n))
    for length in (1,3,5,8):
        a,b,c,d,e,f,other=[word(3) for _ in range(7)]
        v=word(length)
        q=f"我在{a}做{v}去了几处？"
        two=f"我在{a}先去{b}做了{v}，再去{c}做了{v}。"
        first=f"我在{a}的{b}做完了{v}。"
        second=f"后来我在{c}也做过{v}。"
        matrix=[
            ([two],q,"ExactCount",[b,c]),
            ([first,second],f"我做{v}去了几处，在{a}？","ExactCount",[b,c]),
            ([first,f"另有一处做过{v}，地点没记清。"],q,"LowerBound",[b]),
            (["如果"+two],q,"Unresolved",[]),
            ([two.replace("我","邻居")],q,"Unresolved",[]),
            ([f"他说『{two}』"],q,"Unresolved",[]),
            ([two.replace("我","我没")],q,"Unresolved",[]),
            ([first,f"{b}又称{d}。",f"{d}又称{e}。",second.replace(c,e)],q,"ExactCount",[b]),
            ([two,f"当地人管{c}叫{d}。",f"那天第二站就是{d}。"],q,"ExactCount",[b,c]),
            ([first,first.replace(a,other).replace(b,d),second],q,"LowerBound",[b]),
            ([first,"半张票据"+"杂"*830+v+"，地点残缺。",f"{f}那页坏了。"],q,"LowerBound",[b]),
            ([two.replace("。","吗？")],q,"Unresolved",[])]
        yield length,matrix
