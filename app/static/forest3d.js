/* FORGE 3D forest — one living particle tree.
   Trunk = FORGE. Every PROJECT = a limb off the trunk (+ its root below ground at the same bearing).
   Every project limb carries its own MEMORY / RESEARCH / ANALYZE / DESIGN / REPORT branches.
   Off each phase branch grows a sub-branch per tool, procedurally: length and thickness from how often the tool was
   used and how long it ran; every call forks a twig, heavy use forks twigs again; results are leaf clusters.
   Labels are level-of-detail: project names from afar, phase names when you zoom in, tool names up close.
   Performance: ONE preallocated GPU buffer, ONE draw call; growth/sway/pulse in the vertex shader; the structure is
   rebuilt (throttled) only when data changes, with a particle budget so frame time stays flat. */
const FOREST = (() => {
  const CAP = 220000, BUDGET = 170000;
  const PHASES = ["MEMORY", "RESEARCH", "ANALYZE", "DESIGN", "REPORT"];
  let THREE, renderer, scene, camera, controls, mat, geo, el, labelLayer;
  let count = 0, t0 = performance.now(), ready = false, visible = true, onProject = null;
  let A = {};
  const births = new Map();                 // structure key -> birth time (so existing parts never regrow)
  let firstBuild = true, labels = [], activeGroups = new Float32Array(8).fill(-1);
  let data = { projects: [], current: null, active: null }, dirty = false, lastBuild = 0;
  const now = () => (performance.now() - t0) / 1000;
  const STATIC = () => document.body.classList.contains("noanim") || /[?&]static/.test(location.search) ||
                       matchMedia("(prefers-reduced-motion: reduce)").matches;

  function rng(seed) {
    let h = 2166136261 >>> 0;
    for (const ch of String(seed)) h = Math.imul(h ^ ch.charCodeAt(0), 16777619) >>> 0;
    return () => { h += 0x6D2B79F5; let t = h; t = Math.imul(t ^ t >>> 15, t | 1); t ^= t + Math.imul(t ^ t >>> 7, t | 61); return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  }
  const L2 = x => Math.log2(1 + Math.max(0, x));

  /* ------------------------------------------------------------- shaders */
  const VERT = `
    attribute float aT; attribute float aBirth; attribute float aSize; attribute float aKind; attribute float aGroup; attribute float aSeed;
    uniform float uTime; uniform float uGrow; uniform float uPR; uniform float uActive[8]; uniform float uOpacity;
    varying float vAlpha; varying float vHot; varying float vKind;
    void main() {
      vec3 p = position;
      float age = uTime - aBirth - aT * uGrow;
      float vis = smoothstep(0.0, 0.35, age);
      bool spore = aKind > 3.5;
      if (spore) { p.y = mod(p.y + uTime * (1.2 + aSeed * 2.5), 220.0) - 60.0; p.x += sin(uTime * .3 + aSeed * 40.0) * 3.0; vis = 1.0; }
      if (aKind < 1.5 && p.y > 0.0) {
        float s = p.y / 160.0;
        p.x += sin(uTime * .7 + p.y * .03 + aSeed * 6.28) * 1.4 * s * s;
        p.z += cos(uTime * .5 + p.y * .02 + aSeed * 3.14) * 1.1 * s * s;
      }
      float hot = 0.0;
      for (int i = 0; i < 8; i++) { if (abs(uActive[i] - aGroup) < 0.5) hot = 1.0; }
      float pulse = hot * pow(max(0.0, 1.0 - abs(fract(aT - uTime * .45) - .5) * 6.0), 2.0);
      vHot = hot; vKind = aKind;
      float ghost = (aKind > 2.5 && aKind < 3.5) ? .22 : 1.0;
      vAlpha = (vis * ghost * (spore ? .5 : 1.0) * (.45 + .55 * hot) + pulse * .8) * uOpacity;
      vec4 mv = modelViewMatrix * vec4(p, 1.0);
      gl_Position = projectionMatrix * mv;
      gl_PointSize = aSize * (1.0 + hot * .5 + pulse * 1.4) * vis * uPR * (430.0 / -mv.z);
    }`;
  const FRAG = `
    uniform vec3 uInk; uniform vec3 uAcc; uniform vec3 uRoot; uniform vec3 uLeaf;
    varying float vAlpha; varying float vHot; varying float vKind;
    void main() {
      vec2 c = gl_PointCoord - .5; float d = length(c);
      if (d > .5) discard;
      vec3 col = (vKind > 1.5 && vKind < 2.5) ? uRoot : ((vKind > .5 && vKind < 1.5) ? uLeaf : uInk);
      gl_FragColor = vec4(mix(col, uAcc, vHot * .85), smoothstep(.5, 0.0, d) * vAlpha);
    }`;

  /* ------------------------------------------------------------- geometry: curves first, particles second */
  function curve(key, from, dir, length, opts = {}) {
    const r = rng(key);
    const d = dir.clone().normalize();
    const bend = new THREE.Vector3((r() - .5) * .9, opts.down ? -.4 : .5, (r() - .5) * .9).normalize();
    const c = from.clone().addScaledVector(d, length * .5).addScaledVector(bend, length * (opts.bend ?? .22));
    const e = from.clone().addScaledVector(d, length);
    if (opts.down) e.y = Math.min(e.y, from.y - length * .4);
    const at = (t, out = new THREE.Vector3()) => {
      const u = 1 - t;
      return out.set(u * u * from.x + 2 * u * t * c.x + t * t * e.x, u * u * from.y + 2 * u * t * c.y + t * t * e.y,
                     u * u * from.z + 2 * u * t * c.z + t * t * e.z);
    };
    const tan = (t, out = new THREE.Vector3()) => {
      const u = 1 - t;
      return out.set(2 * u * (c.x - from.x) + 2 * t * (e.x - c.x), 2 * u * (c.y - from.y) + 2 * t * (e.y - c.y),
                     2 * u * (c.z - from.z) + 2 * t * (e.z - c.z)).normalize();
    };
    return { key, from: from.clone(), end: e, at, tan, length };
  }
  // a direction tilted away from `axis` by `tilt`, rotated around it by `ang`, nudged upward
  function spread(axis, ang, tilt, upBias, seedR) {
    const a = axis.clone().normalize();
    const ref = Math.abs(a.y) > .9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
    const n1 = new THREE.Vector3().crossVectors(a, ref).normalize(), n2 = new THREE.Vector3().crossVectors(a, n1);
    const side = n1.multiplyScalar(Math.cos(ang)).add(n2.multiplyScalar(Math.sin(ang)));
    return a.multiplyScalar(Math.cos(tilt)).add(side.multiplyScalar(Math.sin(tilt)))
            .add(new THREE.Vector3(0, upBias + (seedR ? (seedR() - .5) * .15 : 0), 0)).normalize();
  }

  let specs = [];
  function limbSpec(c, radius, kind, group, density, size, taper = .6) { specs.push({ type: "limb", c, radius, kind, group, density, size, taper }); return c; }
  function blobSpec(key, center, radius, n, kind, group, size = 1.2) { specs.push({ type: "blob", key, center, radius, n, kind, group, size }); }

  function put(x, y, z, t, birth, size, kind, group, seed) {
    if (count >= CAP) return;
    const i = count++;
    A.pos[i * 3] = x; A.pos[i * 3 + 1] = y; A.pos[i * 3 + 2] = z;
    A.t[i] = t; A.birth[i] = birth; A.size[i] = size; A.kind[i] = kind; A.group[i] = group; A.seed[i] = seed;
  }
  function birthOf(key) {
    if (!births.has(key)) births.set(key, firstBuild || STATIC() ? -10 : now());
    return births.get(key);
  }
  function emit(scale) {
    const P = new THREE.Vector3(), T = new THREE.Vector3(), N1 = new THREE.Vector3(), N2 = new THREE.Vector3();
    const up = new THREE.Vector3(0, 1, 0), X = new THREE.Vector3(1, 0, 0);
    for (const s of specs) {
      if (s.type === "blob") {
        const r = rng(s.key), birth = birthOf(s.key) + .5, n = Math.max(6, Math.round(s.n * scale));
        for (let k = 0; k < n; k++) {
          const th = r() * Math.PI * 2, ph = Math.acos(2 * r() - 1), rr = s.radius * Math.cbrt(r());
          put(s.center.x + rr * Math.sin(ph) * Math.cos(th), s.center.y + rr * Math.cos(ph) * .7, s.center.z + rr * Math.sin(ph) * Math.sin(th),
              r(), birth, s.size * (.5 + r()), s.kind, s.group, r());
        }
        continue;
      }
      const c = s.c, r = rng(c.key), birth = birthOf(c.key);
      const n = Math.max(12, Math.round(c.length * s.radius * s.density * scale));
      for (let k = 0; k < n; k++) {
        const t = Math.pow(r(), .9);
        c.at(t, P); c.tan(t, T);
        N1.crossVectors(T, Math.abs(T.y) > .9 ? X : up).normalize(); N2.crossVectors(T, N1);
        const rad = s.radius * (1 - t * s.taper) * Math.sqrt(r()), ang = r() * Math.PI * 2;
        P.addScaledVector(N1, Math.cos(ang) * rad).addScaledVector(N2, Math.sin(ang) * rad);
        put(P.x, P.y, P.z, t, birth, s.size * (.6 + r() * .8), s.kind, s.group, r());
      }
    }
  }
  function estimate() {
    let n = 0;
    for (const s of specs) n += s.type === "blob" ? s.n : Math.max(12, s.c.length * s.radius * s.density);
    return n;
  }

  /* ------------------------------------------------------------- the procedural tree */
  const projGroup = i => 1000 + i * 10;               // limb + root; +1..+5 phases
  const toolGroup = (i, p, j) => 100000 + i * 1000 + p * 100 + j;
  let layout = {};
  function grow() {
    specs = [];
    const newLabels = [];
    const projects = data.projects;
    const n = projects.length;
    const H = 30 + 9 * Math.sqrt(Math.max(n, 1));
    const trunk = limbSpec(curve("trunk", new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 1, 0), H, { bend: .05 }),
                           2.6 + .5 * Math.sqrt(n), 0, 1, 6, 1.5, .35);
    layout = { H, projects: {} };
    projects.forEach((p, i) => {
      const r = rng("p" + p.id);
      const tally = f => Object.values(p.phases || {}).reduce((a, tools) => a + Object.values(tools).reduce((b, t) => b + f(t), 0), 0);
      const calls = tally(t => t.count), secs = tally(t => t.seconds);
      const sf = Math.min(2.6, .75 + .32 * L2(calls) + .08 * L2(secs));
      const az = i * 2.39996 + .4;
      const hAt = n === 1 ? .8 : .42 + .52 * i / Math.max(1, n - 1);
      const origin = trunk.at(hAt);
      const cur = p.id === data.current;
      const g = projGroup(i);
      const limb = limbSpec(curve("limb-" + p.id, origin, new THREE.Vector3(Math.cos(az), .5 + r() * .25, Math.sin(az)), 20 + 9 * sf),
                            1.2 + .45 * sf, 0, g, 7, 1.4, .45);
      const root = limbSpec(curve("root-" + p.id, new THREE.Vector3(0, 0, 0), new THREE.Vector3(Math.cos(az), -.55, Math.sin(az)), 26 + 8 * sf, { down: true }),
                            1.0 + .3 * sf, 2, g, 6, 1.2, .7);
      for (let k = 0; k < 2; k++) {
        const rl = rng(p.id + "rl" + k);
        limbSpec(curve(`rootlet-${p.id}-${k}`, root.at(.5 + .25 * k), new THREE.Vector3(Math.cos(az) + rl() - .5, -.7, Math.sin(az) + rl() - .5), 8 + rl() * 8, { down: true }),
                 .55, 2, g, 6, 1.0, .8);
      }
      newLabels.push({ text: (cur ? "● " : "") + p.title.slice(0, 32), pos: limb.end.clone().add(new THREE.Vector3(0, 3, 0)), kind: "project", lod: 900, project: p.id });
      newLabels.push({ text: p.title.slice(0, 24), pos: root.end, kind: "root", lod: 200, project: p.id });
      layout.projects[p.id] = { end: limb.end.clone(), index: i };
      const ldir = limb.tan(1);
      PHASES.forEach((ph, pi) => {
        const tools = (p.phases || {})[ph] || {};
        const pc = Object.values(tools).reduce((a, t) => a + t.count, 0);
        const ps = Object.values(tools).reduce((a, t) => a + t.seconds, 0);
        const key = `ph-${p.id}-${ph}`;
        const dir = spread(ldir, pi / 5 * Math.PI * 2 + r() * .4, .75, .35, r);
        const start = limb.at(.62 + pi * .085);
        if (!pc) {                                          // unused phase: faint ghost bud
          limbSpec(curve(key, start, dir, 7), .35, 3, g + 1 + pi, 4, 1.0, .5);
          return;
        }
        const len = 9 + 5.5 * L2(pc) + 2.2 * L2(ps);
        const phc = limbSpec(curve(key, start, dir, len), .55 + .22 * L2(pc), 0, g + 1 + pi, 8, 1.3, .55);
        newLabels.push({ text: ph, pos: phc.end, kind: "phase", lod: 165, project: p.id });
        Object.entries(tools).sort((a, b) => b[1].count - a[1].count).forEach(([name, st], j, arr) => {
          const tk = `tool-${p.id}-${ph}-${name}`;
          const tg = toolGroup(i, pi, j);
          const tdir = spread(phc.tan(1), j * 2.39996, .85, .3, rng(tk));
          const tstart = phc.at(.35 + .6 * (j + 1) / (arr.length + 1));
          const tlen = 5 + 4.2 * L2(st.count) + 2.6 * L2(st.seconds);
          const tc = limbSpec(curve(tk, tstart, tdir, tlen), .3 + .16 * L2(st.count), 0, tg, 10, 1.15, .6);
          const secTxt = st.seconds >= 1 ? ` · ${st.seconds >= 60 ? (st.seconds / 60).toFixed(1) + " min" : st.seconds.toFixed(0) + " s"}` : "";
          newLabels.push({ text: `${name}${st.count > 1 ? " ×" + st.count : ""}${secTxt}`, pos: tc.end, kind: "tool", lod: 92, project: p.id });
          const twigs = Math.min(st.count, 14);
          const leavesPer = st.count ? st.leaves / st.count : 0;
          const per = st.seconds / Math.max(1, st.count);
          for (let k = 0; k < twigs; k++) {
            const wk = `${tk}-w${k}`, wr = rng(wk);
            const wc = curve(wk, twigs === 1 ? tc.end : tc.at(.3 + .7 * (k + 1) / twigs), spread(tc.tan(1), k * 2.39996, .9, .4, wr),
                             2.5 + wr() * 2.5 + 1.4 * L2(per));
            limbSpec(wc, .2, 0, tg, 13, .95, .7);
            if (st.count >= 6 && k % 2 === 0) {               // second-order forks on heavily used tools
              for (let q = 0; q < 2; q++) {
                const fk = `${wk}-f${q}`, fr = rng(fk);
                const fc = curve(fk, wc.at(.6), spread(wc.tan(1), q * 3.14 + fr(), .8, .3, fr), 1.8 + fr() * 2);
                limbSpec(fc, .14, 0, tg, 14, .85, .7);
                blobSpec(fk + "-b", fc.end, 1.2 + .25 * leavesPer, 10 + 3 * leavesPer, 1, tg, 1.0);
              }
            } else {
              blobSpec(wk + "-b", wc.end, 1.4 + .3 * leavesPer, 14 + 4 * leavesPer, 1, tg, 1.05);
            }
          }
          if (!twigs) blobSpec(tk + "-b", tc.end, 1.6, 18, 1, tg, 1.05);
        });
      });
    });
    const est = estimate();
    const scale = Math.min(1.6, BUDGET / Math.max(est, 1));
    count = 0;
    const gr = rng("ground"), groundR = 70 + 12 * Math.sqrt(n);
    for (let k = 0; k < 4200; k++) { const rr = groundR * Math.pow(gr(), .7), a = gr() * Math.PI * 2; put(Math.cos(a) * rr, (gr() - .5) * .8, Math.sin(a) * rr, 0, -10, .9 + gr() * .6, 3, -5, gr()); }
    for (let k = 0; k < 600; k++) put((gr() - .5) * 320, gr() * 220 - 60, (gr() - .5) * 320, 0, -10, .9 + gr(), 4, -6, gr());
    emit(scale);
    for (const name of ["position", "aT", "aBirth", "aSize", "aKind", "aGroup", "aSeed"]) {
      const attr = geo.getAttribute(name);
      attr.clearUpdateRanges(); attr.addUpdateRange(0, count * (name === "position" ? 3 : 1)); attr.needsUpdate = true;
    }
    geo.setDrawRange(0, count);
    setLabels(newLabels);
    setActive();
    firstBuild = false;
  }

  function setActive() {
    activeGroups.fill(-1);
    const i = data.projects.findIndex(p => p.id === data.current);
    if (i >= 0) {
      activeGroups[0] = projGroup(i);
      const a = data.active;
      if (a && a.phase) {
        const pi = PHASES.indexOf(a.phase);
        activeGroups[1] = projGroup(i) + 1 + pi;
        const tools = Object.entries((data.projects[i].phases || {})[a.phase] || {}).sort((x, y) => y[1].count - x[1].count);
        const j = tools.findIndex(([nm]) => nm === a.tool);
        if (j >= 0) activeGroups[2] = toolGroup(i, pi, j);
      }
    }
    if (mat) mat.uniforms.uActive.value = activeGroups;
  }

  function setLabels(list) {
    labelLayer.innerHTML = "";
    labels = list.map(L => {
      const d = document.createElement("div");
      d.className = "f-label f-" + L.kind;
      d.textContent = L.text;
      if (L.project && (L.kind === "project" || L.kind === "root")) {
        d.classList.add("f-click");
        d.onclick = () => { focus(L.project); onProject && onProject(L.project); };
      }
      labelLayer.appendChild(d);
      return { ...L, el: d };
    });
  }
  function placeLabels() {
    const w = el.clientWidth, h = el.clientHeight, v = new THREE.Vector3();
    // phase/tool names only for the project you are zoomed into (limb nearest the orbit target)
    let focused = null, best = Infinity;
    for (const [id, pl] of Object.entries(layout.projects || {})) {
      const d = pl.end.distanceTo(controls.target);
      if (d < best) { best = d; focused = id; }
    }
    for (const L of labels) {
      if ((L.kind === "phase" || L.kind === "tool") && L.project !== focused) {
        if (L.el.style.display !== "none") L.el.style.display = "none";
        continue;
      }
      const dist = camera.position.distanceTo(L.pos);
      v.copy(L.pos).project(camera);
      const show = dist < L.lod && v.z < 1 && Math.abs(v.x) < 1.05 && Math.abs(v.y) < 1.05;
      if (!show) { if (L.el.style.display !== "none") L.el.style.display = "none"; continue; }
      L.el.style.display = "";
      L.el.style.opacity = Math.min(1, (L.lod - dist) / (L.lod * .25)).toFixed(2);
      L.el.style.transform = `translate(${((v.x + 1) / 2 * w).toFixed(1)}px, ${((1 - v.y) / 2 * h).toFixed(1)}px)`;
    }
  }

  let tween = null;
  function focus(projectId) {
    const pl = layout.projects?.[projectId];
    if (!pl || !controls) return;
    const toT = pl.end.clone();
    const dir = camera.position.clone().sub(controls.target).normalize();
    tween = { t: 0, fromT: controls.target.clone(), toT, fromP: camera.position.clone(), toP: toT.clone().addScaledVector(dir, 120) };
    controls.autoRotate = false;
    if (STATIC()) { controls.target.copy(tween.toT); camera.position.copy(tween.toP); tween = null; }
  }
  function overview() {
    if (!controls) return;
    const H = layout.H || 50;
    tween = { t: 0, fromT: controls.target.clone(), toT: new THREE.Vector3(0, H * .75, 0), fromP: camera.position.clone(),
              toP: new THREE.Vector3(1.6, .9, 1.8).normalize().multiplyScalar(130 + H * 1.9).add(new THREE.Vector3(0, H * .5, 0)) };
  }

  function themeColors() {
    const dark = document.body.dataset.theme === "dark";
    mat.uniforms.uInk.value.set(dark ? 0xeef3f1 : 0x1b1a17);
    mat.uniforms.uAcc.value.set(dark ? 0xffffff : 0xd6402a);
    mat.uniforms.uRoot.value.set(dark ? 0x8fa4b8 : 0x6b5a46);
    mat.uniforms.uLeaf.value.set(dark ? 0x9ff0d8 : 0x2f6b4f);
    mat.uniforms.uOpacity.value = dark ? .32 : .55;
    mat.blending = dark ? THREE.AdditiveBlending : THREE.NormalBlending;
    mat.needsUpdate = true;
  }
  async function init(container, projectClick) {
    el = container; onProject = projectClick;
    const [three, oc] = await Promise.all([import("three"), import("three/addons/controls/OrbitControls.js")]);
    THREE = three;
    renderer = new THREE.WebGLRenderer({ antialias: false, alpha: true, powerPreference: "high-performance" });
    const pr = Math.min(devicePixelRatio, 1.5);
    renderer.setPixelRatio(pr);
    el.appendChild(renderer.domElement);
    labelLayer = document.createElement("div"); labelLayer.className = "f-labels"; el.appendChild(labelLayer);
    scene = new THREE.Scene();
    camera = new THREE.PerspectiveCamera(42, 1, 1, 3000);
    camera.position.set(200, 130, 225);
    controls = new oc.OrbitControls(camera, renderer.domElement);
    controls.target.set(0, 50, 0); controls.enableDamping = true; controls.dampingFactor = .06;
    controls.autoRotate = true; controls.autoRotateSpeed = .3; controls.minDistance = 18; controls.maxDistance = 900;
    controls.addEventListener("start", () => { controls.autoRotate = false; tween = null; clearTimeout(init._t); });
    controls.addEventListener("end", () => { init._t = setTimeout(() => { controls.autoRotate = true; }, 12000); });
    renderer.domElement.addEventListener("dblclick", overview);
    geo = new THREE.BufferGeometry();
    A = { pos: new Float32Array(CAP * 3), t: new Float32Array(CAP), birth: new Float32Array(CAP), size: new Float32Array(CAP),
          kind: new Float32Array(CAP), group: new Float32Array(CAP), seed: new Float32Array(CAP) };
    const dyn = (arr, k) => new THREE.BufferAttribute(arr, k).setUsage(THREE.DynamicDrawUsage);
    geo.setAttribute("position", dyn(A.pos, 3)); geo.setAttribute("aT", dyn(A.t, 1)); geo.setAttribute("aBirth", dyn(A.birth, 1));
    geo.setAttribute("aSize", dyn(A.size, 1)); geo.setAttribute("aKind", dyn(A.kind, 1)); geo.setAttribute("aGroup", dyn(A.group, 1));
    geo.setAttribute("aSeed", dyn(A.seed, 1));
    geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 40, 0), 600);
    geo.setDrawRange(0, 0);
    mat = new THREE.ShaderMaterial({
      vertexShader: VERT, fragmentShader: FRAG, transparent: true, depthWrite: false,
      uniforms: { uTime: { value: 0 }, uGrow: { value: 1.6 }, uPR: { value: pr }, uActive: { value: activeGroups }, uOpacity: { value: .4 },
                  uInk: { value: new THREE.Color() }, uAcc: { value: new THREE.Color() }, uRoot: { value: new THREE.Color() }, uLeaf: { value: new THREE.Color() } },
    });
    themeColors();
    const pts = new THREE.Points(geo, mat); pts.frustumCulled = false; scene.add(pts);
    new ResizeObserver(resize).observe(el); resize();
    document.addEventListener("visibilitychange", () => { visible = !document.hidden; });
    new MutationObserver(themeColors).observe(document.body, { attributes: true, attributeFilter: ["data-theme"] });
    ready = true;
    loop();
  }
  function resize() {
    const w = el.clientWidth || 800, h = el.clientHeight || 600;
    renderer.setSize(w, h, false); renderer.domElement.style.width = w + "px"; renderer.domElement.style.height = h + "px";
    camera.aspect = w / h; camera.updateProjectionMatrix();
  }
  let lastLabel = 0;
  function loop() {
    requestAnimationFrame(loop);
    if (!visible) return;
    if (dirty && performance.now() - lastBuild > 350) {
      dirty = false; lastBuild = performance.now();
      const fresh = firstBuild;
      grow();
      if (fresh) { overview(); if (STATIC()) { tween.t = 1; controls.target.copy(tween.toT); camera.position.copy(tween.toP); tween = null; } }
    }
    if (tween) {
      tween.t = Math.min(1, tween.t + .025);
      const e = tween.t < .5 ? 2 * tween.t * tween.t : 1 - Math.pow(-2 * tween.t + 2, 2) / 2;
      controls.target.lerpVectors(tween.fromT, tween.toT, e); camera.position.lerpVectors(tween.fromP, tween.toP, e);
      if (tween.t >= 1) tween = null;
    }
    mat.uniforms.uTime.value = now();
    controls.update();
    renderer.render(scene, camera);
    const t = performance.now();
    if (t - lastLabel > 33) { placeLabels(); lastLabel = t; }
  }

  function update(projects, current, active) { data = { projects: Array.isArray(projects) ? projects : [], current, active: active || null }; dirty = true; }
  function setActiveOnly(active) { data.active = active; setActive(); }
  function zoomTo(dist) {     // test/automation helper: move the camera to a distance from the current target
    const dir = camera.position.clone().sub(controls.target).normalize();
    camera.position.copy(controls.target).addScaledVector(dir, dist);
  }
  return { init, update, setActiveOnly, focus, overview, zoomTo, stats: () => ({ particles: count }) };
})();
