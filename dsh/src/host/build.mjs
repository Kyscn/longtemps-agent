import { stripTypeScriptTypes } from "node:module";
import { readdir, readFile, writeFile, mkdir } from "node:fs/promises";
import { dirname, join, relative, resolve } from "node:path";

// Native Node erases TypeScript syntax; the installed DSH loader imports plain ESM.
const source = resolve("src");
for (const item of await readdir(source, { recursive: true, withFileTypes: true })) {
  if (!item.isFile() || !item.name.endsWith(".ts")) continue;
  const path = join(item.parentPath, item.name);
  const dest = join(resolve("dist"), relative(source, path).replace(/\.ts$/, ".js"));
  const js = stripTypeScriptTypes(await readFile(path, "utf8"), {mode:"strip"})
    .replace(/(from\s+["'][^"']+|import\s*\(\s*["'][^"']+)\.ts(["'])/g, "$1.js$2");
  await mkdir(dirname(dest), { recursive: true });
  await writeFile(dest, js);
}

