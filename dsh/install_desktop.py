"""Register the legacy source checkout. Packaged desktop installs use DSH's Add Plugin."""

import argparse
import codecs
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
ENTRY = PROJECT / "dsh" / "dist" / "index.js"
BEGIN = "# BEGIN persona-memory (install_desktop.py)"
END = "# END persona-memory (install_desktop.py)"
PLUGIN_ID = re.compile(r"""(?:^|[\s,{])["']?id["']?\s*:\s*["']?persona-memory["']?(?=[\s,\]}#]|$)""")


def configured_patch(source, data_dir):
    new_line = "\r\n" if "\r\n" in source else "\n"
    def quoted(path):
        return json.dumps(path.as_posix(), ensure_ascii=False)

    block = new_line.join((BEGIN, "- insert:", "    - id: persona-memory",
                           "      name: " + quoted(ENTRY), "      config:",
                           "        projectRoot: " + quoted(PROJECT),
                           "        dataDir: " + quoted(data_dir),
                           "        python: " + quoted(Path(sys.executable).resolve()), END))
    managed = re.compile("^" + re.escape(BEGIN) + r"\r?\n[\s\S]*?^" + re.escape(END) + r"(?=\r?$)", re.M)
    match = managed.search(source)
    if source.count(BEGIN) != int(bool(match)) or source.count(END) != int(bool(match)):
        raise ValueError("配置中的 persona-memory 安装标记不完整或重复，请检查原文件。")
    rest = source if match is None else source[:match.start()] + source[match.end():]
    if any(PLUGIN_ID.search(line) for line in rest.splitlines() if not line.lstrip().startswith("#")):
        raise ValueError("已有手工配置的 persona-memory 条目，请先核对现有设置。")
    if match:
        return source[:match.start()] + block + source[match.end():]

    # Desktop emits a block sequence or an empty list. Keep comments and unrelated settings byte-for-byte.
    tail = re.search(r"(?m)^\.\.\.[ \t]*(?:#[^\r\n]*)?\r?$(?:\n[ \t\r\n]*)?\Z", source)
    before = source[:tail.start()] if tail else source
    content = [line for line in before.splitlines()
               if line.strip() and not line.lstrip().startswith("#") and not re.fullmatch(r"---(?:\s+#.*)?", line)]
    if len(content) == 1 and re.fullmatch(r"[ \t]*\[\s*\][ \t]*(?:#.*)?", content[0]):
        before = re.sub(r"(?m)^[ \t]*\[[ \t]*\][ \t]*", "", before, count=1)
    elif content and (not re.match(r"^-(?:\s|$)", content[0]) or any(
            line.startswith(("---", "...")) for line in content)):
        raise ValueError("桌面配置需要使用一个 YAML 列表。请检查现有文件的格式。")
    if before and not before.endswith("\n"):
        before += new_line
    return before + block + new_line + (source[tail.start():] if tail else "")


def current_bytes(path):
    return path.read_bytes() if path.exists() else None


def install(target, old, new):
    backup = target.with_name(target.name + ".before-persona-memory.bak")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".persona-memory-", delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(new)
            temp.flush()
            os.fsync(temp.fileno())
        except BaseException:
            temp.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if current_bytes(target) != old:
            raise ValueError("桌面配置刚被另一程序修改，请重新运行安装命令。")
        if old is not None and not backup.exists():
            with backup.open("xb") as dest:
                dest.write(old)
        if current_bytes(target) != old:
            raise ValueError("桌面配置在写入前已变动，请重新运行安装命令。")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    if old is not None:
        print("首次安装前的备份：", backup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只核对桌面注册，不写配置")
    parser.add_argument("--data-dir", type=Path, default=PROJECT / "本地数据")
    args = parser.parse_args()
    home = Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh").expanduser()
    profile = home / "profiles" / "desktop"
    if not (profile / "package.json").is_file():
        raise ValueError("请先打开一次 DeepSeek Harness 桌面版初始化配置，然后完全退出。")
    manifest = json.loads((profile / "package.json").read_text(encoding="utf-8-sig"))
    for pkg_name in ("longtemps-dsh", "dsh-persona-memory"):
        if pkg_name in manifest.get("dependencies", {}):
            selected = pkg_name in manifest.get("dsh", {}).get("profile", {}).get("bundles", [])
            print(f"DSH 插件管理器已安装 {pkg_name}。" if selected else
                  f"安装包已登记，请在 DSH 侧边栏的插件页启用 {pkg_name}。")
            return 0 if selected else 1
    if not ENTRY.is_file():
        raise ValueError(f"插件尚未构建，请在 {PROJECT / 'dsh'} 运行 npm run build。")
    data_dir = args.data_dir.expanduser().resolve()
    target = profile / "cordis.patch.yml"
    old = current_bytes(target)
    raw = old or b""
    source = raw.decode("utf-8-sig")
    updated = configured_patch(source, data_dir)
    if source == updated:
        print("桌面配置已登记本插件。记忆数据目录：", data_dir)
        return 0
    if args.check:
        print("桌面配置尚未登记此插件或数据路径不同。")
        return 1
    check = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "persona_memory", "health"],
                           cwd=PROJECT, capture_output=True, encoding="utf-8", timeout=30)
    if check.returncode or not json.loads(check.stdout).get("result", {}).get("ready"):
        raise ValueError("本地 Python 记忆服务健康检查失败。")
    bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""
    install(target, old, bom + updated.encode("utf-8"))
    print("已登记源码入口。日常安装请在 DSH 插件页选择「添加插件」并使用 .tgz 安装包。")
    print("桌面配置：", target)
    print("记忆数据目录：", data_dir)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"安装检查失败：{exc}")
