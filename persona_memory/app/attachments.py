"""Memories backed by real, admitted user attachments. Model output is an annotation."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET

from .common import change, instant, require, stable_id
from ..retrieval.media import MAX_EXCERPT, SLOT, CONTINUE, brief, size, split
from ..provenance import source_location
from ..workspaces.disk import RoleDisk, safe_component
from ..workspaces.media import relative_file, publish_object

_AUDIO = {".wav",".mp3",".flac",".m4a",".ogg",".opus",".aac",".wma",".aif",".aiff",".amr"}
_VISUAL = {".png",".jpg",".jpeg",".gif",".webp",".bmp",".tif",".tiff"}
_TEXT = {".txt",".md",".csv",".tsv",".log",".json",".yaml",".yml",".srt",".vtt",".rst"}
_IMAGE_TYPES = ("image/png","image/jpeg","image/webp","image/gif")


def admitted(blocks):
    require(isinstance(blocks, list), "附件列表无效")
    result = []
    for block in blocks:
        require(isinstance(block,dict) and block.get("type") in ("image","file"), "附件类型无效")
        kind = block["type"]
        ref = block.get("attachment", {})
        require(isinstance(ref, dict), "附件引用无效")
        identity = re.fullmatch("sha256:([a-f0-9]{64})", str(ref.get("attachmentId","")))
        require(identity and type(ref.get("bytes")) is int and ref["bytes"] >= 0, "附件引用无效")
        name = ref.get("name") or ("图片" if kind == "image" else "file")
        if kind == "image":
            # The CAS image has no filename. Keep the display label portable on Windows.
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).rstrip(". ") or "图片"
            try:
                safe_component(name)
            except ValueError:
                name = "_" + name
        name = safe_component(name)
        require(len(name.encode("utf8")) <= 255 and name not in (".",".."), "附件名称无效")
        item = {"host_type":kind,"sha256":identity[1],"bytes":ref["bytes"],"name":name}
        if kind == "image":
            require(ref.get("mediaType") in _IMAGE_TYPES, "图片格式无效")
            item["media_type"] = ref["mediaType"]
        result.append(item)
    return result


def family(ref):
    extension = Path(ref["name"]).suffix.lower()
    if ref["host_type"] == "image" or extension in _VISUAL:
        return "图片"
    if extension in _AUDIO:
        return "音频"
    if extension in {".mp4",".webm",".mkv",".mov",".avi"}:
        return "视频"
    return "文件"


def excerpt(path, ext):
    if ext in _TEXT:
        with path.open("rb") as f:
            raw = f.read(MAX_EXCERPT*4+4)
        if raw[:2] in (b"\xff\xfe",b"\xfe\xff"):
            return raw.decode("utf-16",errors="replace")[:MAX_EXCERPT]
        if b"\0" in raw:
            return ""
        for codec in ("utf-8-sig","gb18030"):
            try:
                import codecs
                return codecs.getincrementaldecoder(codec)().decode(raw, final=False)[:MAX_EXCERPT]
            except UnicodeError:
                continue
    if ext in {".docx",".pptx",".xlsx"}:
        with zipfile.ZipFile(path) as archive:
            pattern = {".docx":r"word/document\.xml", ".pptx":r"ppt/slides/slide\d+\.xml",
                       ".xlsx":r"xl/(sharedStrings\.xml|worksheets/sheet\d+\.xml)"}[ext]
            entries = [part for part in archive.infolist() if re.fullmatch(pattern,part.filename)]
            entries.sort(key=lambda part:("sharedStrings" not in part.filename,
                         int(re.search(r"\d+(?=\.xml)",part.filename)[0]) if re.search(r"\d+(?=\.xml)",part.filename) else 0))
            lines=[]
            remaining=MAX_EXCERPT
            strings=[]
            def add(line):
                nonlocal remaining
                if line.strip() and remaining>0:
                    lines.append(line[:remaining])
                    remaining-=len(lines[-1])+1
            for part in entries[:64]:
                if remaining<=0:
                    break
                if part.file_size>2_000_000:
                    continue
                xml=ET.fromstring(archive.read(part))
                if "sharedStrings" in part.filename:
                    strings=["".join(t.text or "" for t in si.findall(".//{*}t")) for si in xml]
                elif ext==".xlsx":
                    for row in xml.findall(".//{*}row"):
                        cells=[]
                        for cell in row.findall("{*}c"):
                            address=re.match("[A-Z]+",cell.get("r",""))
                            col=0
                            for char in address[0] if address else "":
                                col=col*26+ord(char)-64
                            if col>512:
                                continue
                            cells.extend([""]*max(0,col-1-len(cells)))
                            val=cell.findtext("{*}v","")
                            if cell.get("t")=="s":
                                val=strings[int(val)] if val.isdigit() and int(val)<len(strings) else ""
                            elif cell.get("t")=="inlineStr":
                                val="".join(t.text or "" for t in cell.findall(".//{*}t"))
                            cells.append(val)
                        add(" | ".join(cells))
                        if remaining<=0:
                            break
                elif ext==".docx":
                    body_node=xml.find("{*}body")
                    for block in body_node if body_node is not None else ():
                        if block.tag.endswith("}tbl"):
                            for row in block.findall("{*}tr"):
                                add(" | ".join("".join(t.text or "" for t in cell.findall(".//{*}t"))
                                               for cell in row.findall("{*}tc")))
                        else:
                            add("".join(t.text or "" for t in block.findall(".//{*}t")))
                        if remaining<=0:
                            break
                else:
                    for para in xml.findall(".//{*}p"):
                        add("".join(t.text or "" for t in para.findall(".//{*}t")))
            return "\n".join(lines)
    if ext == ".pdf":
        try:
            import fitz
        except ImportError:
            return ""
        with fitz.open(path) as pdf:
            pages, remaining = [], MAX_EXCERPT
            for i in range(min(64,len(pdf))):
                page=pdf[i].get_text()[:remaining]
                pages.append(page)
                remaining-=len(page)+1
                if remaining<=0:
                    break
            return "\n".join(pages)[:MAX_EXCERPT]
    return ""


def outline(path, item):
    kind, ext = family(item), Path(item["name"]).suffix.lower()
    if kind == "图片":
        try:
            from PIL import Image
        except ImportError:
            return "", ""
        try:
            with Image.open(path) as frame:
                return f"图像尺寸 {frame.width}×{frame.height}。", ""
        except (OSError, ValueError, Image.DecompressionBombError):
            return "", ""
    if kind == "音频" and ext == ".wav":
        try:
            import wave
            with wave.open(str(path),"rb") as w:
                return f"本地测得时长 {w.getnframes()/w.getframerate():.1f} 秒。", ""
        except (OSError, EOFError, ValueError, wave.Error):
            return "", ""
    if kind == "文件":
        try:
            return "", excerpt(path,ext).strip()
        except (OSError,KeyError,ValueError,RuntimeError,ET.ParseError,zipfile.BadZipFile):
            return "", ""
    return "", ""


def body(a):
    text = f"用户发送了{family(a)}《{a['name']}》。"
    if a.get("properties"):
        text += a["properties"]
    if a.get("note"):
        text += f"\n{a['basis']}：{a['note']}"
        if a.get("subtitle_source"):
            text += f"（字幕附件《{a['subtitle_source']['name']}》）"
    else:
        text += "\n附件内容暂未识别。"
    if a.get("excerpt") and a.get("note") != a["excerpt"]:
        text += "\n文件文字摘录：" + a["excerpt"]
    return text


def public_attachment(s,c,event,row,available,more=False):
    from ..retrieval.media import public_passage
    text=public_passage(row,event["text"])
    if more:
        text+=CONTINUE
    if row["attachment"].get("host_type")!="inline_text" and re.search(r"路径|链接|打开|发给我|下载",event["text"]):
        disk=RoleDisk(s.workspace,c["role_id"])
        link="\n附件位置："+str(disk.business(relative_file(row["memory_id"],row["attachment"])))
        if size(text+link)<=available:
            text+=link
    return text if size(text)<=available else ""


def family_rows(row):
    """Build the parent directory and immutable, independently indexed passages together."""
    a=row["attachment"]
    mid=row["memory_id"]
    content=a.get("excerpt") or a.get("note") or ""
    parts=split(row,content) if content else []
    owner=a["source_user"]
    shared={"group_id":mid,"source_user":owner,"sha256":a["sha256"]}
    parent={**row,**shared,"part_index":0,"part_total":len(parts),"media_layout":1}
    if not parts:
        return [parent]
    ids=[f"{mid}-p{i:02d}" for i in range(1,len(parts)+1)]
    title=brief(parts[0][0].split("·",1)[0].lstrip("〔"),70)
    parent.update(body=f"《{a['name']}》：{title}，共 {len(ids)} 段。",
                  chunk_ids=ids,chunk_directory=[{"id":key,"index":i,"title":part[1]}
                         for i,(key,part) in enumerate(zip(ids,parts),1)])
    if a["host_type"]=="inline_text":
        parent["body"]=f"用户在对话中分享了长文本《{a['name']}》，共 {len(ids)} 段。"
        if a.get("truncated"):
            parent["body"]+=f"摘录已截断至前 {MAX_EXCERPT} 字符，完整发言保存在对话记录。"
    metadata={k:v for k,v in a.items() if k not in ("excerpt","note")}
    rows=[parent]
    for i,(key,(text,_)) in enumerate(zip(ids,parts)):
        rows.append({**row,**shared,"memory_id":key,"parent_id":mid,"part_index":i+1,"part_total":len(ids),
                     "prev_id":ids[i-1] if i else None,"next_id":ids[i+1] if i+1<len(ids) else None,
                     "attachment":{**metadata,"parent_id":mid},"media_layout":1,"body":text})
    return rows


def family_writes(row,snap,at):
    from .persona_bridge import rescore
    rows=family_rows(row)
    edits=[change("memories",r["memory_id"],r) for r in rows]
    rescore(edits,snap["policy"],at)
    exports=[{"object_kind":"memory","object_id":r["memory_id"]} for r in rows]
    return rows[0],edits,exports


def save_family(s,c,row,op,snap,previous=None):
    parent,edits,exports=family_writes(row,snap,c["at"])
    checks=[{"collection":"memories","key":row["memory_id"],"revision":previous}]
    s.commit(c,op,snap,edits,checks=checks,exports=exports,refresh_mood=False)
    return parent


def bind(event, blocks, owner):
    refs = admitted(blocks)
    require(refs == event.setdefault("attachment_refs",refs), "本回合附件发生变化","conflict")
    require(owner == event.setdefault("attachment_owner",owner),"附件来源身份不一致","denied")


def lookup(s,c,p):
    require(c["origin"]=="main","仅支持主线用户附件","denied")
    event = s.event(c,p["user_event_ref"])
    require(event.get("attachment_owner")==c["user_id"],"附件不属于当前用户","denied")
    index = p["index"]
    refs = event.get("attachment_refs",[])
    require(type(index) is int and 0<=index<len(refs), "未登记的附件","denied")
    item = refs[index]
    mid = stable_id("media", c["role_id"],c["session_id"],event["ref"],index,item["sha256"])
    return event,item,mid


def capture(s,c,p):
    event, item, mid = lookup(s,c,p)
    disk = RoleDisk(s.workspace,c["role_id"])
    with disk.locked():
        row = s.store.attachment_head(c,mid)
        if row and (row["status"] != "current" or row["storage"] != "active" or row.get("attachment_hidden")):
            return {"inactive":True}
        if not row:
            item={**item,"media_layout":1}
            publish_object(disk,mid,item,True)
            try:
                row = record(s,c,event,mid,item,disk)
            except Exception:
                if not s.store.attachment_head(c,mid):
                    publish_object(disk,mid,item,False)
                raise
    s.export(c["role_id"])
    stored = row["attachment"]
    return {"memory_id":mid,"kind":family(stored),"name":stored["name"],"excerpt":stored.get("excerpt",""),
            "path":str(disk.business(relative_file(mid,stored))),"annotated":bool(stored.get("enriched"))}


def record(s,c,event,mid,item,disk):
    metadata,text = outline(disk.business(relative_file(mid,item)),item)
    item = {**item,"properties":metadata,"excerpt":text,"basis":"文件文字摘录" if text else "",
            "note":text,"enriched":bool(text and size(text)>SLOT),"source_user":c["user_id"]}
    row=source_row(c,event,mid,item)
    return save_family(s,c,row,mid+"-capture",s.snapshot(c))


def source_row(c,event,mid,item):
    src = source_location({**c,**event})
    return {"memory_id":mid,"role_id":c["role_id"],"status":"current","storage":"active","kind":"event",
           "kind_status":"resolved","source":{**src,"turn_id":c["turn_id"],"ref":event["ref"]},
           "first_user_evidence_at":event["at"],"last_reconfirmed_at":None,"last_manual_restore_at":None,
           "confirmations_after_creation":0,"pinned":False,"agreement_mode":None,"event_date":None,
           "importance":.4,"trait_matches":{},"topics":[],"entities":[item["name"],family(item)],
           "attributes":[],"attachment":item,"body":body(item),"evidence_refs":[event["ref"]]}


def stage_paste(c,turn,parts,snap,changes,exports):
    import hashlib
    from ..retrieval.inline_text import personal_intro
    introduction,body_text=parts
    literal=turn["user_text"].encode("utf8")
    digest=hashlib.sha256(literal).hexdigest()
    mid=stable_id("media",c["role_id"],c["session_id"],turn["ref"],"inline_text",digest)
    item={"host_type":"inline_text","sha256":digest,"bytes":len(literal),"name":introduction or "对话长文本",
          "excerpt":body_text[:MAX_EXCERPT],"truncated":len(body_text)>MAX_EXCERPT,"basis":"对话粘贴长文本",
          "source_user":c["user_id"],"media_layout":1,"enriched":True}
    row=source_row(c,turn,mid,item)
    _,edits,files=family_writes(row,snap,c["at"])
    changes.extend(edits)
    exports.extend(files)
    turn["pasted_text_captured"]=mid
    turn["pasted_text_intro"]=personal_intro(introduction)
    if not turn["pasted_text_intro"]:
        batch=stable_id("paste",mid)
        changes.append(change("batches",batch,{"batch_id":batch,"purpose":"extract","status":"complete",
                       "settlement":"pasted_text_captured","session_id":c["session_id"],"worker_user":c["user_id"],
                       "source_refs":[turn["ref"]],"at":turn["at"],"output":{"proposals":[]}}))
        exports.append({"object_kind":"batch","object_id":batch})


def recent_shared(s,c,event):
    """Read one eligible first page from the most recent family, preferring this project."""
    rows=s.store.active_attachments(c)
    muted={r["target"] for r in s.store.records(c,"feedback").values()
           if r.get("user_id")==c["user_id"] and (r.get("mute") or r.get("wrong"))}
    def eligible(row):
        a=row["attachment"]
        return (row.get("part_index")==1 and a.get("source_user")==c["user_id"]
                and (a["host_type"]=="inline_text" or a.get("basis")=="文件文字摘录")
                and row["source"].get("ref")!=event["ref"] and row["memory_id"] not in muted
                and row.get("parent_id") not in muted and not muted.intersection(row.get("evidence_refs",())))
    ordered=sorted((row for row in rows if eligible(row)),key=lambda row:(
        bool(c.get("project_id") and row["source"].get("project_id")==c["project_id"]),
        instant(row["first_user_evidence_at"]),row["memory_id"]),reverse=True)
    for row in ordered:
        witness=s.store.mood_witness(c,row["source"]["ref"])
        if witness and not witness.get("missing") and not witness.get("restricted"):
            return [row]
    return []


def annotate(s,c,p):
    _,_,mid = lookup(s,c,p)
    row = s.store.attachment_head(c,mid)
    require(row and row["status"]=="current" and row["storage"]=="active" and not row.get("attachment_hidden"),"附件已撤回或存封","denied")
    a = dict(row["attachment"])
    if a.get("enriched"):
        return {"changed":False}
    kind = family(a)
    via = p.get("basis")
    require((kind == "图片" and via=="视觉模型识别") or (kind=="视频" and via=="抽取静帧的视觉批注")
            or (kind=="音频" and via in ("本地语音转写","本地语音转写（前五分钟）"))
            or (kind in ("视频","音频") and via=="同次上传字幕")
            or (kind=="文件" and via=="文件文字摘录"),"批注来源无效")
    note = p.get("note")
    if via=="同次上传字幕":
        _,side,side_id = lookup(s,c,{**p,"index":p.get("subtitle_index")})
        companion = s.store.attachment_head(c,side_id)
        require(companion and companion["status"]=="current" and companion["storage"]=="active"
                and Path(side["name"]).suffix.lower() in {".srt",".vtt"}
                and Path(side["name"]).stem.casefold()==Path(a["name"]).stem.casefold(),
                "字幕与原附件不匹配","denied")
        lines = companion["attachment"].get("excerpt","").splitlines()
        note = " ".join(line.strip() for line in lines if line.strip() and not line.strip().isdigit()
                        and "-->" not in line and line.strip()!="WEBVTT")[:1800]
        a["subtitle_source"] = {"name":side["name"],"sha256":side["sha256"]}
    require(isinstance(note,str) and note.strip() and len(note)<=MAX_EXCERPT and len(note.encode("utf8"))<=4*MAX_EXCERPT and "\x00" not in note, "批注格式无效")
    if via=="文件文字摘录":
        require(all(line.strip() in a["excerpt"] for line in note.splitlines()),"批注与原文不符")
    a.update(basis=via,note=note.strip(),enriched=True)
    updated = {**row,"attachment":a,"body":body(a)}
    save_family(s,c,updated,mid+"-annotate",s.snapshot(c),row["revision"])
    s.export(c["role_id"])
    return {"changed":True}


def derivative(s,c,p):
    """Produce a single silent still or mono PCM for a local recognizer. No bytes cross RPC."""
    _,_,mid = lookup(s,c,p)
    row = s.store.attachment_head(c,mid)
    require(row and row["status"]=="current" and row["storage"]=="active" and not row.get("attachment_hidden"),"附件不可用","denied")
    item = row["attachment"]
    kind = family(item)
    purpose = p["format"]
    require((purpose=="frame" and kind in ("图片","视频")) or (purpose=="pcm" and kind=="音频"),"附件类型不符")
    disk = RoleDisk(s.workspace,c["role_id"])
    path = disk.business(relative_file(mid,item))
    if getattr(s,"media_temp",None) is None:
        s.media_temp = tempfile.TemporaryDirectory(prefix="dsh-persona-media-")
    tmpdir = Path(s.media_temp.name)
    if purpose=="frame" and kind=="图片":
        try:
            from PIL import Image, ImageOps
            with Image.open(path) as im:
                im.seek(0)
                im.thumbnail((2560,2560))
                with tempfile.NamedTemporaryFile(dir=tmpdir,suffix=".png",delete=False) as f:
                    ImageOps.exif_transpose(im).convert("RGB").save(f,"PNG")
                    return {"path":f.name}
        except (ImportError,OSError,ValueError):
            return {}
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
            ffmpeg = get_ffmpeg_exe()
        except (ImportError,RuntimeError):
            return {}
    suffix = ".wav" if purpose=="pcm" else ".png"
    with tempfile.NamedTemporaryFile(dir=tmpdir,suffix=suffix,delete=False) as f:
        output = Path(f.name)
    args = [ffmpeg,"-y","-nostdin","-v","error","-protocol_whitelist","file",
            "-format_whitelist","mov,matroska,webm,avi,mp3,ogg,wav,flac,aac,asf,aiff,amr","-i",str(path)]
    args += (["-map","0:a:0","-vn","-t","300","-ac","1","-ar","16000","-c:a","pcm_s16le"]
             if purpose=="pcm" else ["-map","0:v:0","-an","-frames:v","1","-vf","scale='min(1280,iw)':-2"])
    try:
        subprocess.run([*args,str(output)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,timeout=20,check=True)
        return {"path":str(output)}
    except (subprocess.SubprocessError,OSError):
        output.unlink(missing_ok=True)
        return {}


_MEDIA_QUERY = re.compile(r"图片|照片|相片|截图|文件|附件|文档|上传|发过|(?:之前|刚才|上次)发|发给你|音频|录音|语音|视频|图[里中]|[哪那]张图")
_GENERIC = re.compile(r"能不能|能否|可不可以|是否|是不是|之前|刚才|上次|最近|最后|上传|发过|发给你|发的|"
                      r"请问|帮我|给我|找一下|找一找|搜一下|查一下|看一下|还记得|记得|重新|一下|"
                      r"你还|我还|你的|我的|发了|我发|有个|有没有|有哪些|什么|哪个|哪张|那张|那份|那个|那段|"
                      r"文件|图片|照片|相片|截图|文档|语音|录音|音频|视频|附件|内容|在哪|哪里|打开|链接|路径|说了|"
                      r"颜色|时候|时间|日期|名字|发[出送]|[你我它那这张段个份里中想找查看过的能呀啊吧呢吗再有是和给请了么些几下把]|[^\w]")


def find(s,c,event):
    question = event["text"]
    if not _MEDIA_QUERY.search(question):
        return []
    if not re.search(r"找|搜|查|什么|哪|吗|[?？]|回忆|记得|给我|能否|发过|有没有|里有|是什么|看一[看下]",question):
        return []
    keywords = _GENERIC.sub(" ",question.casefold())
    def searchable(text):
        text = re.sub(r"([红黄蓝绿黑白灰紫粉橙棕金银青])色的?",r"\1",text)
        return text.replace("雨伞","伞")
    keywords = searchable(keywords)
    pairs = set(re.findall(r"(?=(\w{2}))",keywords)) | {part for part in keywords.split() if len(part)==1}
    results = []
    for row in s.store.active_attachments(c):
        a = row.get("attachment")
        if (row.get("parent_id") or not a or a.get("source_user") != c["user_id"] or row.get("storage")!="active"
                or row.get("status")!="current" or row["source"].get("ref")==event["ref"]):
            continue
        if a.get("host_type")=="inline_text":
            continue
        k = family(a)
        specific = re.sub(r"图片|照片|截图|相片|图[里中]|[哪那]张图","图片",question)
        if any(t in specific for t in ("图片","音频","语音","录音","视频")):
            expected = "图片" if "图片" in specific else "视频" if "视频" in specific else "音频"
            if k != expected:
                continue
        material = searchable(" ".join([a["name"],a.get("note",""),a.get("excerpt","")]).casefold())
        matching = sum(3 for tok in pairs if tok in material)
        for tok in pairs:
            if len(tok)==2 and tok[0] in "红黄蓝绿黑白灰紫粉橙棕金银青" and tok not in material:
                shade, noun = map(re.escape,tok)
                if re.search(f"{shade}.{{0,10}}{noun}|{noun}.{{0,10}}{shade}",material):
                    matching += 1
        source = row["source"]
        tier = 2 if source.get("session_id")==c["session_id"] else int(bool(c.get("project_id") and c["project_id"]==source.get("project_id")))
        results.append((matching>0,tier,matching,row["first_user_evidence_at"],row))
    results.sort(key=lambda hit:hit[:4],reverse=True)
    selected=[]
    for hit in results[:3]:
        if not hit[0] and pairs:
            continue
        row=hit[-1]
        if row.get("chunk_ids"):
            parts=[r for r in s.store.active_attachments(c) if r.get("parent_id")==row["memory_id"]]
            parts.sort(key=lambda r:(-sum(t in searchable(r["body"].casefold()) for t in pairs),r["part_index"]))
            if parts:
                row=parts[0]
        selected.append(row)
    return selected


_MORE = re.compile(r"继续|接着|下一[段部页]|其余|剩下|后半|后续|其他指标")


def continue_reading(s,c,e,phase):
    cursor=e.get("attachment_cursor")
    if not cursor and _MORE.search(e["text"]):
        previous=e.get("recent_public",[])
        cursor=previous[-1].get("attachment_cursor") if previous else None
    if not cursor or not (phase=="tool" or _MORE.search(e["text"])):
        return []
    members=[r for r in s.store.active_attachments(c) if r.get("parent_id")==cursor["group"]]
    if not members:
        return []
    e["attachment_cursor"]=dict(cursor)
    return sorted((r for r in members if r["memory_id"] not in cursor["read"]),
                  key=lambda r:(r["part_index"]<=cursor["last"],r["part_index"]))


def remember_part(e,row):
    if row.get("parent_id"):
        group=row["parent_id"]
        old=e.get("attachment_cursor",{})
        seen=list(old.get("read",())) if group==old.get("group") else []
        if row["memory_id"] not in seen:
            seen.append(row["memory_id"])
        e["attachment_cursor"]={"group":group,"last":row["part_index"],"read":seen}
