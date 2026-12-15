"""Versioned, code-owned comparison keys. The extractor supplies only semantic categories."""
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType
import re


DOMAINS = MappingProxyType({
    "residence":"place_travel", "commute":"place_travel", "travel_booking":"place_travel", "travel_trip":"place_travel",
    "work":"work_study", "education":"work_study", "health":"health_body", "diet":"food_daily",
    "routine_hobby":"hobby_creation", "relationship":"family_social", "pet":"family_social",
    "identity_profile":"personal_core", "purchase_tool":"consume_daily", "media_event":"hobby_creation",
    "finance_admin":"finance_admin", "assistant_directive":"meta_companion", "unclassified":"unclassified"})
VALUE_TYPES = frozenset("place org role_title person animal food condition item activity other".split())
FREQUENCY = re.compile(r"每[天周星期年月晚]|隔周|频率|作息|\b(?:daily|weekly|every|frequency)\b", re.I)


@dataclass(frozen=True)
class SlotSpec:
    slot_key: str
    predicate_class: str
    cardinality_mode: str
    mutability: str
    count_unit_kind: str | None


_DEFS = {}
def _register(cls, mode, mutability, names):
    for name in names.split():
        _DEFS[name] = SlotSpec(name, cls, mode, mutability, "count_unit" if mode=="event_instance" else None)


for _cls, _mode, _mut, _names in (
    ("residence","mutex_single","mutable","residence.primary"), ("commute","mutex_single","mutable","commute.mode"),
    ("travel_booking","event_instance","none","booking.transport booking.lodging"),("travel_trip","event_instance","none","trip.visit"),
    ("work","mutex_single","mutable","work.employer work.role"), ("education","mutex_single","mutable","edu.school"),
    ("education","event_instance","none","exam.attempt"), ("education","multi_set","mutable","edu.learning"),
    ("health","multi_set","sticky","health.allergy"), ("health","multi_set","mutable","health.condition health.regimen"),
    ("diet","mutex_single","sticky","diet.identity"), ("diet","multi_set","mutable","diet.pref"),
    ("diet","event_instance","none","diet.meal"), ("routine_hobby","mutex_single","mutable","routine.frequency"),
    ("routine_hobby","multi_set","mutable","hobby.item"), ("relationship","mutex_single","mutable","rel.partner"),
    ("relationship","multi_set","mutable","rel.member"), ("pet","multi_set","mutable","pet.profile"),
    ("identity_profile","mutex_single","sticky","id.hometown id.blood_type id.birthday"),
    ("purchase_tool","mutex_single","mutable","tool.primary_ide tool.primary_device"),
    ("purchase_tool","event_instance","none","purchase.item"), ("media_event","event_instance","none","event.attendance"),
    ("finance_admin","event_instance","none","admin.item"), ("assistant_directive","multi_set","mutable","directive.rule")):
    _register(_cls,_mode,_mut,_names)
REGISTRY = MappingProxyType({2: MappingProxyType(_DEFS.copy())})
FROZEN_V2 = 'bad877e19fc5cd1cbfaad3c4dc9bfe23e63b7853bf8fb4803f03a1f5b057db7a'


def _fingerprint(slots):
    rows = (f"{key}|{s.predicate_class}|{s.cardinality_mode}|{s.mutability}|{s.count_unit_kind}"
            for key,s in sorted(slots.items()))
    return sha256("\n".join(rows).encode()).hexdigest()


def verify_registry_immutability(versions=None):
    versions = REGISTRY if versions is None else versions
    if _fingerprint(versions[2]) != FROZEN_V2:
        raise ValueError("version 2 slot definitions have changed")
    known = {}
    for version in sorted(versions):
        for key, spec in versions[version].items():
            signature = spec.cardinality_mode, spec.mutability
            if known.setdefault(key,signature) != signature:
                raise ValueError(f"slot meaning changed: {key}")
    return True


def derive_slot_key(contract_version, predicate_class, value_type, quote, fact_kind):
    if contract_version not in REGISTRY or predicate_class not in DOMAINS or value_type not in VALUE_TYPES:
        return None
    def has(pattern): return re.search(pattern, quote, re.I) is not None
    c = predicate_class
    if c in ("residence","identity_profile") and has(r"籍贯|老家|出生地|我是[\u3400-\u9fff]{1,10}人(?:[，。！？ ]|$)|hometown|originally from|born in"):
        return "id.hometown"
    if c=="work": return {"org":"work.employer","role_title":"work.role"}.get(value_type)
    if c=="travel_booking": return "booking.lodging" if has("酒店|住宿|民宿|hotel|lodging") else "booking.transport"
    if c=="education":
        if has("考[试证]|科[目一二三四]|exam"): return "exam.attempt"
        return "edu.school" if value_type=="org" else "edu.learning"
    if c=="health":
        if has("过敏|不耐|allerg|intoleran"): return "health.allergy"
        return "health.regimen" if has("医嘱|用药|医生|服药|regimen|prescrib") else "health.condition"
    if c=="diet":
        if has("素食|纯素|vegan|vegetarian"): return "diet.identity"
        return "diet.meal" if fact_kind=="occurred" else "diet.pref"
    if c=="routine_hobby":
        return "routine.frequency" if FREQUENCY.search(quote) else "hobby.item"
    if c=="relationship":return "rel.partner" if has("伴侣|男友|女友|对象|分手|妻子|丈夫|partner|spouse") else "rel.member"
    if c=="identity_profile":
        if has("血型|blood type"):return "id.blood_type"
        return "id.birthday" if has("生日|birthday") else None
    if c=="purchase_tool":
        if has(r"编辑器|开发环境|\bide\b|vscode|pycharm|代码工具|code editor"):return "tool.primary_ide"
        return "tool.primary_device" if fact_kind in ("state","preference") and has("主力|设备|手机|电脑|耳机|device|primary|laptop") else "purchase.item"
    return {"residence":"residence.primary","commute":"commute.mode","travel_trip":"trip.visit",
            "pet":"pet.profile","media_event":"event.attendance","finance_admin":"admin.item",
            "assistant_directive":"directive.rule"}.get(c)
