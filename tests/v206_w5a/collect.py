"""Retain initial fast trials and install fresh evidence under the canonical filenames."""
from base import *
assert sys.argv[1:]==['--fast']
boundary()
assert probe()==10061 and not list(HERE.glob('.cold-*'))
prior=OUT/'before_sync_fix'
prior.mkdir(exist_ok=True)
for phase,canonical in [('offline','regression_contract'),('scale','concurrency_scale_real'),
                         ('foreground','foreground'),('host','dsh_host_matrix'),('recall','recall_real_ollama')]:
    next_file=OUT/f'recheck_{phase}.json'
    dst=OUT/(canonical+'.json')
    old=prior/dst.name
    if old.exists() and not next_file.exists():continue
    latest=read(next_file)
    assert latest['finished'] and latest['production']==snapshot()
    if not old.exists():
        assert read(dst)['production']!=snapshot()
        dst.rename(old)
    assert not dst.exists()
    next_file.rename(dst)
print('independent reports retained',len(list(prior.iterdir())))
