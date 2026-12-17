/* FORGE 3D viewer: CAD parts (STL) and simulation result fields (FEA JSON). three.js, loaded on demand. */
const CAD3D = (() => {
  let libs = null;
  async function load() {
    if (!libs) libs = Promise.all([
      import("three"),
      import("three/addons/loaders/STLLoader.js"),
      import("three/addons/controls/OrbitControls.js"),
    ]).then(([THREE, { STLLoader }, { OrbitControls }]) => ({ THREE, STLLoader, OrbitControls }));
    return libs;
  }
  const css = name => getComputedStyle(document.body).getPropertyValue(name).trim();
  const dark = () => document.body.dataset.theme === "dark";

  // colour ramps: day = paper → ochre → vermilion → oxblood; night = indigo → teal → white
  const RAMPS = {
    light: ["#f2eee4", "#efd59a", "#e9a24e", "#d6402a", "#7a1a12"],
    dark: ["#141a3a", "#1f5c9e", "#3fb6c4", "#bff0e4", "#ffffff"],
  };
  function ramp(THREE, t) {
    const stops = RAMPS[dark() ? "dark" : "light"].map(c => new THREE.Color(c));
    const x = Math.min(Math.max(t, 0), 1) * (stops.length - 1), i = Math.min(Math.floor(x), stops.length - 2);
    return stops[i].clone().lerp(stops[i + 1], x - i);
  }
  function gradientCss() { return `linear-gradient(90deg, ${RAMPS[dark() ? "dark" : "light"].join(",")})`; }

  /* shared scene: centred on the floor, orbit controls, grid, lights */
  function stage(THREE, OrbitControls, el, geo, opts) {
    const w = el.clientWidth || 600, h = opts.height || Math.round(w * 0.62);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(devicePixelRatio); renderer.setSize(w, h);
    el.querySelector("canvas")?.remove(); el.querySelector(".cad-loading")?.remove();
    el.prepend(renderer.domElement);
    geo.computeBoundingBox();
    const box = geo.boundingBox, size = new THREE.Vector3(), center = new THREE.Vector3();
    box.getSize(size); box.getCenter(center);
    const shift = new THREE.Vector3(-center.x, -center.y, -box.min.z);
    geo.translate(shift.x, shift.y, shift.z);
    const R = Math.max(size.x, size.y, size.z) || 1;
    const scene = new THREE.Scene();
    const group = new THREE.Group(); group.rotation.x = -Math.PI / 2; scene.add(group);   // CAD Z-up → three Y-up
    scene.add(new THREE.HemisphereLight(0xffffff, 0xd9d2c3, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.3); sun.position.set(R, R * 2, R * 1.5); scene.add(sun);
    scene.add(new THREE.GridHelper(R * 3, 30, dark() ? 0x333333 : 0xc9c2b2, dark() ? 0x1a1a1a : 0xddd7ca));
    const cam = new THREE.PerspectiveCamera(35, w / h, R / 100, R * 50);
    cam.position.set(R * 1.6, R * 1.25, R * 1.9);
    const ctr = new OrbitControls(cam, renderer.domElement);
    ctr.target.set(0, size.z * 0.4, 0); ctr.enableDamping = true;
    ctr.autoRotate = opts.autoRotate !== false; ctr.autoRotateSpeed = 1.2;
    ctr.addEventListener("start", () => { ctr.autoRotate = false; });
    let alive = true;
    (function loop() { if (!alive || !el.isConnected) return; ctr.update(); renderer.render(scene, cam); requestAnimationFrame(loop); })();
    return { group, R, shift, dispose() { alive = false; renderer.dispose(); geo.dispose(); } };
  }

  async function mount(el, url, opts = {}) {
    const { THREE, STLLoader, OrbitControls } = await load();
    const geo = await new Promise((res, rej) => new STLLoader().load(url, res, undefined, rej));
    geo.computeVertexNormals();
    const s = stage(THREE, OrbitControls, el, geo, opts);
    const ink = new THREE.Color(css("--ink") || (dark() ? "#fff" : "#151515"));
    const solid = dark()
      ? new THREE.MeshBasicMaterial({ color: 0x000000, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
      : new THREE.MeshStandardMaterial({ color: 0xe9e3d6, roughness: .85, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
    s.group.add(new THREE.Mesh(geo, solid));
    s.group.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo, 25), new THREE.LineBasicMaterial({ color: dark() ? 0xffffff : ink })));
    return s;
  }

  /* FEA result field: per-vertex colours + legend + optional exaggerated deformation */
  async function mountField(el, url, opts = {}) {
    const { THREE, OrbitControls } = await load();
    const data = await (await fetch(url)).json();
    const geo = new THREE.BufferGeometry();
    const base = new Float32Array(data.positions);
    geo.setAttribute("position", new THREE.BufferAttribute(base.slice(), 3));
    geo.setIndex(data.indices);
    const span = (data.max - data.min) || 1;
    const col = new Float32Array(data.values.length * 3);
    data.values.forEach((v, i) => { const c = ramp(THREE, (v - data.min) / span); col.set([c.r, c.g, c.b], i * 3); });
    geo.setAttribute("color", new THREE.BufferAttribute(col, 3));
    geo.computeVertexNormals();
    const s = stage(THREE, OrbitControls, el, geo, opts);
    s.group.add(new THREE.Mesh(geo, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide })));
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geo, 30),
      new THREE.LineBasicMaterial({ color: dark() ? 0xffffff : 0x151515, transparent: true, opacity: dark() ? .5 : .35 }));
    s.group.add(edges);

    // legend + deformation toggle (HTML, under the canvas)
    const legend = document.createElement("div"); legend.className = "fea-legend";
    const f = v => Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toPrecision(3);
    legend.innerHTML = `<span>${f(data.min)}</span><i style="background:${gradientCss()}"></i><span>${f(data.max)} ${data.unit}</span>`;
    el.appendChild(legend);
    if (data.displacement) {
      const disp = new Float32Array(data.displacement);
      let dmax = 0; for (let i = 0; i < disp.length; i += 3) dmax = Math.max(dmax, Math.hypot(disp[i], disp[i + 1], disp[i + 2]));
      const scale = dmax > 0 ? 0.08 * s.R / dmax : 0;
      const btn = document.createElement("button"); btn.className = "btn fea-deform";
      btn.textContent = `SHOW DEFORMED ×${scale >= 10 ? Math.round(scale) : scale.toFixed(1)}`;
      let on = false;
      btn.onclick = () => {
        on = !on;
        const pos = geo.attributes.position;
        for (let i = 0; i < pos.count; i++)
          pos.setXYZ(i, base[i * 3] + s.shift.x + (on ? disp[i * 3] * scale : 0), base[i * 3 + 1] + s.shift.y + (on ? disp[i * 3 + 1] * scale : 0),
                     base[i * 3 + 2] + s.shift.z + (on ? disp[i * 3 + 2] * scale : 0));
        pos.needsUpdate = true; geo.computeVertexNormals();
        edges.geometry.dispose(); edges.geometry = new THREE.EdgesGeometry(geo, 30);
        btn.textContent = on ? "SHOW UNDEFORMED" : `SHOW DEFORMED ×${scale >= 10 ? Math.round(scale) : scale.toFixed(1)}`;
      };
      legend.appendChild(btn);
    }
    if (data.modes) {                                   // vibration modes: pick a mode, watch it oscillate
      const bar = document.createElement("div"); bar.className = "fea-modes";
      let disp = null, scale = 0.08 * s.R, anim = 0;
      const pos = geo.attributes.position, colA = geo.attributes.color;
      const show = i => {
        const md = data.modes[i];
        md.values.forEach((v, k) => { const c = ramp(THREE, v); colA.setXYZ(k, c.r, c.g, c.b); });
        colA.needsUpdate = true;
        disp = md.displacement;
        bar.querySelectorAll("button").forEach((b, k) => b.classList.toggle("on", k === i));
        if (!anim) tick();
      };
      const tick = () => {
        if (!el.isConnected) return;
        const w = Math.sin(performance.now() / 1000 * Math.PI * 1.6);
        for (let k = 0; k < pos.count; k++)
          pos.setXYZ(k, base[k * 3] + s.shift.x + disp[k * 3] * scale * w, base[k * 3 + 1] + s.shift.y + disp[k * 3 + 1] * scale * w,
                     base[k * 3 + 2] + s.shift.z + disp[k * 3 + 2] * scale * w);
        pos.needsUpdate = true;
        anim = requestAnimationFrame(tick);
      };
      data.modes.forEach((md, i) => {
        const b = document.createElement("button"); b.className = "btn";
        b.textContent = `MODE ${i + 1} · ${md.freq_hz >= 100 ? md.freq_hz.toFixed(0) : md.freq_hz.toFixed(1)} Hz`;
        b.onclick = () => show(i); bar.appendChild(b);
      });
      el.appendChild(bar);
      legend.querySelector(".fea-deform")?.remove();
      show(0);
    }
    return s;
  }
  return { mount, mountField, gradientCss };
})();
