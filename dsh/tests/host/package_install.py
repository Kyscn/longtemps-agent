"""Exercise the Add Plugin service, restart and offline recall from an installed tarball."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from desktop import sse
from live import cli, ROOT


def verify(package, legacy, upgrade_from=None):
    package = package.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="dsh-bundle-") as scratch:
        tmp = Path(scratch)
        host = tmp/"home"
        env = {**os.environ, "ELECTRON_RUN_AS_NODE":"1","DSH_HOME":str(host),
               "DSH_PERSONA_FAKE_KEY":"synthetic","npm_config_offline":"true","PYTHONPATH":""}
        for key in ("PERSONA_MEMORY_DATA","PERSONA_MEMORY_PROJECT","PERSONA_MEMORY_PYTHON"):
            env.pop(key,None)
        mock = tmp/"offline.cjs"
        mock.write_text("globalThis.fetch = async (url,init) => {\n"
            " if(!String(url).startsWith('http://127.0.0.1:1/')) throw new Error('Offline test refused external network access');\n"
            " const front = (JSON.parse(init.body).tools ?? []).length > 0;\n"
            " return new Response(front ? "+json.dumps(sse("本地测试答复。").decode())+" : "+
            json.dumps(sse('{"proposals":[]}').decode())+",{headers:{'content-type':'text/event-stream'}});\n};",encoding="utf8")
        command = cli()
        if os.name == "nt":
            command = [*command[:-1],"--require",str(mock),command[-1]]
        else:
            env["NODE_OPTIONS"] = '--require "'+str(mock)+'"'
        def run(args):
            process = subprocess.run(command+args,cwd=tmp,env=env,stdin=subprocess.DEVNULL,capture_output=True,
                                     encoding="utf8",errors="replace",timeout=90)
            if process.returncode:
                raise AssertionError((process.stdout+"\n"+process.stderr)[-4200:])
            return process.stdout
        run(["headless","--dump-config"])
        profile = host/"profiles/headless"
        if legacy:
            sys.path.insert(0,str(ROOT/"dsh"))
            from install_desktop import configured_patch
            patch = profile/"cordis.patch.yml"
            patch.write_text(configured_patch(patch.read_text(encoding="utf8") if patch.exists() else "",tmp/"old-data"),encoding="utf8")
        data = tmp/"old-data" if legacy else host/"persona-memory"
        report = tmp/"installed.json"
        driver = tmp/"add.mjs"
        artifact = upgrade_from.resolve(strict=True) if upgrade_from else package
        driver.write_text('import {writeFileSync} from "node:fs";\n'
            'export const name="synthetic-plugin-installer"; export const inject=["pluginManager"];\n'
            'export function apply(ctx){let pending;ctx.on("agent/pre-step",async(_event,next)=>{\n'
            'pending ??= ctx.pluginManager.installBundle('+json.dumps(str(artifact))+',{enabled:true});\n'
            'const result=await pending;writeFileSync('+json.dumps(str(report))+',JSON.stringify(result)); return next(); });}',encoding="utf8")
        layers = [{"id":"llm-deepseek","config":{"baseURL":"http://127.0.0.1:1/anthropic","apiKeyEnv":"DSH_PERSONA_FAKE_KEY"}},
                  {"id":"llm-deepseek-account","disabled":True},{"id":"session-title-llm","disabled":True},
                  {"id":"llm-retry","disabled":True}]
        overlay = tmp/"overlay.yml"
        overlay.write_text(json.dumps([*layers,{"insert":[{"name":driver.as_posix(),"id":"synthetic-plugin-installer"}]}]),encoding="utf8")
        print("Add Plugin:",artifact.name,flush=True)
        run(["headless","--patch",str(overlay),"--json","本地安装检查。"])
        result = json.loads(report.read_text(encoding="utf8"))
        assert result.get("bundle")=="dsh-persona-memory" and artifact.name==f"dsh-persona-memory-{result.get('version')}.tgz",result
        if upgrade_from:
            # Upgrade outside a model's pre-step. The official CLI replaces the
            # existing dependency while preserving the enabled bundle entry.
            print("Update installed bundle:",package.name,flush=True)
            run(["plugin","--profile","headless","add","--offline","--ignore-scripts",str(package)])
        manifest = json.loads((profile/"package.json").read_text(encoding="utf8"))
        assert "dsh-persona-memory" in manifest["dsh"]["profile"]["bundles"]
        package_root = profile/"node_modules/dsh-persona-memory"
        version = json.loads((package_root/"package.json").read_text(encoding="utf8"))["version"]
        assert package.name==f"dsh-persona-memory-{version}.tgz",version
        for path in ("dist/index.js","dist/client.js","persona_memory/app/service.py","cordis.patch.yml"):
            assert (package_root/path).is_file(),path
        inspection = tmp/"inspection.json"
        inspect_driver = tmp/"inspect.mjs"
        inspect_driver.write_text('import {writeFileSync} from "node:fs";\n'
            'export const inject=["loader"];export function apply(ctx){ctx.on("agent/pre-step",async(_e,next)=>{\n'
            'const rows=[...ctx.loader.entries()].map(e=>({id:e.options.id,name:e.options.name,disabled:e.disabled,'
            'status:e.fiber?.state})).filter(r=>r.id?.includes("persona"));\n'
            'writeFileSync('+json.dumps(str(inspection))+',JSON.stringify(rows));return next();});}',encoding="utf8")
        overlay.write_text(json.dumps([*layers,{"insert":[{"name":inspect_driver.as_posix(),"id":"test-inspect"}]}]),encoding="utf8")
        reply = run(["headless","--patch",str(overlay),"--json","独立安装的测试项目使用纸鹤图标。"])
        assert "本地测试答复" in reply,reply[-1500:]
        import sqlite3
        with closing(sqlite3.connect((data/"memory.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
            persisted = db.execute("select count(*) from versions where collection='turns' and value like '%纸鹤图标%'").fetchone()[0]
            assert persisted, ([(str(p.relative_to(tmp)),p.stat().st_size) for p in tmp.rglob("memory.sqlite3")],
                               inspection.read_text(encoding="utf8"),(profile/"cordis.patch.yml").read_text(encoding="utf8"))
        if legacy:
            source = (profile/"cordis.patch.yml").read_text(encoding="utf8")
            assert "disabled: true" in source and "old-data" in source,source
            assert not (host/"persona-memory/memory.sqlite3").exists()
        return {"legacy":legacy, "upgrade_from":upgrade_from.name if upgrade_from else None, "version":version, "package":result["bundle"],
                "add_plugin":True, "post_restart_chat_persisted":True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package",type=Path)
    parser.add_argument("--legacy",action="store_true")
    parser.add_argument("--upgrade-from",type=Path,help="install this older local bundle first")
    args = parser.parse_args()
    print(json.dumps(verify(args.package,args.legacy,args.upgrade_from),ensure_ascii=False))
