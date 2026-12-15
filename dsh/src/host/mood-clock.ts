import { resolveTrustedPermissions } from "./permissions.ts";
// Schedule the next qualitative change, including catch-up when DSH reopens or wakes.
export function moodClock(client:any, enabledRole:()=>string|undefined) {
  let timer:ReturnType<typeof setTimeout>|undefined, generation=0, stopped=false;
  function schedule(delay:number) {
    timer=setTimeout(()=>{void refresh();},delay);
    timer.unref?.();
  }
  async function refresh() {
    clearTimeout(timer);
    const ticket=++generation, role=enabledRole();
    if (!role || stopped) return;
    try {
      const view=await client.call("emotion.refresh",{...resolveTrustedPermissions(),role_id:role,session_id:"mood-clock",turn_id:"tick",origin:"worker"},{});
      if (stopped || ticket!==generation || enabledRole()!==role || !view.next_change_at) return;
      const due=Date.parse(view.next_change_at);
      if (Number.isFinite(due)) schedule(Math.max(100,due-Date.now()+50));
    } catch {
      if (!stopped && ticket===generation && enabledRole()===role) schedule(30_000);
    }
  }
  return {refresh, stop() {stopped=true;generation++;clearTimeout(timer);}};
}
