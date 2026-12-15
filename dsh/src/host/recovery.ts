/** The SQLite backlog is authoritative. Timers only wake it after startup, turns or errors. */
export function recovery(enabled:()=>boolean, roles:()=>Promise<string[]>,
    status:(role:string)=>Promise<any>, processRole:(role:string,queue:any)=>Promise<void>, baseDelay=3000) {
  let timer:ReturnType<typeof setTimeout>|undefined, running=false, stopped=false, again=false, failures=0;
  let generation=0;
  const reviewed=new Set<string>();
  function wake(delay=baseDelay) {
    if(stopped || !enabled()) return;
    if(running){again=true;return;}
    if(timer) return;
    timer=setTimeout(()=>{timer=undefined;void tick();},delay);timer.unref?.();
  }
  async function tick() {
    if(stopped || !enabled() || running) return;
    const ticket=generation;
    running=true;again=false;
    let failed=false,remaining=false;
    try {
      for(const role of await roles()){
        if(stopped || !enabled() || ticket!==generation) break;
        try {
          const before=await status(role);
          if(ticket!==generation) break;
          const rescues=reviewed.has(role)?0:before.quarantined_rescuable;
          if(!before.pending && !before.pending_exports && !rescues && !before.embedding?.missing_vectors){
            reviewed.add(role);continue;
          }
          await processRole(role,{...before,quarantined_rescuable:rescues});
          if(ticket!==generation) break;
          const after=await status(role);
          if(rescues && after.quarantined_rescuable>0 && after.quarantined_rescuable<rescues)remaining=true;
          else reviewed.add(role);
          const missing=after.embedding?.missing_vectors??0;
          if(after.pending || after.pending_exports || missing) {
            remaining=true;
            if(after.pending>=before.pending && after.pending_exports>=before.pending_exports && missing>=(before.embedding?.missing_vectors??0)) failed=true;
          }
        } catch {failed=true;}
      }
    } catch {failed=true;}
    finally {
      running=false;
      failures=failed?Math.min(failures+1,8):0;
      if(again || ticket===generation && (failed || remaining)) wake(Math.min(300000,baseDelay*2**failures));
    }
  }
  function cancel(){generation++;clearTimeout(timer);timer=undefined;again=false;failures=0;}
  return {wake,cancel,stop(){stopped=true;cancel();}};
}
