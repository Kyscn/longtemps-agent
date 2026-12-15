"""Check the guard totals and the independent offline contract without rewriting any reports."""
from base import *
from arms import ARMS
assert sys.argv[1:]==['--fast']
boundary()
data=read(OUT/'arm_guardrails.json')
assert data['finished'] and len(data['rows'])==124
print('guard errors',data['errors'])
for arm in ARMS:
    results={key:v['rows'][arm] for key,v in data['rows'].items()}
    assert len([k for k in results if k.startswith('P')])==60
    assert len([k for k in results if k.startswith('S')])==64
    print(arm,'failed',[(key,row['status']) for key,row in results.items() if not row['ok'] or not row['native']],
          'not quiet',[k for k,r in results.items() if k.startswith('S') and not r['quiet']],
          'leaks',[k for k,r in results.items() if r.get('detail',{}).get('leaks')])
reg=read(OUT/('recheck_offline.json' if (OUT/'recheck_offline.json').exists() else 'regression_contract.json'))
prior=read(ARCHIVE/'regression_contract.json')
assert reg['contract']['results']==prior['contract']['results'] and reg['quality']==prior['quality']
print('regression contract verified',reg['quality'])
