// The speaking character chooses the words around facts. Only the memory service can supply facts.
type Line = {slots:Record<string,string>, fallback:string, relativeTime?:string};
type Evidence = {kind:string, status:string, day?:string, period?:string, topic?:string, content?:string,
  same_project?:boolean, records?:{date:string,time:string,project?:string,summary:string,relative_day?:string,user_sentence?:string}[],
  activity_times?:string[], strict?:boolean, subject?:string, field?:string, value?:string};
type Venue = {kind:"venue",status:"found"|"ambiguous"|"unknown",venue?:string,intent?:"review"|"visit",
  explicit_name?:boolean,records?:{speaker:"user",excerpt:string,spoken_at:string}[],candidates?:string[],more?:boolean};

// Conversational wording may be freely rearranged. A glue word cannot introduce an event,
// quote, date, negation, quantity or location of its own. Scoped uncertainty lives in a slot.
const wording = [
  "嗯","唔","欸","诶","哦","喔","噢","啊","呀","呢","啦","哟","喽","喵","喏","嘿","好","好嘞",
  "我想想","我看看","我来看看","让我看看","我帮你看了看","我看到了","看到了","我找到了","找到了",
  "我翻到了","翻到了","我记得","找着了","查到了","我核对过了","核对过了","经核对","我这边查到的是","我帮你找到了","我替你查过了",
  "我能确认的是","能确认的是","我能对上的","能对上的","这条对上了","是这一条","你看","你瞧",
  "你","您","咱们","我们","跟我","和我","对我","跟我说的","说起过","说的","说过","说的是","说起",
  "提到过","提过","提起过","提过的","提到的","提到","聊起过","聊过","聊的是","讲过","讲的是",
  "当时","那会儿","那时候","那次","这条","那条","这件事","这就是","时间是","时间","是在","是在这儿","那是在","这条是","就在","说起来","那天",
  "说起这件事","的那次","这一回","那一回","这里","那边","这个项目","这个聊天","项目里","里头","里",
  "的","在","是","了","就是","说到的","谈到的","至于","说到","具体是","也","还有","和","关于",
  "当时的事是","记下的是","当时那条","大意是","内容是","这儿","给你找到了","这就对上了","那条就是它","你说的","你说的是","你问的","你问的是",
];
const softWording = ["嗯","唔","欸","诶","哦","喔","噢","啊","呀","呢","啦","哟","喽","喵","喏","说起来","这件事","至于"];
const punctuation = /^[，。！？、：；,.!?;:～~…—\s]$/u;
function allowedWording(part:string, words:string[]) {
  // Prefixes overlap (e.g. 找到了 / 了). Bounded dynamic programming is linear in template
  // length even when a provider appends an unrecognized word after many valid fragments.
  const valid=new Set([0]);
  for (let i=0;i<part.length;i++) {
    if (!valid.has(i)) continue;
    if (punctuation.test(part[i])) valid.add(i+1);
    for (const word of words) if (part.startsWith(word,i)) valid.add(i+word.length);
  }
  return valid.has(part.length);
}
const slotPattern = /【([^【】]+)】/gu;
const meanings:Record<string,string>={时间:"完整的本地日期和时刻",项目:"项目名，已带书名式引号",内容:"一件往事的概述，是陈述句",
  原话:"已写明『你当时说过』并引述用户原句的完整一句；直接使用即可",
  情况:"可核实的范围或待澄清的问题，是完整的一句话",事项:"事项名称",字段:"所问的属性名称",值:"已核实的属性值"};

function dateText(day:string) {
  return day.replace(/^(\d{4})-0?(\d+)-0?(\d+)$/, "$1年$2月$3日");
}
function scope(e:Evidence) {
  return [e.same_project ? "这个项目" : "",e.day && dateText(e.day),e.day && e.period!=="全天" ? e.period : ""].filter(Boolean).join("");
}
function describe(summary:string) {
  return summary.replace(/[。！？]+$/u,"")
    .replace(/^关于([^，。]{1,60})，(编号|编码|代号|号码)是/u,"$1的$2是")
    .replace(/^用户(?=提到|排除|觉得|说|喜欢|偏好)/u,"你");
}
function factLine(row:NonNullable<Evidence["records"]>[number]):Line {
  const slots:Record<string,string> = {时间:dateText(row.date)+" "+row.time};
  if (row.project) slots.项目 = "「"+row.project+"」";
  const relativeTime=["今天","昨天","前天"].includes(row.relative_day) ? row.relative_day+" "+row.time : undefined;
  // Only the service can attest a verbatim user sentence. Keep the speaker, quotation and
  // original punctuation together so the role cannot claim the listener's first-person memory.
  if (row.user_sentence) {
    slots.原话="你当时说过「"+row.user_sentence+"」";
    return {slots,relativeTime,fallback:"【时间】，"+(row.project?"在【项目】里，":"")+"【原话】。"};
  }
  slots.内容=describe(row.summary);
  return {slots,relativeTime,fallback:"【时间】，你"+(row.project?"在【项目】里":"")+"提过这件事。当时聊的是【内容】。"};
}
export function publicProject(name:unknown) {
  return typeof name==="string" && !/^(?:default|default[-_]workspace)$/iu.test(name.trim()) ? name.trim() : "";
}
function factLines(e:Evidence):Line[] {
  if (e.kind==="field_scope" && e.content) return [{slots:{情况:e.content},fallback:"【情况】"}];
  if (e.kind==="self" && e.content) return [{slots:{情况:e.content.replace(/[。]+$/u,"")},fallback:"【情况】。"}];
  if (e.kind==="identifier") {
    return [{slots:{事项:String(e.subject),字段:String(e.field),值:String(e.value)},fallback:"【事项】的【字段】是【值】。"}];
  }
  const records = (e.records ?? []).map(row=>factLine({...row,project:publicProject(row.project)}));
  if (e.status==="found" && records.length) return records;
  const when = scope(e), period = when || "那段时间";
  const situation = {
    outside_period:"我没找到你在"+period+"提过这件事的依据",
    activity_only:period+(e.activity_times?.length ? " "+e.activity_times.join("、") : "")+"你确实发过消息，可我"+(e.topic?"查不到当时提过这件事的内容":"想不起能核实的具体内容"),
    unverified:when ? "我没找到"+period+"的相关发言，还不能确定当时聊过什么" : "我没查到你什么时候提过这件事",
    clarify:"你想问"+period+"的哪句话？给我几个关键词，我再帮你找找",
  }[e.status];
  if (!situation) return [];
  return [{slots:{情况:situation},fallback:"【情况】。"},...(e.status==="outside_period"?records:[])];
}
export function addresses(profile:string) {
  // A phrase occurring somewhere in a biography is insufficient. The verb must explicitly
  // name the listener; compact published cards also use the quoted notation 称「…」.
  const pattern=/(?:称(?:呼)?(?:用户|主人公|对方|你|来访者)(?:为|作|做)?|(?:叫|喊|唤)(?:用户|对方|你)|(?:让她|让他|请你|你可以|你就|你)(?:叫|喊|称呼)我(?:为)?|(?:^|[，。；\s])叫我(?=[「『“‘"'])|直呼|称(?=[「『“‘"']))[：:\s]*(?:[「『“‘"']([^」』”’"'\n]{1,14})[」』”’"']|([\p{L}·]{1,14})(?=[，。；、\s]|$))/gu;
  const result:string[]=[];
  for (const m of profile.matchAll(pattern)) {
    const before=profile.slice(Math.max(0,m.index-15),m.index);
    if (/(?:不要|不再|别|避免|禁止|不能|从不|不可以)[^，。；\n]{0,10}$/u.test(before)) continue;
    const word=(m[1]??m[2]).trim();
    if (/^[\p{L}\p{M}· ]{1,14}$/u.test(word)) result.push(word);
  }
  return result;
}
function fill(template:string,slots:Record<string,string>,address:string) {
  if (slots.原话 && /[。！？!?]」$/u.test(slots.原话)) template=template.replace(/【原话】。$/u,"【原话】");
  if (slots.情况 && /[。！？!?]$/u.test(slots.情况)) template=template.replace(/【情况】[。！？!?]+/gu,"【情况】");
  return template.replace(slotPattern,(_,key)=>key==="称呼"?address:slots[key]);
}
function displaySlots(line:Line,clock:unknown,question:string) {
  if (line.relativeTime && !/哪天|哪一天|几月|几日|几号|日期|星期|时间戳|绝对时间|年月日/u.test(question))
    return {...line.slots,时间:line.relativeTime};
  return line.slots;
}
function fallback(lines:Line[],profile:string,choice?:any,question="") {
  const names=addresses(profile);
  const name=names.includes(choice?.address) ? choice.address : choice?.address==="" ? "" : names[0];
  return (name?name+"，":"")+lines.map((line,i)=>{
    let sentence=line.fallback;
    const place=line.slots.项目 ? "在【项目】里" : "";
    if (choice?.tone==="亲近") {
      if (line.slots.原话) sentence="【时间】，"+(place?place+"，":"")+"【原话】。";
      else if (line.slots.时间) sentence="是【时间】呀。那会儿你"+place+"跟我提过，聊的是【内容】。";
      else if (line.slots.事项) sentence="【事项】的【字段】呀，是【值】。";
      else sentence="嗯，【情况】。";
    } else if (choice?.tone==="郑重") {
      if (line.slots.原话) sentence=(i===0?"我核对过了。":"")+line.fallback;
      else if (line.slots.时间) sentence=(i===0?"我核对过了。":"")+"【时间】，您"+place+"提过这件事，大意是【内容】。";
      else if (line.slots.事项) sentence="您问的【事项】，其【字段】是【值】。";
    }
    return fill(sentence,displaySlots(line,choice?.clock,question),"");
  }).join("\n");
}
function validate(plan:any, lines:Line[], profile:string, question:string) {
  const address = plan?.address || "";
  if (address && !addresses(profile).includes(address)) return;
  if (!Array.isArray(plan?.lines) || plan.lines.length!==lines.length) return;
  const result:string[] = [];
  for (const [i,line] of lines.entries()) {
    let template = plan.lines[i];
    if (typeof template!=="string" || !template || template.length>180) return;
    if (i===0 && address && template.startsWith(address) &&
        /^(?:[，。！？,!?～~：:\s]|[呀啊喵哟呢][，。！？,!?～~])/u.test(template.slice(address.length)))
      template="【称呼】"+template.slice(address.length);
    const keys=Array.from(template.matchAll(slotPattern),m=>m[1]);
    const useAddress=keys.includes("称呼");
    if (useAddress && (!address || i!==0)) return;
    const required = Object.keys(line.slots);
    if (keys.length!==required.length+Number(useAddress) || required.some(k=>!keys.includes(k))) return;
    // Check each region separately. Joining them could accidentally admit a word that straddles a fact.
    const words=line.slots.情况 ? softWording : wording;
    // "我在…里翻到了" describes the character recalling, while "我在…里说过"
    // would wrongly make the character the speaker. Only accept the former construction.
    const checked=template.replace(/我在【项目】里(?=翻到|找到|查到)/gu,"在【项目】里");
    if (!checked.split(/【[^【】]+】/u).every(part=>allowedWording(part,words))) return;
    result.push(fill(template,displaySlots(line,plan.clock,question),address));
  }
  return result.join("\n");
}
async function venueReply(e:Venue,profile:string,question:string,send:any,emotion:string) {
  const ambiguous=e.status==="ambiguous", unknown=e.status==="unknown";
  const rows=e.records??[], names=e.candidates??[];
  if (!unknown && (ambiguous ? names.length<2 : !e.venue || rows.length!==2 || rows.some(r=>r.speaker!=="user"||!r.excerpt))) return "";
  // The model sees the two attested passages in speaking order. Final substitution always
  // attributes them to the user and does not turn their timestamps into dates of visits.
  const askBack=e.status==="found"&&e.intent==="visit";
  const openings=ambiguous||unknown?["让我确认一下","嗯","我怕猜错了"]:e.explicit_name?
    ["说起","嗯，说到","我还记得"]:["你说的那家，是","是","你是说"];
  const endings=unknown?["你说的是哪一家呀？","你指的是哪家店？","你说的那家叫什么？"]:
    ambiguous?["你说的是【候选】呀？","你指的是【候选】？","是【候选】吗？"]:
    ["这回吃得怎么样？","这次你觉得呢？","这回合你口味吗？","这一次呢？"];
  let plan:any={};
  if (profile) {
    const evidence=ambiguous||unknown?{可能的店名:names}:{
      店名:e.venue,用户先前的发言摘录:rows[0].excerpt,用户后来一次的发言摘录:rows[1].excerpt};
    try {
      const raw=await send({purpose:"persona-memory:character-reply",messages:[
        {role:"system",content:"按当前角色口吻接住这句日常对话。叫法、开头、收尾从给你的选项中选择，也可以不叫对方。措辞可以亲近、郑重或简洁。两段材料都是用户提过的经历，先后指发言顺序；不要推断哪一天到店。在需要确认店名的情况下只问是哪一家。只返回 JSON 对象，字段为 address、tone、opening、ending。"},
        {role:"user",content:JSON.stringify({角色:profile,此刻语气:emotion,当前对话:question,已核实:evidence,
          可用称呼:addresses(profile),语气:["亲近","郑重","简洁"],开头:openings,收尾:e.status!=="found"||askBack?endings:[]})}]});
      plan=JSON.parse(raw.replace(/^\s*```(?:json)?\s*|\s*```\s*$/giu,""))??{};
    } catch { /* The two attested excerpts remain available during a model outage. */ }
  }
  const choices=addresses(profile);
  const address=choices.includes(plan.address)?plan.address:plan.address===""?"":choices[0];
  const start=(address?address+"，":"")+(openings.includes(plan.opening)?plan.opening:openings[0]);
  const tone=["亲近","郑重","简洁"].find(t=>typeof plan.tone==="string"&&plan.tone.startsWith(t));
  const ending=(endings.includes(plan.ending)?plan.ending:endings[tone==="郑重"?1:0]).replace("你",tone==="郑重"?"您":"你");
  if (unknown) return start+"，"+ending;
  if (ambiguous) {
    const choices=e.more?names.join("、")+"，还是另一家":names.slice(0,-1).join("、")+"还是"+names.at(-1);
    return start+"，"+ending.replace("【候选】",choices);
  }
  const venue=start+e.venue+(e.explicit_name?"，":tone==="亲近"?"呀？":"吗？");
  const listener=tone==="郑重"?"您":"你";
  const earlier=listener+(tone==="亲近"?"先前跟我说过":"先前提过")+"「"+rows[0].excerpt+"」";
  const later="后来又提到「"+rows[1].excerpt+"」。";
  return venue+earlier+"，"+later+(askBack?ending:"");
}

export async function characterReply(e:Evidence|Venue, profile:string, question:string, send:any, emotion="") {
  if (e.kind==="venue") return venueReply(e as Venue,profile,question,send,emotion);
  const facts=e as Evidence;
  if (facts.kind==="identifier" && facts.strict) return facts.value;
  const lines = factLines(facts);
  if (!lines.length) return "";
  const plain=fallback(lines,profile,undefined,question);
  if (!profile) return plain;
  const messages=[
    {role:"system",content:"你在和用户对话。按下面已发布的人设写出角色自己会说的一整句或几句，自然接住用户的问题，直接回答。\n"+
      "你可以重新安排词序、停顿、语气和称呼。每行对应一条依据，每个【占位符】在本行用一次，系统会原样填入。"+
      "如需称呼对方，仅在首行加入【称呼】，address 必须是角色人设里已有的称呼。别把角色自己的名字当成用户。"+
      "占位符以外只用下列连接语、语气词和普通标点，可以自由搭配、完全省略。不要给往事添加细节或逐字引语。\n"+
      wording.join("、")+"\n有【情况】的行只可加称呼和语气，其余照原样。JSON 中写【时间】等占位符，勿直接写日期或材料的值。"+
      "\n再选最适合你说话的 tone：亲近、郑重、简洁。clock 选相对（近几天的聊天可说今天、昨天）或完整（说年月日）。只输出 JSON，如 "+
      "{\"tone\":\"简洁\",\"clock\":\"完整\",\"address\":\"\",\"lines\":[\"你在【项目】提起过，是【时间】。当时聊的是【内容】。\"]}。自然地改写，按实际槽位和人设作答。\n角色设定："+JSON.stringify(profile)+
      (emotion ? "\n当下情绪只影响措辞："+JSON.stringify(emotion) : "")},
    // The author needs the shape and scope, not the literal payload. Withholding it also
    // prevents models that diligently repeat numbers from accidentally defeating substitution.
    {role:"user",content:JSON.stringify({用户问题:question,核实结果:e.status,可用的用户称呼:addresses(profile),每行必须使用的槽位:lines.map(l=>
      Object.fromEntries(Object.keys(l.slots).map(key=>["【"+key+"】",meanings[key]])))})},
  ];
  try {
    const output=await send({purpose:"persona-memory:character-reply",messages});
    const json=output.replace(/^\s*```(?:json)?\s*|\s*```\s*$/giu,"");
    const plan=JSON.parse(json);
    return validate(plan,lines,profile,question) || fallback(lines,profile,plan,question);
  } catch { return plain; }
}
