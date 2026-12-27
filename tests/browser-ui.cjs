/* Independent frontend integration against an actual local MirrorFence server.
 * Start a fresh isolated simulator first; this test deliberately replaces its synthetic run.
 * MIRRORFENCE_URL must be local loopback. No real merchant input or credentials.
 */
"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const origin=process.env.MIRRORFENCE_URL || "http://127.0.0.1:18765";
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/,"Require a local isolated synthetic origin");
const output=process.env.MIRRORFENCE_UI_OUTPUT || path.join(process.cwd(),"ui-test-output");
const browserPath=process.env.MIRRORFENCE_CHROMIUM;
const postHeaders={"Content-Type":"application/json","X-MirrorFence-Lab":"synthetic","Origin":origin};
const same=(a,b)=>assert.equal(a,b);
(async()=>{
  fs.mkdirSync(output,{recursive:true});
  const browser=await chromium.launch(browserPath?{executablePath:browserPath,headless:true}:{headless:true});
  const context=await browser.newContext({viewport:{width:1366,height:900},acceptDownloads:true,colorScheme:"light"});
  const page=await context.newPage();
  const network=[],errors=[],bad=[],screenshots=[];
  let phase="startup";
  context.on("request",req=>{const u=req.url();if(!u.startsWith(origin+"/")&&!u.startsWith("blob:"))bad.push(u);network.push({phase,method:req.method(),path:u.replace(origin,"")});});
  page.on("pageerror",e=>errors.push(e.message));
  page.on("dialog",d=>d.accept());
  const getState=async()=>{const r=await context.request.get(origin+"/api/state");assert(r.ok(),await r.text());return r.json();};
  const waitReady=async(fn)=>{await page.waitForFunction(()=>document.querySelector("#workbench").getAttribute("aria-busy")==="false");if(fn)await page.waitForFunction(fn);};
  const click=async(id,fn)=>{await page.locator("#"+id).click();await waitReady(fn);};
  const assertVisible=async(id,text)=>{assert.match((await page.locator("#"+id).innerText()),text);};
  const snap=async(name,full=false)=>{await page.screenshot({path:path.join(output,name+".png"),fullPage:full,animations:"disabled"});screenshots.push(name+".png");};
  const noOverflow=async()=>{
    const sizes=await page.evaluate(()=>({viewport:window.innerWidth,scroll:document.documentElement.scrollWidth}));
    assert(sizes.scroll<=sizes.viewport+1,"Horizontal page overflow: "+JSON.stringify(sizes));
  };
  const load=async(id)=>{
    const current=await getState();
    await page.locator("#scenario").selectOption(id);
    await click(current.scenario_id===id?"reset":"load",()=>document.querySelector("#run-status").textContent==="Ready");
    const s=await getState();same(s.scenario_id,id);same(s.timeline.length,0);return s;
  };
  try{
    await page.goto(origin+"/");
    await waitReady(()=>document.querySelector("#stat-attempts").textContent==="0"&&document.querySelector("#scenario").options.length>=10);
    let s=await getState();same(s.scenario_id,"lost-ack");same(s.timeline.length,0);
    same(await page.locator("#retry").isDisabled(),true);
    same(network.filter(x=>x.method==="POST").length,0);
    await noOverflow();await snap("01-start");
    phase="ack-lost";
    await click("next",()=>document.querySelector("#stat-attempts").textContent==="1");
    s=await getState();same(s.timeline[0].outcome,"ack_lost");same(s.timeline[0].http_status,null);same(s.timeline[0].committed,true);
    await assertVisible("receipt-http",/Connection closed/);await assertVisible("receipt-commit",/Committed/);
    await snap("02-ack-lost",true);
    phase="retry";
    same(await page.locator("#retry").isEnabled(),true);
    await click("retry",()=>document.querySelector("#stat-attempts").textContent==="2");
    s=await getState();same(s.timeline.at(-1).outcome,"duplicate");same(s.stats.claims,1);same(s.stats.mirrors,1);
    same(await page.locator("#receipt-outcome").innerText(),"Duplicate");
    // Click the prior actual receipt and inspect its own committed/closed state.
    await page.locator("#timeline button").first().click();await assertVisible("receipt-http",/Connection closed/);
    await page.locator("#timeline button").last().click();await assertVisible("receipt-outcome",/Duplicate/);
    await snap("03-safe-retry",true);
    await page.locator("#outcome-title").scrollIntoViewIfNeeded();
    await snap("03-safe-retry-workbench");
    await page.locator("#receipt").screenshot({path:path.join(output,"03-selected-receipt.png"),animations:"disabled"});screenshots.push("03-selected-receipt.png");
    phase="remaining";
    await click("run",()=>document.querySelector("#run-status").textContent==="Queue complete");
    s=await getState();assert(s.complete);same(s.remaining,0);same(s.stats.mirrors,1);
    same(await page.locator("#run").isDisabled(),true);
    phase="report";
    const dl=page.waitForEvent("download");await page.locator("#report").click();const report=await dl;const json=JSON.parse(fs.readFileSync(await report.path(),"utf8"));
    assert.equal(json.scenario_id||json.state?.scenario_id,"lost-ack");
    await waitReady();
    phase="explore";
    await load("order-lab");const before=await getState();
    await click("explore",()=>!document.querySelector("#exploration-result").hidden);
    same(await page.locator("#explore-total").innerText(),"24");same(await page.locator("#explore-passed").innerText(),"24");same(await page.locator("#explore-failed").innerText(),"0");
    assert.deepEqual(await getState(),before,"Exploration must not mutate canonical run");
    await page.locator(".example summary").first().click();await snap("04-order-exploration",true);
    phase="stale";
    // Deliberate second client action: same actual synthetic server, same exact revision.
    const result=await context.request.post(origin+"/api/step",{headers:postHeaders,data:{run_id:before.run_id,expected_revision:before.revision,step_id:before.steps[0].id,mode:"normal"}});
    assert(result.ok(),await result.text());
    await click("next");
    await assertVisible("notice",/another client/);
    const latest=await getState();same(latest.timeline.length,1);
    same(await page.locator("#stat-attempts").innerText(),"1");
    phase="rollback";
    await load("rollback");await click("next");s=await getState();
    same(s.timeline[0].outcome,"rolled_back");same(s.stats.claims,0);same(s.stats.mirrors,0);
    await assertVisible("receipt-commit",/Not committed/);
    await click("retry");s=await getState();same(s.timeline.at(-1).outcome,"applied");same(s.stats.claims,1);
    phase="signature";
    await load("raw-hmac");await click("next");s=await getState();same(s.timeline[0].outcome,"rejected_signature");same(s.stats.claims,0);
    await click("retry");s=await getState();same(s.timeline.at(-1).outcome,"rejected_signature");
    phase="unknown-response";
    // Explicitly simulated connection failure at UI API boundary, not a real transaction claim.
    let intercepted=0;
    await page.route(origin+"/api/step",async route=>{intercepted++;await route.abort("failed");});
    const beforeError=await getState();await click("next");same(intercepted,1);same(await page.locator("#run").isDisabled(),true);
    await assertVisible("notice",/refresh/i);
    await page.unroute(origin+"/api/step");
    assert.deepEqual(await getState(),beforeError);
    await click("refresh");same(await page.locator("#run").isEnabled(),true);
    phase="mobile";
    await load("same-time");await click("run");s=await getState();assert(s.mirror.some(x=>x.state==="conflict"));
    await page.setViewportSize({width:390,height:844});await noOverflow();
    await page.locator("#theme").click();same(await page.locator("html").getAttribute("data-theme"),"dark");
    await snap("05-mobile-dark",true);
    const mirror=await page.locator("#mirror").boundingBox(), stateCell=await page.locator("#mirror [data-label=State]").first().boundingBox();
    assert(stateCell&&mirror&&stateCell.x>=mirror.x-1&&stateCell.x+stateCell.width<=mirror.x+mirror.width+1,"Mobile mirror state should be entirely visible without horizontal scrolling");
    await page.getByRole("link",{name:"See receipts ↓"}).click();
    const jump=await page.locator("#timeline-title").boundingBox(); assert(jump && jump.y>=-2 && jump.y<844,"Evidence jump should expose timeline");
    await page.setViewportSize({width:320,height:720});await noOverflow();
    await page.emulateMedia({forcedColors:"active",reducedMotion:"reduce"});await snap("06-narrow-forced-colors",true);
    await page.setViewportSize({width:844,height:390});await noOverflow();
    phase="keyboard";
    await page.locator("#theme").focus();await page.keyboard.press("Enter");same(await page.locator("html").getAttribute("data-theme"),"light");
    const focus=await page.evaluate(()=>document.activeElement?.id);same(focus,"theme");
    await page.keyboard.press("Tab");
    assert((await page.evaluate(()=>document.activeElement?.tagName))!=="BODY");
    assert.deepEqual(errors,[]);assert.deepEqual(bad,[]);
    fs.writeFileSync(path.join(output,"report.json"),JSON.stringify({result:"PASS",screenshots,errors,bad,network},null,2)+"\n");
    console.log("MirrorFence live-browser UI passed (loaded only local origin; lost acknowledgment, retry, order, rollback, signature, conflict, report, network uncertainty, responsive and keyboard).");
  } catch(error) {
    await snap("failure-"+phase,true).catch(()=>{});
    fs.writeFileSync(path.join(output,"failure.json"),JSON.stringify({phase,error:String(error),errors,bad,network},null,2));
    throw error;
  } finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
