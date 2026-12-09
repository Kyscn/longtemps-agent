// DSH serves this browser half through its authenticated app and its shared React runtime.
(window as any).__ModuleLoader__.load({id:"dsh-persona-memory", factory(require: any) {
  const React = require("react");
  const h = React.createElement;
  const {useState, useEffect, useRef} = React;
  const styles = `
    .dpm-panel{color:var(--dsw-alias-label-primary,inherit);font:inherit;font-size:14px;line-height:1.55;max-width:850px;margin:0 auto;padding:4px 2px 24px}
    .dpm-panel *{box-sizing:border-box}
    .dpm-panel h2,.dpm-panel h3,.dpm-panel p{margin:0}.dpm-panel h2{font-size:20px}.dpm-panel h3{font-size:15px}
    .dpm-panel .dpm-nav{display:flex;flex-wrap:wrap;gap:4px;border-bottom:1px solid var(--dsw-alias-border-primary,#8885);margin:4px 0 16px}
    .dpm-panel button,.dpm-panel input,.dpm-panel select,.dpm-panel textarea{font:inherit;color:inherit}
    .dpm-panel button{padding:6px 12px;border:1px solid var(--dsw-alias-border-primary,#8886);border-radius:7px;background:transparent;cursor:pointer}
    .dpm-panel button:disabled{cursor:default;opacity:.6}.dpm-panel .dpm-nav button{border:0;border-radius:0;padding:8px;background:none}
    .dpm-panel .dpm-nav [aria-pressed=true]{box-shadow:inset 0 -2px currentColor;font-weight:650}
    .dpm-panel .dpm-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(180px,100%),1fr));gap:12px}
    .dpm-panel .dpm-stack:not([hidden]){display:grid;gap:14px}.dpm-panel [hidden]{display:none!important}.dpm-panel .dpm-field{display:grid;gap:5px;min-width:0}
    .dpm-panel .dpm-field>span,.dpm-panel .dpm-check>span{font-weight:600}
    .dpm-panel .dpm-field input,.dpm-panel .dpm-field select,.dpm-panel textarea{background:var(--dsw-alias-bg-base,Canvas);color:var(--dsw-alias-label-primary,CanvasText);border:1px solid var(--dsw-alias-border-primary,#8887);border-radius:6px;padding:7px 9px;width:100%}
    .dpm-panel textarea{resize:vertical;min-height:120px}.dpm-panel .dpm-check{display:flex;align-items:center;gap:8px}
    .dpm-panel .dpm-check input{width:17px;height:17px;accent-color:var(--dsw-alias-label-primary,#4678cc)}
    .dpm-panel .dpm-muted{font-size:13px;color:var(--dsw-alias-label-secondary,inherit)}
    .dpm-panel .dpm-actions{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
    .dpm-panel .dpm-primary{font-weight:600;background:var(--dsw-alias-label-primary,CanvasText);color:var(--dsw-alias-bg-base,Canvas)}
    .dpm-panel .dpm-error{color:var(--dsw-alias-status-error,#bd3838)}
    .dpm-panel .dpm-scroll{overflow-x:auto;max-width:100%}
    .dpm-panel table{width:100%;font-size:13px;border-collapse:collapse;text-align:left}
    .dpm-panel th,.dpm-panel td{padding:7px 8px;border-bottom:1px solid var(--dsw-alias-border-primary,#8884);vertical-align:top}
    .dpm-panel td:first-child{min-width:150px;overflow-wrap:anywhere}.dpm-panel td:not(:first-child),.dpm-panel th{white-space:nowrap}
    .dpm-panel summary{cursor:pointer}.dpm-panel details p{margin-top:5px;min-width:175px}.dpm-panel code{overflow-wrap:anywhere}
    .dpm-panel .dpm-guide section{display:grid;gap:3px}.dpm-panel button:focus-visible,.dpm-panel input:focus-visible,.dpm-panel textarea:focus-visible,.dpm-panel select:focus-visible,.dpm-panel summary:focus-visible{outline:2px solid Highlight;outline-offset:2px}
  `;

  async function request(path: string, data?: any, signal?: AbortSignal) {
    const res = await fetch(new URL("api/persona-memory/" + path, document.baseURI), {
      method:data === undefined ? "GET" : "POST", credentials:"same-origin", cache:"no-store", signal,
      ...(data === undefined ? {} : {headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)}),
    });
    let value;
    try { value = await res.json(); } catch { throw new Error("设置服务没有响应，请检查插件是否已加载。"); }
    if (!res.ok) throw new Error(value.error || "请求未完成，请重试。");
    return value;
  }
  const btn = (text: string, props: any = {}) => h("button",{type:"button",...props},text);
  const field = (name: string, control: any) => h("label",{className:"dpm-field"},h("span",null,name),React.cloneElement(control,{"aria-label":name}));
  const check = (name: string, value: boolean, onChange: any) =>
    h("label",{className:"dpm-check"},h("input",{type:"checkbox",checked:value,onChange:(e: any)=>onChange(e.target.checked)}),h("span",null,name));
  const option = (value: string, label: string) => h("option",{value,key:value},label);
  const message = (value: string, error=false) => value ? h("p",{role:error?"alert":"status",className:error?"dpm-error":"dpm-muted"},value) : null;
  const statusText = (status: any) => typeof status === "string" ? status : status?.message || "";
  let uiWorkspace:any;

  function Settings({onDirty}:any) {
    const [draft,setDraft] = useState(null), [status,setStatus] = useState(""), [info,setInfo] = useState("");
    const [queue,setQueue]=useState(null);
    const [error,setError] = useState(""), [busy,setBusy] = useState(false), [dirty,setDirty] = useState(false);
    const active = useRef(0);
    useEffect(()=>{onDirty?.(dirty);return ()=>onDirty?.(false);},[dirty]);
    function accept(value: any) {
      setDraft({enabled:value.enabled,eggEnabled:value.eggEnabled,source:value.source || "text",text:value.text || "",path:value.path || "",version:value.version,roleId:value.roleId});
      setStatus(statusText(value.status));
      if(value.queue) setQueue(value.queue);
      setDirty(false);
    }
    async function read(replace: boolean) {
      const turn = ++active.current;
      setBusy(true); setError(""); setInfo("");
      try {
        const latest = await request("settings");
        if (turn !== active.current) return;
        if (replace || !dirty) accept(latest);
        else {setStatus(statusText(latest.status));if(latest.queue)setQueue(latest.queue);}
      } catch (cause: any) { if (turn === active.current) setError(cause.message); }
      finally { if (turn === active.current) setBusy(false); }
    }
    useEffect(() => { void read(true); return () => { active.current++; }; },[]);
    function change(key: string, value: any) {
      setDraft((previous: any)=>({...previous,[key]:value})); setDirty(true); setInfo("");
    }
    async function save(e: any, reloadFile = false) {
      e.preventDefault();
      const turn = ++active.current;
      setBusy(true); setError(""); setInfo("");
      try {
        const value = await request("settings",reloadFile ? {...draft,reloadFile:true} : draft);
        if (turn !== active.current) return;
        accept(value); setInfo(reloadFile ? "已重新读取文件并保存。" : "设置已保存。");
      } catch (cause: any) { if (turn === active.current) setError(cause.message); }
      finally { if (turn === active.current) setBusy(false); }
    }
    if (!draft) return h("div",{className:"dpm-stack"},message(error || "正在读取设置…",Boolean(error)),error&&btn("重新读取",{onClick:()=>read(true)}));
    return h("form",{onSubmit:save,className:"dpm-stack"},
      h("fieldset",{disabled:busy,style:{border:0,margin:0,padding:0,minWidth:0},className:"dpm-stack"},
        check("启用人设与记忆",draft.enabled,(v: boolean)=>change("enabled",v)),
        check("启用记忆彩蛋",draft.eggEnabled,(v: boolean)=>change("eggEnabled",v)),
        field("初始人设来源",h("select",{value:draft.source,onChange:(e: any)=>change("source",e.target.value)},
          option("text","手动输入"),option("file","本机文件路径"))),
        draft.source === "file" ? field("人设文件路径",h("input",{type:"text",value:draft.path,placeholder:"例如 F:\\角色资料\\初始人设.md",onChange:(e: any)=>change("path",e.target.value)}))
          : field("初始人设",h("textarea",{value:draft.text,rows:8,placeholder:"例如：我叫云禾，是镇上的图书管理员。说话慢，喜欢先听对方讲完。",onChange:(e: any)=>change("text",e.target.value)})),
        h("div",{className:"dpm-actions"},
          btn(busy?"处理中…":"保存设置",{type:"submit",className:"dpm-primary",disabled:!dirty}),
          draft.source==="file" && btn("重新从文件导入",{onClick:(e: any)=>save(e,true),disabled:!draft.path.trim()}),
          btn("刷新状态",{onClick:()=>read(false)}),
          error && btn("重新载入已保存设置",{onClick:()=>read(true)}))),
      queue && h("p",null,"已整理 "+queue.processed+" / "+queue.total+" 轮 · 待整理 "+queue.pending+
        " 轮"+(queue.quarantined?" · 校验隔离 "+queue.quarantined+" 轮":"")+" · 活跃长期记忆 "+queue.long_term+" 条，引用 "+queue.linked_rounds+" 轮原话"+(queue.pending_exports?" · 待写入文件 "+queue.pending_exports+" 项":"")),
      message(info), message(status), message(error,true));
  }

  function Guide() {
    const section = (title: string,...parts: any[]) => h("section",null,h("h3",null,title),...parts.map((p,i)=>h("p",{key:i},p)));
    return h("div",{className:"dpm-stack dpm-guide"},
      section("和馆员聊天","输入 /egg 进入记忆馆。可以直接问「该怎么称呼你」「刚刚我和角色聊了什么」「她的设定里哪一点让你印象最深」。馆员的口吻来自最高意志，可以跨 DSH 工作区查阅当前角色的公开对话、人设、情绪、长期与存封资料。你可以报项目名或关键词。"),
      section("未聊完的事","你明确提过的计划会留下来源。约定日期过去后，角色可以在闲聊时问一次。你可以说「面试改到周五了」「面试通过了」或「不想聊面试」。点回复旁的「为什么提起这件事」可以核对原话，也能选择「以后别主动提」。"),
      section("临时记忆怎样成为长期记忆","临时记忆保留逐轮原话，方便回查。整理时从这些回合中提取值得保留的事实、偏好、约定和经历，写入长期记忆。同一件事可以合并，普通寒暄也可能没有新条目。重开 DSH 后会接着处理积压的回合。角色设置里可以刷新整理进度。"),
      section("设置角色","在「角色设置」中勾选启用，输入人设，或选择「本机文件路径」并填写 DSH 所在电脑的 UTF-8 文本或 Markdown 文件完整路径。建议开头写明角色姓名、身份，接着写说话方式和对用户的称呼。点击「保存设置」。文件内容会复制到本机手稿；在外面修改原文件后，点「重新从文件导入」。"),
      section("开始对话","在 DSH 打开项目并聊天。人设发布后，可以在原角色的会话或新会话问“你叫什么名字”。以后要修改人设，在这里更新内容并保存。"),
      section("管理多个角色","在「角色设置」输入新角色名称，点「创建并切换」，再为它填写人设。切换角色会使用各自的聊天和记忆，旧聊天保留给原角色。在有工作区上下文时插件会为切换后的角色创建新对话。"),
      section("备份与删除角色","选择一个角色并点「删除所选角色」。警告下的路径链接会打开角色文件夹。「备份完整角色」另存该角色的文件、设置和数据库。确认两次并输入角色名后，插件才会清除该角色资料。DSH 中的原聊天记录可继续保留。"),
      section("保存照片、录音和文件","在聊天输入框添加文件并发送。角色会把原件存入自己的「长期记忆/附件」，在记忆里留下原件链接、来源和批注。下次可以按文件名、发文件时说的话或已识别的内容来找。","图片或视频静帧需要支持看图的模型才能补图注。录音使用本机已就绪的语音识别服务。也可以在同一条消息附上同名字幕，例如「采访.wav」和「采访.srt」。无法识别内容时仍保存原件，并标明状态。DSH 的麦克风听写只提交文字，希望保留原音时请发送录音文件。"),
      section("联系之前的记忆","可以先聊某家店的名字和上周的评价，下次再讲前天在那里吃了什么。问到同一家店时，角色能根据来源把这几件事联系起来。只说“那家”而有两家店都符合时，角色应先问你指哪家。可在「长期记忆/关联记忆/关联记忆.md」核对来源。"),
      section("角色此刻的心情","每轮普通聊天完成后，记忆模型都会结合这次交流复核心情。安心可以当场替换不安，也可以与尚未消散的委屈并存。换个对话问“你现在什么心情，为什么？”，再问“我哪句话让你觉得委屈？”，有原话依据时角色可以指出它。","没有新互动时，每项感受分别按人设和最高意志的权重自然淡去。人设占 70%，最高意志占 30%。在「记忆测试」选择「我的活跃记忆（只读）」，可查看上一轮的复核时间、每项感受的强度、减半时间和预计淡去时间，也可调整模拟时间观察变化。","原话、发言时间和已有长期记忆的链接也保存在「情绪/当前情绪.md」中。"),
      section("人设怎样成长","在设置中保存的初始手稿决定姓名、身份等核心设定。普通聊天中反复出现的真实反馈，可以让角色形成交流习惯。长期性格变化还要跨日得到印证，有相反证据时会暂缓。你可在「人设/动态印象/变更依据.md」核对已发布变化的来源。","「最高意志/记忆模型人设.md」记录记忆模型整理资料时遵循的原则。它可以检索角色资料、写工作笔记，再凭多次独立的主线证据调整自己的整理方法。彩蛋聊天单独保存。"),
      section("回顾发言","想回顾聊天，可以问“我今天下午跟你说过什么？”，接着问“晚上呢？”。角色会用平时的口吻回答，时间按本机时间计算，并告诉你在哪个项目聊过。有聊天记录却记不起细节时，角色会说明能确认到什么程度。如果只需要复制编号，可以说“这个项目的验收编号是什么？只报编号”。"),
      section("分清记忆和想象","角色介绍身世、说起当下的感受或复述以往聊天时，会核对设定、情绪和有来源的记录。资料里找不到的事可以直接回答“我还说不准”。想听即兴故事时，可以明确说“给我编一个故事”。"),
      section("跨对话记忆","一轮聊天完成后，后台会自动整理。询问之前的事情时，带上事件、人物或项目线索。匹配问题的材料中，当前对话优先，其次是同项目的其他对话，再到其他项目。较早的资料可能没有项目标记。关闭「启用人设与记忆」会暂停角色扮演和记忆读写；已保存的手稿和记忆可以在重新启用后继续使用。"),
      section("彩蛋会话","在原聊天输入 /egg 并发送，DSH 会打开「记忆彩蛋」。直接输入文字即可对话，也可以发送 /dream 你好。若已回到原聊天，再发 /egg 会打开同一个彩蛋。已开启彩蛋时，在原聊天发送 /dream 加台词，答复也会出现在彩蛋里。","在任一边发送 /egg exit 即可回到原聊天。彩蛋实录单独保存，只有普通聊天参与主线记忆整理。"),
      section("和潜意识聊什么","可以问“你最近整理时注意到了什么？”，看看哪些事有主线记忆支持，哪些想法还可以纠正。要核对彩蛋里的原话，可以问“我第 2 回合说了什么？”或给出几个原词。角色会依据本场实录核对说话人和时间。"),
      section("查看权重和情绪变化","打开「记忆测试」，用示例数据尝试不同项目、对话、问题和日期。选「我的活跃记忆（只读）」后点击「计算预览」，可展开记忆查看分数与入选原因，也能看到与问题相关的往事，以及当前这份情绪随模拟时间淡去的结果。模拟时间只应用于当次预览。"),
      section("移除角色或排查问题","在「手动输入」模式清空文本并保存，会移除当前的初始身份。历史版本和记忆仍会保留，也可重新填入人设。保存后点「刷新状态」查看整理结果。模型暂时不可用时，手稿仍保存在本机，后续对话完成后会重试。"));
  }

  const numeric = (v: any) => typeof v === "number" && Number.isFinite(v) ? String(Number(v.toFixed(3))) : "—";
  const localTime = (iso: string) => {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (n: number)=>String(n).padStart(2,"0");
    return date.getFullYear()+"-"+pad(date.getMonth()+1)+"-"+pad(date.getDate())+"T"+pad(date.getHours())+":"+pad(date.getMinutes());
  };
  function Lab({roleId}:any) {
    const labId = React.useId();
    const defaults = {dataset:"demo",project:"",session:"",query:"",at:"",max_items:4};
    const [args,setArgs] = useState(defaults), [result,setResult] = useState(null), [busy,setBusy] = useState(false), [error,setError] = useState("");
    const [dirty,setDirty] = useState(false);
    const active = useRef(0);
    const run = async (next: any) => {
      const sequence = ++active.current;
      setError(""); setBusy(true);
      try {
        const payload:any = {...next,roleId};
        for (const key of ["at","project","session","query"]) if (!payload[key]) delete payload[key];
        if (payload.at) payload.at = new Date(payload.at).toISOString();
        const value = await request("lab",payload);
        if (sequence !== active.current) return;
        setResult(value);
        setArgs({...next,at:localTime(value.at),project:value.project || "",session:value.session || "",query:value.query ?? next.query,max_items:value.max_items ?? next.max_items});
        setDirty(false);
      } catch (cause: any) { if (sequence === active.current) setError(cause.message); }
      finally { if (sequence === active.current) setBusy(false); }
    };
    useEffect(()=>{ void run(defaults); return ()=>{ active.current++; }; },[]);
    const update = (key: string, value: any) => { setArgs((v: any)=>({...v,[key]:value})); setDirty(true); };
    const changeDataset = (dataset: string) => { const next = {...defaults,dataset}; setArgs(next); setResult(null); void run(next); };
    const projects = result?.projects || [], sessions = result?.sessions || [];
    const projectLabel = (id: string) => projects.find((item: any)=>item.id===id)?.name || id || "项目未知";
    const sessionLabel = (id: string) => sessions.find((item: any)=>item.id===id)?.name || id || "对话未知";
    const scopeLabel: Record<string,string> = {same_session:"同一对话",same_conversation:"同一对话",same_project:"同一项目",cross_project:"跨项目",other_project:"跨项目",unknown:"来源未知",unknown_project:"项目未知"};
    const rowId = (id:string) => labId+"-memory-"+id;
    function causeViews() {
      const groups = new Map<string, any>();
      for (const cause of result?.emotion_causes ?? []) {
        const key = JSON.stringify([cause.ref,cause.reason,cause.quote]);
        if (!groups.has(key)) groups.set(key,{...cause,feelings:[]});
        groups.get(key).feelings.push(cause);
      }
      return Array.from(groups,([key,cause]) => {
        const links = (cause.memory_links ?? []).flatMap((link:any) => {
          const row = result.rows.find((candidate:any)=>candidate.id===link.memory_id);
          if (!row) return [];
          const target = rowId(row.id);
          return [h("a",{key:row.id,href:"#"+encodeURIComponent(target),onClick:(event:any)=>{
            const details = document.getElementById(target) as HTMLDetailsElement | null;
            if (!details) return;
            event.preventDefault();
            details.open = true;
            details.querySelector("summary")?.focus();
            details.scrollIntoView({block:"nearest"});
          }},"查看长期记忆 · "+row.text)];
        });
        const origin = [cause.at && localTime(cause.at).replace("T"," "),cause.project].filter(Boolean).join(" · ");
        return h("div",{key},h("strong",null,cause.feelings.map((f:any)=>f.label).join("、")+"的来源"),
          cause.reason && h("p",null,cause.reason),
          h("p",null,cause.quote ? "你说过「"+cause.quote+"」" : "这条情绪的具体原话暂时无法核对。"),
          origin && h("p",{className:"dpm-muted"},origin),
          ...cause.feelings.filter((f:any)=>f.decay).map((f:any)=>{
            const d = f.decay;
            return h("p",{key:f.label},f.label+" · 当前强度 "+numeric(d.remaining_strength)+"/3",
              h("br"),d.legacy ? "沿用旧版衰减速度" :
                "人设 "+d.persona_percent+"%（"+d.persona+(d.persona_backed?"":"，未取得明确依据")+"） · 最高意志 "+
                (100-d.persona_percent)+"%（"+d.will+"，"+d.policy+(d.repeated?"，同类互动再次出现":"")+"）",
              d.persona_quote && h(React.Fragment,null,h("br"),"人设依据「"+d.persona_quote+"」"),
              h("br"),"每 "+d.half_life_minutes+" 分钟减半。无新互动时，预计 "+localTime(d.fades_at).replace("T"," ")+" 淡去。");
          }),
          links.length ? h("div",{className:"dpm-actions"},...links) : h("p",{className:"dpm-muted"},"暂无可关联的长期记忆。"));
      });
    }
    function rowView(row: any, index: number) {
      return h("tr",{key:row.id ?? index},
        h("td",null,h("details",{id:rowId(row.id)},h("summary",null,row.text),
          h("p",{className:"dpm-muted"},projectLabel(row.project)+" / "+sessionLabel(row.session)),
          h("p",null,"来源优先级 "+(row.priority ?? "—")+" · 基础分 "+numeric(row.base)+" · 匹配度 "+numeric(row.relevance)),
          h("p",null,"半衰期 "+numeric(row.half_life)+" 天 · 分层 "+(row.tier || "—")),
          row.created_at && h("p",null,"记录时间 "+localTime(row.created_at).replace("T"," ")),
          row.reason && h("p",null,row.reason))),
        h("td",null,scopeLabel[row.scope] || row.scope || "未知"),h("td",null,numeric(row.score)),
        h("td",null,row.selected?"已入选":"未入选"),h("td",null,row.rank ?? "—"));
    }
    return h("div",{className:"dpm-stack"},
      h("form",{className:"dpm-stack",onSubmit:(e: any)=>{e.preventDefault();void run(args);}},
        h("fieldset",{disabled:busy,className:"dpm-grid",style:{margin:0,padding:0,border:0}},
          field("数据来源",h("select",{value:args.dataset,onChange:(e: any)=>changeDataset(e.target.value)},option("demo","示例数据"),option("current","我的活跃记忆（只读）"))),
          field("模拟时间（本地）",h("input",{type:"datetime-local",value:args.at,onChange:(e: any)=>update("at",e.target.value)})),
          field("项目",h("select",{value:args.project,onChange:(e: any)=>{setArgs({...args,project:e.target.value,session:""});setDirty(true);}},
            option("","默认项目"),...projects.map((p: any)=>option(p.id,p.name)))),
          field("对话",h("select",{value:args.session,onChange:(e: any)=>update("session",e.target.value)},
            option("","默认对话"),...sessions.filter((s: any)=>!args.project || s.project===args.project).map((s: any)=>option(s.id,s.name)))),
          field("查询内容",h("input",{value:args.query,placeholder:"输入记忆中的线索",onChange:(e: any)=>update("query",e.target.value)})),
          field("最多入选条数",h("input",{type:"number",min:1,max:4,required:true,value:args.max_items,onChange:(e: any)=>update("max_items",e.target.value===""?"":Number(e.target.value))}))),
        h("div",{className:"dpm-actions"},btn(busy?"计算中…":"计算预览",{type:"submit",disabled:busy,className:"dpm-primary"}),
          btn("使用当前时间",{disabled:busy,onClick:()=>update("at",localTime(new Date().toISOString()))}))),
      message(error,true), dirty&&message("参数已更改，点击「计算预览」更新结果。"),
      result && h("div",{className:"dpm-stack"},h("h3",null,"记忆分配"),
        h("p",{className:"dpm-muted"},"计算时间 "+localTime(result.at).replace("T"," ")+" · "+projectLabel(result.project)+" · "+sessionLabel(result.session)),
        result.emotion_text && h("section",null,h("h4",null,"情绪随时间的变化"),
          result.emotion_causes?.length
            ? h("p",null,result.emotion_causes.map((c:any)=>c.degree ? c.label+"（"+c.degree+"）" : c.label).join("、"))
            : h("p",null,result.emotion_text),
          result.emotion_review && h("p",{className:"dpm-muted"},"最近一轮 "+localTime(result.emotion_review.at).replace("T"," ")+
            " · "+result.emotion_review.mode+" · "+result.emotion_review.action+
            (result.emotion_review.detail ? "。"+result.emotion_review.detail+"。" : "")),
          ...causeViews(),h("p",{className:"dpm-muted"},"依据当前保存的情绪推算，只影响本次预览。")),
        result.related_memory && h("section",null,h("h4",null,"本次问题关联的记忆"),h("p",{style:{whiteSpace:"pre-line"}},result.related_memory)),
        result.rows?.length ? h("div",{className:"dpm-scroll"},h("table",null,
          h("thead",null,h("tr",null,...["记忆与明细","来源范围","记忆分","筛选","顺位"].map(x=>h("th",{key:x,scope:"col"},x)))),
          h("tbody",null,...result.rows.map(rowView)))) :
        h("p",null,args.dataset==="current"?"还没有已整理的活跃记忆。":"当前条件下没有匹配的记忆。")));
  }

  function WeeklyReplay() {
    const [report,setReport]=useState(null),[baseline,setBaseline]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
    const key="dsh-persona-memory/week-replay-v1";
    useEffect(()=>{try{setBaseline(JSON.parse(localStorage.getItem(key)||"null"));}catch{}},[]);
    async function run(){setBusy(true);setError("");try{setReport(await request("replay",{}));}catch(e:any){setError(e.message);}finally{setBusy(false);}}
    return h("section",{className:"dpm-stack"},h("h3",null,"七天对话回放"),
      h("p",null,"用两位虚构角色和三个项目，重放面试改期、停止追问和长期记忆召回。全程使用临时记忆库和本地模拟答复。"),
      h("div",{className:"dpm-actions"},btn(busy?"回放中…":"运行七天回放",{disabled:busy,onClick:run}),
        report && btn("保存为对照",{onClick:()=>{try{localStorage.setItem(key,JSON.stringify(report));setBaseline(report);}catch{setError("浏览器未能保存对照。");}}})),
      message(error,true),report && h("div",null,h("p",null,report.version+" · "+report.passed+" / "+report.steps.length+" 项通过"),
        baseline && h("p",null,"对照版本 "+baseline.version+" · "+baseline.passed+" / "+baseline.steps.length+" 项通过"),
        ...report.steps.map((r:any)=>h("details",{key:r.id},h("summary",null,(r.passed?"通过":"失败")+" · 第 "+r.day+" 天 · "+r.title),
          h("p",null,r.detail),h("p",null,"本地回放耗时 "+r.ms+" 毫秒"+(baseline?.steps?.find((x:any)=>x.id===r.id)?
            "，对照 "+(baseline.steps.find((x:any)=>x.id===r.id).passed?"通过":"失败"):""))))));
  }

  function ReplyBasis({messageId,sessionId}:any){
    const [open,setOpen]=useState(false),[view,setView]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
    const dialog=useRef(null);
    useEffect(()=>{setOpen(false);setView(null);setError("");},[sessionId,messageId]);
    useEffect(()=>{if(open && dialog.current && !dialog.current.open)dialog.current.showModal();},[open]);
    if(!sessionId || /^egg[-_]/u.test(sessionId)) return null;
    async function load(action="read",target?:string,expected_version?:number){setBusy(true);setError("");try{
      setView(await request("basis",{session:sessionId,message:messageId,action,target,expected_version}));
    }catch(e:any){setError(e.message);}finally{setBusy(false);}}
    return h("span",{"data-persona-basis":true,style:{position:"relative"}},btn("为什么提起这件事",{onClick:()=>{
      setOpen(!open);if(!open)void load();},"aria-expanded":open}),
      open && h("dialog",{ref:dialog,onClose:()=>setOpen(false),"aria-label":"回复依据",
        style:{whiteSpace:"normal",width:"min(28rem,90vw)",maxHeight:"75vh",overflowY:"auto",padding:"18px",
          color:"var(--dsw-alias-label-primary,CanvasText)",background:"var(--dsw-alias-bg-base,Canvas)",
          border:"1px solid var(--dsw-alias-border-primary,#8886)",borderRadius:10}},
        h("div",{style:{display:"flex",alignItems:"center",justifyContent:"space-between",marginBottom:12}},
          h("strong",null,"回复依据"),btn("关闭依据",{onClick:()=>dialog.current?.close()})),
        busy && "正在核对…",error,view && h("span",null,...view.items.map((item:any)=>h("span",{key:item.target+item.ref,style:{display:"block"}},
          h("strong",null,item.kind+" · "+(item.project||"项目未登记")),item.unavailable ? h("span",{style:{display:"block"}},"这条依据的原文当前不可查看。") : h("span",{style:{display:"block"}},localTime(item.at).replace("T"," ")+" · "+(item.speaker==="assistant"?"角色说过":item.speaker && item.speaker!=="user"?"发言记录":"你说过")+"「"+item.quote+"」"),
          (item.interpretation || "")+" ",btn(item.wrong?"撤销依据待核对":"这条依据记错了",{disabled:busy||item.unavailable&&!item.wrong,onClick:()=>load(item.wrong?"unwrong":"wrong",item.target,item.wrong_version)}),
          btn(["长期记忆","关联记忆"].includes(item.kind) ? (item.muted?"恢复聊天检索":"从聊天检索中隐藏")
            : (item.muted?"撤销不主动提起":"以后别主动提"),{disabled:busy||item.unavailable&&!item.muted,onClick:()=>load(item.muted?"unmute":"mute",item.target,item.mute_version)}))),
          !view.items.length && h("span",{style:{display:"block"}},view.tracked?"这条回复没有可核对的记忆引用。":"这条历史回复没有保存可核对的引用。"),
          typeof view.first_reply_ms==="number" && h("span",{style:{display:"block"}},"本轮从准备到首字 "+view.first_reply_ms+" 毫秒"),
          btn(view.wrong?"撤销记错标记":"记错了",{disabled:busy||!view.tracked,onClick:()=>load(view.wrong?"unwrong":"wrong",undefined,view.wrong_version)}))));
  }

  function RoleChooser({onRole,dirty}:any) {
    const [data,setData]=useState(null),[selected,select]=useState(""),[name,setName]=useState("");
    const [warning,setWarning]=useState(null),[stage,setStage]=useState(0),[typed,setTyped]=useState("");
    const [backup,setBackup]=useState(""),[info,setInfo]=useState(""),[error,setError]=useState(""),[busy,setBusy]=useState(false);
    function accept(v:any) {
      setData(v);select(v.active);onRole(v.active);setStage(0);setWarning(null);setTyped("");setBackup("");
    }
    useEffect(()=>{
      const controller=new AbortController();
      request("roles",undefined,controller.signal).then(v=>{if(!controller.signal.aborted)accept(v);})
        .catch((e:any)=>{if(!controller.signal.aborted)setError(e.message);});
      return ()=>controller.abort();
    },[]);
    async function run(action:string) {
      if(busy)return;
      if(dirty && ["switch","create","delete"].includes(action)){
        setError("角色设置有未保存的修改。请先保存或重新载入，再更换角色。");return;
      }
      setBusy(true);setError("");setInfo("");
      try {
        const input:any={action,id:selected,revision:data?.revision};
        if(action==="create")input.name=name.trim();
        if(action==="delete"){input.name=typed;input.token=warning.token;}
        if(action==="openBackup") input.path=backup;
        if(["switch","create","delete"].includes(action))input.fromSessionId=uiWorkspace?.selection.getSnapshot()?.sessionId;
        const v=await request("roles",input);
        if(action==="warn"){setWarning(v);setStage(1);setBackup("");setTyped("");}
        else if(action==="backup"){setBackup(v.path);setInfo("已保存这个角色的完整备份。");}
        else if(v.roles){
          accept(v);setName("");
          if(v.sessionId) uiWorkspace?.openSession(v.sessionId);
          if(action!=="list")setInfo(v.chatHint??(action==="delete"?"角色资料与记忆已删除。":"当前角色已更新。"));
        }
      } catch(e:any) {setError(e.message);}
      finally {setBusy(false);}
    }
    function folderLink(path:string,action:string) {
      const pathUrl="file:///"+path.replace(/\\/g,"/").replace(/^\//,"").split("/").map((part,index)=>
        index===0 && /^[A-Za-z]:$/.test(part)?part:encodeURIComponent(part)).join("/");
      return h("a",{href:pathUrl,onClick:(e:any)=>{e.preventDefault();void run(action);},style:{overflowWrap:"anywhere"}},path);
    }
    const picked=data?.roles.find((r:any)=>r.id===selected);
    return h("section",{className:"dpm-stack","aria-label":"角色管理"},h("h3",null,"角色管理"),
      data && h(React.Fragment,null,field("选择角色",h("select",{value:selected,disabled:busy,onChange:(e:any)=>{select(e.target.value);setWarning(null);setStage(0);setError("");setInfo("");}},
        ...data.roles.map((r:any)=>option(r.id,r.name+(r.deleting?"（待完成删除）":r.id===data.active?"（当前）":""))))),
        h("div",{className:"dpm-actions"},btn("切换到此角色",{disabled:busy||!picked||picked.deleting||selected===data.active,onClick:()=>run("switch")}),
          btn("删除所选角色",{disabled:busy||!picked,onClick:()=>run("warn")}),btn("刷新角色列表",{disabled:busy,onClick:()=>run("list")})),
        !stage && h("div",{className:"dpm-actions"},field("新角色名称",h("input",{value:name,maxLength:60,onChange:(e:any)=>setName(e.target.value)})),
          btn("创建并切换",{disabled:busy||!name.trim(),onClick:()=>run("create")})),
        stage>0 && warning && h("div",{className:"dpm-stack",role:"alert"},
          h("strong",null,stage===1?"删除「"+warning.name+"」将清空这个角色的全部记忆。":"再次确认：删除「"+warning.name+"」后，将无法在插件里找回它的记忆和设定。"),
          h("p",null,"角色文件夹（点击打开）。请先备份需要保留的内容。"),folderLink(warning.path,"folder"),
          h("div",{className:"dpm-actions"},btn("备份完整角色（含数据库）",{disabled:busy,onClick:()=>run("backup")}),backup&&folderLink(backup,"openBackup")),
          stage===2&&field("输入要删除的角色名",h("input",{value:typed,onChange:(e:any)=>setTyped(e.target.value)})),
          h("div",{className:"dpm-actions"},btn("取消删除",{disabled:busy,onClick:()=>{setStage(0);setWarning(null);}}),
            stage===1?btn("我已了解，继续删除",{disabled:busy,onClick:()=>setStage(2)}):
              btn("确认永久删除",{disabled:busy||typed!==warning.name,onClick:()=>run("delete")})))),
      message(error,true),message(info));
  }
  function Panel() {
    const [tab,setTab] = useState("settings");
    const tabs = [["settings","角色设置"],["lab","记忆测试"],["guide","使用说明"]];
    const [roleId,setRoleId]=useState(""),[dirty,setDirty]=useState(false);
    return h("div",{className:"dpm-panel"},h("style",null,styles),h("h2",null,"人设与记忆"),
      h("nav",{className:"dpm-nav","aria-label":"人设与记忆页面"},...tabs.map(([key,label])=>btn(label,{key,"aria-pressed":tab===key,onClick:()=>setTab(key)}))),
      // Keep the form mounted so consulting the guide or preview preserves an unsaved draft.
      h("div",{hidden:tab!=="settings",className:"dpm-stack"},h(RoleChooser,{onRole:setRoleId,dirty}),h(Settings,{key:roleId,onDirty:setDirty})),
      tab==="lab" && h("div",{className:"dpm-stack"},h(Lab,{key:roleId,roleId}),h(WeeklyReplay)),tab==="guide" && h(Guide));
  }
  function apply(ctx: any) {
    ctx.slots.inject("settings.section",()=>ctx.slots.register({name:"settings.section",id:"persona-memory",label:()=>"人设与记忆",order:36},Panel));
    ctx.slots.inject("plugins.bundle.config",()=>ctx.slots.register({name:"plugins.bundle.config",key:"dsh-persona-memory"},Panel));
    ctx.slots.inject("conversation.chat.assistant-actions",()=>ctx.slots.register({name:"conversation.chat.assistant-actions",
      id:"persona-memory-basis",order:35,inject:(sessionId:string)=>({sessionId})},ReplyBasis));
    // The generic slash card clips a long single-line reply and only expands multiline
    // results. Render the complete command response, including results saved before upgrade.
    ctx.slots.inject("conversation.chat.commandview",()=>ctx.slots.register(
      {name:"conversation.chat.commandview",key:"dream"},({node}:any)=>h("div",{
        "data-persona-dream":true,role:node.outcome?.kind==="error"?"alert":undefined,
        style:{whiteSpace:"pre-wrap",overflowWrap:"anywhere",minWidth:0,maxWidth:"100%"}
      },node.outcome?.text ?? "正在与记忆彩蛋对话…")));
    ctx.inject(["commandUi","uiWorkspace"],(scope:any)=>{
      const workspace = scope.uiWorkspace;
      uiWorkspace=workspace;
      scope.on("command/executed",(sid:string,name:string,result:any)=>{
        if (result.kind!=="success" || workspace.selection.getSnapshot().sessionId!==sid) return;
        if (name!=="egg" && !(name==="dream" && !/^egg[-_]/u.test(sid))) return;
        // The native command result carries plain text. Only our navigation
        // receipts can select a local session; a model's reply is never parsed.
        const match = /^(?:彩蛋会话 (egg-[\da-f]{24})|返回原聊天 ([\p{L}\p{N}_.-]{1,128}))\n/u.exec(result.text ?? "");
        const target = match?.[1] ?? match?.[2];
        if (target && target!==sid) {
          // DSH settles the submitted draft in the promise chain following this
          // notification. Keep its conversation mounted through that commit.
          setTimeout(()=>{
            if (workspace.selection.getSnapshot().sessionId===sid) workspace.openSession(target);
          },0);
        }
      });
      // Make a bare /egg or its menu item open immediately, while advertising
      // free-form command arguments so that "/egg exit" is also recognized.
      scope.commandUi.decorate({name:"egg",available:()=>true,
        ui:{kind:"action",run:(session:any)=>scope.commandUi.execute(session,"/egg")}});
    });
  }
  return {inject:["slots"],apply};
}});
