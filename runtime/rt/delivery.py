from dataclasses import dataclass
from engine.ledger_views import wire
from .handles import check


@dataclass(frozen=True)
class TurnLink:
    turn_id: str
    user_ref: str
    reply_ref: str
    delivery_state: str


def assemble(a, links, raw, boundary_ids, budget):
    by_reply = {t.reply_ref:t for t in links if t.delivery_state=='DELIVERED'}
    pairs = []
    for key in reversed(a.recent_refs()):
        link = by_reply.get(key)
        if not link or not link.user_ref or not link.reply_ref:
            continue
        try:
            u,r = a._own(link.user_ref),a._own(key)
            if u['type']!='raw' or r['type']!='reply' or not a._visible(link.user_ref):
                continue
            if (a.operation_status(link.turn_id+'/raw').get('result')!=link.user_ref or
                    a.operation_status(link.turn_id+'/deliver').get('result')!=key):
                continue
            pairs.append([link.user_ref,key])
        except ValueError:
            continue

    # Preflight each row through Authority. Only the last read session supplies the model.
    def measure(refs):
        token,rows = a.begin_read(refs)
        a._sessions.pop(token,None)
        return rows

    current = measure([raw])
    size = lambda rows: sum(len(r['text'].encode()) for r in rows)
    left = budget-size(current)
    recent = []
    dropped = 0
    boundaries = list(dict.fromkeys(k for k in boundary_ids if k!=raw))
    check(len(boundaries)<=23,'CONTEXT_LIMIT')
    extra = measure(boundaries)
    selected = []
    for pair in pairs:
        rows = [measure([k])[0] for k in pair]
        n = size(rows)
        trial = rows+recent
        if dropped or n>left or len(trial)+len(extra)+1>24 or len(wire(trial+extra+current))>65536:
            dropped += n
        else:
            left -= n
            recent = trial
            selected = pair+selected
    keys = list(dict.fromkeys(selected+boundaries+[raw]))
    token,rows = a.begin_read(keys)
    return token,rows,dict(recent_available=len(pairs),recent_sent=len(selected)//2,dropped_bytes=dropped)


def confirm(a, turn):
    did = turn+'/deliver'
    try:
        state = a.confirm_delivery(did,op_id=turn+'/confirm')
        check(state=='DELIVERED','DELIVERY_ABORTED',409)
    except Exception:
        if a.operation_status(turn+'/confirm').get('result')!='DELIVERED':
            a.abort_delivery(did)
            check(False,'DELIVERY_ABORTED',409)


def deliver(a, turn, token, obj, hook):
    did = turn+'/deliver'
    a.deliver(token,did,obj,op_id=did)
    hook('delivered')
    confirm(a,turn)
    hook('confirmed')
    return a.operation_status(did)['result']


def recover(a,turn):
    raw,reply,confirmed,write = [a.operation_status(turn+'/'+op) for op in ('raw','deliver','confirm','write')]
    key = reply.get('result')
    if key and not confirmed.get('result'):
        if a._own(key)['status']=='PENDING_DELIVERY':
            confirm(a,turn)
            confirmed = a.operation_status(turn+'/confirm')
    return raw.get('result'),key,confirmed.get('result'),write.get('result')
