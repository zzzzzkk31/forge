/* FORGE artifact renderers (full cards) + thumbnail glyphs. Colours come from CSS classes. */
const VIZ = (() => {
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = v => {
    if (typeof v === "boolean") return v ? "yes" : "no";
    if (typeof v !== "number") return Array.isArray(v) ? esc(v.join("; ")) : (v && typeof v === "object" ? esc(JSON.stringify(v)) : esc(v));
    if (!isFinite(v)) return "∞";
    const a = Math.abs(v);
    if (a !== 0 && (a < 1e-3 || a >= 1e6)) return v.toExponential(3);
    return (+v.toFixed(a < 1 ? 4 : a < 100 ? 3 : 1)).toLocaleString("en-US");
  };
  const label = k => String(k).replace(/_/g, " ");
  const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : "";
  const SERIES = ["v-ink", "v-acc", "v-ghost"];

  function card(v, tag, inner, bad) {
    const el = document.createElement("div");
    el.className = "vcard";
    el.innerHTML = `<div class="vcard-head"><div class="vcard-title">${esc(v.title)}</div><div class="vcard-tag${bad ? " bad" : ""}">${esc(tag)}</div></div>${inner}`;
    return el;
  }
  const stats = obj => `<div class="stats">${Object.entries(obj || {}).map(([k, v]) =>
    `<div class="stat"><small>${esc(label(k))}</small><b>${fmt(v)}</b></div>`).join("")}</div>`;
  const grid = (W, H, step = 20) => {
    let g = "";
    for (let x = step; x < W; x += step) g += `<line x1="${x}" y1="0" x2="${x}" y2="${H}" class="v-grid"/>`;
    for (let y = step; y < H; y += step) g += `<line x1="0" y1="${y}" x2="${W}" y2="${y}" class="v-grid"/>`;
    return g;
  };
  const svg = (W, H, body) => `<svg viewBox="0 0 ${W} ${H}">${grid(W, H)}${body}</svg>`;

  /* ------------------------------------------------------------ geometry helpers (shared with thumbs) */
  function airfoilPaths(v, W, H, pad) {
    const sc = W - 2 * pad, cy = H / 2;
    const P = ([x, y]) => `${(pad + x * sc).toFixed(1)},${(cy - y * sc).toFixed(1)}`;
    const loop = [...v.upper].reverse().concat(v.lower.slice(1)).map(P).join(" ");
    const camber = v.upper.map((u, i) => [(u[0] + v.lower[i][0]) / 2, (u[1] + v.lower[i][1]) / 2]).map(P).join(" ");
    return { loop, camber, sc, cy };
  }
  function planformFit(v, W, H, pad) {
    const xs = v.outline.map(p => p[0]), ys = v.outline.map(p => p[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const s = Math.min((W - 2 * pad) / (maxX - minX || 1), (H - 2 * pad) / (maxY - minY || 1));
    const ox = W / 2, oy = pad + ((H - 2 * pad) - (maxY - minY) * s) / 2 - minY * s;
    return { s, ox, oy, pts: v.outline.map(([x, y]) => `${(ox + x * s).toFixed(1)},${(oy + y * s).toFixed(1)}`).join(" "), span: maxY - minY };
  }
  function armPose(v, x0, y0, scale) {
    const angles = [58, -40, -28, -15, -10, -5];
    let x = x0, y = y0, a = 0; const pts = [[x, y]];
    v.links.forEach((l, i) => {
      a += angles[i] ?? -5; const len = (l.x1 - l.x0) * scale;
      x += len * Math.cos(a * Math.PI / 180); y -= len * Math.sin(a * Math.PI / 180); pts.push([x, y]);
    });
    return pts;
  }

  /* ------------------------------------------------------------ full renderers */
  function airfoil(v) {
    const W = 720, H = 260, { loop, camber, sc, cy } = airfoilPaths(v, W, H, 30);
    const body = `<line x1="30" y1="${cy}" x2="${W - 30}" y2="${cy}" class="v-ghost"/>
      <line x1="${30 + .25 * sc}" y1="30" x2="${30 + .25 * sc}" y2="${H - 30}" class="v-acc" stroke-dasharray="2 4"/>
      <text x="${30 + .25 * sc + 5}" y="40" font-size="10" class="v-acct">c/4</text>
      <polygon points="${loop}" class="v-fill"/>
      <polyline points="${camber}" class="v-acc" stroke-dasharray="4 3"/>
      <text x="30" y="${H - 10}" font-size="10">LE  x/c = 0</text><text x="${W - 30}" y="${H - 10}" font-size="10" text-anchor="end">TE  x/c = 1</text>`;
    return card(v, "AIRFOIL", svg(W, H, body) + stats(v.stats));
  }
  function planform(v) {
    const W = 720, H = 400, f = planformFit(v, W, H, 40), m = v.mac;
    const mac = m ? [1, -1].map(sg => `<line x1="${f.ox + sg * m.y * f.s}" y1="${f.oy + m.x_le * f.s}" x2="${f.ox + sg * m.y * f.s}" y2="${f.oy + (m.x_le + m.c) * f.s}" class="v-acc" stroke-width="1.6"/>
      <circle cx="${f.ox + sg * m.y * f.s}" cy="${f.oy + (m.x_le + .25 * m.c) * f.s}" r="3.5" class="v-accf"/>`).join("") : "";
    const body = `<line x1="${f.ox}" y1="10" x2="${f.ox}" y2="${H - 10}" class="v-ghost"/>
      <polygon points="${f.pts}" class="v-fill"/>${mac}
      <text x="14" y="${H - 12}" font-size="10" class="v-acct">— MAC   ● aerodynamic centre</text>`;
    return card(v, "PLANFORM", svg(W, H, body) + stats(v.stats));
  }
  function arm(v) {
    const W = 720, H = 380, total = v.links.reduce((a, l) => a + (l.x1 - l.x0), 0) || 1;
    const pts = armPose(v, 140, H - 80, 420 / total);
    let body = `<line x1="20" y1="${H - 44}" x2="${W - 20}" y2="${H - 44}" class="v-ink"/>
      <rect x="105" y="${H - 64}" width="70" height="20" class="v-bg"/><rect x="128" y="${H - 80}" width="24" height="16" class="v-bg"/>`;
    for (let i = 0; i < pts.length - 1; i++)
      body += `<line x1="${pts[i][0]}" y1="${pts[i][1]}" x2="${pts[i + 1][0]}" y2="${pts[i + 1][1]}" class="v-ink" stroke-width="${Math.max(3, 10 - i * 3)}" stroke-linecap="round"/>`;
    v.links.forEach((l, i) => {
      const [x, y] = pts[i];
      body += `<circle cx="${x}" cy="${y}" r="10" class="v-bg" stroke-width="1.5"/><circle cx="${x}" cy="${y}" r="3" class="v-accf"/>
        <text x="${x + 15}" y="${y - 12}" font-size="11" class="v-strong">J${i + 1}  ${fmt(l.torque)} N·m</text>`;
    });
    const [ex, ey] = pts[pts.length - 1];
    body += `<rect x="${ex - 11}" y="${ey}" width="22" height="18" class="v-acc" stroke-width="1.5"/><text x="${ex}" y="${ey + 34}" font-size="11" text-anchor="middle" class="v-acct">${fmt(v.payload_kg)} kg</text>`;
    const base = v.base ? `<tr><td>J0</td><td>yaw</td><td>${fmt(v.base.required_torque_with_SF_Nm)} N·m</td><td>base bearing + drive</td></tr>` : "";
    const rows = v.links.map((l, i) => `<tr><td>J${i + 1}</td><td>${fmt(l.x1 - l.x0)} m</td><td>${fmt(l.torque)} N·m</td><td>${esc(l.motor)}</td></tr>`).join("");
    return card(v, "KINEMATICS", svg(W, H, body) + `<div class="tbl-wrap"><table class="tbl"><tr><th>Joint</th><th>Link</th><th>Req. torque</th><th>Drive</th></tr>${base}${rows}</table></div>`);
  }
  function table(v) {
    return card(v, "DATA", `<div class="tbl-wrap"><table class="tbl"><tr>${v.columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr>${v.rows.map(r => `<tr>${r.map(c => `<td>${fmt(c)}</td>`).join("")}</tr>`).join("")}</table></div>` + (v.footer ? `<div class="foot">${esc(v.footer)}</div>` : ""));
  }
  function bom(v) {
    const rows = v.rows.map(r => {
      const url = safeUrl(r[6]);
      return `<tr><td>${esc(r[0])}</td><td>${fmt(r[1])}</td><td>${esc(r[2])}</td><td>${esc(r[3])}</td><td>${esc(r[4])}</td><td>${url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(r[5] || "link")} ↗</a>` : esc(r[5])}</td></tr>`;
    }).join("");
    return card(v, "BILL OF MATERIALS", `<div class="tbl-wrap"><table class="tbl"><tr><th>Part</th><th>Qty</th><th>Spec</th><th>Unit</th><th>Total</th><th>Source</th></tr>${rows}</table></div>
      <div class="foot"><span>${v.rows.length} line items</span><span>total <b>${esc(v.currency)} ${fmt(v.total)}</b></span></div>`);
  }
  function kv(v) {
    const items = Object.entries(v.items || {}).filter(([k]) => k !== "warnings");
    const warn = (v.items?.warnings || []).map(w => `<div class="wnote">⚠ ${esc(w)}</div>`).join("");
    return card(v, v.status === "bad" ? "FAIL" : v.status === "ok" ? "PASS" : "RESULT",
      items.map(([k, val]) => `<div class="kvrow"><span>${esc(label(k))}</span><span>${fmt(val)}</span></div>`).join("") + warn, v.status === "bad");
  }
  function spec(v) {
    return card(v, "DOSSIER", `<div class="spec">${v.sections.map(s => `<h4>${esc(s.heading).toUpperCase()}</h4>${Object.entries(s.items).map(([k, val]) => `<div class="kvrow"><span>${esc(k)}</span><span>${esc(val)}</span></div>`).join("")}`).join("")}</div>`);
  }
  function mem(v) {
    return card(v, "LEARNED", `<div class="kvrow"><span>${esc(v.entry.category)} · importance ${v.entry.importance}</span><span></span></div><p style="font-family:'IBM Plex Sans';font-size:15px;margin-top:10px">${esc(v.entry.content)}</p>`);
  }
  const sigClass = s => {
    s = (s || "").toLowerCase();
    if (/gnd|ground/.test(s)) return "v-ghost";
    if (/(^|\D)(3\.3|3v3|5v|12v|24v|vin|vcc|vbat|vmot|power|\d+v)/.test(s)) return "v-acc";
    return "v-ink";
  };
  function wiring(v) {
    const c = v.connections, row = 30, W = 720, H = Math.max(100, c.length * row + 50);
    let body = `<rect x="16" y="16" width="200" height="${H - 32}" class="v-bg"/><text x="26" y="${H - 24}" font-size="10" class="v-strong">${esc(v.controller)}</text>`;
    c.forEach((k, i) => {
      const y = 38 + i * row, cl = sigClass(k.signal);
      body += `<text x="26" y="${y + 4}" font-size="11" class="v-strong">${esc(k.from).slice(0, 26)}</text>
        <circle cx="216" cy="${y}" r="3" class="v-inkf"/>
        <path d="M216 ${y} C 320 ${y}, 340 ${y}, 450 ${y}" class="${cl}" stroke-width="1.4"/>
        <text x="333" y="${y - 5}" font-size="9" text-anchor="middle">${esc(k.signal).slice(0, 18)}</text>
        <circle cx="450" cy="${y}" r="3" class="v-inkf"/>
        <text x="460" y="${y + 4}" font-size="11" class="v-strong">${esc(k.to).slice(0, 34)}</text>`;
    });
    const notes = (v.notes || []).map(n => `<div class="wnote">▸ ${esc(n)}</div>`).join("");
    const det = c.some(k => k.notes) ? `<div class="tbl-wrap"><table class="tbl"><tr><th>From</th><th>To</th><th>Note</th></tr>${c.filter(k => k.notes).map(k => `<tr><td>${esc(k.from)}</td><td>${esc(k.to)}</td><td>${esc(k.notes)}</td></tr>`).join("")}</table></div>` : "";
    return card(v, "WIRING", svg(W, H, body) + notes + det);
  }
  function chartBody(v, W, H, L, R, T, B, axes) {
    const all = v.series.flatMap(s => s.points);
    if (!all.length) return "";
    let [x0, x1] = [Math.min(...all.map(p => p[0])), Math.max(...all.map(p => p[0]))];
    let [y0, y1] = [Math.min(...all.map(p => p[1])), Math.max(...all.map(p => p[1]))];
    if (x0 === x1) x1 = x0 + 1; if (y0 === y1) y1 = y0 + 1;
    const py = (y1 - y0) * .08; y0 -= py; y1 += py;
    const X = x => L + (x - x0) / (x1 - x0) * (W - L - R), Y = y => H - B - (y - y0) / (y1 - y0) * (H - T - B);
    let s = "";
    if (axes) {
      for (let i = 0; i <= 4; i++) {
        const yv = y0 + (y1 - y0) * i / 4, xv = x0 + (x1 - x0) * i / 4;
        s += `<text x="${L - 6}" y="${Y(yv) + 3}" font-size="9" text-anchor="end">${fmt(yv)}</text><text x="${X(xv)}" y="${H - B + 14}" font-size="9" text-anchor="middle">${fmt(xv)}</text>`;
      }
      s += `<line x1="${L}" y1="${T}" x2="${L}" y2="${H - B}" class="v-ink"/><line x1="${L}" y1="${H - B}" x2="${W - R}" y2="${H - B}" class="v-ink"/>
        <text x="${(L + W - R) / 2}" y="${H - 8}" font-size="10" text-anchor="middle" class="v-strong">${esc(v.x_label)}</text>
        <text x="14" y="${(T + H - B) / 2}" font-size="10" text-anchor="middle" transform="rotate(-90 14 ${(T + H - B) / 2})" class="v-strong">${esc(v.y_label)}</text>`;
    }
    v.series.forEach((sr, i) => {
      const pts = sr.points.slice().sort((a, b) => a[0] - b[0]).map(p => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ");
      s += `<polyline points="${pts}" class="${SERIES[i % 3]}" stroke-width="${axes ? 1.8 : 1.4}"/>`;
    });
    return s;
  }
  function chart(v) {
    const body = chartBody(v, 720, 340, 60, 16, 16, 40, true);
    const legend = `<div class="stats">${v.series.map((s, i) => `<div class="stat"><small>series ${i + 1} · ${["solid", "accent", "dashed"][i % 3]}</small><b>${esc(s.name)}</b></div>`).join("")}</div>`;
    return card(v, "CHART", svg(720, 340, body) + legend);
  }

  function cad(v) {
    const links = [["STEP", v.step], ["STL", v.stl], ["SOURCE .py", v.source]]
      .map(([t, u]) => `<a class="btn" href="${esc(u)}" download>${t} ↓</a>`).join(" ");
    return card(v, v.valid === false ? "CAD · CHECK GEOMETRY" : "CAD · STEP",
      `<div class="cad-view" data-stl="${esc(v.stl)}"><div class="cad-loading">loading 3D model…</div></div>
       <div class="cad-links">${links}<span class="dim">drag to orbit · scroll to zoom</span></div>
       ${v.description ? `<p class="cad-desc">${esc(v.description)}</p>` : ""}${stats(v.stats)}`, v.valid === false);
  }

  function fea(v) {
    return card(v, v.status === "bad" ? "FEA · FAIL" : "FEA · PASS",
      `<div class="cad-view fea-view" data-field="${esc(v.field)}"><div class="cad-loading">loading result field…</div></div>
       <div class="cad-links"><span class="dim">${esc(v.label)} · drag to orbit · scroll to zoom</span></div>${stats(v.stats)}
       ${v.history ? `<h4 class="sub">HISTORY</h4>` + svg(720, 280, chartBody(v.history, 720, 280, 60, 16, 16, 40, true)) : ""}`, v.status === "bad");
  }

  function pcb(v) {
    const imgs = Object.entries(v.renders || {}).map(([k, u]) => `<figure class="pcb-shot"><img src="${esc(u)}" alt="${esc(k)}"><figcaption>${esc(k)} · KiCad 3D render</figcaption></figure>`).join("");
    const dl = Object.entries(v.downloads || {}).map(([t, u]) => `<a class="btn" href="${esc(u)}" download>${esc(t)} ↓</a>`).join(" ");
    const warn = (v.warnings || []).map(w => `<div class="wnote">▸ ${esc(w)}</div>`).join("");
    return card(v, v.status === "ok" ? "PCB · DRC CLEAN" : "PCB · CHECK DRC",
      `<div class="pcb-shots">${imgs}</div>
       <div class="cad-links">${dl}<a class="btn" href="${esc(v.schematic)}" target="_blank">SCHEMATIC ↗</a></div>
       ${v.description ? `<p class="cad-desc">${esc(v.description)}</p>` : ""}${stats(v.stats)}
       <h4 class="sub">SCHEMATIC</h4><img class="sch" src="${esc(v.schematic)}" alt="schematic">${warn}`, v.status !== "ok");
  }
  function code(v) {
    const sizes = [["RAM", v.ram], ["FLASH", v.flash]].filter(([, u]) => u)
      .map(([k, u]) => `<div class="stat"><small>${k}</small><b>${u.percent}% · ${(u.used / 1024).toFixed(1)} / ${(u.total / 1024).toFixed(0)} kB</b></div>`).join("");
    const errs = (v.errors || []).map(e => `<div class="wnote">✕ ${esc(e)}</div>`).join("");
    const files = (v.files || []).map(f => `<details ${v.files.length === 1 ? "open" : ""}><summary>${esc(f.path)}</summary><pre class="codeblock">${esc(f.content)}</pre></details>`).join("");
    return card(v, v.status === "success" ? `BUILD OK · ${esc(v.board)}` : v.status === "failed" ? "BUILD FAILED" : "NOT BUILT",
      `${v.description ? `<p class="cad-desc">${esc(v.description)}</p>` : ""}
       <div class="stats"><div class="stat"><small>board</small><b>${esc(v.board)}</b></div><div class="stat"><small>build</small><b>${esc(v.status)}</b></div>${sizes}</div>
       ${v.status === "success" ? `<div class="board-ctl" data-project="${esc(v.project || v.title)}">
          <select class="bc-port"><option value="">detecting boards…</option></select>
          <button class="btn bc-refresh" title="rescan USB ports">↻</button>
          <button class="run bc-flash">FLASH ↯</button>
          <select class="bc-baud"><option>115200</option><option>9600</option><option>57600</option><option>230400</option><option>921600</option></select>
          <button class="btn bc-mon">MONITOR</button>
        </div>
        <pre class="codeblock bc-log" hidden></pre>
        <form class="bc-send" hidden><input placeholder="send to board…"><button class="btn">SEND</button></form>` : ""}
       ${errs}${v.log_tail ? `<pre class="codeblock">${esc(v.log_tail)}</pre>` : ""}${files}`, v.status === "failed");
  }
  function image(v) {
    return card(v, "FUSION", `<img class="sch" src="${esc(v.src)}" alt="${esc(v.title)}">`);
  }

  function fit2d(allPts, W, H, pad) {
    const xs = allPts.map(p => p[0]), ys = allPts.map(p => p[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const sc = Math.min((W - 2 * pad) / (maxX - minX || 1), (H - 2 * pad) / (maxY - minY || 1));
    const ox = pad + ((W - 2 * pad) - (maxX - minX) * sc) / 2, oy = pad + ((H - 2 * pad) - (maxY - minY) * sc) / 2;
    return { P: ([x, y]) => [ox + (x - minX) * sc, oy + (maxY - y) * sc], sc };
  }
  function flatBody(v, W, H, pad) {
    const f = fit2d(v.outline, W, H, pad);
    const pts = v.outline.map(p => f.P(p).map(n => n.toFixed(1)).join(",")).join(" ");
    let s = `<polygon points="${pts}" class="v-fill" stroke-width="1.2"/>`;
    for (const [a, b] of v.bends) { const A = f.P(a), B = f.P(b); s += `<line x1="${A[0]}" y1="${A[1]}" x2="${B[0]}" y2="${B[1]}" class="v-acc" stroke-dasharray="5 3"/>`; }
    for (const [x, y, d] of v.holes) { const C = f.P([x, y]); s += `<circle cx="${C[0]}" cy="${C[1]}" r="${(d / 2 * f.sc).toFixed(1)}" class="v-ink"/>`; }
    return s;
  }
  function flat(v) {
    const rows = (v.table || []).map(t => `<tr><td>${esc(t.edge)}</td><td>${t.angle_deg}°</td><td>R${t.inside_radius_mm}</td><td>${t.bend_allowance_mm}</td><td>${t.bend_deduction_mm}</td><td>${t.flat_leg_mm}</td></tr>`).join("");
    return card(v, "SHEET METAL · FLAT", svg(720, 420, flatBody(v, 720, 420, 30)) +
      `<div class="cad-links"><a class="btn" href="${esc(v.dxf)}" download>FLAT DXF ↓</a><a class="btn" href="${esc(v.step)}" download>STEP ↓</a><a class="btn" href="${esc(v.stl)}" download>STL ↓</a><span class="dim">red dashed = bend lines</span></div>` +
      stats(v.stats) + (rows ? `<div class="tbl-wrap"><table class="tbl"><tr><th>Edge</th><th>Angle</th><th>Radius</th><th>BA mm</th><th>BD mm</th><th>Flat leg mm</th></tr>${rows}</table></div>` : ""));
  }
  function toolpath(v) {
    const all = v.paths.flatMap(p => p.points);
    const f = fit2d(all, 720, 420, 30);
    let s = "";
    for (const pth of v.paths) s += `<polyline points="${pth.points.map(p => f.P(p).map(n => n.toFixed(1)).join(",")).join(" ")} ${f.P(pth.points[0]).join(",")}" class="${pth.kind === "outer" ? "v-ink" : "v-acc"}" stroke-width="1.3"/>`;
    const warn = (v.warnings || []).map(w => `<div class="wnote">⚠ ${esc(w)}</div>`).join("");
    return card(v, "CNC · G-CODE", svg(720, 420, s) + `<div class="cad-links"><a class="btn" href="${esc(v.gcode)}" download>G-CODE .nc ↓</a><span class="dim">red = inner cut-outs (first) · black = outline with tabs (last)</span></div>` + stats(v.stats) + warn, (v.warnings || []).length > 0);
  }

  const R = { airfoil, planform, arm, table, bom, kv, spec, memory: mem, wiring, chart, cad, fea, pcb, code, image, flat, toolpath };

  /* ------------------------------------------------------------ thumbnail glyphs */
  function glyph(v) {
    const W = 100, H = 80;
    try {
      switch (v.kind) {
        case "airfoil": { const a = airfoilPaths(v, W, H, 8); return `<polygon points="${a.loop}" class="v-fill" stroke-width=".8"/><line x1="8" y1="${a.cy}" x2="92" y2="${a.cy}" class="v-ghost"/>`; }
        case "planform": { const f = planformFit(v, W, H, 8); return `<polygon points="${f.pts}" class="v-fill" stroke-width=".8"/>`; }
        case "arm": { const total = v.links.reduce((a, l) => a + (l.x1 - l.x0), 0) || 1; const p = armPose(v, 22, 66, 62 / total);
          return `<line x1="6" y1="70" x2="94" y2="70" class="v-ink"/><polyline points="${p.map(q => q.join(",")).join(" ")}" class="v-ink" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>${p.slice(0, -1).map(q => `<circle cx="${q[0]}" cy="${q[1]}" r="2.6" class="v-accf"/>`).join("")}`; }
        case "chart": return `<line x1="10" y1="70" x2="92" y2="70" class="v-ink"/><line x1="10" y1="8" x2="10" y2="70" class="v-ink"/>` + chartBody(v, W, H, 12, 6, 8, 12, false);
        case "bom": { const n = Math.min(v.rows.length, 6); let s = ""; for (let i = 0; i < n; i++) s += `<rect x="${14 + i * 13}" y="${68 - 10 - ((i * 37) % 40)}" width="8" height="${10 + ((i * 37) % 40)}" class="${i === n - 1 ? "v-accf" : "v-inkf"}"/>`; return s + `<line x1="8" y1="68" x2="92" y2="68" class="v-ink"/>`; }
        case "wiring": { let s = `<rect x="8" y="10" width="26" height="60" class="v-bg"/>`; const n = Math.min(v.connections.length, 7); for (let i = 0; i < n; i++) { const y = 16 + i * 8; s += `<path d="M34 ${y} C 55 ${y}, 60 ${y}, 86 ${y}" class="${sigClass(v.connections[i].signal)}"/><circle cx="86" cy="${y}" r="1.5" class="v-inkf"/>`; } return s; }
        case "cad": {  // isometric block in the part's proportions
          const [x, y, z] = (v.bbox || [1, 1, 1]).map(n => Math.max(n, 1e-3)); const m = Math.max(x, y, z);
          const a = 34 * x / m, b = 34 * y / m, c = 34 * z / m, cx = 50, cy = 44 + c / 2 - 6;
          const p = (dx, dy, dz) => `${(cx + (dx - dy) * .87).toFixed(1)},${(cy + (dx + dy) * .5 - dz).toFixed(1)}`;
          return `<polygon points="${p(0, 0, c)} ${p(a, 0, c)} ${p(a, b, c)} ${p(0, b, c)}" class="v-fill" stroke-width=".8"/>
            <polygon points="${p(a, 0, c)} ${p(a, 0, 0)} ${p(a, b, 0)} ${p(a, b, c)}" class="v-ink" stroke-width=".8"/>
            <polygon points="${p(0, b, c)} ${p(a, b, c)} ${p(a, b, 0)} ${p(0, b, 0)}" class="v-ink" stroke-width=".8"/>
            <text x="6" y="12" font-size="9" class="v-strong" style="font-family:IBM Plex Mono">3D</text>`;
        }
        case "fea": {  // colour ramp bars, like a field
          let g = "";
          const day = ["#f2eee4", "#efd59a", "#e9a24e", "#d6402a", "#7a1a12"], night = ["#141a3a", "#1f5c9e", "#3fb6c4", "#bff0e4", "#ffffff"];
          const pal = document.body.dataset.theme === "dark" ? night : day;
          for (let i = 0; i < 9; i++) { const hgt = 10 + 50 * Math.abs(Math.sin(i * 0.9 + 0.4)); g += `<rect x="${10 + i * 9}" y="${70 - hgt}" width="7" height="${hgt}" fill="${pal[Math.min(4, Math.floor(hgt / 13))]}" stroke="none"/>`; }
          return g + `<line x1="8" y1="70" x2="92" y2="70" class="v-ink"/><text x="6" y="12" font-size="9" class="v-strong" style="font-family:IBM Plex Mono">FEA</text>`;
        }
        case "pcb": return `<rect x="12" y="12" width="76" height="56" rx="2" class="v-fill"/>
            <rect x="20" y="20" width="18" height="22" class="v-inkf"/><path d="M38 31 H60 V50 H78 M50 20 V40 M24 42 V58 H70" class="v-ink"/>
            <circle cx="60" cy="50" r="2" class="v-accf"/><circle cx="78" cy="50" r="2" class="v-accf"/><text x="6" y="10" font-size="8" class="v-strong" style="font-family:IBM Plex Mono">PCB</text>`;
        case "code": { let s2 = `<text x="6" y="12" font-size="9" class="v-strong" style="font-family:IBM Plex Mono">{ }</text>`;
          for (let i = 0; i < 6; i++) s2 += `<line x1="${14 + (i % 3) * 6}" y1="${22 + i * 9}" x2="${40 + ((i * 23) % 44)}" y2="${22 + i * 9}" class="${i === 2 ? "v-acc" : "v-ink"}"/>`;
          return s2 + (v.status === "success" ? `<circle cx="86" cy="12" r="4" class="v-inkf"/>` : `<circle cx="86" cy="12" r="4" class="v-accf"/>`); }
        case "image": return `<rect x="10" y="12" width="80" height="56" class="v-ink"/><path d="M14 62 L38 36 L54 52 L64 44 L86 62" class="v-ink"/><circle cx="70" cy="26" r="5" class="v-acc"/>`;
        case "flat": return flatBody(v, W, H, 8) + `<text x="6" y="12" font-size="8" class="v-strong" style="font-family:IBM Plex Mono">DXF</text>`;
        case "toolpath": { const all = v.paths.flatMap(p => p.points); const f = fit2d(all, W, H, 8);
          return v.paths.map(pth => `<polyline points="${pth.points.map(p => f.P(p).map(n => n.toFixed(1)).join(",")).join(" ")}" class="${pth.kind === "outer" ? "v-ink" : "v-acc"}"/>`).join("") + `<text x="6" y="12" font-size="8" class="v-strong" style="font-family:IBM Plex Mono">NC</text>`; }
        case "memory": return `<circle cx="50" cy="40" r="22" class="v-ink"/><circle cx="50" cy="40" r="12" class="v-ghost"/><circle cx="50" cy="40" r="4" class="v-accf"/>`;
        default: { let s = ""; for (let i = 0; i < 6; i++) s += `<line x1="12" y1="${14 + i * 10}" x2="${50 + ((i * 29) % 38)}" y2="${14 + i * 10}" class="v-ink"/><line x1="70" y1="${14 + i * 10}" x2="88" y2="${14 + i * 10}" class="v-ghost"/>`; return s; }
      }
    } catch { return ""; }
  }

  return {
    render(v) {
      try { return (R[v.kind] || kv)(v); }
      catch (e) { console.error(e); return card({ title: v.title || "artifact" }, "ERROR", `<p>${esc(e.message)}</p>`, true); }
    },
    thumb(v) { return `<svg viewBox="0 0 100 80" class="vcard-thumb">${glyph(v)}</svg>`; },
    esc,
  };
})();
