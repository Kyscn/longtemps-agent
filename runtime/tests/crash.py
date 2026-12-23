import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from rt.service import RuntimeService


def stop(phase):
    if phase==sys.argv[2]:
        os._exit(71)


with RuntimeService(sys.argv[1],hook=stop) as svc:
    sid = svc.load_role('neutral_ref','fixture',write_mode='sync')['session_id']
    svc.chat_turn(sid,'crash-fixture')
