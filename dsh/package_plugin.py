"""Assemble an npm-compatible DSH bundle from an allowlist of runtime files."""
import argparse
import gzip
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile


DSH = Path(__file__).resolve().parent
PROJECT = DSH.parent


def runtime_files():
    manifest = json.loads((DSH/"package.json").read_text(encoding="utf8"))
    manifest.pop("scripts", None)
    files = {"package.json":(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode(),
             "LICENSE":(PROJECT/"LICENSE").read_bytes(),
             "README.md":(DSH/"README.package.md").read_bytes(),
             "cordis.patch.yml":(DSH/"cordis.patch.yml").read_bytes()}
    # Use the source map for names rather than collecting stale output or user files.
    for source in (DSH/"src").rglob("*.ts"):
        target = Path("dist")/source.relative_to(DSH/"src").with_suffix(".js")
        files[target.as_posix()] = (DSH/target).read_bytes()
    service = PROJECT/"persona_memory"
    for file in [*service.rglob("*.py"), *sorted((service/"skills").glob("*.md")), service/"retrieval/topics.json", service/"consolidation/lexicon.default.json", *sorted((service/"store/migrations").glob("*.sql"))]:
        files[file.relative_to(PROJECT).as_posix()] = file.read_bytes()
    for entry in manifest["exports"].values():
        if entry.removeprefix("./") not in files:
            raise ValueError(f"Missing declared package export: {entry}")
    return manifest,files


def pack(destination):
    manifest, files = runtime_files()
    destination.mkdir(parents=True,exist_ok=True)
    output = destination/f"{manifest['name']}-{manifest['version']}.tgz"
    with tempfile.NamedTemporaryFile(dir=destination,delete=False) as raw:
        tmp = Path(raw.name)
        try:
            with gzip.GzipFile(filename="",mode="wb",fileobj=raw,mtime=0) as compressed:
                with tarfile.open(fileobj=compressed,mode="w|",format=tarfile.USTAR_FORMAT) as archive:
                    for name, data in sorted(files.items()):
                        info = tarfile.TarInfo("package/"+name)
                        info.size = len(data)
                        info.mode = 0o644
                        archive.addfile(info,io.BytesIO(data))
        except BaseException:
            raw.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp,output)
    finally:
        tmp.unlink(missing_ok=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir",type=Path,default=PROJECT/"插件安装包")
    print(pack(parser.parse_args().out_dir).resolve())
