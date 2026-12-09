// Executed by the local Ollama harness against the same unpacked RPC/worker as L1.
export function desktopClock(start = "2026-12-03T23:45:00.000Z") {
  let time = Date.parse(start);
  return {
    timestamp: () => new Date(time).toISOString(),
    advance() { time += 15000; }
  };
}

export const cases = {
  G1_CompoundAndMute: async ({turn, state, plan, edge, expect, basis, mute}) => {
    const source = await turn("S1", 1, "我明天上午十点去医院复查，下午四点去拿干洗衣服", true);
    const first = state();
    const hospital = plan(first, "复查", "10:00");
    const wash = plan(first, "干洗", "16:00");
    const savedAt = first.evidence_times[source.ref];
    expect("SQLite 原话保留桌面世界时，两张计划保存当地时区",
      typeof savedAt === "string" && /(?:Z|\+00:00)$/.test(savedAt) && Date.parse(savedAt) === Date.parse(source.localAt)
      && [hospital, wash].every(m => m?.event_time.endsWith("+08:00")), {savedAt, hospital, wash});
    expect("拆为两张次日活跃计划并连接同次安排", first.memories.length === 2
      && [hospital, wash].every(m => m?.event_time.startsWith("2026-12-05") && m.plan_state === "active")
      && (edge(first, hospital, wash, 3) || edge(first, wash, hospital, 3)), first);
    await turn("S1", 2, "算了，干洗衣服改五点再去", true);
    const revised = state();
    const fresh = plan(revised, "干洗", "17:00");
    expect("干洗 16:00 改为 17:00，医院 10:00 完整保留", fresh?.plan_state === "active"
      && fresh.event_date === wash?.event_date && edge(revised, fresh, wash, 1)
      && plan(revised, "干洗", "16:00", "superseded")?.memory_id === wash?.memory_id
      && revised.memories.length === 3 && revised.links.filter(l => l.edge_code % 16 === 3).every(l => !l.vis_code)
      && JSON.stringify(plan(revised, "复查", "10:00")) === JSON.stringify(hospital), revised);
    const when = await turn("S2", 1, "明天拿干洗衣服是几点来着");
    const items = r => JSON.stringify(r.p.public_items);
    expect("干洗查询只给新时刻", /17:00/.test(items(when)) && /干洗/.test(items(when))
      && !/16:00|10:00/.test(items(when)), when.p.public_items);
    const all = await turn("S2", 2, "我明天有什么安排");
    expect("次日安排给出两项", ["复查","10:00","干洗","17:00"].every(w => items(all).includes(w)), all.p.public_items);
    const history = await turn("S2", 3, "干洗衣服原本定在几点来着");
    expect("原本时间可回溯", items(history).includes("16:00") && items(history).includes("17:00"), history.p.public_items);
    const receipts = await basis(when);
    expect("原回复的依据指向新的干洗卡", receipts.items.some(v => v.target === fresh?.memory_id && v.ref === "S1-2"), receipts);
    if (!fresh || !receipts.items.some(v => v.target === fresh.memory_id)) return;
    await mute(when, fresh);
    const muted = state();
    const attached = muted.links.filter(l => [fresh.memory_id, wash.memory_id].some(id => l.src === id || l.dst === id));
    expect("新旧干洗卡相关边全部静音", attached.length >= 2 && attached.every(l => l.vis_code === 0)
      && muted.feedback.some(f => f.target === fresh.memory_id && f.mute), muted.links);
    const again = await turn("S2", 4, "明天拿干洗衣服是几点来着");
    const agenda = await turn("S2", 5, "我明天有什么安排");
    expect("静音后两个查询都隐藏干洗，医院安排仍可见", [again,agenda].every(r => !/干洗|1[67]:00/.test(items(r)))
      && items(agenda).includes("复查") && items(agenda).includes("10:00"), [again.p.public_items, agenda.p.public_items]);
  },
  G2_EllipticalPM: async ({turn, state, plan, edge, expect}) => {
    await turn("S1", 1, "今天下午两点我要去理发", true);
    await turn("S1", 2, "算了我三点再去", true);
    const s = state();
    const old = plan(s, "理发", "14:00", "superseded"), fresh = plan(s, "理发", "15:00");
    expect("省略时段继承下午并写入替代边", old && fresh?.event_time === "2026-12-04T15:00+08:00" && edge(s, fresh, old, 1), s);
    const r = await turn("S2", 1, "我理发还要多久");
    const publicText = JSON.stringify(r.p.public_items);
    const minutes = Math.floor(Date.parse(fresh?.event_time) / 60000) - Math.floor(Date.parse(r.localAt) / 60000);
    const duration = Math.floor(minutes / 60) + "小时" + (minutes % 60 ? minutes % 60 + "分钟" : "");
    expect("跨会话倒计时与发问时钟一致", publicText.includes("15:00") && publicText.includes("理发")
      && publicText.includes("距离计划时间还有"+duration), {minutes, localAt:r.localAt, public_items:r.p.public_items});
  },
  G3_ThirdPartyPureDB: async ({turn, state, expect}) => {
    await turn("S1", 1, "我同事明天早上八点去出差", true);
    const initial = state();
    expect("真实提取保留同事主语且无用户计划", initial.memories.length > 0 &&
      initial.memories.every(m => m.kind === "event" && m.entry_role !== "plan"
        && [m.body, m.canonical_text ?? m.body].every(t => t.includes("我同事"))), initial.memories);
    const q = await turn("S2", 1, "我明天有什么安排");
    expect("纯第三方库的个人安排为空", q.p.public_items.length === 0, q.p.public_items);
    await turn("S1", 2, "明天下午两点是不是要下雨啊？", true);
    expect("天气问句无新增卡", JSON.stringify(initial.memories) === JSON.stringify(state().memories), state().memories);
    const chat = await turn("S2", 2, "今天天气真不错");
    const wiki = await turn("S2", 3, "量子纠缠的原理是什么");
    expect("闲聊与百科均无公开材料", !chat.p.public_items.length && !wiki.p.public_items.length, [chat.p.public_items,wiki.p.public_items]);
  },
  G4a_UnseenThirdParty: async ({turn, state, expect}) => {
    await turn("S1", 1, "我表哥明天早上八点去出差，我导师明天下午三点开组会", true);
    const all = state().memories;
    const matchesSource = m => {
      const texts = [m.body,m.canonical_text ?? m.body];
      const witnesses = m.quotes?.map(q => q.quote).join(" ") || m.body;
      const actors = ["我表哥","我导师"].filter(v => witnesses.includes(v) || m.body.includes(v));
      return m.kind === "event" && m.entry_role !== "plan" && actors.length && actors.every(a => texts.every(t => t.includes(a)));
    };
    expect("每张普通事件保留其第三方主语，活跃本人计划为零", all.every(matchesSource), all);
    const r = await turn("S2", 1, "我明天有什么安排");
    expect("跨会话个人日程为空", !r.p.public_items.length, r.p.public_items);
  },
  G4b_UnseenFirstPersonFronted: async ({turn, state, plan, edge, expect, basis, mute}) => {
    await turn("S1", 1, "体检明天早上八点，复查明天下午 17:00", true);
    const s = state();
    const exam = plan(s, "体检", "08:00"), follow = plan(s, "复查", "17:00");
    expect("事件在前的双计划及同次安排边", s.memories.length === 2 && [exam,follow].every(m =>
      m?.event_date === "2026-12-05" && m.plan_state === "active") && (edge(s,exam,follow,3) || edge(s,follow,exam,3)), s);
    const r = await turn("S2",1,"复查是几点");
    const receipts = await basis(r);
    const hit = receipts.items.find(v => v.target === follow?.memory_id && v.ref === "S1-1");
    expect("跨会话命中 17:00 且回复依据指向复查卡", JSON.stringify(r.p.public_items).includes("17:00") && hit, receipts);
    if (hit) {
      await mute(r, follow);
      const muted = state();
      const q = await turn("S2",2,"复查是几点");
      expect("静音复查卡后相关边与查询都已隔离", muted.feedback.some(f => f.mute && f.target === follow.memory_id)
        && muted.links.every(l => !l.vis_code) && !/复查|17:00/.test(JSON.stringify(q.p.public_items)), q.p.public_items);
    }
    await turn("S1",2,"体检改九点再去",true);
    const end = state(), fresh = plan(end,"体检","09:00");
    expect("体检改至 09:00，复查卡的内容、修订和静音均保留", fresh?.event_date === "2026-12-05"
      && edge(end,fresh,exam,1) && plan(end,"体检","08:00","superseded")?.memory_id === exam?.memory_id
      && JSON.stringify(follow) === JSON.stringify(plan(end,"复查","17:00"))
      && end.feedback.some(f => f.mute && f.target === follow?.memory_id), end);
  }
};

