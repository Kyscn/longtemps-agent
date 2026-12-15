import os, subprocess, sys, tempfile, zipfile
from contextlib import contextmanager
from pathlib import Path
from audit import ROOT,HERE,BASE,OLD

@contextmanager
def export(version):
    with tempfile.TemporaryDirectory(prefix="lt206-") as tmp:
        path=Path(tmp)
        env={k:v for k,v in os.environ.items() if k.upper() in
             {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT"}}
        env.update(PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1",HOME=tmp,APPDATA=tmp,LOCALAPPDATA=tmp,
                   USERPROFILE=tmp,TEMP=tmp,TMP=tmp,TMPDIR=tmp)
        z=path/"source.zip"
        subprocess.run(["git","-c","core.autocrlf=false","archive","--format=zip","-o",z,
                       {"v1":OLD,"v2":BASE}[version]],cwd=ROOT,check=True)
        with zipfile.ZipFile(z) as f:f.extractall(tmp)
        subprocess.run(["node","src/host/build.mjs"],cwd=path/"dsh",env=env,check=True)
        yield path,env

