// Ground the content and its clock against the same witnessed row. A conjunction
// can start a second claim about another row from the same time window.
type SpeechRow={time?:string,date?:string,relative_day?:string,period?:string,
  project?:string,summary?:string,user_sentence?:string,speaker?:string};
const compact=(s:string)=>s.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu,"");
const spokenHour=["十二","一","两","三","四","五","六","七","八","九","十","十一"];
export function clockAliases(row:SpeechRow):string[] {
  const [h,m]=(row.time??"").split(":").map(Number);
  if(!Number.isInteger(h)||!Number.isInteger(m)||h<0||h>23||m<0||m>59)return [];
  const part=h<6?"凌晨":h<12?"上午":h<14?"中午":h<18?"下午":"晚上";
  const aliases=[row.date,row.relative_day,row.time,part,row.period==="全天"?"":row.period,
    (row.relative_day??"")+part];
  for(const hour of [String(h),String(h%12||12),spokenHour[h%12]]) {
    aliases.push(hour+"点"+(m===0?"整":m+"分"),hour+"点"+(m?"多":""));
    if(m===30)aliases.push(hour+"点半");
  }
  return aliases.filter((t):t is string=>Boolean(t));
}
const clocks=/\d{4}[-年]\d{1,2}[-月]\d{1,2}日?|\d{1,2}[:：]\d{2}|[零一二两三四五六七八九十\d]+点(?:半|整|多|\d+分)?|(?:今天|昨天|前天|明天)?(?:上午|下午|晚上|中午|凌晨)|今天|昨天|前天|明天/gu;
const quoted=/“([^”]+)”|「([^」]+)」|『([^』]+)』|"([^"]+)"/gu;
const framing=/主人|当然|是呀|是的|没错|确实|还记得|记得|那时候|那会儿|当时|那时|然后|后来|分别|一起|一块儿|告诉(?:过)?我|跟我|和我|对我|咱们|我们|你家(?:的)?|你的|我家(?:的)?|你|曾经|曾|聊(?:到|起|及)(?:了|过)?|聊(?:了|过)(?:天|话)?|提(?:到|起|及)(?:了|过)?|说(?:过|了)?|提过|关于|的事(?:情)?|话题|的话|还|也|都|呀|啦|啊|哦|呢|嗯|嘛|喔|哈|了|的|噢/gu;
const social=/^(?:(?:你|您|主人)?(?:还)?(?:想|要不要|愿不愿意|想不想|可以|要)(?:继续|再|接着|一起)?(?:聊聊|说说|聊|听听|听|讲讲)(?:它们|它|这个|这件事|那个话题|这个话题|哪个|哪一个)?(?:吗|呢|呀)?|(?:嗯|好呀|是呀|是的|当然|记得|聊过|说过话|有呀|有的|没错|主人|呀|啦|啊|哦|呢|嘛|喔|哈)+)$/u;
function norm(s:string) {
  return compact(s.replace(/名(?:字)?叫(?:做)?|名为|叫做/gu,"叫").replace(/一只|我家(?:的)?|我(?:养|有)(?:了)?|有只|的/gu,""));
}
function supports(part:string,row:SpeechRow,quotes:string[]) {
  let claim=part;
  for(const match of part.matchAll(/§(\d+)§/gu)) {
    if(!row.user_sentence?.includes(quotes[Number(match[1])]))return false;
    claim=claim.replace(match[0],"");
  }
  const core=norm(claim.replace(clocks,"").replaceAll("您","你").replace(framing,"").replace(/^家里(?:养着|养的|的)?/u,""));
  if(!core||/^(?:有|聊|是|有过|聊过天)$/u.test(core))return true;
  const sources=[row.user_sentence,row.summary,row.project].filter((s):s is string=>Boolean(s)).map(norm);
  if(sources.some(s=>s.includes(core)))return true;
  return false;
}
export function speechGrounded(sentence:string,state:any):boolean|undefined {
  const receipt=state.prepared?.verified_answer;
  if(receipt?.render_mode!=="conversational")return undefined;
  const rows:SpeechRow[]=(receipt.records??[]).filter((r:SpeechRow)=>!r.speaker||r.speaker==="user");
  if(!rows.length||/default(?:[-_]workspace)?\b/iu.test(sentence))return false;
  const quotes:string[]=[];
  const surfaced=sentence.replace(quoted,(_match,...groups)=>{
    quotes.push(groups.slice(0,4).find((g:unknown)=>typeof g==="string"));return "§"+(quotes.length-1)+"§";
  });
  const speaker=surfaced.replace(/(?:告诉(?:过)?|跟|和|对|向|给)我/gu,"");
  if(/[“”「」『』"]/u.test(surfaced)||/(?:我|角色|助手)(?:自己|当时|那时|也|还|曾经)*(?:对你|跟你|和你|向你)?(?:说|讲|提|告诉|养|叫|喜欢|吃|家的)/u.test(speaker))return false;
  let scope=rows;
  for(const part of surfaced.normalize("NFKC").split(/[，,。！？!?；;、\n]|以及|还有|和(?![我你])|与|跟(?![我你])/u).filter(Boolean)){
    if(social.test(compact(part)))continue;
    const times=part.match(clocks);
    if(times)scope=rows.filter(row=>times.every(t=>clockAliases(row).includes(t)));
    if(!scope.some(row=>supports(part,row,quotes)))return false;
  }
  return true;
}
