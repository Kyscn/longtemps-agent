import re, subprocess, json, unicodedata
from pathlib import Path
from hashlib import sha256
from corpus import cases
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE="04f6aa4f826468706cd08eb852ee3a013f9ed72e"
OLD="57f028f4e4bdcfbdb24983dd801da5eb945f20df"
def norm(s):
    return "".join(re.findall("[a-z一-鿿]",unicodedata.normalize("NFKC",s).casefold()))
def grams(s):
    return {s[i:i+4] for i in range(len(s)-3)}
def audit(data):
    files={}
    strings=[]
    literal=set()
    for path in subprocess.check_output(["git","ls-tree","--name-only","-rz",BASE],cwd=ROOT).decode().split("\0"):
        p=Path(path)
        if not path or not ("tests" in p.parts or p.parts[0] in ("docs","evaluation","benchmarks","examples","contracts") or p.suffix in (".md",".txt",".rst")):continue
        raw=(ROOT/p).read_bytes()
        files[path]=sha256(raw).hexdigest()
        if p.suffix in (".png",".jpg"):continue
        s=raw.decode("utf-8-sig")
        strings.append(norm(s))
        literal.update(grams(unicodedata.normalize("NFKC",s).casefold()))
        if p.suffix==".json":
            strings.append(norm(json.dumps(json.loads(s),ensure_ascii=False)))
    prior="\n".join(strings)
    seen=grams(prior)
    result={}
    for c in data:
        utterances=[r[k] for r in c["rows"] for k in ("text","reply","tool","attachment") if k in r]
        g=set().union(*(grams(norm(s)) for s in utterances))
        raw=set().union(*(grams(unicodedata.normalize("NFKC",s).casefold()) for s in utterances))
        result[c["id"]]=dict(count=len(g),literal_count=len(raw),hits=sorted((g&seen)|(raw&literal)),names=[n for n in c["names"] if norm(n) in prior])
    return dict(files=files,cases=result,gram_hits=sum(len(r["hits"]) for r in result.values()),
                name_hits=sum(len(r["names"]) for r in result.values()),
                normalization="NFKC casefold literal (including punctuation and digits) AND Han + a-z concatenation per utterance; annotated names checked as substrings")
if __name__=="__main__":
    a=audit(cases())
    print(len(a["files"]),a["gram_hits"],a["name_hits"])
    print(sorted({x for r in a["cases"].values() for x in r["hits"]+r["names"]}))

