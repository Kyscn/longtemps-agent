import {createInterface} from "node:readline";
createInterface({input:process.stdin}).on("line",line=>{
  const q=JSON.parse(line);
  setTimeout(()=>process.stdout.write(JSON.stringify({request_id:q.request_id,type:"response",contract:"1.0",ok:true,result:q.payload})+"\n"),q.method==="slow"?60:1);
});
