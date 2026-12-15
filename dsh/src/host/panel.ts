type PanelActions = {
  read: () => unknown;
  save: (input: Record<string, unknown>) => unknown;
  lab: (input: Record<string, unknown>) => unknown;
  starGraph?: (input: Record<string, unknown>) => unknown;
  roles?: (input: Record<string, unknown>) => unknown;
  basis?: (input: Record<string, unknown>) => unknown;
  replay?: (input: Record<string, unknown>) => unknown;
};

function json(value: unknown, status = 200) {
  return Response.json(value, {status, headers:{"Cache-Control":"no-store"}});
}

// DSH authenticates its /api channel and admits only owner peers to exact fetch routes.
export function attachPanel(ctx: any, actions: PanelActions) {
  if (typeof ctx.inject !== "function") return;
  ctx.inject(["connection"], (scope: any) => {
    const route = (path: string, methods: string[], handler: (request: Request) => Promise<Response>) =>
      scope.effect(() => scope.connection.fetch.register({
        path:"/api/persona-memory/" + path, methods, requestBody:"buffered", fetch:handler,
      }));
    async function handle(request: Request, action: (input: Record<string, unknown>) => unknown) {
      let input: Record<string, unknown> = {};
      if (request.method === "POST") {
        if (request.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase() !== "application/json")
          return json({error:"请求需要使用 JSON。"},415);
        try {
          const parsed = await request.json();
          if (!parsed || Array.isArray(parsed) || typeof parsed !== "object")
            return json({error:"设置格式有误。"},400);
          if(["audience_context","local_judgment","runtime","manual"].some(k=>Object.hasOwn(parsed,k)))
            return json({error:"请求不能指定宿主授权。"},400);
          delete parsed.origin;
          input = parsed;
        } catch { return json({error:"请求内容无法读取。"},400); }
      }
      try {
        return json(await action(input));
      } catch (cause) {
        const error = cause as {message?:string,code?:string};
        return json({error:error?.message || "操作未完成，请重试。"},error?.code === "conflict" ? 409 : 400);
      }
    }
    route("settings", ["GET","POST"], request =>
      handle(request, request.method === "GET" ? () => actions.read() : input => actions.save(input)));
    route("lab", ["POST"], request => handle(request, input => actions.lab(input)));
    if(actions.starGraph) route("star-graph",["GET","POST"],request=>handle(request,input=>{
      if (request.method==="GET") {
        const query=new URL(request.url).searchParams;
        if (query.has("read_cap")) input.read_cap=query.get("read_cap");
        if (query.has("seed_entities")) input.seed_entities=query.getAll("seed_entities").flatMap(s=>s.split(","));
      }
      return actions.starGraph!(input);
    }));
    if(actions.basis) route("basis",["POST"], request=>handle(request,input=>actions.basis!(input)));
    if(actions.replay) route("replay",["POST"], request=>handle(request,input=>actions.replay!(input)));
    if(actions.roles) route("roles",["GET","POST"],request=>handle(request,input=>actions.roles!(request.method==="GET"?{action:"list"}:input)));
  });
}
