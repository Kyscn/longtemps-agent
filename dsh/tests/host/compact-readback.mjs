// Independent reader for ordinary evidence in the actual UTF-8 host block.
export function readback(text) {
  return text.split("\n").flatMap(line=>{
    const match=/^(用户|助手|第三方|推测|未标注)(?:（([^）]*)）)?：(.*)$/u.exec(line);
    if(!match)return [];
    return [{speaker:match[1],meta:match[2]??"",body:match[3]}];
  });
}
export const literal=text=>text.replace(/^〔(?:助手发言|用户发言|发言人未核实)〕/u,"");

