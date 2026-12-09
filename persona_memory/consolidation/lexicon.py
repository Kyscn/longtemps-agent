"""Local consolidation vocabulary. Overrides apply only to lexical evidence tests."""
import copy
import json
import logging
from pathlib import Path
import re

_DEFAULT_DATA = json.loads(Path(__file__).with_name("lexicon.default.json").read_bytes())
_GROUPS = {"negations","negation_patterns","exclusions","predicates","corrections"}


def _words(values):
    return "|".join(map(re.escape, sorted(values,key=len,reverse=True))) or r"(?!)"


class Lexicon:
    def __init__(self,data):
        self.predicates = data["predicates"]
        self.predicate = re.compile(_words(self.predicates))
        self.exclusion = re.compile(_words(data["exclusions"]))
        self.correction = re.compile(_words(data["corrections"]))
        self.negation = re.compile("|".join([_words(data["negations"]), *data["negation_patterns"]]), re.I)

    def normal(self, text):
        # Mask a non-negating homograph before inspecting affixes inside it.
        text = self.exclusion.sub(lambda m:" " * len(m[0]),text)
        return self.predicate.sub(lambda m:self.predicates[m[0]],text)


DEFAULT = Lexicon(_DEFAULT_DATA)


def _entries(values):
    if not isinstance(values,(dict,list)) or len(values)>256:
        raise ValueError("invalid vocabulary")
    terms=list(values)+list(values.values()) if isinstance(values,dict) else values
    if not all(isinstance(x,str) and 0<len(x.strip())<=128 for x in terms):
        raise ValueError("invalid entry")


def load_override(directory):
    """Read workspace/lexicon.override.json. Invalid edits never partially take effect."""
    path=Path(directory)/"lexicon.override.json"
    try:
        with path.open("rb") as f: raw=f.read(65537)
        if len(raw)>65536:raise ValueError("oversized")
        patch=json.loads(raw)
        if not isinstance(patch,dict) or patch.get("schema_version",1)!=1 or patch.keys()-{"schema_version","add","remove"}:
            raise ValueError("unknown format")
        data=copy.deepcopy(_DEFAULT_DATA)
        for op in ("remove","add"):
            groups=patch.get(op,{})
            if not isinstance(groups,dict) or groups.keys()-_GROUPS:raise ValueError("unknown group")
            for key,values in groups.items():
                _entries(values)
                if key=="predicates" and op=="add":
                    if not isinstance(values,dict):raise ValueError("expected aliases")
                    data[key].update(values)
                else:
                    if not isinstance(values,list):raise ValueError("expected list")
                    if op=="remove":
                        if key=="predicates":
                            for word in values:data[key].pop(word,None)
                        else:data[key]=[v for v in data[key] if v not in values]
                    elif key=="negation_patterns":
                        for pattern in values:
                            # Custom regex permits words, alternatives and character classes.
                            # Keep user-edited patterns free of unbounded repetition and backreferences.
                            if not re.fullmatch(r"[\w\u3400-\u9fff\[\]|^-]+",pattern) or re.compile(pattern).search(""):
                                raise ValueError("invalid negation pattern")
                        data[key].extend(values)
                    else:data[key].extend(values)
        return Lexicon(data)
    except FileNotFoundError:
        return DEFAULT
    except (OSError,UnicodeError,ValueError,re.error,RecursionError):
        logging.getLogger(__name__).warning("lexicon.override.json 无法加载，已使用默认语义词表。")
        return DEFAULT
