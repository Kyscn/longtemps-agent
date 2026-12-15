// Invoked by panel_desktop.py against an isolated DSH profile.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {readFileSync,realpathSync,unlinkSync,writeFileSync} from "node:fs";
import {basename,dirname,join} from "node:path";
const require = createRequire(import.meta.url);
const {chromium} = require(process.env.PERSONA_TEST_PLAYWRIGHT || "playwright");
const [url, sourcePath] = process.argv.slice(2);
const fixture = realpathSync(sourcePath);
assert.equal(basename(fixture),"source.md");
assert.match(basename(dirname(fixture)),/^persona-panel-browser-/);
assert.equal(readFileSync(fixture,"utf8"),"我叫云帆，守着虚构灯塔。");
const browser = await chromium.launch({
  headless:true,
  ...(process.env.PERSONA_TEST_BROWSER ? {executablePath:process.env.PERSONA_TEST_BROWSER} : {}),
});
const page = await browser.newPage({locale:"zh-CN",viewport:{width:1152,height:900}});
page.setDefaultTimeout(15000);
try {
  const origin = new URL(url).origin;
  await page.route("**/*",route=>{
    const requested = new URL(route.request().url());
    return requested.protocol.startsWith("http") && requested.origin!==origin ? route.abort() : route.continue();
  });
  const launch=new URL(url);
  if (process.env.PERSONA_TEST_DSH_BOOTSTRAP) launch.searchParams.set("token",process.env.PERSONA_TEST_DSH_BOOTSTRAP);
  await page.goto(launch.href);
  await page.getByRole("button",{name:/^(继续|Continue)$/}).click();
  const later=page.getByRole("button",{name:/^(?:稍后配置|Configure later|关闭|Close)$/i});
  try {await later.waitFor({timeout:3500});await later.click();} catch (error) {
    if (error.name!=="TimeoutError") throw error;
  }
  async function openSettings() {
    await page.keyboard.press("Control+Alt+Comma");
    await page.getByRole("button",{name:"人设与记忆",exact:true}).click();
  }
  const composer=page.locator('[contenteditable="true"]:visible').last();
  async function send(text) {
    await composer.fill(text);await composer.press("Enter");
  }
  async function chat(text, expected) {
    await send(text);
    await page.getByText(expected,{exact:true}).last().waitFor();
  }
  await openSettings();
  const ui=page.locator(".dpm-panel:visible");
  const read=()=>page.evaluate(async()=>JSON.parse(await (await fetch(new URL("api/persona-memory/settings",document.baseURI))).text()));
  async function testRoles(original,fromChat=false) {
    async function roleSettings() {
      let p=page.locator(".dpm-panel:visible").last();
      if(!await p.isVisible()){await openSettings();p=page.locator(".dpm-panel:visible").last();}
      await p.getByRole("button",{name:"角色设置",exact:true}).click();
      await p.getByLabel("选择角色").waitFor();
      return p;
    }
    async function waitRole(id,same=true) {
      await page.waitForFunction(async([id,same])=>{
        const r=await (await fetch(new URL("api/persona-memory/roles",document.baseURI))).json();
        return (r.active===id)===same;
      },[id,same]);
    }
    let rolesPanel=await roleSettings();
    await rolesPanel.getByLabel("新角色名称").fill("船灯测试员");
    const created=page.waitForResponse(r=>r.url().endsWith("/api/persona-memory/roles")&&r.request().method()==="POST"&&r.request().postDataJSON()?.action==="create");
    await rolesPanel.getByRole("button",{name:"创建并切换"}).click();
    const data=await (await created).json();
    if(fromChat) assert.match(data.sessionId,/^session-[a-f\d-]+$/);
    await waitRole("role-a",false);
    rolesPanel=await roleSettings();
    const other=(await read()).roleId;
    assert.notEqual(other,"role-a");
    assert.equal((await read()).text,"");
    await rolesPanel.getByLabel("选择角色").selectOption("role-a");
    await rolesPanel.getByRole("button",{name:"切换到此角色"}).click();
    await waitRole("role-a");
    assert.match((await read()).text,original);
    rolesPanel=await roleSettings();
    await rolesPanel.getByLabel("选择角色").selectOption(other);
    await rolesPanel.getByRole("button",{name:"删除所选角色"}).click();
    await rolesPanel.getByText(/将清空这个角色的全部记忆/).waitFor();
    assert.match(await rolesPanel.getByRole("link",{name:new RegExp(other)}).getAttribute("href"),/^file:/);
    await rolesPanel.getByRole("button",{name:"备份完整角色（含数据库）"}).click();
    await rolesPanel.getByText("已保存这个角色的完整备份。").waitFor();
    await rolesPanel.getByRole("button",{name:"我已了解，继续删除"}).click();
    assert.equal(await rolesPanel.getByRole("button",{name:"确认永久删除"}).isDisabled(),true);
    await rolesPanel.getByLabel("输入要删除的角色名").fill("船灯测试员");
    await rolesPanel.getByRole("button",{name:"确认永久删除"}).click();
    await rolesPanel.getByText("角色资料与记忆已删除。").waitFor();
    assert.equal(await rolesPanel.getByLabel("选择角色").locator("option").count(),1);
    console.log("Created and switched independent roles, retained the first manuscript, and backed up/deleted the second through both warnings.");
  }
  async function uploadSample() {
    await composer.fill("PANEL_MEDIA 这是我刚上传的虚构验收清单。");
    await page.locator('input[type="file"][multiple]').last().setInputFiles(
      ["虚构集市.txt","虚构集市.wav","虚构集市.srt"].map(name=>join(dirname(fixture),name)));
    await page.getByText("虚构集市.txt",{exact:true}).last().waitFor();
    await page.getByRole("button",{name:"发送消息",exact:true}).click();
    await page.getByText("已接收虚构验收清单。",{exact:true}).last().waitFor();
  }
  if (process.env.PERSONA_TEST_MEDIA_ONLY==="1") {
    await page.getByRole("button",{name:/^(关闭|Close)$/i}).last().click();
    await chat("PANEL_CHAT 请简单问候。","临时会话已建立。");
    await uploadSample();
  } else if (process.env.PERSONA_TEST_ROLES_ONLY==="1") {
    await page.getByRole("button",{name:/^(关闭|Close)$/i}).last().click();
    await chat("ROLE_ONLY 临时旧对话，请简单问候。","临时会话已建立。");
    await openSettings();
    await testRoles(/^$/,true);
  } else {
  const start=await read();
  assert.equal(start.enabled,true);
  const text="我叫云岚，是测试用的装帧师。遇到批评会反复琢磨。";
  await ui.getByLabel("启用记忆彩蛋").uncheck();
  await ui.getByLabel("初始人设",{exact:true}).fill(text);
  await ui.getByRole("button",{name:"使用说明"}).click();
  await ui.getByRole("heading",{name:"跨对话记忆"}).waitFor();
  assert.equal(await ui.getByLabel("初始人设",{exact:true}).isVisible(),false);
  await ui.getByRole("button",{name:"角色设置"}).click();
  assert.equal(await ui.getByLabel("初始人设",{exact:true}).inputValue(),text);
  await ui.getByRole("button",{name:"保存设置"}).click();
  await ui.getByText("设置已保存。",{exact:true}).waitFor();
  const updated=await read();
  assert.equal(updated.text,text);
  assert.equal(updated.enabled,true);
  assert.equal(updated.eggEnabled,false);
  assert.match(updated.status,/完成发布/);
  const short=join(dirname(fixture),"data","roles","角色资料","role-a","人设","当前版本","短人设.md");
  assert.match(readFileSync(short,"utf8"),/云岚/);
  console.log("Fresh Web profile published the named character before the first user turn.");
  await page.getByRole("button",{name:/^(关闭|Close)$/i}).last().click();
  await chat("PANEL_CHAT 请简单问候。","临时会话已建立。");
  async function waitForMood(labels) {
    await page.waitForFunction(async expected=>{
      const response=await fetch(new URL("api/persona-memory/lab",document.baseURI),{method:"POST",
        headers:{"Content-Type":"application/json"},body:JSON.stringify({dataset:"current"})});
      const lab=await response.json();
      return lab.emotion_review?.mode==="回合复核" &&
        JSON.stringify(lab.emotion_causes.map(c=>c.label).sort())===JSON.stringify(expected);
    },[...labels].sort());
  }
  await waitForMood([]);
  await page.getByRole("button",{name:"为什么提起这件事",exact:true}).last().click();
  await page.getByText("这条回复没有可核对的记忆引用。",{exact:true}).last().waitFor();
  await page.getByRole("button",{name:"记错了",exact:true}).last().click();
  await page.getByRole("button",{name:"已标记记错",exact:true}).last().waitFor();
  await page.getByRole("button",{name:"关闭依据",exact:true}).click();
  await send("你个笨猫。");
  await waitForMood(["不安","委屈"]);
  await send("我相信你。");
  await waitForMood(["安心","委屈"]);
  await openSettings();
  await ui.getByRole("button",{name:"记忆测试"}).click();
  await ui.getByLabel("数据来源").selectOption("current");
  await ui.getByText(/每 204 分钟减半/).waitFor();
  await ui.getByRole("button",{name:"角色设置",exact:true}).click();
  console.log("Completed DSH rounds preserve a slow-fading hurt while reassurance immediately replaces unease.");
  await ui.getByLabel("启用人设与记忆").uncheck();
  await ui.getByRole("button",{name:"保存设置"}).click();
  await ui.getByText("设置已保存。",{exact:true}).waitFor();
  assert.equal((await read()).enabled,false);
  await page.getByRole("button",{name:/^(关闭|Close)$/i}).last().click();
  await chat("PANEL_OLD_CHECK，请读取临时测试文件。","临时文件读取验证成功。");
  console.log("The existing conversation successfully executed the built-in read tool while the plugin was off.");
  await openSettings();
  await ui.getByLabel("初始人设来源").selectOption("file");
  await ui.getByLabel("人设文件路径").fill(sourcePath);
  const saved=page.waitForResponse(r=>r.url().endsWith("/api/persona-memory/settings")&&r.request().method()==="POST");
  await ui.getByRole("button",{name:"保存设置"}).click();
  assert.equal((await saved).status(),200);
  assert.match((await read()).text,/虚构灯塔/);
  writeFileSync(sourcePath,"我叫云帆，守着第二座虚构灯塔。","utf8");
  await ui.getByRole("button",{name:"重新从文件导入"}).click();
  await ui.getByText("已重新读取文件并保存。",{exact:true}).waitFor();
  assert.match((await read()).text,/第二座/);
  unlinkSync(sourcePath);
  await ui.getByLabel("启用记忆彩蛋").check();
  await ui.getByLabel("启用人设与记忆").check();
  await ui.getByRole("button",{name:"保存设置"}).click();
  await ui.getByText("设置已保存。",{exact:true}).waitFor();
  assert.equal((await read()).eggEnabled,true);
  await ui.getByRole("button",{name:"记忆测试"}).click();
  await ui.getByText("同一对话",{exact:true}).first().waitFor();
  assert.ok(await ui.locator("tbody tr").count()>=3);
  await ui.getByLabel("模拟时间（本地）").fill("2026-01-01T12:00");
  await ui.getByRole("button",{name:"计算预览"}).click();
  await ui.getByText(/计算时间 2026-01-01 12:00/).waitFor();
  await ui.getByRole("button",{name:"运行七天回放"}).click();
  await ui.getByText(/13 \/ 13 项通过/).first().waitFor();
  await ui.getByRole("button",{name:"保存为对照"}).click();
  await ui.getByText(/对照版本/).waitFor();
  assert.equal(await ui.getByText("已入选",{exact:true}).count(),0);
  await ui.getByLabel("数据来源").selectOption("current");
  await ui.getByText(/还没有.*活跃记忆/).waitFor();
  // Exercise a real browser click independently of the model's consolidation decisions.
  const labRoute="**/api/persona-memory/lab";
  const fixturePreview=async route=>{
    const response=await route.fetch(), preview=await response.json();
    const row={id:"fictional-source",text:"对装帧效果的反馈",project:"虚构项目",scope:"same_project",session:"fixture"};
    const cause={reason:"用户表示认可",ref:"fixture/1",quote:"你做得真好",project:"虚构项目",at:preview.at,
      memory_links:[{memory_id:row.id}]};
    await route.fulfill({response,json:{...preview,rows:[row],emotion_text:"温暖。",
      emotion_causes:[{...cause,label:"温暖"},{...cause,label:"开心"}]}});
  };
  await page.route(labRoute,fixturePreview);
  await ui.getByRole("button",{name:"计算预览"}).click();
  await ui.getByText("用户表示认可",{exact:true}).waitFor();
  await ui.getByText("你说过「你做得真好」",{exact:true}).waitFor();
  await ui.getByRole("link",{name:"查看长期记忆 · 对装帧效果的反馈"}).click();
  assert.equal(await ui.locator("tbody details[open]").innerText().then(s=>s.includes("虚构项目")),true);
  await page.unroute(labRoute,fixturePreview);
  await page.getByRole("button",{name:/^(关闭|Close)$/i}).last().click();
  const parentWitness=page.getByText("临时文件读取验证成功。",{exact:true}).last();
  await chat("给馆员的蓝票在信封里。","蓝票记下了。");
  await send("/egg");
  await parentWitness.waitFor({state:"hidden"});
  await chat("我该怎么称呼你？","叫我馆员就好。我替这座记忆馆照看藏书，也喜欢陪你翻翻旧事。");
  await chat("云帆的角色设定怎么样？","云帆守着第二座虚构灯塔。");
  await chat("刚刚我和云帆聊了什么？","你说过「给馆员的蓝票在信封里。」");
  await chat("EGG_ONLY_FLUTE","我听到了竹笛。");
  await chat("/dream EGG_ONLY_CRANE","我看到了纸鹤。");
  const dreamRow=page.locator("[data-persona-dream]").filter({hasText:"我看到了纸鹤。"}).last();
  assert.equal(await dreamRow.evaluate(row=>getComputedStyle(row).whiteSpace),"pre-wrap");
  await composer.fill("仅留在彩蛋输入框的未发送草稿");
  await page.getByText(/^PANEL_CHAT 请简单问候/).first().click();
  await parentWitness.waitFor();
  await send("/dream EGG_ONLY_RELAY");
  await parentWitness.waitFor({state:"hidden"});
  await page.getByText("我收到了口信。",{exact:true}).last().waitFor();
  assert.equal((await composer.innerText()).trim(),"仅留在彩蛋输入框的未发送草稿");
  await send("/egg exit");
  await parentWitness.waitFor();
  assert.equal((await composer.innerText()).trim(),"");
  await send("/egg");
  await page.getByText("我收到了口信。",{exact:true}).last().waitFor();
  assert.equal((await composer.innerText()).trim(),"");
  await send("/egg exit");
  await parentWitness.waitFor();
  assert.equal((await composer.innerText()).trim(),"");
  assert.equal(await page.getByText("我收到了口信。",{exact:true}).count(),0);
  await chat("PANEL_AFTER_EGG","普通聊天已恢复。");
  await uploadSample();
  console.log("DSH opened the egg, answered native text and /dream, forwarded a misplaced /dream privately, and returned to the original chat.");
  await page.getByRole("button",{name:/^(插件|Plugins)$/i}).first().click();
  await page.getByText("longtemps-dsh",{exact:true}).first().click();
  await page.locator("[data-plugin-config] .dpm-panel").getByRole("button",{name:"使用说明"}).waitFor();
  console.log("DSH settings and installed plugin detail page, text/file save and reimport, toggles, guide and both memory previews passed.");
  await testRoles(/第二座/);
  }
} catch (err) {
  console.error("Visible page:",(await page.locator("body").innerText()).slice(-3500));
  console.error("Visible buttons:",JSON.stringify(await page.getByRole("button").evaluateAll(els=>els.map(e=>[e.getAttribute("aria-label"),e.title,e.textContent.trim().slice(0,40)]).slice(-45))));
  throw err;
} finally { await browser.close(); }
