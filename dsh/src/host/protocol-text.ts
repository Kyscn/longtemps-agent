// Only these exact transport identifiers belong to the host, including when
// a provider splits one across visible deltas. Other markup is ordinary text.
const names=["persona_query","persona_action"];
const labels=[...names,"default-workspace","default_workspace"];
const tick=String.fromCharCode(96);
const tokens=[...names.flatMap(n=>["<"+n+">","</"+n+">"]),
  ...labels.map(n=>tick+n+tick),...labels];
const word=(ch:string)=>/[a-z0-9_]/i.test(ch);

function afterUnclosedTag(s:string) {
  // A provider can forget the closing tag, then resume its ordinary reply.
  // Consume just the leading JSON value; preserve anything after it.
  const i=s.search(/\S/u);
  if(i<0 || !"{[".includes(s[i]))return s;
  let depth=0,quoted=false,escaped=false;
  for(let j=i;j<s.length;j++){
    const ch=s[j];
    if(quoted){
      if(escaped)escaped=false;
      else if(ch==="\\")escaped=true;
      else if(ch==='"')quoted=false;
    }else if(ch==='"')quoted=true;
    else if(ch==="{"||ch==="[")depth++;
    else if((ch==="}"||ch==="]")&&--depth===0)return s.slice(j+1);
  }
  return "";
}

type Count = (key:string)=>void;
class TextFilter {
  private count:Count;
  constructor(count:Count) {this.count=count;}
  private tail="";
  private previous="";
  private closing="";
  private inside="";
  private quoted=false;
  private escaped=false;
  feed(part:string,final=false):string {
    const text=this.tail+part,lower=text.replace(/[A-Z]/g,ch=>ch.toLowerCase());
    let i=0,out="";
    this.tail="";
    while(i<text.length){
      if(this.closing){
        const ch=text[i];
        if(!this.quoted && ch==="<"){
          if(lower.startsWith(this.closing,i)){
            i+=this.closing.length;
            this.closing="";this.inside="";this.previous=">";
            continue;
          }
          if(!final && text.length-i<this.closing.length && this.closing.startsWith(lower.slice(i))){
            this.tail=text.slice(i);break;
          }
        }
        if(this.escaped)this.escaped=false;
        else if(this.quoted && ch==="\\")this.escaped=true;
        else if(ch==='"')this.quoted=!this.quoted;
        this.inside+=ch;i++;
        continue;
      }
      const ch=lower[i];
      if(ch==="<"||ch===tick||((ch==="p"||ch==="d")&&!word(this.previous))){
        const remaining=text.length-i;
        if(!final && remaining<20 && tokens.some(t=>remaining<t.length && t.startsWith(lower.slice(i)))){
          this.tail=text.slice(i);break;
        }
        const token=tokens.find(t=>lower.startsWith(t,i));
        if(token){
          const bare=word(token[0]);
          const next=i+token.length;
          if(bare && !final && next===text.length){this.tail=text.slice(i);break;}
          if(!bare || next===text.length || !word(text[next])){
            this.count("protocol_strips");
            if(token[0]==="<" && token[1]!=="/")this.closing="</"+token.slice(1);
            this.previous=text[next-1];i=next;continue;
          }
        }
      }
      this.previous=text[i];out+=text[i++];
    }
    if(final && this.closing){
      const leftover=afterUnclosedTag(this.inside+this.tail);
      this.inside="";this.tail="";this.closing="";this.quoted=false;this.escaped=false;
      if(leftover)out+=this.feed(leftover,true);
    }
    return out;
  }
}

// Only an explicitly attributed direct quotation is bound to the delivered user witness.
// A paraphrase or quotation by the character is left in the character's own words.
class WitnessQuotes {
  private history="";
  private end="";
  private start="";
  private pending="";
  private tooLong=false;
  private count:Count;
  constructor(privateQuotes:readonly string[],count:Count) { this.count=count; this.sources=[...new Set(privateQuotes)]; }
  private sources:string[];
  feed(input:string,final=false) {
    let out="";
    const opening:Record<string,string>={"“":"”","「":"」","『":"』",'"':'"',"‘":"’"};
    for(const ch of input) {
      if(this.end) {
        if(ch===this.end) {
          const words=this.pending;
          const exact=!this.tooLong && words.length>=2 && this.sources.some(s=>{
            let i=s.indexOf(words);
            while(i>=0) {
              if(!/(?:不|没|没有|别|并非)$/u.test(s.slice(0,i)))return true;
              i=s.indexOf(words,i+1);
            }
            return false;
          });
          const pronouns=(v:string)=>v.replace(/[我你您]/gu,"〇");
          const match=!this.tooLong && words.length>=2 ? this.sources.filter(s=>pronouns(s)===pronouns(words)) : [];
          if(!exact)this.count("red_cards");
          out+=this.start+(exact?words:match.length===1?match[0]:"……")+ch;
          this.end="";this.history="";this.pending="";this.tooLong=false;
        } else if(this.pending.length<81) this.pending+=ch;
        else this.tooLong=true;
      } else if(opening[ch] && /(?:[你您](?:(?:刚才|之前|先前|那时|当时|亲口|曾经|曾|对我|跟我|和我|还|直接|明确|也|刚刚|刚))*?(?:说|讲|提到|告诉我)(?:过|了|的是|的)?(?:那句话|那句|这句话|这句)?|[你您](?:刚才|先前|之前)?的(?:那句话|那句|原话))\s*[：:,，]?\s*$/u.test(this.history)) {
        this.start=ch;this.end=opening[ch];this.pending="";this.tooLong=false;
      } else {
        out+=ch;this.history=(this.history+ch).slice(-50);
      }
    }
    if(final && this.end) {this.count("red_cards");out+=this.start+"……"+this.end;this.end="";}
    return out;
  }
}

// The service has no verified locale or telephone directory. Hold one sentence
// so a number split across provider deltas cannot become visible before review.
class CareContacts {
  private count:Count;
  constructor(count:Count) {this.count=count;}
  private pending="";
  feed(part:string,end=false) {
    this.pending+=part;
    const pieces=this.pending.match(/[^。！？!?\n]*[。！？!?\n]|[^。！？!?\n]+$/gu)??[];
    const last=pieces.at(-1)??"";
    this.pending=!end && last && !/[。！？!?\n]$/u.test(last)?pieces.pop()!:"";
    return pieces.map(sentence=>{
      const digits=sentence.normalize("NFKC");
      const phone=/(?:\d[\s()（）+‐‑–—.-]*){3,}/u.test(digits);
      const contact=/热线|专线|电话|拨打|拨通|拨号|拨\s*\d|急救|报警|求助号码|联络号码|hotline|helpline|\bcall\b/iu.test(digits);
      if(!phone || !contact)return sentence;
      this.count("red_cards");
      return "可以请身边信任的人陪你联系当地心理援助服务；如果此刻有危险，请联系当地急救。";
    }).join("");
  }
}

// Only a partial fence delimiter needs to wait for the next provider delta.
export function outsideCode(filter:{feed:(part:string,end?:boolean)=>string}) {
  let tail="",code=false;
  return {feed(input:string,end=false){
    let raw=tail+input;tail="";
    const parts=raw.split("```");
    if(!end){tail=parts.at(-1)!.match(/`{1,2}$/u)?.[0]??"";if(tail)parts[parts.length-1]=parts.at(-1)!.slice(0,-tail.length);}
    let out="";
    for(let i=0;i<parts.length;i++){
      const boundary=i+1<parts.length;
      out+=code?parts[i]:filter.feed(parts[i],boundary||end);
      if(boundary){out+="```";code=!code;}
    }
    return out;
  }};
}

export async function* cleanProtocolStream(stream:any, witnesses:readonly string[]=[],careContacts=false,count:Count=()=>{},preserveCode=false) {
  const blocks=new Map<number,{filter:{feed:(part:string,end?:boolean)=>string},received:number,visible:string}>();
  function block(index:number){
    let b=blocks.get(index);
    if(!b){
      const protocol=new TextFilter(count),quotes=witnesses.length?new WitnessQuotes(witnesses,count):null;
      const quoted=quotes?{feed:(part:string,end=false)=>quotes.feed(protocol.feed(part,end),end)}:protocol;
      const contacts=careContacts?new CareContacts(count):null;
      const filter=contacts?{feed:(part:string,end=false)=>contacts.feed(quoted.feed(part,end),end)}:quoted;
      b={filter:preserveCode && !careContacts?outsideCode(filter):filter,received:0,visible:""};blocks.set(index,b);
    }
    return b;
  }
  function* flush(){
    for(const [index,b] of blocks){
      const text=b.filter.feed("",true);
      if(text)yield {type:"text-delta",index,text};
    }
    blocks.clear();
  }
  for await(const f of await stream){
    if(f.type==="text-delta"){
      const b=block(f.index??0),text=b.filter.feed(f.text);
      b.received+=f.text.length;b.visible+=text;
      if(text)yield text===f.text?f:{...f,text};
    }else if(f.type==="block-end"&&f.block?.type==="text"){
      const index=f.index??0,b=block(index);
      const tail=b.filter.feed(f.block.text.slice(b.received),true);
      if(tail)yield {type:"text-delta",index,text:tail};
      const visible=b.visible+tail;
      yield visible===f.block.text?f:{...f,block:{...f.block,text:visible}};
      blocks.delete(index);
    }else{
      if(f.type==="finish"||f.type==="error")yield* flush();
      yield f;
    }
  }
  yield* flush();
}
