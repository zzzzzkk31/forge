/* FORGE reasoning tree: the agent's work drawn as a growing tree.
   root = request · trunk = reasoning · branches = phases · nodes = tool calls · leaves = results */
const TREE = (() => {
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const cut = (s, n) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };

  const PHASES = [
    { key: "BRIEF", file: "request.md" },
    { key: "MEMORY", file: "memory.db", ang: -64 },
    { key: "RESEARCH", file: "sources.web", ang: -32 },
    { key: "ANALYZE", file: "calc.py", ang: 0 },
    { key: "DESIGN", file: "design.svg", ang: 32 },
    { key: "REPORT", file: "dossier.md", ang: 64 },
  ];
  const TOOL_PHASE = {
    recall: "MEMORY", remember: "MEMORY", web_search: "RESEARCH",
    robot_arm_sizing: "ANALYZE", airfoil_naca4: "ANALYZE", wing_analysis: "ANALYZE", atmosphere: "ANALYZE",
    beam_check: "ANALYZE", material_lookup: "ANALYZE", power_budget: "ANALYZE", calculate: "ANALYZE",
    fea_static: "ANALYZE", fea_thermal: "ANALYZE", thermal_calc: "ANALYZE", thermal_expansion: "ANALYZE",
    impact_check: "ANALYZE", armor_study: "ANALYZE", trajectory_sim: "ANALYZE", vibration_fatigue: "ANALYZE",
    xfoil_polar: "ANALYZE", wing_vlm: "ANALYZE", fea_modal: "ANALYZE", fea_thermal_transient: "ANALYZE", fea_nonlinear: "ANALYZE", cad_inspect: "RESEARCH",
    cad_model: "DESIGN", show_wiring: "DESIGN", pcb_design: "DESIGN", kicad_lookup: "RESEARCH",
    firmware_project: "DESIGN", fusion: "DESIGN", sheet_metal: "DESIGN", cnc_toolpath: "DESIGN", show_chart: "DESIGN", show_bom: "DESIGN", show_spec_sheet: "REPORT", _report: "REPORT",
  };
  const SLOTS = [0, 13, -13, 6, -6, 15, -15, 9, -9, 3, -3];
  const R = { x: 500, y: 668 }, T = { x: 500, y: 528 };
  const PH_LEN = 178, TOOL_LEN = 146, LEAF_LEN = 62;

  let st;
  const drawn = new Set();
  function reset(title) {
    st = { title: title || "", phases: {}, tools: {}, order: [], visited: ["BRIEF"], current: "BRIEF", tip: null,
      reason: 0, sources: 0, calcs: 0, tokens: 0, running: false };
    PHASES.slice(1).forEach(p => st.phases[p.key] = { tools: [] });
    drawn.clear();
  }
  reset();

  const pol = (o, ang, len) => ({ x: o.x + len * Math.sin(ang * Math.PI / 180), y: o.y - len * Math.cos(ang * Math.PI / 180) });
  const phaseOf = name => TOOL_PHASE[name] || "ANALYZE";
  function phasePos(key) { return pol(T, PHASES.find(p => p.key === key).ang, PH_LEN); }
  function visit(key) {
    if (!st.visited.includes(key)) st.visited.push(key);
    st.current = key;
  }

  /* ------------------------------------------------------------ model API */
  function addTool(id, name, label) {
    if (st.tools[id]) return st.tools[id];
    const ph = phaseOf(name);
    visit(ph);
    const list = st.phases[ph].tools;
    const n = list.length;
    const ring = Math.floor(n / SLOTS.length);
    const base = PHASES.find(p => p.key === ph).ang;
    // stay inside the phase's own sector (±15°) and stagger depth, so phases never collide
    const ang = base + SLOTS[n % SLOTS.length] + ring * 4;
    const t = { id, name, label: label || name, phase: ph, ang, len: TOOL_LEN - 36 + (n % 5) * 34 + ring * 17, leaves: [], status: "run" };
    list.push(id); st.tools[id] = t; st.order.push(id); st.tip = id;
    if (ph === "ANALYZE") st.calcs++;
    return t;
  }
  function setLabel(id, label) { if (st.tools[id]) st.tools[id].label = label; }
  function finish(id, ok, leaves) {
    const t = st.tools[id]; if (!t) return;
    t.status = ok ? "ok" : "err";
    if (leaves) t.leaves = leaves.slice(0, 9);
    if (t.name === "web_search") st.sources += t.leaves.length;
  }
  function addLeaf(id, label) { const t = st.tools[id]; if (t && t.leaves.length < 9 && !t.leaves.includes(label)) t.leaves.push(label); }

  /* ------------------------------------------------------------ render */
  function cls(key, base, extra) {
    const isNew = !drawn.has(key); drawn.add(key);
    const anim = base === "t-ghost" ? "fade" : (base === "t-br" || base === "t-leaf") ? "grow" : "appear";
    return `class="${base}${extra ? " " + extra : ""}${isNew ? " " + anim : ""}"`;
  }
  function curve(a, b, ang, bend) {
    const c = pol(a, ang, bend);
    return `M${a.x.toFixed(1)},${a.y.toFixed(1)} Q${c.x.toFixed(1)},${c.y.toFixed(1)} ${b.x.toFixed(1)},${b.y.toFixed(1)}`;
  }

  function render(svg) {
    let s = "";
    // concentric rings around the root (sense of origin)
    [44, 78, 116, 160].forEach(r => s += `<circle cx="${R.x}" cy="${R.y}" r="${r}" class="t-ring"/>`);
    s += `<line x1="40" y1="${R.y}" x2="960" y2="${R.y}" class="t-ring"/>`;

    const tipTool = st.tip ? st.tools[st.tip] : null;
    const activePhase = tipTool ? tipTool.phase : null;

    // ghost phases: dashed target branches + fan
    PHASES.slice(1).forEach(p => {
      if (st.visited.includes(p.key)) return;
      const P = phasePos(p.key);
      s += `<path d="${curve(T, P, 0, 70)}" ${cls("g-" + p.key, "t-ghost")}/>`;
      for (let i = -2; i <= 2; i++) {
        const E = pol(P, p.ang + i * 13, 96 + Math.abs(i) * 6);
        s += `<path d="${curve(P, E, p.ang, 40)}" ${cls(`gf-${p.key}${i}`, "t-ghost")}/>`;
      }
      s += `<circle cx="${P.x}" cy="${P.y}" r="5" class="t-ghost"/>`;
      s += `<text x="${P.x + 10}" y="${P.y + 4}" class="t-ghost-label">${p.key}</text>`;
    });

    // trunk
    s += `<path d="M${R.x},${R.y} C${R.x - 6},${R.y - 50} ${T.x + 6},${T.y + 60} ${T.x},${T.y}" pathLength="1" ${cls("trunk", "t-br", st.running || st.order.length ? "act" : "")}/>`;
    const tl = [["reasoning", `×${st.reason}`], ["sources", st.sources], ["calculations", st.calcs], ["tokens", st.tokens.toLocaleString()]];
    tl.forEach(([k, v], i) => {
      const y = R.y - 30 - i * 24;
      s += `<line x1="${R.x + 3}" y1="${y}" x2="${R.x + 16}" y2="${y}" class="t-leaf"/><text x="${R.x + 20}" y="${y + 3}" class="t-trunk-label">${v} ${k}</text>`;
    });

    // visited phases with their tools
    PHASES.slice(1).forEach(p => {
      if (!st.visited.includes(p.key)) return;
      const P = phasePos(p.key);
      const act = p.key === activePhase;
      s += `<path d="${curve(T, P, 0, 70)}" pathLength="1" ${cls("b-" + p.key, "t-br", act ? "act" : "")}/>`;
      st.phases[p.key].tools.forEach(id => {
        const t = st.tools[id];
        const N = pol(P, t.ang, t.len);
        const tip = id === st.tip;
        s += `<path d="${curve(P, N, p.ang, 52)}" pathLength="1" ${cls("tb-" + id, "t-br", tip ? "tip" : "")}/>`;
        // leaves: fan of thin lines ending in small boxes
        const k = t.leaves.length;
        const spread = Math.min(9, 54 / Math.max(k, 1));
        t.leaves.forEach((lf, i) => {
          const a = t.ang + (i - (k - 1) / 2) * spread;
          const E = pol(N, a, LEAF_LEN + (i % 2) * 12);
          s += `<path d="${curve(N, E, t.ang, 22)}" pathLength="1" ${cls(`lf-${id}-${i}`, "t-leaf", tip ? "tip" : "")}/>`;
          s += `<rect x="${(E.x - 2.5).toFixed(1)}" y="${(E.y - 4).toFixed(1)}" width="5" height="8" ${cls(`lb-${id}-${i}`, "t-box", tip ? "tip" : "")}><title>${esc(lf)}</title></rect>`;
          // label runs outward along the leaf direction (readable on both sides)
          const L = pol(N, a, LEAF_LEN + (i % 2) * 12 + 7);
          const right = a >= 0;
          const rot = right ? a - 90 : a + 90;
          s += `<text x="${L.x.toFixed(1)}" y="${L.y.toFixed(1)}" text-anchor="${right ? "start" : "end"}" dominant-baseline="middle" transform="rotate(${rot.toFixed(1)} ${L.x.toFixed(1)} ${L.y.toFixed(1)})" class="t-leaf-label fade">${esc(cut(lf, tip ? 30 : 22))}</text>`;
        });
        // tool node
        s += `<circle cx="${N.x.toFixed(1)}" cy="${N.y.toFixed(1)}" r="4.2" ${cls("tn-" + id, "t-node", t.status === "err" ? "err" : "")}/>`;
        s += `<circle cx="${N.x.toFixed(1)}" cy="${N.y.toFixed(1)}" r="1.8" class="t-dot${tip ? " tip" : ""}"/>`;
        if (tip && st.running) s += `<circle cx="${N.x.toFixed(1)}" cy="${N.y.toFixed(1)}" r="5" class="t-pulse"/>`;
        const right = t.ang >= 0;
        s += `<text x="${(N.x + (right ? 8 : -8)).toFixed(1)}" y="${(N.y + 13).toFixed(1)}" text-anchor="${right ? "start" : "end"}" class="t-label fade">${esc(cut(t.label, 22))}${t.status === "run" ? " ···" : t.status === "err" ? " ✕" : ""}</text>`;
      });
      // phase node on top
      s += `<circle cx="${P.x}" cy="${P.y}" r="7.5" ${cls("pn-" + p.key, "t-node")}/><circle cx="${P.x}" cy="${P.y}" r="3" class="t-dot${act ? " tip" : ""}"/>`;
      s += `<text x="${P.x + (p.ang < 0 ? -13 : 13)}" y="${P.y + 4}" text-anchor="${p.ang < 0 ? "end" : "start"}" class="t-ph-label">${p.key}</text>`;
    });

    // split node + root
    s += `<circle cx="${T.x}" cy="${T.y}" r="4" class="t-node"/>`;
    s += `<circle cx="${R.x}" cy="${R.y}" r="7" class="t-dot${!st.order.length && st.running ? " tip" : ""}"/>`;
    if (st.running && !st.order.length) s += `<circle cx="${R.x}" cy="${R.y}" r="8" class="t-pulse"/>`;
    s += `<text x="${R.x}" y="${R.y + 22}" text-anchor="middle" class="t-root-label">${esc(cut(st.title || "awaiting request", 60))}</text>`;
    svg.innerHTML = s;
  }

  /* ------------------------------------------------------------ stepper */
  function renderStepper(svg) {
    const W = svg.clientWidth || 800, H = 56, pad = 40, y = 30;
    const step = (W - 2 * pad) / (PHASES.length - 1);
    const reachedIdx = Math.max(...st.visited.map(k => PHASES.findIndex(p => p.key === k)));
    let s = "";
    for (let i = 0; i < PHASES.length - 1; i++) {
      const done = i < reachedIdx;
      s += `<line x1="${pad + i * step}" y1="${y}" x2="${pad + (i + 1) * step}" y2="${y}" class="s-line${done ? "" : " ghost"}"/>`;
    }
    PHASES.forEach((p, i) => {
      const x = pad + i * step, visited = st.visited.includes(p.key), cur = p.key === st.current;
      s += `<text x="${x}" y="${y - 12}" text-anchor="middle" font-size="8.5" class="s-file">${p.file}</text>`;
      if (cur) s += `<circle cx="${x}" cy="${y}" r="7" class="s-cur"/><circle cx="${x}" cy="${y}" r="3" class="s-dot"/>`;
      else s += `<circle cx="${x}" cy="${y}" r="${visited ? 4.5 : 4}" class="${visited ? "s-dot" : "s-ring"}"/>`;
      s += `<text x="${x}" y="${y + 20}" text-anchor="middle" font-size="9" font-weight="${cur ? 600 : 400}" letter-spacing="1">${i + 1} · ${p.key}</text>`;
    });
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.innerHTML = s;
  }

  /* ------------------------------------------------------------ event stream */
  function renderStream(svg, events, elapsed) {
    const W = svg.clientWidth || 800, H = 44, y = 26, pad = 8;
    const span = Math.max(30, elapsed * 1.08);
    const X = t => pad + (t / span) * (W - 2 * pad);
    let s = `<line x1="${pad}" y1="${y}" x2="${W - pad}" y2="${y}" class="e-tick"/>`;
    for (let x = pad; x <= W - pad; x += 9) s += `<line x1="${x}" y1="${y - 2}" x2="${x}" y2="${y + 2}" class="e-tick"/>`;
    let lastLbl = -1e9;
    for (const e of events) {
      const xn = X(e.t), x = xn.toFixed(1);
      if (e.kind === "phase") {
        s += `<circle cx="${x}" cy="${y}" r="4" class="e-ph"/>`;
        if (xn - lastLbl > 56) { s += `<text x="${x}" y="${y - 9}" text-anchor="middle" font-size="8" class="e-lbl">${esc(e.label.toLowerCase())}</text>`; lastLbl = xn; }
      }
      else if (e.kind === "tool") s += `<line x1="${x}" y1="${y - 8}" x2="${x}" y2="${y + 8}" class="e-ev"/>`;
      else s += `<line x1="${x}" y1="${y - 4}" x2="${x}" y2="${y + 4}" class="e-ev" opacity=".5"/>`;
    }
    const nx = X(elapsed);
    s += `<path d="M${nx - 5},${y + 15} L${nx + 5},${y + 15} L${nx},${y + 8} Z" class="e-now"/>`;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.innerHTML = s;
  }

  return {
    PHASES, reset, addTool, setLabel, finish, addLeaf, visit, phaseOf, render, renderStepper, renderStream,
    get state() { return st; },
    nodeCount() { return st.order.length + st.order.reduce((a, id) => a + st.tools[id].leaves.length, 0) + st.visited.length; },
  };
})();
