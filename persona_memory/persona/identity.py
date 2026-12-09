"""Locate a compact, verbatim identity declaration in a registered role manuscript."""
import re


HEADING = re.compile(r"^\\?(#{1,6})\s+(.+)$")
TITLE = re.compile(r"(.+?)(?:\s*[·｜]\s*|\s+[|—-]\s+)(.+)")
TITLE_NAME = re.compile(r"[\u3400-\u9fff]{1,8}|[A-Za-z][A-Za-z'’ -]{0,35}")
ROLE_NOUN = re.compile(r"身份[：:]|(?:匠|师|士|员|官|家|歌手|助手|女仆|管家|掌柜|旅人|守望人|守塔人|管理员)$")
THIRD_PERSON_ROLE = re.compile(r"^([\u3400-\u9fff]{1,8})是(?:一[位名个])?([^，,。！；;]+)")
OTHER_SUBJECT = re.compile(r"用户|主人|朋友|好友|同事|亲属|家人|邻居|示例|样例|设定|手册|资料|指南|其他|角色|人设|的")
NON_ROLE_SECTION = re.compile(r"^(?:示例|样例|对话示范|对话示例|用户(?:$|信息|资料|设定|角色|姓名|称呼|档案)|其他(?:角色|人物))")
NAME_DECLARATION = re.compile(
    r"^(?:(?:(?:角色|角色本人|你|我|她|他)的)?(?:姓名|名字|角色名|角色姓名)(?:\s*[：:]\s*|是|叫)|"
    r"(?:我|你|她|他|角色)(?:名叫|叫做|叫|名为)(?!用户|主人|对方|我|你|他|她|什么|谁))"
)
ROLE_DECLARATION = re.compile(r"^(?:(?:你|我)是|你(?:扮演|饰演)(?:的角色是)?|(?:角色身份|身份)\s*[：:])")
NON_DECLARATIVE = re.compile(r"[？?]|(?:吗|么)[。！]?$|^(?:我|你|她|他)(?:是否|是不是|是(?:否|不是|不叫)|叫(?:不出|不上|不清|醒|了一声))")


def _plain(text):
    return re.sub(r"\\?[*_#`]", "", text).strip()


def _excerpt(sentence):
    # Keep the declaration short even when an author continues with an entire
    # paragraph of appearance, instructions or examples in the same sentence.
    part = re.split(r"[（(]", sentence, maxsplit=1)[0].strip()
    if len(part) > 64:
        part = re.split(r"[，,、]", part, maxsplit=1)[0]
    return part if len(part) <= 64 else ""


def identity_excerpt(manuscript):
    """Return source text, including its original spelling and formatting, or ''."""
    title = ""
    named, roles, third_person = [], [], []
    skip_level = 0
    fence = ""
    for raw in manuscript.splitlines():
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            marker = line[:3]
            if not fence or fence == marker:
                fence = "" if fence else marker
            continue
        if fence:
            continue
        heading = HEADING.match(line)
        if heading:
            level = len(heading[1])
            if skip_level and level > skip_level:
                continue
            skip_level = level if NON_ROLE_SECTION.match(_plain(heading[2])) else 0
            if skip_level:
                continue
            if not title and level == 1 and TITLE.fullmatch(_plain(heading[2])):
                title = heading[2].strip()
            line = heading[2]
        if skip_level or not line or line.startswith(">"):
            continue
        line = re.sub(r"^\\?[-*+]\s+", "", line)
        if re.match(r"^(?:用户|主人|对话示例|示例)\s*[：:]", _plain(line)):
            continue
        for sentence in re.findall(r"[^。！？?!；;]+[。！？?!；;]?", line):
            if NON_DECLARATIVE.search(_plain(sentence)):
                continue
            quote = _excerpt(sentence)
            if not quote:
                continue
            plain = _plain(quote)
            if NAME_DECLARATION.match(plain):
                (third_person if plain.startswith(("他", "她")) else named).append(quote)
            elif ROLE_DECLARATION.match(plain):
                roles.append(quote)
            else:
                role = THIRD_PERSON_ROLE.match(plain)
                if role and not OTHER_SUBJECT.search(role[1]) and ROLE_NOUN.search(role[2]):
                    (roles if role[1] in ("她", "他") else named).append(quote)

    # A role-card title often pairs name and occupation more compactly than
    # the body. Explicit prose naming the character takes priority if it differs.
    if title and len(title) <= 64:
        name, description = (field.strip() for field in TITLE.fullmatch(_plain(title)).groups())
        for quote in named + roles + third_person:
            declaration = _plain(quote)
            prefix = NAME_DECLARATION.match(declaration) or ROLE_DECLARATION.match(declaration)
            value = (declaration[prefix.end():].lstrip(" \t「“\"『") if prefix
                     else THIRD_PERSON_ROLE.match(declaration)[1])
            if re.match(re.escape(name) + r"(?=[，,。！？!?:：；;」”\"』\s]|$)", value):
                return title
        if not named and TITLE_NAME.fullmatch(name) and ROLE_NOUN.search(description) and not OTHER_SUBJECT.search(name):
            return title
    candidates = named or roles or third_person
    return candidates[0] if candidates else ""


def with_identity_excerpt(short, quote):
    """Add the verified identity once without changing any worker-selected quote."""
    return short if not quote or quote in short else quote + "\n" + short
