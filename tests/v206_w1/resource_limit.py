"""Restrict the entire inherited process tree, including Node -> Python."""
import ctypes
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CPU_LIMIT = max(1,(os.cpu_count() or 1)//2)
THREADS = dict.fromkeys(("OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS"),"1")
os.environ.update(THREADS)
if os.name == "nt":
    kernel=ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype=ctypes.c_void_p
    handle=ctypes.c_void_p(kernel.GetCurrentProcess())
    current, system=ctypes.c_size_t(), ctypes.c_size_t()
    assert kernel.GetProcessAffinityMask(handle,ctypes.byref(current),ctypes.byref(system))
    mask=sum([1<<i for i in range(64) if current.value & 1<<i][:CPU_LIMIT])
    assert kernel.SetProcessAffinityMask(handle,ctypes.c_size_t(mask))
    assert kernel.SetPriorityClass(handle,subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    assert kernel.GetProcessAffinityMask(handle,ctypes.byref(current),ctypes.byref(system))
    EVIDENCE=dict(mask=hex(current.value),cores=current.value.bit_count(),priority=kernel.GetPriorityClass(handle))
    assert EVIDENCE["cores"]<=CPU_LIMIT and EVIDENCE["priority"]==subprocess.BELOW_NORMAL_PRIORITY_CLASS
    class Limited(subprocess.Popen):
        def __init__(self,*args,**kwargs):
            kwargs["creationflags"]=kwargs.get("creationflags",0)|subprocess.BELOW_NORMAL_PRIORITY_CLASS|subprocess.CREATE_NO_WINDOW
            super().__init__(*args,**kwargs)
    subprocess.Popen=Limited
else:
    if hasattr(os,"sched_getaffinity"):
        os.sched_setaffinity(0,sorted(os.sched_getaffinity(0))[:CPU_LIMIT])
    EVIDENCE=dict(cores=CPU_LIMIT)

def isolated(root):
    env={k:v for k,v in os.environ.items() if k.upper() in
         {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT"}}
    offline=root/"tests/v206_bench/offline"
    env.update(THREADS,PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1",
               PYTHONPATH=str(offline),NODE_OPTIONS='--require="'+(offline/"block.cjs").as_posix()+'"')
    env.update(dict.fromkeys(("HOME","APPDATA","LOCALAPPDATA","USERPROFILE","TEMP","TMP","TMPDIR"),str(root)))
    return env
