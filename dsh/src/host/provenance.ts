import { permitted,resolveTrustedPermissions } from "./permissions.ts";
import { isAbsolute, win32 } from "node:path";

/** Resolve legacy session IDs against the host's immutable headers without loading transcripts. */
export async function backfillProjects(ctx: any, client: any, workerContext: any): Promise<number> {
  try {
    const worker = {...workerContext,...resolveTrustedPermissions(workerContext),origin:"worker"};
    if(!permitted(worker))return 0;
    const {missing_sessions} = await client.call("project.backfill",worker,{sessions:[]});
    if (!missing_sessions?.length) return 0;
    const wanted = new Set<string>(missing_sessions);
    const paths = new Map<string,Map<string,string>>();
    function add(header: any) {
      if (!header || !wanted.has(header.id) || typeof header.cwd !== "string" ||
          !(isAbsolute(header.cwd) || win32.isAbsolute(header.cwd)) ||
          header.origin === "subagent" || /^egg[-_]/.test(header.id)) return;
      const projects = paths.get(header.id) ?? new Map<string,string>();
      const key = /^(?:[a-z]:[/\\]|[/\\]{2})/i.test(header.cwd) ? win32.normalize(header.cwd).toLowerCase() : header.cwd;
      projects.set(key,header.cwd);
      paths.set(header.id,projects);
    }
    const query = ctx.get?.("sessionQuery") ?? ctx.sessionQuery;
    // DSH rc.5 returns the complete list of persisted and live headers in one call.
    if (query?.listSessions) for (const record of await query.listSessions()) add(record.header);
    for (const sid of wanted) add(ctx.sessions?.get?.(sid)?.header);
    const sessions = [];
    for (const [session_id, projects] of paths) {
      if (projects.size === 1) sessions.push({session_id,project_id:[...projects.values()][0]});
    }
    if (!sessions.length) return 0;
    const result = await client.call("project.backfill",worker,{sessions});
    return result.updated;
  } catch {
    ctx.logger?.warn?.("旧记忆的项目来源暂未补全，将在下次自动整理时重试。");
    return 0;
  }
}
