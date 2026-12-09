"""Bounded, independently readable passages from a verified attachment."""
import re
from pathlib import PurePath

from .material import serialize_public_item
from ..provenance import public_project


MAX_EXCERPT = 12000
SLOT = 380
DELIVERY = 520
CONTINUE = "\n同一份资料还有其他内容，可以接着看。"
_COLUMNS = re.compile(r"\s*[|｜\t]\s*|\s{2,}")
_VERSION = re.compile(r"(?<![a-z0-9])v?\d+(?:\.\d+)+(?:[-_][a-z0-9]+(?:[.-][a-z0-9]+)*)?", re.I)


def size(text):
    return len(serialize_public_item({"text":text}).encode("utf8"))


def brief(text, limit):
    return text.encode("utf8")[:limit].decode("utf8","ignore").strip()


def label(row):
    project = public_project(row["source"].get("project_name")) or "项目未登记"
    if row["attachment"].get("host_type")=="inline_text":
        return f"〔长文本摘录：{brief(project,48)}｜用户对话分享，非用户个人事实〕"
    basis = row["attachment"].get("basis") or "原件信息"
    return f"〔附件来源：{brief(project,48)}｜{basis}〕"


def columns(line):
    stripped = line.strip(" |｜\t")
    cols = _COLUMNS.split(stripped)
    if len(cols)==1:
        cols = re.split(r"[,，]",stripped) if "," in stripped else cols
    return [c.strip() for c in cols]


def fragments(line, fits):
    """Keep complete lines whenever they fit. Split oversized lines at meaningful boundaries."""
    while line and not fits(line):
        lo, hi = 0, len(line)
        while lo < hi:
            mid = (lo+hi+1)//2
            if fits(line[:mid]):
                lo=mid
            else:
                hi=mid-1
        if not lo:
            raise ValueError("附件标题超出分片预算")
        boundaries = list(re.finditer(r"[。！？；;，,、|｜\t ]|\.(?=\s)",line[:lo]))
        cut = boundaries[-1].end() if boundaries and boundaries[-1].end()>=lo//3 else lo
        # An identifier, decimal or percentage must stay together when it fits on its own.
        token = re.search(r"[A-Za-z0-9_.%+-]+$",line[:cut])
        if token and token.start()>0 and re.match(r"[A-Za-z0-9_.%+-]",line[cut:cut+1]):
            cut=token.start()
        yield line[:cut].rstrip()
        line=line[cut:].lstrip()
    if line:
        yield line


def split(row, content):
    if row["attachment"].get("host_type")=="inline_text":
        # Each passage is a contiguous source slice, including original line breaks.
        prefix=label(row)
        fits=lambda value:size(value)<=SLOT and size(prefix+value)<=DELIVERY
        result=[]
        while content:
            lo,hi=1,min(len(content),SLOT)
            while lo<hi:
                mid=(lo+hi+1)//2
                if fits(content[:mid]):
                    lo=mid
                else:
                    hi=mid-1
            cut=lo
            if cut<len(content):
                ends=list(re.finditer(r'[。！？!?\n](?:[」』”’"])?|[.](?=\s)',content[:cut]))
                if ends and ends[-1].end()>=cut//3:
                    cut=ends[-1].end()
            chunk,content=content[:cut],content[cut:]
            result.append((chunk,brief(chunk,72)))
        return result
    if size(content)<=SLOT and size(label(row)+content)<=DELIVERY:
        return []
    lines=[line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return []
    name=PurePath(row["attachment"]["name"]).stem
    heading=next((i for i,line in enumerate(lines[:32]) if len(columns(line))>=2),None)
    table=lines[heading] if heading is not None else ""
    def plain(line):
        return line.strip("#* |｜：:").strip()
    boilerplate=re.compile(r"^(?:(?:图片|图像|表格|截图)?(?:内容)?(?:描述|说明|数据转录|转录|数据|标题)|以下是.*)[：:]?$")
    candidates=[plain(line) for line in (lines[:heading] if table else lines[:1])
                if plain(line) and not boilerplate.fullmatch(plain(line))
                and not re.fullmatch(r"[\s|｜:\-]+",line)]
    named=next((m[1] for line in candidates if (m:=re.search(r'标题(?:为|是)?[：:\s]*[“「《"]([^”」》"]+)',line))),"")
    literal=next((s for s in reversed(candidates) if len(s.encode())<=110),"")
    title=brief(named or literal or name,72) or "附件"
    header=(table if size(table)<=140 else "分栏摘录") if table else ""
    paragraph=[]
    # Start with the data rows. Preserve explanatory text and notes alongside the source transcription.
    sequence=(list(enumerate(lines))[heading+1:]+list(enumerate(lines))[:heading]) if table else enumerate(lines)
    for i,line in sequence:
        if re.fullmatch(r"[\s|｜:\-]+",line) or plain(line)==title or boilerplate.fullmatch(plain(line)):
            continue
        if table and i>heading and (header!=table or size(line)>SLOT-90):
            cells, names=columns(line),columns(table)
            if len(cells)==len(names) and len(cells)>1:
                if header!=table or size(label(row)+title+header+line)>DELIVERY-32:
                    paragraph.extend(f"{names[0]} {cells[0]}，{n} {v}" for n,v in zip(names[1:],cells[1:]))
                    continue
        paragraph.append(line)
    if not paragraph and content.strip():
        paragraph=[content.strip()]
    def anchor(index,total):
        return f"〔{title}·{index}/{total}〕\n"+(header+"\n" if header else "")
    # The safe input bound is 12000 characters, hence no more than five index digits.
    prefix=anchor(99999,99999)
    def fits(s):
        return size(prefix+s)<=SLOT and size(label(row)+prefix+s)<=DELIVERY
    parts=[]
    current=""
    for line in paragraph:
        if current and line.startswith("#"):
            parts.append(current)
            current=""
        for piece in fragments(line,fits):
            joined=current+"\n"+piece if current else piece
            if current and not fits(joined):
                parts.append(current)
                current=piece
            else:
                current=joined
    if current:
        parts.append(current)
    return [(anchor(i,len(parts))+v,brief(v.splitlines()[0],72)) for i,v in enumerate(parts,1)]


def topic_question(text):
    from .lexical import _GENERIC, _QUESTION
    return bool(_QUESTION.search(text) and not _GENERIC.search(text))


def topic_match(question, memory):
    """Require an actual subject in the source; a generic question or vector neighbour is insufficient."""
    from .lexical import terms
    value=(memory["body"]+" "+memory["attachment"]["name"]).casefold()
    versions=_VERSION.findall(question.casefold())
    if versions and not all(v in _VERSION.findall(value) for v in versions):
        return False
    if versions:
        return True
    clues = terms(re.sub(r"效果|指标|情况|怎么样|是多少|能不能|帮我|结果|请问|这个|那个"," ",question))
    matched=[w for w in clues if w in value and (len(w)>1 or w.isalpha())]
    return bool(any(len(w)>=3 for w in matched) or len(matched)>=2 or
                len(clues)==1 and clues[0] in matched and len(clues[0])>=2)


def passage(row):
    return label(row)+row["body"]


def public_passage(row, question):
    text=passage(row)
    if size(text)<=DELIVERY:
        return text
    from .lexical import terms
    a=row["attachment"]
    content=a.get("excerpt") or a.get("note") or row["body"]
    parts=split(row,content)
    if parts:
        clues=terms(question)
        section=max(parts,key=lambda part:sum(word in part[0].casefold() for word in clues))[0]
    else:
        section=content
    return label(row)+section
