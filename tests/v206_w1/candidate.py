from contextlib import contextmanager
import shutil, subprocess, tempfile
from pathlib import Path
from resource_limit import ROOT, isolated

@contextmanager
def candidate():
    with tempfile.TemporaryDirectory(prefix=".cold-",dir=ROOT/"tests/v206_w1") as tmp:
        path=Path(tmp)
        paths=subprocess.check_output(["git","ls-files","-z","--cached","--others","--exclude-standard"],cwd=ROOT).decode()
        for name in filter(None,paths.split("\0")):
            if name.startswith(("tests/v206_w1/.cold-","tests/v206_w1/reports/","dsh/dist/")):continue
            if not (ROOT/name).is_file():continue
            (path/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,path/name)
        env=isolated(path)
        build=subprocess.run(["node","src/host/build.mjs"],cwd=path/"dsh",env=env,capture_output=True)
        if build.returncode: raise RuntimeError(build.stderr.decode("utf8","replace"))
        yield path,env
