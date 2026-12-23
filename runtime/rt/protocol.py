from engine.ledger_views import wire, string
from engine.write_session import parse
from .handles import check, public_text


def query(step):
    if type(step) is not dict or 'search' not in step:
        return None
    calls = step['search']
    check(set(step)=={'search'} and type(calls) is list and len(calls)==1)
    word = string(calls[0],64)
    check(not any(c.isspace() for c in word))
    return word


def excerpt(text, span):
    check(type(span) is list and len(span)==2 and all(type(i) is int for i in span))
    a,b = span
    check(0<=a<b<=len(text))
    return text[a:b]


def answer(obj, rows):
    check(type(obj) is dict and set(obj)=={'utterance','disposition','claims'})
    text = public_text(string(obj['utterance'],8192))
    claims = obj['claims']
    check(obj['disposition'] in ('ANSWER','CLARIFY','CONVERSE','ABSTAIN'))
    check(type(claims) is list and len(claims)<=32 and len(wire(claims))<=16384)
    check(not claims or obj['disposition']=='ANSWER')
    parents = {r['ref'] for r in rows if r['may_be_claimed_parent']}
    spans = []
    for item in claims:
        check(type(item) is dict and set(item)=={'span','refs'})
        excerpt(text,item['span'])
        a,b = item['span']
        check(all(b<=x or a>=y for x,y in spans))
        spans.append((a,b))
        refs = item['refs']
        check(type(refs) is list and 1<=len(refs)<=12 and len(wire(refs))<=1024 and
              all(type(k) is str and k in parents for k in refs) and len(set(refs))==len(refs))
    return obj


def proposals(batch, raw, rows):
    check(type(batch) is list and len(batch)<=6)
    parents = {r['ref'] for r in rows if r['may_be_claimed_parent']}
    replaced = set()
    for item in batch:
        parse(item)
        check(item['op']=='cue' and item['kind']=='PROSPECTIVE' and 'trigger_anchors' in item and 'ttl' not in item)
        public_text(item['text'])
        check(raw in item['claimed_source_refs'] and set(item['claimed_source_refs'])<=parents)
        if 'supersedes' in item:
            k = item['supersedes']
            check(k not in replaced and any(r['ref']==k and r['ledger']==3 for r in rows))
            replaced.add(k)
    return batch
