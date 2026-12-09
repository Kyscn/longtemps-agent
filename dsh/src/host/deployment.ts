import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const bundledId = "persona-memory-bundle";

function ourLegacyEntry(entry: any) {
  const {id, name, config} = entry.options ?? {};
  if (id !== "persona-memory" || typeof config?.projectRoot !== "string" ||
      !isAbsolute(config.projectRoot) || typeof name !== "string") return false;
  // The desktop loader canonicalizes a configured Windows path before apply().
  try {
    const path = name.startsWith("file:") ? fileURLToPath(name) : name;
    return isAbsolute(path) && resolve(path) === resolve(config.projectRoot, "dsh/dist/index.js");
  } catch {
    return false;
  }
}

function hostPython() {
  const dshHome = process.env.DSH_HOME || resolve(homedir(), ".dsh");
  const resourceRoot = (process as any).resourcesPath || resolve(dirname(process.execPath), "resources");
  const binary = process.platform === "win32" ? "python.exe" : "bin/python3";
  const candidates = [
    resolve(resourceRoot, "runtime/primary-runtime/dependencies/python", binary),
    resolve(dshHome, "dsh-runtimes/dsh-primary-runtime/dependencies/python", binary)
  ];
  return candidates.find(path => existsSync(path)) ?? (process.platform === "win32" ? "python" : "python3");
}

export async function resolveDeployment(ctx: any, config: any, moduleUrl: string) {
  const directory = dirname(fileURLToPath(moduleUrl));
  const packageRoot = resolve(directory, "..");
  const packaged = existsSync(resolve(packageRoot, "persona_memory/retrieval/topics.json"));
  const entries: any[] = [...(ctx.loader?.entries?.() ?? [])];
  const old = entries.find(ourLegacyEntry);
  const bundle = entries.find(e => e.options.id === bundledId && (e.options.name === "longtemps-dsh" || e.options.name === "dsh-persona-memory"));
  if (!packaged && old && bundle && !bundle.disabled && ctx.fiber?.entry === old) return;

  // A bundle update supplies its own code and retains the existing SQLite, role
  // folder and Python executable. Persist retirement through the official loader
  // so disabling or removing the package cannot restart the old copy.
  const inherited = packaged && bundle && old ? old.options.config : {};
  if (packaged && bundle && old && !old.disabled) {
    await old.parent.tree.update(old.options.id, {disabled:true});
    // Installing a bundle can itself hold the profile's package-management lock.
    // Let the manager persist this retirement after the current installation settles.
    ctx.inject(["pluginManager"], (scope: any) => {
      void scope.pluginManager.setPluginEnabled(old.id, false).then((result: any) => {
        if (result.error) scope.logger.warn("旧人设插件入口将在下次启动时重新检查。");
      }).catch(() => scope.logger.warn("旧人设插件入口将在下次启动时重新检查。"));
    });
  }
  const root = resolve(config.projectRoot ?? process.env.PERSONA_MEMORY_PROJECT ??
    (packaged ? packageRoot : resolve(packageRoot, "..")));
  const originalData = resolve(homedir(), ".persona-memory");
  const defaultDshHome = resolve(homedir(),".dsh");
  const dshHome = resolve(process.env.DSH_HOME || defaultDshHome);
  const useOriginalData = !packaged || (dshHome === defaultDshHome && existsSync(resolve(originalData,"memory.sqlite3")));
  const defaultData = useOriginalData ? originalData : resolve(dshHome,"persona-memory");
  const data = resolve(config.dataDir ?? process.env.PERSONA_MEMORY_DATA ?? inherited.dataDir ?? defaultData);
  const python = config.python ?? process.env.PERSONA_MEMORY_PYTHON ??
    (inherited.python && existsSync(inherited.python) ? inherited.python : hostPython());
  return {root,data,python};
}
