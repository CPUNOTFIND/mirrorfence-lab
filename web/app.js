"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, value) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (value !== undefined) n.textContent = String(value);
    return n;
  };
  const fmt = (value) => value === undefined || value === null || value === "" ? "—" : String(value);
  const integer = (v) => Number.isSafeInteger(v) && v >= 0;
  const count = (v) => integer(v) ? String(v) : "—";
  const labels = {
    applied:"Applied",duplicate:"Duplicate",stale:"Stale",equal:"Equal",conflict:"Conflict",collision:"Collision",
    reconcile_required:"Needs reconciliation",rejected_signature:"Signature rejected",rejected_contract:"Contract rejected",
    rolled_back:"Rolled back",ack_lost:"Ack lost"
  };
  const tones = {
    applied:"good",duplicate:"good",stale:"warn",equal:"good",conflict:"bad",collision:"bad",
    reconcile_required:"warn",rejected_signature:"bad",rejected_contract:"bad",rolled_back:"warn",ack_lost:"warn"
  };
  const faultLabels = {none:"No scripted fault",rollback:"Rollback",lost_ack:"Lose HTTP acknowledgment"};
  const signatureLabels = {current:"Current",previous:"Previous",tampered:"Tampered",invalid:"Invalid",malformed:"Malformed","not-checked":"Not checked"};
  const providers = {shopify:"Shopify-like",woocommerce:"WooCommerce-like"};
  let catalog = [], state = null, selectedStep = null, selectedReceipt = null;
  let busy = false, unknown = false, theme = "";
  const say = (message, tone = "idle") => {
    const n = $("notice");
    n.dataset.status = tone;
    n.textContent = message;
    n.hidden = !message;
  };
  const arr = (v) => Array.isArray(v) ? v : [];
  const getScenario = (id) => catalog.find(x => x.id === id);
  const step = () => state && arr(state.steps).find(x => x.id === selectedStep);
  const validState = (s) => !!(s && typeof s.run_id === "string" && Number.isInteger(s.revision) &&
    typeof s.scenario_id === "string" && Array.isArray(s.steps) && Array.isArray(s.timeline) &&
    Array.isArray(s.mirror) && Array.isArray(s.reviews) && Array.isArray(s.invariants) && s.stats &&
    integer(s.remaining) && typeof s.complete === "boolean");
  function setDisabled() {
    const current = step(), next = state && arr(state.steps).some(x => x.attempted === 0);
    const usable = !busy && !unknown && !!state;
    const canLoad = !busy && !unknown && !!state && !!getScenario($("scenario").value);
    $("scenario").disabled = busy || !catalog.length;
    $("load").disabled = !canLoad || $("scenario").value === state?.scenario_id;
    $("reset").disabled = !canLoad || !state;
    $("refresh").disabled = busy;
    $("next").disabled = !usable || !next;
    $("run").disabled = !usable || !next;
    $("deliver").disabled = !usable || !current;
    $("retry").disabled = !usable || !current || !(current.attempted > 0);
    $("report").disabled = !usable;
    $("explore").disabled = !usable || !getScenario(state?.scenario_id)?.explorable;
    $("workbench").setAttribute("aria-busy", busy ? "true" : "false");
  }
  async function request(path, data) {
    const init = data === undefined ? {cache:"no-store",credentials:"same-origin"} : {
      method:"POST",cache:"no-store",credentials:"same-origin",
      headers:{"Content-Type":"application/json","X-MirrorFence-Lab":"synthetic"},
      body:JSON.stringify(data)
    };
    let response;
    try { response = await fetch(path, init); }
    catch { throw Object.assign(new Error("Connection lost. The server may have completed the action; refresh before another attempt."), {uncertain:true}); }
    let body;
    try { body = await response.json(); }
    catch { throw Object.assign(new Error("Unreadable response from the local engine. Refresh state before continuing."), {uncertain:true}); }
    if (!response.ok) {
      const error = Object.assign(new Error(typeof body?.error === "string" ? body.error : "Local engine returned HTTP " + response.status), {status:response.status, serverState:body?.state});
      // A server error after dispatch may not prove that the write failed.
      if (response.status >= 500) error.uncertain = true;
      throw error;
    }
    return body;
  }
  async function guarded(action, {mutation = false} = {}) {
    if (busy || (mutation && unknown)) return;
    busy = true;
    setDisabled();
    try { await action(); }
    catch (err) {
      if (err?.status === 409 && validState(err.serverState)) {
        update(err.serverState);
        unknown = false;
        say("The run changed in another client. Current server state is shown. Review it and choose the operation again. Nothing was automatically retried.", "warning");
      } else {
        if (mutation && (err?.uncertain || err?.status === 409)) unknown = true;
        say(fmt(err?.message || "Local engine error."), "error");
      }
    } finally {
      busy = false;
      setDisabled();
    }
  }
  function loadCatalog(data) {
    if (!Array.isArray(data?.scenarios) || !data.scenarios.every(x => typeof x?.id === "string" && typeof x.title === "string")) {
      throw new Error("The local scenario catalog was not recognized.");
    }
    catalog = data.scenarios;
    $("scenario").replaceChildren(...catalog.map(s => { const o = el("option","",s.title); o.value = s.id; return o; }));
    $("version").textContent = "v" + fmt(data.version);
  }
  function selectStep(id, render = true) {
    if (!state?.steps.some(x => x.id === id)) return;
    selectedStep = id;
    for (const btn of $("steps").querySelectorAll("button[data-step]")) btn.setAttribute("aria-pressed",String(btn.dataset.step === id));
    if (render) renderSelectedStep();
    setDisabled();
  }
  function selectReceipt(id, render = true) {
    if (!state?.timeline.some(x => String(x.id) === String(id))) return;
    selectedReceipt = String(id);
    for (const btn of $("timeline").querySelectorAll("button[data-receipt]")) btn.setAttribute("aria-pressed",String(btn.dataset.receipt === selectedReceipt));
    if (render) renderReceipt();
  }
  function update(next, {keepSelected = false} = {}) {
    if (!validState(next)) throw Object.assign(new Error("The local engine returned an invalid state. Refresh before continuing."), {uncertain:true});
    const changedRun = state?.run_id !== next.run_id || state?.scenario_id !== next.scenario_id;
    const oldLast = state?.timeline.at(-1)?.id;
    state = next;
    $("scenario").value = next.scenario_id;
    if (changedRun) { selectedStep = null; selectedReceipt = null; clearExploration(); }
    if (!arr(next.steps).some(s => s.id === selectedStep)) selectedStep = (arr(next.steps).find(s=>s.attempted===0) || next.steps[0])?.id ?? null;
    if (!keepSelected && next.timeline.at(-1)?.id !== oldLast) selectedReceipt = next.timeline.length ? String(next.timeline.at(-1).id) : null;
    if (!arr(next.timeline).some(r => String(r.id) === selectedReceipt)) selectedReceipt = next.timeline.length ? String(next.timeline.at(-1).id) : null;
    renderState();
  }
  function renderScenarioDescription() {
    const preview = getScenario($("scenario").value);
    const current = getScenario(state?.scenario_id);
    $("scenario-description").textContent = preview?.description || "No scenario selected.";
    if (state) {
      $("run-context").textContent = (current?.title || state.scenario_id) + " · revision " + fmt(state.revision) +
          (preview && preview.id !== state.scenario_id ? " · select Load scenario to switch" : " · active run");
      $("run-status").textContent = state.complete ? "Queue complete" : state.timeline.length ? "In progress" : "Ready";
      $("run-status").className = "tag " + (state.complete ? "good" : "");
    } else $("run-context").textContent = "No run loaded.";
    $("explore-availability").textContent = current?.explorable ? "The active scenario supports bounded schedule exploration." : "The active scenario does not provide schedule exploration. Try an ordering scenario in the catalog.";
  }
  function renderSteps() {
    const parent = $("steps");
    const focused = document.activeElement?.dataset?.step;
    parent.replaceChildren();
    if (!state.steps.length) parent.append(el("p","empty","This scenario has no delivery steps."));
    state.steps.forEach((s,i) => {
      const b = el("button","step-btn"); b.type="button"; b.dataset.step=s.id;
      b.setAttribute("aria-pressed",String(s.id===selectedStep));
      b.setAttribute("aria-label","Select delivery " + (i+1) + ": " + fmt(s.label));
      b.append(el("span","step-num",String(i+1).padStart(2,"0")));
      const name=el("span","step-name");
      name.append(el("b","",fmt(s.label)),el("small","",faultLabels[s.fault] || fmt(s.fault)));
      b.append(name,el("span","step-attempt",s.attempted > 0 ? count(s.attempted)+"×" : "New"));
      b.addEventListener("click",()=>selectStep(s.id));
      parent.append(b);
    });
    if (focused) for (const b of parent.querySelectorAll("button")) if(b.dataset.step===focused) b.focus({preventScroll:true});
    $("remaining").textContent=count(state.remaining);
    renderSelectedStep();
  }
  const fillPairs=(target,pairs)=>{
    target.replaceChildren(...pairs.flatMap(([name,value])=>[el("dt","",name),el("dd","",fmt(value))]));
  };
  function renderSelectedStep() {
    const s = step();
    $("selected-title").textContent = s?.label || "None selected";
    fillPairs($("selected-fields"),s ? [
      ["Provider",providers[s.provider] || s.provider],["Tenant",s.tenant],["Topic",s.topic],
      ["Delivery ID",s.delivery_id],["Event ID",s.event_id],["Product ID",s.product_id],
      ["Source time",s.source_time],["Scripted fault",faultLabels[s.fault]||s.fault],["Signature fixture",signatureLabels[s.signature]||s.signature]
    ] : []);
  }
  function showMirror(parent,rows) {
    parent.replaceChildren();
    if (!arr(rows).length) { parent.append(el("p","empty","No mirror records.")); return; }
    const wrap=el("div","scrollzone"); wrap.tabIndex=0; wrap.setAttribute("role","region"); wrap.setAttribute("aria-label","Mirror data");
    const table=el("table","mirror-table"), head=el("thead"), hr=el("tr"), tbody=el("tbody");
    const columns=["Provider / tenant","Product","Source time","Title","Status","State"];
    table.setAttribute("role","table");head.setAttribute("role","rowgroup");tbody.setAttribute("role","rowgroup");hr.setAttribute("role","row");
    columns.forEach(label=>{ const th=el("th","",label);th.scope="col";th.setAttribute("role","columnheader");hr.append(th); });
    head.append(hr); table.append(head,tbody);
    for (const row of rows) {
      const tr=el("tr"), scope=el("td");
      scope.append(el("b","",providers[row.provider]||fmt(row.provider)),el("br"),el("span","mono",fmt(row.tenant)));
      const stateCell=el("td");stateCell.append(el("span","tag "+(row.state==="conflict"?"bad":row.state==="active"?"good":""),fmt(row.state)));
      tr.append(scope,el("td","mono",fmt(row.product_id)),el("td","mono",fmt(row.source_time)),el("td","mirror-title-cell",fmt(row.title)),el("td","",fmt(row.status)),stateCell);
      tr.setAttribute("role","row"); Array.from(tr.cells).forEach((cell,i)=>{cell.dataset.label=columns[i];cell.setAttribute("role","cell");});
      tbody.append(tr);
    }
    wrap.append(table);parent.append(wrap);
  }
  const outcomeLabel=(code)=>labels[code]||fmt(code);
  const outcomeTag=(code)=>el("span","tag "+(tones[code]||""),outcomeLabel(code));
  const transport=(r)=>r.http_status===null ? "Connection closed" : "HTTP "+fmt(r.http_status);
  function renderTimeline() {
    const parent=$("timeline"), focused=document.activeElement?.dataset?.receipt;
    const scrollTop=parent.scrollTop;
    parent.replaceChildren();
    $("outcome-summary").replaceChildren();
    Object.entries(state.stats.outcomes||{}).filter(([,v])=>integer(v)&&v>0).forEach(([code,v])=>{
      $("outcome-summary").append(el("span","tag "+(tones[code]||""),outcomeLabel(code)+" · "+v));
    });
    if (!state.timeline.length) parent.append(el("p","empty","No receipts yet. Run the first delivery to begin."));
    for (const r of state.timeline) {
      const b=el("button","receipt-button");b.type="button";b.dataset.receipt=String(r.id);b.setAttribute("aria-pressed",String(String(r.id)===selectedReceipt));
      b.setAttribute("aria-label","Inspect attempt "+fmt(r.ordinal)+": "+fmt(r.label)+", "+outcomeLabel(r.outcome));
      const name=el("span","receipt-name");name.append(el("b","",fmt(r.label)),el("small","",fmt(r.delivery_id)));
      b.append(el("span","ordinal","#"+fmt(r.ordinal)),name,outcomeTag(r.outcome),el("span","transport-value",transport(r)));
      b.addEventListener("click",()=>selectReceipt(r.id));
      parent.append(b);
    }
    parent.scrollTop=scrollTop;
    if (focused) for (const b of parent.querySelectorAll("button")) if (b.dataset.receipt===focused) b.focus({preventScroll:true});
    renderReceipt();
  }
  function renderReceipt() {
    const r=state.timeline.find(x=>String(x.id)===selectedReceipt);
    $("receipt").hidden=!r;
    if (!r) return;
    $("receipt-title").textContent="Attempt "+fmt(r.ordinal)+" · "+fmt(r.label);
    $("receipt-outcome").textContent=outcomeLabel(r.outcome);$("receipt-outcome").className="tag "+(tones[r.outcome]||"");
    $("receipt-explain").textContent=fmt(r.detail);
    $("receipt-http").textContent=transport(r);
    $("receipt-commit").textContent=r.committed===true?"Committed":r.committed===false?"Not committed":"Unknown";
    $("receipt-claims").textContent=count(r.claims_after);
    fillPairs($("receipt-fields"),[
      ["Provider / tenant",(providers[r.provider]||fmt(r.provider))+" / "+fmt(r.tenant)],["Topic",r.topic],["Delivery ID",r.delivery_id],["Event ID",r.event_id],
      ["Product ID",r.product_id],["Source time",r.source_time],["Signature verification",signatureLabels[r.signature]||r.signature]
    ]);
    showMirror($("receipt-mirror"),r.mirror_after);
  }
  function renderReviews() {
    const parent=$("reviews");parent.replaceChildren();$("review-count").textContent=count(state.reviews.length);
    if (!state.reviews.length) parent.append(el("p","empty","No review cases in this run."));
    for (const r of state.reviews) {
      const n=el("article","review-item");
      n.append(el("b","row-key",fmt(r.product_id)),el("p","",fmt(r.reason)),el("p","mono",fmt(r.tenant)+" · "+fmt(r.delivery_id)));
      parent.append(n);
    }
  }
  function renderInvariants() {
    const parent=$("invariants");parent.replaceChildren();
    if (!state.invariants.length) parent.append(el("p","empty","No checks supplied by the engine."));
    for (const r of state.invariants) {
      const n=el("article","check-item"),h=el("header");
      const checkStatus = ["pass","fail","pending"].includes(r.status) ? r.status : "unknown";
      h.append(el("b","",fmt(r.label)),el("span","tag "+({pass:"good",fail:"bad",pending:"warn"}[checkStatus]||""),checkStatus==="pass"?"Pass":checkStatus==="fail"?"Fail":checkStatus==="pending"?"Pending":"Unknown"));
      n.append(h,el("p","",fmt(r.detail)));parent.append(n);
    }
  }
  function renderState() {
    renderScenarioDescription();renderSteps();renderTimeline();renderReviews();renderInvariants();
    for (const name of ["attempts","claims","mirrors","reviews"]) $("stat-"+name).textContent=count(state.stats[name]);
    showMirror($("mirror"),state.mirror);
    const latest=state.timeline.at(-1);
    $("queue-feedback").textContent=latest ? count(state.stats.attempts)+" attempt(s) · "+outcomeLabel(latest.outcome)+(latest.committed===true?" · committed":latest.committed===false?" · not committed":"") : "No receipts yet.";
    setDisabled();
  }
  function clearExploration() {$("exploration-result").hidden=true;$("explore-examples").replaceChildren();}
  function showExploration(result) {
    if (!result || result.scenario_id!==state?.scenario_id ||
       !integer(result.schedules)||!integer(result.passed)||!integer(result.failed)||
       result.passed+result.failed!==result.schedules || !Array.isArray(result.expected)||!Array.isArray(result.examples)) {
      throw new Error("The local explorer returned an unrecognized result.");
    }
    $("exploration-result").hidden=false;
    $("explore-total").textContent=count(result.schedules);
    $("explore-passed").textContent=count(result.passed);
    $("explore-failed").textContent=count(result.failed);
    showMirror($("explore-expected"),result.expected);
    $("example-count").textContent=count(result.examples.length)+" returned examples across "+count(result.schedules)+" tested schedules.";
    $("explore-examples").replaceChildren();
    for (const ex of result.examples) {
      const d=el("details","example"),summary=el("summary");
      const outcome=ex.passed===true?"Pass":ex.passed===false?"Fail":"Unknown";
      summary.append(el("span","tag "+(ex.passed===true?"good":ex.passed===false?"bad":""),outcome),el("span","mono",arr(ex.order).map(id=>fmt(state.steps.find(x=>x.id===id)?.label||id)).join(" → ")));
      const m=el("div");showMirror(m,ex.mirror);d.append(summary,m);$("explore-examples").append(d);
    }
  }
  async function refresh(initial = false) {
    await guarded(async()=>{
      say("Reading the local engine…");
      if (!catalog.length) loadCatalog(await request("/api/catalog"));
      update(await request("/api/state"),{keepSelected:true});
      unknown=false;say(initial ? "" : "Current state read from the local engine.","success");
    });
  }
  async function mutate(path,data,success) {
    return guarded(async()=>{
      say("Waiting for the engine…");
      const next=await request(path,{run_id:state.run_id,expected_revision:state.revision,...data});
      update(next);
      unknown=false;say(success,"success");
    },{mutation:true});
  }
  async function loadScenario(scenarioId) {
    if (!getScenario(scenarioId)) return;
    if (state?.timeline.length && !window.confirm("Start a new run? The current local run will be replaced. Export its report first if you need it.")) return;
    await mutate("/api/load",{scenario_id:scenarioId},"New experiment loaded. No deliveries executed yet.");
  }
  $("refresh").addEventListener("click",()=>refresh());
  $("scenario").addEventListener("change",()=>{renderScenarioDescription();setDisabled();});
  $("load").addEventListener("click",()=>loadScenario($("scenario").value));
  $("reset").addEventListener("click",()=>loadScenario(state.scenario_id));
  $("deliver").addEventListener("click",()=>{const s=step();if(s) mutate("/api/step",{step_id:s.id,mode:"normal"},"Delivery executed. Inspect the latest receipt.");});
  $("retry").addEventListener("click",()=>{const s=step();if(s?.attempted>0)mutate("/api/step",{step_id:s.id,mode:"retry"},"Retry executed. Inspect its new receipt.");});
  $("next").addEventListener("click",()=>{const s=state?.steps.find(x=>x.attempted===0);if(s){selectStep(s.id);mutate("/api/step",{step_id:s.id,mode:"normal"},"Next delivery executed. Inspect the receipt.");}});
  $("run").addEventListener("click",()=>{if(state?.remaining>0)mutate("/api/run",{},"Remaining queue executed. Review the receipts and invariant checks.");});
  $("explore").addEventListener("click",()=>guarded(async()=>{
    say("Exploring all bounded schedules…");
    showExploration(await request("/api/explore",{scenario_id:state.scenario_id}));
    say("Independent exploration completed. Active run was not replaced.","success");
  }));
  $("report").addEventListener("click",()=>guarded(async()=>{
    const body=await request("/api/report");
    const url=URL.createObjectURL(new Blob([JSON.stringify(body,null,2)+"\n"],{type:"application/json"}));
    const a=el("a");a.href=url;a.download="mirrorfence-lab-report.json";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    say("Report generated by the local engine. Review it before sharing.","success");
  }));
  $("theme").addEventListener("click",()=>{
    theme=theme===""?"dark":theme==="dark"?"light":"";
    if(theme) document.documentElement.dataset.theme=theme; else delete document.documentElement.dataset.theme;
    $("theme").textContent="Theme: "+(theme||"system");$("theme").setAttribute("aria-label","Color theme: "+(theme||"system")+". Switch color theme");
  });
  refresh(true);
})();
