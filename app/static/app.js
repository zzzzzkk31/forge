const FORGE_UI_VERSION = "3.2";   // must match FORGE_VERSION in server.py
/* FORGE front-end controller */
const $ = s => document.querySelector(s);
const esc = VIZ.esc;
const qs = new URLSearchParams(location.search);
const run = { engine: localStorage.getItem("forge-engine") || "claude", conv: null, busy: false, t0: 0, elapsed: 0, events: [], tokens: 0, artifacts: [], lastTextTick: 0, writing: "", timer: null };

/* ================================================================ THEME */
function setTheme(t) {
  document.body.dataset.theme = t; localStorage.setItem("forge-theme", t);
  $("#btn-theme").textContent = t === "dark" ? "◑ DAY" : "◐ NIGHT";
}
setTheme(qs.get("theme") || localStorage.getItem("forge-theme") || "light");
$("#btn-theme").onclick = () => setTheme(document.body.dataset.theme === "dark" ? "light" : "dark");

/* ================================================================ RENDER LOOP */
let renderQueued = false;
function paint() {
  if (renderQueued) return; renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    const st = TREE.state;
    TREE.renderStepper($("#stepper"));
    TREE.renderStream($("#evstream"), run.events, run.elapsed);
    const idx = TREE.PHASES.findIndex(p => p.key === st.current);
    $("#run-step").textContent = `STEP ${run.busy || run.events.length ? idx + 1 : 0} / ${TREE.PHASES.length}`;
    $("#run-phase").textContent = run.busy || run.events.length ? st.current : "IDLE";
    $("#tr-nodes").textContent = TREE.nodeCount();
    $("#tr-ph").textContent = `${st.visited.length}/${TREE.PHASES.length}`;
    $("#tr-bar").style.width = (st.visited.length / TREE.PHASES.length * 100) + "%";
    $("#tr-src").textContent = st.sources;
    $("#ev-count").textContent = `${run.events.length} events`;
    $("#elapsed").textContent = run.elapsed.toFixed(1);
    $("#tok").textContent = run.cost ? `$${run.cost.toFixed(3)} · ${run.cacheHit ?? 0}% cached` : `${run.tokens.toLocaleString()} tok`;
  });
}
addEventListener("resize", paint);
function pushEvent(kind, label) {
  run.events.push({ t: run.elapsed, kind, label: label || "" });
}
function setPhaseEvent(prev) {
  const cur = TREE.state.current;
  if (cur !== prev) pushEvent("phase", cur);
}
function setWriting(file, text) {
  $("#wr-file").textContent = file;
  run.writing = text;
  $("#wr-body").textContent = text.slice(-260);
}

/* ================================================================ STATUS / MEMORY */
function showOutdated(serverVersion) {
  if (document.getElementById("outdated")) return;
  const b = document.createElement("div");
  b.id = "outdated"; b.className = "outdated";
  b.innerHTML = `<b>RESTART FORGE</b> — the running server (${serverVersion ? "v" + serverVersion : "an older version"}) is older than this interface (v${FORGE_UI_VERSION}). Close the old FORGE / run.bat window and start FORGE again from the Desktop icon.`;
  document.body.appendChild(b);
}
async function refreshStatus() {
  try {
    const s = await (await fetch("/api/status")).json();
    if (s.version !== FORGE_UI_VERSION) showOutdated(s.version);
    if (run.engine === "local") {
      const L = s.local || {};
      $("#meta-model").textContent = `${L.model || "forge-local"} · ${L.model === "forge-local-pro" ? "qwen3-coder 30B" : "qwen3 8B"} · your GPU · ${!L.ollama ? "OLLAMA NOT RUNNING" : L.ready ? "online" : "MODEL MISSING — run setup_local.bat"}`;
    } else {
      $("#meta-model").textContent = `${s.model} · adaptive thinking · ${s.credentials ? "online" : "NOT SIGNED IN — run ant auth login"}`;
    }
    $("#mem-n").textContent = s.memories; $("#mm-n").textContent = s.memories;
    const mem = await (await fetch("/api/memory")).json();
    if (mem.length) $("#mm-last").textContent = "“" + mem[mem.length - 1].content + "”";
  } catch { $("#meta-model").textContent = "server offline"; }
}

/* ================================================================ ARTIFACTS */
function addArtifact(v) {
  run.artifacts.push(v);
  const box = $("#thumbs");
  box.querySelector(".thumb-empty")?.remove();
  box.querySelectorAll(".thumb.sel").forEach(t => t.classList.remove("sel"));
  const el = document.createElement("div");
  el.className = "thumb sel";
  el.innerHTML = `<span class="no">${String(run.artifacts.length).padStart(2, "0")}</span>${VIZ.thumb(v)}<small>${esc(v.kind)} · ${esc(v.title)}</small>`;
  el.onclick = () => openArtifact(v);
  box.prepend(el);
}
function clearArtifacts() {
  run.artifacts = [];
  $("#thumbs").innerHTML = `<div class="thumb-empty">artifacts appear here</div><div class="thumb-empty"></div><div class="thumb-empty"></div>`;
}
function openArtifact(v) {
  $("#modal-title").textContent = `ARTIFACT · ${v.kind}`;
  const body = $("#modal-body"); body.innerHTML = ""; body.appendChild(VIZ.render(v));
  $("#modal").classList.remove("hidden");
  const bc = body.querySelector(".board-ctl");
  if (bc) initBoardControls(bc);
  const view = body.querySelector(".cad-view");
  if (view) requestAnimationFrame(() => (view.dataset.field ? CAD3D.mountField(view, view.dataset.field) : CAD3D.mount(view, view.dataset.stl))
    .catch(e => { view.innerHTML = `<div class="cad-loading">3D viewer failed: ${esc(e.message)}</div>`; }));
}

/* ================================================================ REPORT */
function scrollReport(force) {
  const r = $("#report");
  if (force || r.scrollHeight - r.scrollTop - r.clientHeight < 200) r.scrollTop = r.scrollHeight;
}
function addQuestion(text) {
  $("#intro")?.remove();
  const el = document.createElement("div"); el.className = "q"; el.textContent = text;
  $("#report").appendChild(el); scrollReport(true);
}
function addAnswer() {
  const el = document.createElement("div"); el.className = "a";
  $("#report").appendChild(el);
  return { el, text: "" };
}
function renderMd(a, live) {
  a.el.innerHTML = window.marked ? DOMPurify.sanitize(marked.parse(a.text || "")) : esc(a.text).replace(/\n/g, "<br>");
  a.el.classList.toggle("live", !!live && !!a.text);
  a.el.querySelectorAll("a").forEach(x => { x.target = "_blank"; x.rel = "noopener"; });
}
function addNote(a, text, err) {
  const n = document.createElement("div"); n.className = "note" + (err ? " err" : ""); n.textContent = text;
  a.el.after(n); scrollReport();
}
function addFeedback(a) {
  const fb = document.createElement("div"); fb.className = "fb";
  fb.innerHTML = `<button data-r="1">▲ USEFUL</button><button data-r="-1">▼ NEEDS WORK</button>`;
  fb.onclick = async e => {
    const b = e.target.closest("button"); if (!b || !run.conv) return;
    const r = +b.dataset.r;
    const note = r < 0 ? prompt("What should FORGE do differently next time? It will remember.") || "" : "";
    await fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ conv_id: run.conv, rating: r, note }) });
    b.classList.add("sent"); b.textContent = "✓ LEARNED"; refreshStatus();
  };
  a.el.appendChild(fb);
}

/* ================================================================ RUN LIFECYCLE */
function startRun(title) {
  TREE.reset(title.split("\n")[0]);
  TREE.state.running = true;
  run.busy = true; run.events = []; run.t0 = performance.now(); run.elapsed = 0; run.lastTextTick = 0;
  $("#send").disabled = true;
  $("#meta-status").textContent = "reasoning…";
  pushEvent("phase", "BRIEF");
  clearInterval(run.timer);
  let ticks = 0;
  run.timer = setInterval(() => {
    run.elapsed = (performance.now() - run.t0) / 1000;
    $("#elapsed").textContent = run.elapsed.toFixed(1);
    if (++ticks % 5 === 0) TREE.renderStream($("#evstream"), run.events, run.elapsed);
  }, 100);
  setWriting("request.md", title);
  paint();
}
function endRun() {
  if (window.forest) { forest.active = { ...(forest.active || {}), running: false }; pushForest(); }
  clearInterval(run.timer);
  run.elapsed = (performance.now() - run.t0) / 1000;
  TREE.state.running = false;
  run.busy = false; $("#send").disabled = false;
  Object.values(TREE.state.tools).forEach(t => { if (t.status === "run") t.status = "err"; });
  $("#meta-status").textContent = `complete · ${TREE.state.order.length} steps · ${run.elapsed.toFixed(1)} s`;
  paint();
}

/* handles one streamed event; shared by live runs and the demo */
function handle(a, ev, ctx) {
  const st = TREE.state, prev = st.current;
  switch (ev.type) {
    case "meta": run.conv = ev.conv_id; liveProject(ev.title); break;
    case "thinking_start": st.reason++; $("#meta-status").textContent = "reasoning…"; pushEvent("think"); break;
    case "thinking": setWriting("reasoning.log", (run.writing + ev.text).slice(-600)); break;
    case "text": {
      if (!ctx.reportId) { ctx.reportId = "report-" + Date.now(); TREE.addTool(ctx.reportId, "_report", "synthesis → report.md"); $("#meta-status").textContent = "writing the report"; liveStep("synthesis", "REPORT"); }
      a.text += ev.text;
      const heads = [...a.text.matchAll(/^#{1,3}\s+(.+)$/gm)].map(m => m[1].trim());
      heads.forEach(h => TREE.addLeaf(ctx.reportId, h));
      if (run.elapsed - run.lastTextTick > 1) { pushEvent("text"); run.lastTextTick = run.elapsed; }
      setWriting("report.md", a.text);
      clearTimeout(ctx.md); ctx.md = setTimeout(() => { renderMd(a, true); scrollReport(); }, 70);
      break;
    }
    case "tool_start":
      if (ctx.reportId) { TREE.finish(ctx.reportId, true); ctx.reportId = null; }
      TREE.addTool(ev.id, ev.name, ev.name); ctx.inputs[ev.id] = ""; ctx.lastTool = ev.id; liveStep(ev.name, null, ev.id);
      $("#meta-status").textContent = `running ${ev.name}`;
      setWriting(`${ev.name}.py`, ""); pushEvent("tool"); break;
    case "search_start":
      if (ctx.reportId) { TREE.finish(ctx.reportId, true); ctx.reportId = null; }
      TREE.addTool(ev.id, "web_search", ev.name && ev.name !== "web_search" ? ev.name.replace(/_/g, " ") : "web search"); ctx.inputs[ev.id] = ""; ctx.lastSearch = ev.id; ctx.lastTool = ev.id;
      liveStep(ev.name === "web_fetch" ? "web_fetch" : "web_search", "RESEARCH", ev.id);
      $("#meta-status").textContent = "searching the web"; setWriting("search.query", ""); pushEvent("tool"); break;
    case "tool_input": {
      const id = ev.kind === "server_tool_use" ? ctx.lastSearch : ctx.lastTool;
      if (!id) break;
      ctx.inputs[id] = (ctx.inputs[id] || "") + ev.text;
      setWriting($("#wr-file").textContent, ctx.inputs[id]);
      if (ev.kind === "server_tool_use") { const q = (ctx.inputs[id].match(/"query"\s*:\s*"([^"]*)/) || [])[1]; if (q) TREE.setLabel(id, `“${q}”`); }
      break;
    }
    case "search_results": TREE.finish(ev.id, true, ev.results.map(r => r.title || r.url)); liveDone(ev.id, ev.results.length); break;
    case "tool_result":
      TREE.finish(ev.id, !ev.error, ev.summary || []);
      liveDone(ev.id, (ev.summary || []).length);
      if (ev.visual) addArtifact(ev.visual);
      if (ev.name === "remember") refreshStatus();
      break;
    case "notice": addNote(a, "◆ " + ev.text); break;
    case "error": addNote(a, "✕ " + ev.text, true); $("#meta-status").textContent = "error"; break;
    case "done":
      run.tokens += (ev.usage?.input || 0) + (ev.usage?.output || 0); st.tokens = run.tokens;
      run.cost = (run.cost || 0) + (ev.usage?.cost_usd || 0);
      run.cacheHit = ev.usage?.cache_hit_pct ?? run.cacheHit;
      break;
  }
  setPhaseEvent(prev);
  paint();
}

async function send(text) {
  const note = attachmentNote();
  if (!text.trim() && note) text = "Inspect the model I imported: what is it, its size, mass and any design concerns?";
  if (run.busy || !text.trim()) return;
  if (run.attachments.some(a => a.state === "busy")) { alert("Wait until the import has finished."); return; }
  addQuestion((note ? "⤒ " + run.attachments.filter(a => a.state === "ok").map(a => a.name).join(", ") + "\n" : "") + text);
  text = note + text;
  run.attachments = []; renderAttachments();
  const a = addAnswer();
  const ctx = { inputs: {} };
  startRun(text);
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ conv_id: run.conv, message: text, provider: run.engine }) });
    if (!res.ok) throw new Error(`server returned ${res.status}`);
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        if (chunk.startsWith("data: ")) handle(a, JSON.parse(chunk.slice(6)), ctx);
      }
    }
  } catch (e) { addNote(a, "✕ " + e.message, true); }
  if (ctx.reportId) TREE.finish(ctx.reportId, true);
  clearTimeout(ctx.md); renderMd(a, false); addFeedback(a);
  endRun(); refreshStatus(); refreshRoots();
}

/* ================================================================ SESSIONS */
async function openSessions() {
  const list = await (await fetch("/api/conversations")).json();
  const box = $("#sess-list"); box.innerHTML = list.length ? "" : `<div class="li"><p>No sessions yet.</p></div>`;
  for (const c of list) {
    const el = document.createElement("div"); el.className = "li";
    el.innerHTML = `<span class="tag">${c.provider === "local" ? "local" : "claude"}</span><p>${esc(c.title)}<small>${new Date(c.updated * 1000).toLocaleString()}</small></p><button class="x" title="delete">✕</button>`;
    el.onclick = async e => {
      if (e.target.classList.contains("x")) { e.stopPropagation(); if (confirm("Delete this session?")) { await fetch(`/api/conversations/${c.id}`, { method: "DELETE" }); if (c.id === run.conv) newSession(); openSessions(); } return; }
      $("#sessions").classList.add("hidden"); setEngine(c.provider || "claude", false); loadSession(c.id);
    };
    box.appendChild(el);
  }
  $("#sessions").classList.remove("hidden");
}
function newSession() {
  if (run.busy) return;
  run.conv = null; run.events = []; run.elapsed = 0;
  TREE.reset(); clearArtifacts();
  $("#report").innerHTML = ""; location.reload();
}
async function loadSession(id) {
  if (run.busy) return;
  const c = await (await fetch(`/api/conversations/${id}`)).json();
  run.conv = id; run.events = []; run.elapsed = 0; clearArtifacts();
  $("#report").innerHTML = "";
  let lastUser = c.title, lastBot = null;
  for (const t of c.transcript) {
    if (t.role === "user") { addQuestion(t.text); lastUser = t.text; continue; }
    const a = addAnswer(); a.text = t.text; renderMd(a, false); addFeedback(a);
    (t.visuals || []).forEach(addArtifact);
    lastBot = t;
  }
  // rebuild the tree of the most recent turn
  TREE.reset(lastUser.split("\n")[0]);
  if (lastBot) {
    if (lastBot.thinking) TREE.state.reason = 1;
    (lastBot.tools || []).forEach((tool, i) => {
      const id = "h" + i;
      TREE.addTool(id, tool.name, tool.name === "web_search" ? `“${tool.query || "search"}”` : tool.name);
      TREE.finish(id, !tool.error, tool.summary || []);
      pushEvent("tool");
    });
    if (lastBot.text) { TREE.addTool("hr", "_report", "synthesis → report.md"); [...lastBot.text.matchAll(/^#{1,3}\s+(.+)$/gm)].forEach(m => TREE.addLeaf("hr", m[1].trim())); TREE.finish("hr", true); }
  }
  $("#meta-status").textContent = `session restored · ${TREE.state.order.length} steps`;
  refreshRoots().then(() => setTimeout(() => FOREST.focus(id), 450));
  scrollReport(true); paint();
}

/* ================================================================ MEMORY BANK */
async function openMemory() {
  const items = await (await fetch("/api/memory")).json();
  const list = $("#mem-list");
  list.innerHTML = items.length ? "" : `<div class="li"><p>Memory is empty. FORGE learns as you work, or teach it above.</p></div>`;
  for (const it of items.slice().reverse()) {
    const el = document.createElement("div"); el.className = "li";
    el.innerHTML = `<span class="tag ${esc(it.category)}">${esc(it.category)}</span><p>${esc(it.content)}<small>${esc(it.created)} · importance ${it.importance} · recalled ${it.uses}×</small></p><button class="x" title="forget">✕</button>`;
    el.querySelector(".x").onclick = async () => { await fetch(`/api/memory/${it.id}`, { method: "DELETE" }); el.remove(); refreshStatus(); };
    list.appendChild(el);
  }
  $("#memory").classList.remove("hidden");
}
$("#mem-form").onsubmit = async e => {
  e.preventDefault(); const v = $("#mem-input").value.trim(); if (!v) return;
  await fetch("/api/memory", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content: v, category: "preference", importance: 4 }) });
  $("#mem-input").value = ""; openMemory(); refreshStatus();
};

/* ================================================================ BOARDS: FLASH + SERIAL MONITOR */
let monitorSource = null;
function initBoardControls(bc) {
  const card = bc.parentElement, log = card.querySelector(".bc-log"), form = card.querySelector(".bc-send");
  const portSel = bc.querySelector(".bc-port"), project = bc.dataset.project;
  const out = (t, cls) => { log.hidden = false; const line = document.createElement("div"); if (cls) line.className = cls; line.textContent = t; log.appendChild(line); if (log.childElementCount > 2000) log.firstChild.remove(); log.scrollTop = log.scrollHeight; };
  const scan = async () => {
    const ports = await (await fetch("/api/serial/ports")).json();
    portSel.innerHTML = ports.length
      ? ports.map(p => `<option value="${esc(p.port)}">${esc(p.port)} · ${esc(p.board_hint || p.description)}</option>`).join("")
      : `<option value="">no board found — plug in USB (auto-detect on flash)</option>`;
  };
  scan();
  bc.querySelector(".bc-refresh").onclick = scan;
  bc.querySelector(".bc-flash").onclick = async e => {
    const btn = e.target; btn.disabled = true;
    if (monitorSource) { monitorSource.close(); monitorSource = null; bc.querySelector(".bc-mon").textContent = "MONITOR"; }
    out(`▸ flashing ${project}${portSel.value ? " to " + portSel.value : " (auto port)"} …`, "bc-info");
    try {
      const res = await fetch("/api/firmware/flash", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project, port: portSel.value || null }) });
      if (!res.ok) throw new Error((await res.json()).detail || res.status);
      const reader = res.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true }); let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const ev = JSON.parse(buf.slice(6, i)); buf = buf.slice(i + 2);
          if (ev.type === "line") out(ev.text, /error|failed/i.test(ev.text) ? "bc-err" : "");
          else out(ev.ok ? "✓ upload complete" : `✕ upload failed (exit ${ev.code}) — check the port, cable and BOOT button`, ev.ok ? "bc-ok" : "bc-err");
        }
      }
    } catch (err) { out("✕ " + err.message, "bc-err"); }
    btn.disabled = false;
  };
  bc.querySelector(".bc-mon").onclick = e => {
    const btn = e.target;
    if (monitorSource) { monitorSource.close(); monitorSource = null; btn.textContent = "MONITOR"; form.hidden = true; out("▸ monitor closed", "bc-info"); return; }
    if (!portSel.value) { out("✕ choose a port first (plug the board in and press ↻)", "bc-err"); return; }
    const baud = bc.querySelector(".bc-baud").value;
    monitorSource = new EventSource(`/api/serial/monitor?port=${encodeURIComponent(portSel.value)}&baud=${baud}`);
    monitorSource.onmessage = m => { const ev = JSON.parse(m.data); out(ev.type === "open" ? `▸ ${ev.port} @ ${ev.baud} baud` : ev.text, ev.type === "error" ? "bc-err" : ev.type === "open" ? "bc-info" : ""); };
    monitorSource.onerror = () => { out("✕ serial connection lost", "bc-err"); monitorSource.close(); monitorSource = null; btn.textContent = "MONITOR"; form.hidden = true; };
    btn.textContent = "STOP MONITOR"; form.hidden = false;
  };
  form.onsubmit = async e => {
    e.preventDefault(); const inp = form.querySelector("input"); const text = inp.value; inp.value = "";
    out("» " + text, "bc-info");
    const r = await fetch("/api/serial/send", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ port: portSel.value, text }) });
    if (!r.ok) out("✕ " + (await r.json()).detail, "bc-err");
  };
}
document.addEventListener("click", e => { if (e.target.closest("[data-close]") && monitorSource) { monitorSource.close(); monitorSource = null; } });

/* ================================================================ IMPORT MODELS */
run.attachments = [];
function renderAttachments() {
  $("#attach").innerHTML = run.attachments.map((a, i) =>
    `<span class="chip-att ${a.state}">${a.state === "busy" ? "importing" : a.state === "err" ? "failed" : a.kind} · ${esc(a.name)}${a.state === "err" ? ` — ${esc(a.error)}` : ""}<b data-i="${i}" title="remove">✕</b></span>`).join("");
  $("#attach").querySelectorAll("b").forEach(b => b.onclick = () => { run.attachments.splice(+b.dataset.i, 1); renderAttachments(); });
}
async function importFile(file) {
  const ext = file.name.split(".").pop().toLowerCase();
  const a = { name: file.name.replace(/\.[^.]+$/, ""), kind: ext === "stl" ? "STL mesh" : "STEP", state: "busy" };
  if (!["step", "stp", "stl"].includes(ext)) { a.state = "err"; a.error = "only .step / .stp / .stl"; run.attachments.push(a); renderAttachments(); return; }
  run.attachments.push(a); renderAttachments();
  try {
    const res = await fetch(`/api/upload?filename=${encodeURIComponent(file.name)}&name=${encodeURIComponent(a.name)}`, { method: "POST", body: file });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `upload failed (${res.status})`);
    a.state = "ok"; a.part = data.part; a.info = data.result;
    if (data.visual) addArtifact(data.visual);
  } catch (e) { a.state = "err"; a.error = e.message; }
  renderAttachments();
}
function attachmentNote() {
  const ok = run.attachments.filter(a => a.state === "ok");
  if (!ok.length) return "";
  const lines = ok.map(a => `- '${a.part}' (${a.kind}${a.info?.bbox_mm ? `, ${a.info.bbox_mm.join(" x ")} mm` : ""})`).join("\n");
  return `[I imported my own model(s) into FORGE:\n${lines}\nUse cad_inspect on STEP parts first; part names work in fea_static, fea_thermal, cad_model (load_part) and fusion import_part.]\n\n`;
}
$("#btn-import").onclick = () => $("#file").click();
$("#file").onchange = e => { [...e.target.files].forEach(importFile); e.target.value = ""; };
let dragDepth = 0;
addEventListener("dragenter", e => { if (e.dataTransfer?.types?.includes("Files")) { dragDepth++; $("#drop").classList.remove("hidden"); } });
addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop").classList.add("hidden"); } });
addEventListener("dragover", e => e.preventDefault());
addEventListener("drop", e => { e.preventDefault(); dragDepth = 0; $("#drop").classList.add("hidden"); [...(e.dataTransfer?.files || [])].forEach(importFile); });

/* ================================================================ DEMO (no API key needed) */
async function demo() {
  const tools = await (await fetch("/api/demo")).json();
  const prompt = "Design a 3-DOF robot arm (1 kg payload, ESP32) and run a quick wing study for its carrier drone.";
  addQuestion(prompt);
  const a = addAnswer(), ctx = { inputs: {} };
  startRun(prompt);
  const wait = ms => new Promise(r => setTimeout(r, ms * (+qs.get("speed") || 1)));
  const H = ev => handle(a, ev, ctx);
  H({ type: "meta", conv_id: "demo-run", title: "DEMO · robot arm + wing study" });
  H({ type: "thinking_start" });
  for (const w of "Need joint torques first, then motors, then wiring. Recall user prefs.".split(" ")) { H({ type: "thinking", text: w + " " }); await wait(40); }
  await wait(300);
  H({ type: "tool_start", id: "d0", name: "recall" }); await wait(500);
  H({ type: "tool_result", id: "d0", name: "recall", summary: ["prefers ESP32", "owns Bambu P1S", "budget €300"] }); await wait(400);
  const searches = [
    ["NEMA23 stepper 3Nm price", ["StepperOnline 23HS45-4204S", "Oyostepper NEMA23 3.0Nm", "RS Components NEMA23", "AliExpress 57HS112", "Amazon NEMA 23 bundle"]],
    ["TMC2209 vs TB6600 robot arm", ["BTT TMC2209 datasheet", "Reddit r/robotics drivers", "Trinamic app note", "TB6600 review"]],
  ];
  for (let i = 0; i < searches.length; i++) {
    const id = "s" + i; H({ type: "search_start", id });
    for (const ch of `{"query": "${searches[i][0]}"}`.match(/.{1,6}/g)) { H({ type: "tool_input", kind: "server_tool_use", text: ch }); await wait(30); }
    await wait(500);
    H({ type: "search_results", id, results: searches[i][1].map(t => ({ title: t, url: "https://example.com" })) }); await wait(400);
  }
  for (let i = 0; i < tools.length; i++) {
    const t = tools[i], id = "t" + i;
    H({ type: "thinking_start" });
    H({ type: "tool_start", id, name: t.name });
    for (const ch of JSON.stringify(t.input).match(/.{1,14}/g).slice(0, 30)) { H({ type: "tool_input", kind: "tool_use", text: ch }); await wait(15); }
    await wait(450);
    H({ type: "tool_result", id, name: t.name, error: t.error, visual: t.visual, summary: t.summary });
    await wait(450);
  }
  H({ type: "tool_start", id: "rm", name: "remember" }); await wait(300);
  H({ type: "tool_result", id: "rm", name: "remember", summary: ["shoulder needs ≥ 22 N·m with SF 1.8"] });
  const report = `## Concept\nA 3-DOF arm with a **stepper-driven shoulder** (NEMA34 + 10:1 planetary), a GIM6010 BLDC actuator at the elbow and a DS5160 servo at the wrist. Reach 0.63 m, payload 1 kg.\n\n## Calculations\n| Joint | Required (SF 1.8) | Drive | Margin |\n|---|---|---|---|\n| J1 | 22.3 N·m | NEMA34 118 mm · 10:1 | 30 % |\n| J2 | 8.4 N·m | GIM6010 8:1 | 18 % |\n| J3 | 1.5 N·m | DS5160 | 190 % |\n\n## Electronics\nESP32-WROOM-32 drives the TMC2209 over STEP/DIR, reads AS5600 encoders on I²C and generates the servo PWM.\n\n## Next steps\nVerify the shoulder bracket with FEA and test the gearbox backlash before you order.`;
  for (const ch of report.match(/[\s\S]{1,9}/g)) { H({ type: "text", text: ch }); await wait(18); }
  H({ type: "done", usage: { input: 48210, output: 6120 } });
  if (ctx.reportId) TREE.finish(ctx.reportId, true);
  renderMd(a, false); endRun();
  if (qs.has("open")) { const cadArt = run.artifacts.filter(x => x.kind === qs.get("open")).pop() || run.artifacts[run.artifacts.length - 1]; if (cadArt) openArtifact(cadArt); }
}

/* ================================================================ WIRING */
const input = $("#input");
input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px"; });
input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); } });
$("#composer").onsubmit = e => { e.preventDefault(); const t = input.value; input.value = ""; input.style.height = "auto"; send(t); };
document.querySelectorAll(".sugg button").forEach(b => b.onclick = () => send(b.dataset.p));
function setEngine(e, fresh) {
  if (run.busy) return;
  run.engine = e; localStorage.setItem("forge-engine", e);
  $("#engine-name").textContent = e === "local" ? "LOCAL" : "CLAUDE";
  refreshStatus();
  if (fresh && run.conv) newSession();  // sessions never mix engines
}
setEngine(qs.get("engine") || run.engine, false);
$("#btn-engine").onclick = () => setEngine(run.engine === "local" ? "claude" : "local", true);
$("#btn-new").onclick = newSession;
$("#btn-sessions").onclick = openSessions;
$("#btn-mem").onclick = openMemory;
document.querySelectorAll(".overlay").forEach(o => o.addEventListener("click", e => { if (e.target === o || e.target.hasAttribute("data-close")) o.classList.add("hidden"); }));
addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll(".overlay").forEach(o => o.classList.add("hidden")); });

if (qs.has("static")) document.body.classList.add("noanim");
/* ================================================================ 3D FOREST DATA */
const forest = window.forest = { projects: [], live: {} };
const PHASE_OF = n => n === "synthesis" ? "REPORT" : (n === "web_search" || n === "web_fetch") ? "RESEARCH" : TREE.phaseOf(n);
function pushForest(active) { FOREST.update(forest.projects, run.conv, active || forest.active); }
async function refreshRoots() {
  let list = null;
  try {
    const r = await fetch("/api/forest");
    if (r.ok) list = await r.json();
  } catch {}
  if (!Array.isArray(list)) {                 // older server without /api/forest: fall back to plain project roots
    try {
      const convs = await (await fetch("/api/conversations")).json();
      list = Array.isArray(convs) ? convs.map(c => ({ id: c.id, title: c.title, updated: c.updated, phases: {} })) : [];
    } catch { list = []; }
  }
  forest.projects = list;
  forest.active = { running: run.busy };
  pushForest();
}
function liveProject(title) {             // make sure the running conversation has a limb, even before it is saved
  if (!Array.isArray(forest.projects)) forest.projects = [];
  if (!run.conv || forest.projects.some(p => p.id === run.conv)) return;
  forest.projects.push({ id: run.conv, title: title || "new project", phases: {}, updated: Date.now() / 1000 });
  pushForest();
}
function liveStep(name, phase, id) {      // a step starts: grow its sub-branch (or fork a new twig)
  const p = Array.isArray(forest.projects) ? forest.projects.find(x => x.id === run.conv) : null;
  if (!p) return;
  p.phases = p.phases || {};
  const ph = phase || PHASE_OF(name);
  const slot = ((p.phases[ph] = p.phases[ph] || {})[name] = p.phases[ph][name] || { count: 0, seconds: 0, leaves: 0, errors: 0 });
  slot.count += 1;
  if (id) forest.live[id] = { slot, t: performance.now() };
  forest.active = { phase: ph, tool: name, running: true };
  pushForest();
}
function liveDone(id, leaves) {           // a step finishes: its time and results shape the branch
  const l = forest.live[id];
  if (!l) return;
  l.slot.seconds += (performance.now() - l.t) / 1000;
  l.slot.leaves += Math.min(leaves || 0, 9);
  delete forest.live[id];
  pushForest();
}
FOREST.init($("#forest"), id => { if (!run.busy) loadSession(id); }).then(refreshRoots).then(() => {
  if (qs.has("focus")) setTimeout(() => { FOREST.focus(qs.get("focus")); }, 600);           // test/automation hooks
  if (qs.has("zoom")) setTimeout(() => FOREST.zoomTo(+qs.get("zoom")), qs.has("focus") ? 2600 : 900);
});
clearArtifacts(); refreshStatus(); paint();
if (document.fonts) document.fonts.ready.then(paint);
if (qs.has("demo")) demo();
if (qs.has("session")) loadSession(qs.get("session")).then(() => { if (qs.has("open")) { const a = run.artifacts.filter(x => x.kind === qs.get("open")).pop(); if (a) openArtifact(a); } });
