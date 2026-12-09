"""Recognize a small, explicit set of user commands on the registered user text."""

import re


_POLITE = r"(?:(?:麻烦|请|帮我|我想(?:让你)?|我希望你|你能(?:不能)?|你可以|能否|能不能|可以|让我们|我们|给我|帮忙|再|来)\s*)*"
_REPORTED = re.compile(
    r"""[“”‘’「」『』"'`]|(?:据说|转述|引用|复述|转发|举例|假设|假如|如果|翻译|造句|"""
    r"""这句话|这句|口令|指令|台词|原话|小说|是什么意思|的意思|怎么说|什么叫|让你说|不是让你|并非|并不|不是我的|"""
    r"""不想|不要|别再|别去|无需|不必|不用|禁止|不准|不需要|撤销授权|"""
    r"""(?:说|问|写道|留言|回复|转告)(?:我)?[：:]|"""
    r"""(?:他|她|朋友|别人|同学|同桌|对方)(?:刚刚?|曾经?|之前|也|还)?(?:说|问|写|想|让|发|希望|要求))"""
)
_PLACE = r"[\w· -]{1,30}(?:馆|店|书屋|车站|公园)"
_EVENT = r"(?:这|那|上次|上周|上个月|以前|之前|当时|当年|我们|我在|我去|我上次|我上周|关于)[\w· -]{0,72}(?:事|经历|故事|细节|记录|面馆|餐馆|书屋|车站|公园|家店|吃饭|次|天)"
_TARGET = r"(?:" + _PLACE + r"(?:" + _EVENT + r")?|" + _EVENT + r")"
_RECALL = re.compile(
    _POLITE + r"(?P<action>(?:继续|连续|持续)(?:深度|深入)?回忆|深度回忆|深入回忆)"
    + r"(?:一下|一会儿|一会|下)?\s*" + _TARGET + r"?(?:吧|吗|呢|可以吗|好吗|好不好)?"
)
_EGG = re.compile(_POLITE + r"(?:进入|打开|开启|启动|切换到|切到|回到)(?:独立)?彩蛋(?:模式|会话)?(?:吧|吗)?")
_EXIT = re.compile(
    _POLITE + r"(?:(?:退出|离开|结束|关闭|停止|取消)(?:(?:连续|深度|独立)?(?:回忆|彩蛋)(?:模式|会话)?)?"
    r"|(?:回到|返回|切回)(?:原来(?:的)?)?主线(?:会话)?|(?:别|不用|不要|无需)(?:再|继续)?(?:深度)?回忆)"
    r"(?:这件事|那件事|这次的事)?(?:了|吧|啦)?"
)
_SWITCH = re.compile(_POLITE + r"(?:换(?:个|一个|一下)?话题|换(?:一|另)?家店|改聊|说说别的|聊点别的|换个实体)")
_QUESTION = re.compile(r"(?:什么|哪|几|谁|怎么|多少|是否|何时|多久|吗|么|如何)")
_QUOTED_TARGET = re.compile(r'「[^「」\n]+」|“[^“”\n]+”|『[^『』\n]+』|"[^"\n]+"')


def is_indirect(text):
    return bool(_REPORTED.search(text))


def command(text):
    """Do not promote an arbitrary RPC intent or a quoted instruction to a grant."""
    # A quotation may identify a target, but its contents can never issue a command.
    text = _QUOTED_TARGET.sub("那件事", text.strip())
    clauses = [s.strip() for s in re.split(r"[，,。！？!?；;\n]", text) if s.strip()]
    if not clauses:
        return None
    clause = clauses[0]
    if _EXIT.fullmatch(clause):
        return "exit"
    if _SWITCH.match(clause):
        return "switch"
    if is_indirect(text) or any(not _QUESTION.search(s) for s in clauses[1:]):
        return None
    if _EGG.fullmatch(clause):
        return "enter_egg"
    match = _RECALL.fullmatch(clause)
    if match:
        return "recall_once" if match["action"] in ("深度回忆", "深入回忆") else "recall_continuous"
    return None
