"""Resolve an ordinary Chinese field question against an existing evidenced attribute."""
import re

from .relevance import _entity_groups, _evidenced_attributes, _term


_PREFIX = re.compile(r"^(?:(?:请问|请告诉我|告诉我|请帮我查一下|帮我查一下|"
                     r"(?:我想(?:请你)?|请你?|麻烦你?)?(?:(?:帮|替)我)?(?:核实|核对|查证|确认)(?:一下|下)?|"
                     r"(?:你)?(?:还记得|记不记得|记得)|之前|当时)[，,：:\s]*)+")
_QUALIFIER = re.compile(r"(?:(?:请)?(?:只报|只要|只答|只回复|只回答|仅报|仅回答)(?:出)?(?:该|这个)?"
                        r"(?:验收编号|编号|号码|代号|编码|答案|结果)(?:即可|就好|就行)?|"
                        r"(?:不必|不用|不要)查文件|(?:想不起来|不知道|不记得)就说不知道)")
_ENDING = re.compile(r"(?:是(?:什么|多少|哪(?:个|一个))|叫(?:什么|啥)|"
                     r"有多少|是多少|是什么来着|来着|吗|呢)[呢啊来着\s]*$")
_NAME = re.compile(r"[\w· -]{2,64}")
_FIELD = re.compile(r"[\w -]{1,24}")
_GENERIC = {"这个", "那个", "这里", "那里", "我们", "项目", "这个项目", "本项目", "名字", "编号"}
_IDENTIFIERS = {"编号": {"number", "no", "id", "code"}, "号码": {"number", "no"},
                "代号": {"code", "codename"}, "编码": {"code", "id"}}
_ASSIGNMENT = r"(?:\s|[：:=]|定为|设为|设置为|指定为|选为|改为|叫做|叫作|叫|为|是)*[「『“\"‘《]?\s*"
_OCCASIONS = {"这次":"current","本次":"current","这一次":"current","这回":"current",
              "上次":"previous","上一次":"previous","上回":"previous",
              "下次":"next","下一次":"next","下回":"next"}
_OCCASION = re.compile("|".join(sorted(_OCCASIONS, key=len, reverse=True)))
_HAN = re.compile(r"[\u3400-\u9fff]{2,}")
_SOURCE_ASK = re.compile(r"(.+?)(?:是(?:我在)?哪(?:次|段)聊天(?:里|中)?(?:我)?(?:说|提)(?:过|到)?的)"
                         r"[？?，,。\s]*(?:(?:我的)?原话是什么|我当时怎么说的)?[？?。\s]*$")
_NAME_QUESTION = re.compile(r"(.+?)(?:叫(?:做|作)?(?:什么|啥)(?:名[字称]?)?|"
                            r"(?:的)?名[字称](?:是|叫)(?:什么|啥))(?:来着)?[呢啊呀吗\s]*$")
_DETERMINER = re.compile(r"^(?:有(?:一|两)?|那一?|这一?|一)(?:只|条|匹|艘|辆|架|座|棵|株|盆|本|件|台|把|个)")
_NAME_KEYS = {"name", "名字", "名称", "姓名", "叫", "叫做", "叫作"}


def identifier_field(label):
    return label.endswith((*_IDENTIFIERS, "领取号"))


def _simple_field(owner, label):
    if len(owner) > 16 or owner.endswith("之间"):
        return False
    # A conjunction joins two subjects. Retain a short proper-name prefix such as X和YZ.
    if re.search(r".(?:与|跟).|.{2}和.{2}|^.和.$", owner):
        return False
    if re.search(r"^[我你](?:们)?(?:现在|最近|以前|正在|常常|曾经|刚|去|在|做|有|想|要|会|给|为|把|将)", owner):
        return False
    if re.search(r"(?:给|向|为|替).+(?:提供|介绍|推荐|提出|讲解|做|写|选|找)", owner):
        return False
    return not re.search(r"比|更|有没有|是不是|能否|可[以否]|是否|能不能", label)


def _name_question(text, spec):
    match = _NAME_QUESTION.fullmatch(text)
    if not match or re.search(r"帮.{0,8}(?:想|起|选|取)|(?:打算|应该|可以|想让|如果|假设|假如|试试|比如|不如|要不要|该)(?:.{0,8})叫", text):
        return None
    noun = _DETERMINER.sub("", match[1]).strip()
    modifier, _, owner = noun.rpartition("的")
    if not re.fullmatch(r"[\w· -]{1,64}", owner) or owner in {"你", "我", "它", "他", "她", "自己", "你自己", "我自己"}:
        return None
    # An explicit field can itself take 叫什么 (e.g. 展厅的验收编号叫什么).
    if identifier_field(owner):
        return None
    # Possessors and descriptive qualifiers distinguish individuals. A subjective
    # adjective can be omitted when there is just one evidenced name.
    required = modifier if not re.fullmatch(r"(?:很|特别|非常)?(?:可爱|漂亮|好看)", modifier) else ""
    return {**spec, "intent": "exact", "named_fact": (_term(owner), "名字"), "name_question": True,
            **({"owner_modifier": required} if required else {})}


def _naming_prefix(subject, modifier):
    who = re.escape(subject)
    if modifier and not subject.startswith(modifier + "的"):
        who = re.escape(modifier) + "的" + who
    verb = r"\s*[，,]?\s*(?:的?(?:名字|名称|姓名)\s*(?:是|为|叫)|(?:名叫|叫(?:做|作)?|(?:取名|命名|起名)(?:为|叫)?))"
    return who + verb + r"\s*[「『“\"‘《]?\s*"


_NAME_END = r"(?=$|[」』”\"’》\s。！？，、；,.!?;])"
_NAME_WORD = r"([A-Za-z0-9\u3400-\u9fff](?:[A-Za-z0-9\u3400-\u9fff·.\-]{0,22}[A-Za-z0-9\u3400-\u9fff])?)"
_UNCERTAIN_NAME = re.compile(r"什么|哪个|谁|名字|名称|^(?:啥|吗|呢|叫做|叫作|是|为|不详|未知|不知道)$|[吗呢]$")


def name_statement_quote(witness, subject, value, modifier=""):
    """Return the literal naming assertion admitted by the same evidence checks."""
    from persona_memory.consolidation.grounding import direct_statement
    pattern = _naming_prefix(subject, modifier) + re.escape(str(value)) + _NAME_END
    for sentence in re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]?", witness):
        clause = sentence[0]
        for hit in re.finditer(pattern, clause):
            # Quoted names are fine; somebody else's statement about a name is not.
            lead = clause[:hit.start()]
            report = r"(?:说(?:过|道)?|提到|转述|写道|台词|告诉我)"
            prior = witness[:sentence.start() + hit.start()]
            if (not re.search(report + r"[：:，,\s「『“\"].*$", lead)
                    and not re.search(report + r"[：:，,\s]*(?:“[^”]*|「[^」]*|『[^』]*|\"[^\"]*)$", prior)
                    and not re.search(r"(?:不是|并非|不确定|难道|否认)[「『“\"\s]*$", lead)
                    and direct_statement(clause, hit[0])):
                end = hit.end()
                if clause[end:end+1] in {"」", "』", "”", "’", '"', "》"}:
                    end += 1
                return clause[hit.start():end]
    return None


def name_in_statement(witness, subject, value, modifier=""):
    return name_statement_quote(witness, subject, value, modifier) is not None


def extract_witnessed_names(witness, subject, modifier=""):
    """Collect bounded literal names, then verify each against its own assertion."""
    if not subject:
        return []
    pattern = _naming_prefix(subject, modifier) + _NAME_WORD + _NAME_END
    names = []
    for match in re.finditer(pattern, witness):
        value = match[1]
        # An unqualified subject must start a noun phrase, not the suffix of an unrelated noun.
        lead = witness[:match.start()]
        if lead and re.search(r"[\w]$", lead) and not re.search(r"(?:的|我|有|[只条匹艘辆架座棵株盆本件台把个])$", lead):
            continue
        if not _UNCERTAIN_NAME.search(value) and name_in_statement(witness, subject, value, modifier):
            if value not in names:
                names.append(value)
    return names


def has_name_field(memory, owner, names=()):
    subjects = {_term(name) for name in (owner, *names)}
    return any(isinstance(a, dict) and _term(a.get("key")) in _NAME_KEYS
               and _term(a.get("subject")) in subjects for a in memory.get("attributes") or ())


def _request_text(text):
    """Keep sentence boundaries and peel off only known answer-format instructions."""
    sentences, strict = [], False
    for sentence in re.split(r"[。！？?!；;\n]+", text):
        clauses = []
        for clause in re.split(r"[，,]", sentence):
            part = clause.strip()
            if _QUALIFIER.fullmatch(part):
                strict |= part.removeprefix("请").startswith(("只", "仅"))
            elif part:
                clauses.append(part)
        if clauses:
            sentences.append("，".join(clauses))
    return "？".join(sentences), strict


def named_fact_query(spec):
    """Only use an object and field that the user actually named in this question."""
    from .query import _ASKED
    if spec.get("intent") in {"period", "standing_rule"} or spec.get("prefetch_eligible") or spec.get("quoted_utterance"):
        return spec
    if any(re.search(pattern, spec["query_text"]) for _, pattern in _ASKED):
        return spec
    text, strict = _request_text(spec["query_text"])
    text = _PREFIX.sub("", text)
    source_ask = _SOURCE_ASK.fullmatch(text)
    if source_ask:
        noun = source_ask[1].strip()
    else:
        if "？" in text:
            return spec
        if "，" in text:
            # A pause can separate a named field from its question word. An
            # additional request or assertion is not part of a single lookup.
            stem, tail = text.split("，", 1)
            if not _ENDING.fullmatch(tail) or _ENDING.search(stem):
                return spec
            text = stem + tail
        naming = _name_question(text, spec)
        if naming:
            if strict:
                naming["strict_field_reply"] = True
            return naming
        ending = _ENDING.search(text)
        if not ending:
            return spec
        if (ending[0].startswith("呢") and not re.search(r"[?？]", spec["query_text"])
                and not _PREFIX.match(spec["query_text"].strip())):
            return spec
        noun = text[:ending.start()].strip()
    leading = _OCCASION.match(noun)
    if leading:
        noun = noun[leading.end():].removeprefix("的").strip("，, ")
    occasion = _OCCASION.search(noun)
    if leading and occasion and _OCCASIONS[leading[0]] != _OCCASIONS[occasion[0]]:
        return spec
    if occasion and occasion.start() >= 2 and occasion.end() < len(noun):
        owner = noun[:occasion.start()].removesuffix("的")
        label = noun[occasion.end():].removeprefix("的")
    else:
        occasion = leading
        owner, sep, label = noun.rpartition("的")
        if not sep:
            suffix = next((s for s in ("验收编号", "领取号", *_IDENTIFIERS) if noun.endswith(s)), None)
            if not suffix:
                return spec
            owner, label = noun[:-len(suffix)], suffix
    assignment = re.fullmatch(r"(?:我(?:们)?(?:给|为)|给|为)(.+?)(?:设定|设置|选定|确定|定|设|选|取|起)", owner)
    owner = _term(assignment[1] if assignment else owner).strip("「」『』“”《》 ")
    label = _term(label)
    if owner in _GENERIC or not _NAME.fullmatch(owner) or not _FIELD.fullmatch(label):
        return spec
    if not (identifier_field(label) or occasion or source_ask or strict or _simple_field(owner, label)):
        return spec
    return {**spec, "intent": "exact", "named_fact": (owner, label),
            **({"strict_field_reply": True} if strict else {}),
            **({"occasion":_OCCASIONS[occasion[0]]} if occasion else {}),
            **({"source_requested":True} if source_ask else {})}


def compatible_field_body(memory, owner, label):
    """Only veto an explicit assignment of this field to a different object."""
    pattern = r"(?:^|[，,。！？!?；;：:\n])\s*([\w· -]{1,32}?)的" + re.escape(label) + r"\s*(?:是|为|[：:=])"
    subjects = {_term(s) for s in re.findall(pattern, memory.get("body", "").casefold())}
    if not subjects or owner in subjects:
        return True
    return any(owner in group and group.intersection(subjects) for group in _entity_groups(memory))


def chinese_short_name(owner):
    return bool(_HAN.fullmatch(owner))


def matching_owners(memory, owner, witnesses):
    """Names come from active evidence, independent of whether a particular field was stored."""
    from persona_memory.consolidation.grounding import direct_statement
    names = {}
    for item in memory.get("entities", []):
        if isinstance(item, dict):
            name = item.get("name") or item.get("key")
            if name:
                alternatives = item.get("aliases") or ()
                names.setdefault(name, set()).update([alternatives] if isinstance(alternatives, str) else alternatives)
        elif isinstance(item, str):
            names.setdefault(item,set())
    aliases = memory.get("entity_aliases", memory.get("aliases"))
    if isinstance(aliases, dict):
        for name, alternatives in aliases.items():
            names.setdefault(name,set()).update([alternatives] if isinstance(alternatives,str) else alternatives or ())
    bound = {_term(alias) for group in names.values() for alias in group}
    for attr in _evidenced_attributes(memory):
        if attr["evidence"] in witnesses and _term(attr["subject"]) not in bound:
            names.setdefault(attr["subject"],set())
    hits = {}
    for name, alternatives in names.items():
        terms = {_term(n) for n in (name, *alternatives)}
        exact = owner in terms
        if not exact and not any(_matches_name(n, owner) or chinese_short_name(owner) and
                                 (n.startswith(owner) or n.endswith(owner)) for n in terms):
            continue
        if any(direct_statement(w, name) for w in witnesses.values()):
            hits[name] = 2 if owner == _term(name) else 1
    return hits


def occasion_matches(occasion, value, witness, owner, field):
    """A scope word in another assertion cannot qualify the requested value."""
    for clause in re.split(r"[。；;！？!?\n，,]", witness):
        marks = {_OCCASIONS[m[0]] for m in _OCCASION.finditer(clause)}
        if (marks == {occasion} and owner in clause and
                re.search(re.escape(field) + _ASSIGNMENT + re.escape(str(value)) + r"(?![\w\d])", clause)):
            return True
    return False


def _matches_name(name, owner):
    return name == owner or (len(owner) >= 3 and name.startswith(owner))


def _field_strength(label, attr, body):
    key = _term(attr["key"])
    if label == "名字" and key in _NAME_KEYS:
        return 3
    if label == key:
        return 3
    value = re.escape(_term(str(attr["value"])))
    def says(field):
        return re.search(re.escape(field) + _ASSIGNMENT + value, body) is not None
    if says(label):
        return 3
    for suffix, keys in _IDENTIFIERS.items():
        if not label.endswith(suffix):
            continue
        qualifier = label[:-len(suffix)]
        if qualifier and qualifier not in _term(attr["subject"]):
            continue
        if says(suffix):
            return 2
        if re.split(r"[_\W]+", key)[-1] in keys:
            return 1
    return 0


def resolve_named_fact(spec, memory, *, exact_owner=False):
    """Translate the literal field into this row's key, retaining all query constraints."""
    owner, label = spec["named_fact"]
    groups = _entity_groups(memory, include_unbound_aliases=False)
    def matches_owner(name):
        return name == owner if exact_owner else _matches_name(name, owner)
    named = set().union(*(g for g in groups if any(matches_owner(n) for n in g)))
    attrs = _evidenced_attributes(memory)
    body = _term(memory.get("body"))
    subjects = {_term(a["subject"]) for a in attrs}
    clauses = re.split(r"[。；，,.!?;！？\n]", body) if len(subjects) > 1 else []
    matches = {}
    for attr in attrs:
        subject = _term(attr["subject"])
        if subject not in named and not matches_owner(subject):
            continue
        if spec.get("asked_subject") and _term(spec["asked_subject"]) not in {owner, subject}:
            continue
        if attr["polarity"] == "affirmed":
            evidence = body
            if clauses:
                evidence = "。".join(c for c in clauses if (owner in c or subject in c)
                                    and not any(other in c for other in subjects - {subject}))
            weight = _field_strength(label, attr, evidence)
            if weight:
                pair = (attr["subject"], attr["key"])
                matches[pair] = max(matches.get(pair, 0), weight)
    best = max(matches.values(), default=0)
    winners = [pair for pair, weight in matches.items() if weight == best]
    if len(winners) != 1:
        return None
    subject, key = winners[0]
    group = [a for a in attrs if (a["subject"], a["key"]) == (subject, key)]
    positive = {str(a["value"]) for a in group if a["polarity"] == "affirmed"}
    if len(positive) != 1 or any(str(a["value"]) in positive for a in group if a["polarity"] == "denied"):
        return None
    # The object may be indexed only as an attribute subject in older rows.
    entities = [n for g in groups if _term(subject) in g for n in g if matches_owner(n)]
    return {**spec, "entities": sorted(set(entities)), "asked_subject": subject, "asked_key": key,
            **({"reference_unresolved": False} if spec.get("name_question") else {})}
