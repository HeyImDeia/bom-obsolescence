/* Loading scene for a running assessment: a small isometric parts factory drawn with three.js.
   Six floor areas follow the run's six stages (normalize, dispatch, lookup, risk check,
   alternatives, write-back). No build step: vendor/three.min.js is loaded on first use.

   FactoryScene.load()        loads three.js once; resolves when it is ready.
   FactoryScene.mount(host)   draws into host and returns { update(state), destroy() },
                              or null when WebGL is not available.
   state: { stage, partsDone, partsTotal, flaggedCount } and, optionally, label, status and
   fraction for the text on top. Without a stage for a few seconds the camera tours the areas.
   Under prefers-reduced-motion the scene is drawn still and the camera cuts instead of gliding. */
(function () {
  "use strict";

  const AREAS = ["Normalize", "Dispatch", "Lookup", "Risk check", "Alternatives", "Write-back"];
  const SPACING = 16;       // world units between area centres, along +x
  const OUTLINE = 0.05;     // silhouette thickness in world units
  const VIEW = 9.2;         // world units of height shown on a wide host
  const MIN_DWELL = 3.0;    // seconds at an area before the camera moves on
  const TOUR_EVERY = 9;     // seconds per area while touring
  const STALE = 6;          // seconds without a stage before the tour starts
  const TAGS = ["EOL", "NRND", "PCN"];
  const CHIP_HALF = 0.125;  // half the height of a part, pins included

  const PALETTES = {
    light: {
      bg: "#eef2f6", pad: "#f8fafc", padLine: "#b8c3cf", grid: "#dbe2ea", decal: "#9aa8b7",
      light: "#fcfdfe", mid: "#c3cdd8", dark: "#6f7e8f", ink: "#18232e",
      accent: "#0b6bcb", warn: "#f29d1b", ok: "#38a868", shadow: "#1d2a37", shadowAlpha: 0.2,
    },
    dark: {
      bg: "#0d1117", pad: "#141a22", padLine: "#2e3843", grid: "#1b222b", decal: "#3b4754",
      light: "#d5dce4", mid: "#8a96a3", dark: "#4b5664", ink: "#030507",
      accent: "#4493f8", warn: "#f0a020", ok: "#3fb950", shadow: "#000000", shadowAlpha: 0.5,
    },
  };

  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const frac = (v) => v - Math.floor(v);
  const lerp = (a, b, x) => a + (b - a) * x;
  const smooth = (a, b, v) => { const x = clamp((v - a) / (b - a), 0, 1); return x * x * (3 - 2 * x); };
  const easeInOut = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
  const angleLerp = (a, b, x) => a + (Math.atan2(Math.sin(b - a), Math.cos(b - a))) * x;
  // A repeatable number in [0, 1) for a pair of integers, so loops replay the same "random" choices.
  function hash(a, b) {
    let h = Math.imul(a | 0, 374761393) + Math.imul(b | 0, 668265263);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  }
  // Whether the n-th part through the risk check is flagged, spreading flagged parts evenly at the given ratio.
  const isFlagged = (n, ratio) => Math.floor((n + 1) * ratio) > Math.floor(n * ratio);

  let loading = null;
  function load(src) {
    if (window.THREE) return Promise.resolve();
    if (!loading) {
      loading = new Promise((resolve, reject) => {
        const s = document.createElement("script");
        s.src = src || SCRIPT_BASE + "vendor/three.min.js";
        s.async = true;
        s.onload = () => (window.THREE ? resolve() : reject(new Error("three.js did not load.")));
        s.onerror = () => { loading = null; s.remove(); reject(new Error("three.js did not load.")); };
        document.head.appendChild(s);
      });
    }
    return loading;
  }
  // vendor/ sits next to this file, wherever the page is served from.
  const SCRIPT_BASE = (function () {
    const src = document.currentScript && document.currentScript.src;
    return src ? src.slice(0, src.lastIndexOf("/") + 1) : "";
  })();

  /* ---------- shared kit: materials, geometry cache, outlined solids ---------- */
  function makeKit(T, pal) {
    const disposables = [];
    const keep = (x) => { disposables.push(x); return x; };
    // Toon ramp: with the sun below, tops, fronts (+z) and sides (+x) each land on their own band.
    const tones = keep(new T.DataTexture(new Uint8Array([38, 38, 38, 102, 178, 255]), 6, 1, T.RedFormat));
    tones.minFilter = tones.magFilter = T.NearestFilter;
    tones.generateMipmaps = false;
    tones.needsUpdate = true;

    const roles = [];   // [material, palette key] pairs, recoloured on a theme change
    const toon = (key, extra) => {
      const m = keep(new T.MeshToonMaterial(Object.assign({ gradientMap: tones, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }, extra)));
      roles.push([m, key]);
      return m;
    };
    const basic = (key, extra) => {
      const m = keep(new T.MeshBasicMaterial(extra || {}));
      if (key) roles.push([m, key]);
      return m;
    };

    const blob = document.createElement("canvas");
    blob.width = blob.height = 64;
    const bctx = blob.getContext("2d");
    const grad = bctx.createRadialGradient(32, 32, 4, 32, 32, 31);
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(0.55, "rgba(255,255,255,0.7)");
    grad.addColorStop(1, "rgba(255,255,255,0)");
    bctx.fillStyle = grad;
    bctx.fillRect(0, 0, 64, 64);
    const blobTex = keep(new T.CanvasTexture(blob));

    const mat = {
      light: toon("light"), mid: toon("mid"), dark: toon("dark"), accent: toon("accent"),
      glow: basic("accent"), glowWarn: basic("warn"),
      outline: basic("ink", { side: T.BackSide }),
      edge: (function () { const m = keep(new T.LineBasicMaterial({ transparent: true, opacity: 0.9 })); roles.push([m, "ink"]); return m; })(),
      pad: basic("pad", { polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2 }),
      padLine: (function () { const m = keep(new T.LineBasicMaterial()); roles.push([m, "padLine"]); return m; })(),
      grid: (function () { const m = keep(new T.LineBasicMaterial({ depthWrite: false })); roles.push([m, "grid"]); return m; })(),
      shadow: basic("shadow", { map: blobTex, transparent: true, depthWrite: false }),
      beam: basic("accent", { transparent: true, opacity: 0.16, side: T.DoubleSide, depthWrite: false }),
    };
    const chipMat = {
      plain: toon("light", { vertexColors: true }),
      warn: toon("warn", { vertexColors: true }),
      ok: toon("ok", { vertexColors: true }),
    };

    const geos = new Map();
    const geo = (key, make) => { if (!geos.has(key)) geos.set(key, keep(make())); return geos.get(key); };
    const box = (w, h, d) => geo("b" + [w, h, d], () => new T.BoxGeometry(w, h, d));
    const rbox = (w, h, d, r) => geo("r" + [w, h, d, r], () => new T.RoundedBoxGeometry(w, h, d, 3, r));
    const cyl = (r, h, n, r2) => geo("c" + [r, h, n, r2], () => new T.CylinderGeometry(r, r2 == null ? r : r2, h, n || 16));
    const sphere = (r) => geo("s" + r, () => new T.SphereGeometry(r, 18, 12));
    const capsule = (r, len) => geo("p" + [r, len], () => new T.CapsuleGeometry(r, len, 4, 12));
    const torus = (r, tube) => geo("t" + [r, tube], () => new T.TorusGeometry(r, tube, 8, 32));

    // Crease lines on hard edges (rounded shapes have none), and the scale that makes the back-face
    // copy one OUTLINE thicker on every side.
    const edgeCache = new Map();
    const edgesOf = (g) => {
      if (!edgeCache.has(g)) {
        const e = new T.EdgesGeometry(g, 40);
        edgeCache.set(g, e.attributes.position.count ? keep(e) : (e.dispose(), null));
      }
      return edgeCache.get(g);
    };
    const scaleCache = new Map();
    const outlineScale = (g) => {
      if (!scaleCache.has(g)) {
        g.computeBoundingBox();
        const s = g.boundingBox.getSize(new T.Vector3());
        scaleCache.set(g, new T.Vector3((s.x + 2 * OUTLINE) / Math.max(s.x, 1e-3), (s.y + 2 * OUTLINE) / Math.max(s.y, 1e-3), (s.z + 2 * OUTLINE) / Math.max(s.z, 1e-3)));
      }
      return scaleCache.get(g);
    };
    function solid(g, m, opts) {
      const mesh = new T.Mesh(g, m);
      if (!opts || opts.outline !== false) {
        const o = new T.Mesh(g, mat.outline);
        o.scale.copy(outlineScale(g));
        mesh.add(o);
      }
      const e = (!opts || opts.edges !== false) && edgesOf(opts && opts.edgeGeo ? opts.edgeGeo : g);
      if (e) mesh.add(new T.LineSegments(e, mat.edge));
      return mesh;
    }
    function shadow(w, d) {
      const s = new T.Mesh(geo("plane", () => new T.PlaneGeometry(1, 1)), mat.shadow);
      s.rotation.x = -Math.PI / 2;
      s.scale.set(w, d, 1);
      s.position.y = 0.012;
      s.renderOrder = 1;
      return s;
    }

    // Canvas textures (floor numbers, signs, tags) repaint with the palette.
    const painters = [];
    function canvasTexture(w, h, paint) {
      const c = document.createElement("canvas");
      c.width = w; c.height = h;
      const tex = keep(new T.CanvasTexture(c));
      tex.colorSpace = T.SRGBColorSpace;
      tex.anisotropy = 4;
      const draw = (p) => { const ctx = c.getContext("2d"); ctx.clearRect(0, 0, w, h); paint(ctx, p, w, h); tex.needsUpdate = true; };
      painters.push(draw);
      draw(pal);
      return tex;
    }
    function decal(text, width, opts) {
      const tex = canvasTexture(512, 128, (ctx, p, w, h) => {
        ctx.fillStyle = p[(opts && opts.color) || "decal"];
        ctx.font = (opts && opts.font) || "700 88px 'JetBrains Mono', ui-monospace, monospace";
        ctx.textBaseline = "middle";
        ctx.textAlign = (opts && opts.align) || "left";
        ctx.fillText(text, ctx.textAlign === "center" ? w / 2 : 8, h / 2 + 4);
      });
      const m = keep(new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false }));
      const mesh = new T.Mesh(geo("plane", () => new T.PlaneGeometry(1, 1)), m);
      mesh.scale.set(width, width / 4, 1);
      mesh.renderOrder = 1;
      return mesh;
    }
    // Verdict tags over parts: amber for the at-risk states, green for Active.
    const tagMaterial = (text, key) => keep(new T.SpriteMaterial({
      map: canvasTexture(240, 88, (ctx, p, w, h) => {
        ctx.fillStyle = p[key];
        ctx.strokeStyle = p.ink;
        ctx.lineWidth = 6;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(4, 4, w - 8, h - 8, 14); else ctx.rect(4, 4, w - 8, h - 8);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = key === "ok" ? "#06200f" : "#1a1206";
        ctx.font = "800 46px 'JetBrains Mono', ui-monospace, monospace";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(text, w / 2, h / 2 + 3);
      }),
    }));
    const tagMats = TAGS.map((text) => tagMaterial(text, "warn"));
    const okTag = tagMaterial("Active", "ok");

    // A part: an IC body with pins (one merged mesh, pins darker through vertex colours) and an
    // accent label plate that appears once the part is normalised.
    const chipGeo = geo("chip", () => {
      const tint = (g, v) => { g.setAttribute("color", new T.BufferAttribute(new Float32Array(g.attributes.position.count * 3).fill(v), 3)); return g; };
      const pieces = [tint(new T.BoxGeometry(0.8, 0.24, 0.56), 1)];
      for (let i = 0; i < 4; i++) {
        for (const s of [-1, 1]) {
          const pin = new T.BoxGeometry(0.09, 0.05, 0.12);
          pin.translate(-0.27 + i * 0.18, -0.1, s * 0.32);
          pieces.push(tint(pin, 0.45));
        }
      }
      const merged = T.mergeGeometries(pieces);
      pieces.forEach((p) => p.dispose());
      return merged;
    });
    const chipBody = box(0.8, 0.24, 0.56);
    function chip(labelled) {
      const m = solid(chipGeo, chipMat.plain, { edgeGeo: chipBody });
      const label = new T.Mesh(box(0.46, 0.02, 0.3), mat.glow);
      label.position.y = 0.13;
      label.visible = !!labelled;
      m.add(label);
      m.userData.label = label;
      return m;
    }
    const tagMat = (n) => tagMats[n % TAGS.length];
    function tag(n) {
      const s = new T.Sprite(tagMats[n % TAGS.length]);
      s.scale.set(1.0, 0.37, 1);
      s.position.y = 0.62;
      s.visible = false;
      return s;
    }
    // tone: "plain", "warn" (at risk) or "ok" (active).
    function setTone(c, tone) { c.material = chipMat[tone] || chipMat.plain; }

    function applyPalette(p) {
      roles.forEach(([m, key]) => m.color.set(p[key]));
      mat.shadow.opacity = p.shadowAlpha;
      painters.forEach((draw) => draw(p));
    }
    applyPalette(pal);

    return {
      T, mat, geo, box, rbox, cyl, sphere, capsule, torus, solid, shadow, decal, chip, tag, tagMat, okTag, setTone, applyPalette,
      dispose() { disposables.forEach((d) => d.dispose()); },
    };
  }

  /* ---------- props shared by several areas ---------- */
  function makeBelt(K, length, width) {
    const T = K.T, g = new T.Group(), H = 0.62;
    const frame = K.solid(K.box(length, 0.26, width), K.mat.dark);
    frame.position.y = H - 0.13;
    g.add(frame);
    for (const s of [-1, 1]) {
      const rail = K.solid(K.box(length, 0.1, 0.08), K.mat.mid);
      rail.position.set(0, H + 0.03, s * (width / 2 + 0.04));
      g.add(rail);
      const roller = K.solid(K.cyl(0.14, width + 0.06, 14), K.mat.mid);
      roller.rotation.x = Math.PI / 2;
      roller.position.set(s * length / 2, H - 0.13, 0);
      g.add(roller);
      for (const sz of [-1, 1]) {
        const leg = K.solid(K.box(0.12, H - 0.26, 0.12), K.mat.mid);
        leg.position.set(s * (length / 2 - 0.35), (H - 0.26) / 2, sz * (width / 2 - 0.12));
        g.add(leg);
      }
    }
    g.add(K.shadow(length + 0.5, width + 0.7));
    const slats = [], n = Math.max(3, Math.round(length / 0.7));
    for (let i = 0; i < n; i++) {
      const s = new T.Mesh(K.box(0.07, 0.012, width * 0.86), K.mat.mid);
      s.position.y = H + 0.006;
      g.add(s);
      slats.push(s);
    }
    return {
      group: g,
      top: H + 0.012,
      update(t, speed) { slats.forEach((s, i) => { s.position.x = -length / 2 + 0.1 + frac(i / n + (t * speed) / length) * (length - 0.2); }); },
    };
  }

  function makeRobot(K) {
    const T = K.T, g = new T.Group();
    g.add(K.shadow(1.0, 0.9));
    const legs = [-1, 1].map((s) => {
      const hip = new T.Group();
      hip.position.set(s * 0.16, 0.36, 0);
      const leg = K.solid(K.capsule(0.09, 0.18), K.mat.mid);
      leg.position.y = -0.18;
      hip.add(leg);
      g.add(hip);
      return hip;
    });
    const body = new T.Group();
    body.position.y = 0.36;
    g.add(body);
    const torso = K.solid(K.rbox(0.66, 0.56, 0.52, 0.1), K.mat.light);
    torso.position.y = 0.3;
    body.add(torso);
    const chest = new T.Mesh(K.box(0.22, 0.07, 0.02), K.mat.glow);
    chest.position.set(0, 0.38, 0.265);
    body.add(chest);
    for (const s of [-1, 1]) {
      const arm = K.solid(K.capsule(0.07, 0.3), K.mat.mid);
      arm.rotation.x = 1.25;
      arm.position.set(s * 0.4, 0.3, 0.16);
      body.add(arm);
    }
    const head = new T.Group();
    head.position.y = 0.6;
    body.add(head);
    const skull = K.solid(K.rbox(0.52, 0.38, 0.44, 0.1), K.mat.light);
    skull.position.y = 0.2;
    head.add(skull);
    const visor = K.solid(K.box(0.4, 0.13, 0.04), K.mat.dark);
    visor.position.set(0, 0.22, 0.22);
    head.add(visor);
    const eye = new T.Mesh(K.box(0.3, 0.05, 0.02), K.mat.glow);
    eye.position.set(0, 0.22, 0.245);
    head.add(eye);
    const stalk = new T.Mesh(K.cyl(0.02, 0.18, 6), K.mat.dark);
    stalk.position.y = 0.47;
    head.add(stalk);
    const bulb = K.solid(K.sphere(0.065), K.mat.accent, { edges: false });
    bulb.position.y = 0.6;
    head.add(bulb);
    const carry = new T.Group();
    carry.position.set(0, 0.36, 0.48);
    body.add(carry);
    const held = K.chip(true);
    held.visible = false;
    carry.add(held);
    return { group: g, legs, body, head, bulb, held, heading: 0 };
  }

  // Place a robot for this frame: walking swings the legs and bobs the body.
  function poseRobot(K, r, x, z, face, moving, t, dt) {
    r.group.position.set(x, 0, z);
    r.heading = dt ? angleLerp(r.heading, face, Math.min(1, dt * 10)) : face;
    r.group.rotation.y = r.heading;
    const swing = moving ? Math.sin(t * 11) * 0.55 : 0;
    r.legs[0].rotation.x = swing;
    r.legs[1].rotation.x = -swing;
    r.body.position.y = 0.36 + (moving ? Math.abs(Math.sin(t * 11)) * 0.05 : Math.sin(t * 2.2) * 0.012);
  }
  const blink = (K, mesh, on) => { mesh.material = on ? K.mat.glow : K.mat.accent; };
  const at = (o, x, y, z) => { o.position.set(x, y, z); return o; };

  function makePad(K, index) {
    const T = K.T, g = new T.Group();
    const plane = K.geo("plane", () => new T.PlaneGeometry(1, 1));
    const pad = new T.Mesh(plane, K.mat.pad);
    pad.rotation.x = -Math.PI / 2;
    pad.scale.set(13.2, 10.4, 1);
    g.add(pad);
    const border = new T.LineSegments(K.geo("padEdges", () => new T.EdgesGeometry(new T.PlaneGeometry(13.2, 10.4))), K.mat.padLine);
    border.rotation.x = -Math.PI / 2;
    border.position.y = 0.004;
    g.add(border);
    const num = K.decal(String(index + 1).padStart(2, "0"), 3.4);
    num.rotation.x = -Math.PI / 2;
    num.position.set(-4.7, 0.006, 4.4);
    g.add(num);
    return g;
  }
  function floorLabel(K, text, x, z, width) {
    const d = K.decal(text, width || 3.2, { font: "600 64px 'Public Sans', system-ui, sans-serif", align: "center" });
    d.rotation.x = -Math.PI / 2;
    d.position.set(x, 0.006, z);
    return d;
  }

  /* ---------- 1. Normalize: messy parts in, lined up and labelled parts out ---------- */
  function areaNormalize(K) {
    const T = K.T, g = new T.Group();
    const belt = makeBelt(K, 9.6, 1.1);
    belt.group.position.x = 0.6;
    g.add(belt.group);
    const gateX = 0.9, startX = -3.9, endX = 5.0;

    const hopper = new T.Group();
    hopper.position.set(-4.5, 0, 0);
    g.add(hopper);
    hopper.add(K.shadow(2.4, 2.4));
    const bin = K.solid(K.box(1.8, 0.9, 1.8), K.mat.mid);
    bin.position.y = 1.4;
    hopper.add(bin);
    const mouth = new T.Mesh(K.box(1.5, 0.02, 1.5), K.mat.dark);
    mouth.position.y = 1.86;
    hopper.add(mouth);
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
      const leg = K.solid(K.box(0.14, 0.95, 0.14), K.mat.dark);
      leg.position.set(sx * 0.75, 0.475, sz * 0.78);
      hopper.add(leg);
    }
    const pile = [];
    for (let i = 0; i < 8; i++) {
      const c = K.chip(false);
      c.position.set((hash(i, 1) - 0.5) * 1.1, 1.95 + (i % 3) * 0.1, (hash(i, 2) - 0.5) * 1.1);
      c.rotation.set((hash(i, 3) - 0.5) * 1.2, hash(i, 4) * 6, (hash(i, 5) - 0.5) * 1.2);
      hopper.add(c);
      pile.push(c);
    }

    const gate = new T.Group();
    gate.position.x = gateX;
    g.add(gate);
    gate.add(K.shadow(1.2, 2.8));
    for (const s of [-1, 1]) {
      const pillar = K.solid(K.box(0.36, 1.7, 0.36), K.mat.light);
      pillar.position.set(0, 0.85, s * 0.9);
      gate.add(pillar);
    }
    const beam = K.solid(K.box(0.62, 0.46, 2.16), K.mat.light);
    beam.position.y = 1.9;
    gate.add(beam);
    const stripe = new T.Mesh(K.box(0.02, 0.12, 1.7), K.mat.glow);
    stripe.position.set(0.32, 1.9, 0);
    gate.add(stripe);
    const comb = K.solid(K.box(0.12, 0.34, 1.0), K.mat.dark);
    comb.position.y = 1.5;
    gate.add(comb);
    const lamp = K.solid(K.sphere(0.13), K.mat.accent, { edges: false });
    lamp.position.y = 2.25;
    gate.add(lamp);

    const parts = [];
    for (let i = 0; i < 7; i++) { const c = K.chip(false); g.add(c); parts.push(c); }

    return {
      group: g,
      update(t, dt, D) {
        const speed = 0.9, len = endX - startX;
        belt.update(t, speed);
        const n = D.known ? clamp(D.total, 2, 7) : 7;
        const left = D.total ? Math.ceil(8 * (1 - D.done / D.total)) : 8;
        pile.forEach((c, i) => { c.visible = i < Math.max(1, left); });
        let near = false;
        parts.forEach((c, i) => {
          c.visible = i < n;
          if (!c.visible) return;
          const run = (t * speed) / len + i / n;
          const cycle = Math.floor(run), x = startX + frac(run) * len;
          const mess = 1 - smooth(gateX - 1.1, gateX + 0.15, x);
          const wobble = Math.sin(t * 7 + i * 1.7) * 0.1 * mess;
          const drop = (1 - smooth(startX, startX + 0.5, x)) * 0.9;
          c.position.set(x, belt.top + CHIP_HALF + drop + mess * 0.04, (hash(cycle, i * 4) - 0.5) * 0.55 * mess);
          c.rotation.set((hash(cycle, i * 4 + 1) - 0.5) * 0.6 * mess, (hash(cycle, i * 4 + 2) - 0.5) * 2.6 * mess + wobble, (hash(cycle, i * 4 + 3) - 0.5) * 0.6 * mess);
          c.scale.setScalar(Math.max(0.001, 1 - smooth(endX - 0.45, endX, x)));
          c.userData.label.visible = x > gateX + 0.1;
          if (Math.abs(x - gateX) < 0.25) near = true;
        });
        blink(K, lamp, near);
      },
    };
  }

  /* ---------- 2. Dispatch: the orchestrator sends each part down its own lane ---------- */
  function areaDispatch(K) {
    const T = K.T, g = new T.Group();
    const ox = -1.3, period = 1.8;
    const belt = makeBelt(K, 4.2, 1.1);
    belt.group.position.x = -4.4;
    g.add(belt.group);
    const feed = [0, 1, 2].map(() => { const c = K.chip(true); g.add(c); return c; });

    const orch = new T.Group();
    orch.position.x = ox;
    g.add(orch);
    orch.add(K.shadow(2.8, 2.8));
    const base = K.solid(K.cyl(1.15, 0.36, 24), K.mat.mid);
    base.position.y = 0.18;
    orch.add(base);
    const body = K.solid(K.cyl(0.9, 1.0, 24), K.mat.light);
    body.position.y = 0.86;
    orch.add(body);
    const band = new T.Mesh(K.cyl(0.915, 0.12, 24), K.mat.glow);
    band.position.y = 0.98;
    orch.add(band);
    const head = new T.Group();
    head.position.y = 1.36;
    orch.add(head);
    const dome = K.solid(K.geo("dome", () => new T.SphereGeometry(0.72, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2)), K.mat.light, { edges: false });
    head.add(dome);
    const nozzle = K.solid(K.box(0.62, 0.3, 0.34), K.mat.mid);
    nozzle.position.set(0.72, 0.22, 0);
    head.add(nozzle);
    const tip = new T.Mesh(K.box(0.03, 0.18, 0.22), K.mat.glow);
    tip.position.set(1.04, 0.22, 0);
    head.add(tip);
    const beacon = K.solid(K.sphere(0.12), K.mat.accent, { edges: false });
    beacon.position.y = 0.78;
    head.add(beacon);

    const lanes = [], robots = [];
    for (let k = 0; k < 4; k++) {
      const lane = K.solid(K.box(1, 0.04, 0.5), K.mat.mid, { outline: false });
      lane.position.y = 0.02;
      g.add(lane);
      lanes.push(lane);
      const r = makeRobot(K);
      g.add(r.group);
      robots.push(r);
    }
    const flying = K.chip(true);
    g.add(flying);

    let laneCount = 0;
    const spots = [];
    function layout(n) {
      laneCount = n;
      spots.length = 0;
      for (let k = 0; k < 4; k++) {
        const on = k < n, z = (k - (n - 1) / 2) * 2.1, x = 4.6;
        lanes[k].visible = robots[k].group.visible = on;
        if (!on) continue;
        spots.push({ x, z });
        const sx = ox + 1.0, sz = z * 0.18, dx = x - 0.5 - sx, dz = z - sz;
        const len = Math.hypot(dx, dz);
        lanes[k].scale.set(len, 1, 1);
        lanes[k].position.set(sx + dx / 2, 0.02, sz + dz / 2);
        lanes[k].rotation.y = Math.atan2(-dz, dx);
      }
    }
    const aim = (k) => Math.atan2(-spots[k].z, spots[k].x - ox);

    const tipWorld = new T.Vector3();
    return {
      group: g,
      update(t, dt, D) {
        const n = D.total ? clamp(D.total, 1, 4) : 4;
        if (n !== laneCount) layout(n);
        belt.update(t, 1.2 / period);
        const beat = t / period, k = Math.floor(beat), phi = frac(beat);
        feed.forEach((c, j) => {
          const x = -2.45 - (j + 1 - phi) * 1.2;
          c.position.set(x, belt.top + CHIP_HALF, 0);
          c.rotation.set(0, 0, 0);
          c.scale.setScalar(Math.max(0.001, smooth(-6.4, -6.0, x) * (1 - smooth(-2.9, -2.45, x))));
        });
        const lane = ((k % n) + n) % n, prev = (((k - 1) % n) + n) % n;
        head.rotation.y = angleLerp(aim(prev), aim(lane), easeInOut(smooth(0, 0.3, phi)));
        blink(K, beacon, phi > 0.3 && phi < 0.45);
        // The part leaves the nozzle, hops down the lane and lands in the robot's hands.
        head.updateWorldMatrix(true, false);
        tipWorld.set(1.15, 0.22, 0).applyMatrix4(head.matrixWorld);
        g.worldToLocal(tipWorld);
        const r = robots[lane], s = spots[lane];
        const hx = s.x - 0.48, hy = 0.72, hz = s.z;
        const hop = easeInOut(smooth(0.38, 0.86, phi));
        flying.visible = phi > 0.3 && phi < 0.9;
        flying.scale.setScalar(Math.max(0.001, smooth(0.3, 0.38, phi) * (1 - smooth(0.86, 0.9, phi))));
        flying.position.set(lerp(tipWorld.x, hx, hop), lerp(tipWorld.y, hy, hop) + Math.sin(Math.PI * hop) * 1.1, lerp(tipWorld.z, hz, hop));
        flying.rotation.set(0, hop * Math.PI * 2, 0);
        robots.forEach((rb, j) => {
          if (j >= n) return;
          const got = j === lane && phi > 0.86;
          rb.held.visible = got;
          poseRobot(K, rb, spots[j].x, spots[j].z, -Math.PI / 2, false, t + j, dt);
          rb.head.rotation.x = got ? Math.sin(smooth(0.86, 1, phi) * Math.PI) * 0.3 : 0;
          blink(K, rb.bulb, got);
        });
        if (r) r.group.position.y = phi > 0.86 ? Math.sin(smooth(0.86, 1, phi) * Math.PI) * 0.08 : 0;
      },
    };
  }

  /* ---------- 3. Lookup: robots check parts at the datasheet terminal, or search the web ---------- */
  function areaLookup(K) {
    const T = K.T, g = new T.Group(), period = 9;

    const inbox = K.solid(K.box(1.1, 0.7, 1.8), K.mat.mid);
    inbox.position.set(-4.4, 0.35, 0);
    g.add(inbox);
    g.add(at(K.shadow(1.6, 2.3), -4.4, 0.012, 0));
    const waiting = [0, 1].map((i) => { const c = K.chip(true); c.position.set(-4.4, 0.7 + CHIP_HALF, -0.4 + i * 0.8); g.add(c); return c; });

    const outbox = K.solid(K.box(1.1, 0.5, 1.8), K.mat.mid);
    outbox.position.set(4.6, 0.25, 0);
    g.add(outbox);
    g.add(at(K.shadow(1.6, 2.3), 4.6, 0.012, 0));
    const done = [];
    for (let i = 0; i < 6; i++) {
      const c = K.chip(true);
      c.position.set(4.6 + (i % 2 ? 0.2 : -0.2), 0.5 + CHIP_HALF + Math.floor(i / 2) * 0.26, i % 2 ? 0.35 : -0.35);
      c.rotation.y = Math.PI / 2;
      g.add(c);
      done.push(c);
    }

    // Datasheet terminal, screen facing the camera.
    const term = new T.Group();
    term.position.set(0.4, 0, -2.9);
    g.add(term);
    term.add(K.shadow(2.4, 1.4));
    const desk = K.solid(K.box(1.9, 0.8, 0.9), K.mat.mid);
    desk.position.y = 0.4;
    term.add(desk);
    const monitor = new T.Group();
    monitor.position.set(0, 1.4, 0);
    monitor.rotation.x = -0.12;
    term.add(monitor);
    const frame = K.solid(K.box(1.6, 1.05, 0.14), K.mat.light);
    monitor.add(frame);
    const screen = new T.Mesh(K.box(1.34, 0.8, 0.02), K.mat.dark);
    screen.position.z = 0.075;
    monitor.add(screen);
    [0.22, 0.08, -0.06, -0.2].forEach((y, i) => {
      const line = new T.Mesh(K.box(i === 0 ? 0.7 : 1.0 - i * 0.12, 0.05, 0.01), K.mat.mid);
      line.position.set(-0.1 - i * 0.03, y, 0.09);
      monitor.add(line);
    });
    const scan = new T.Mesh(K.box(1.3, 0.04, 0.012), K.mat.glow);
    scan.position.z = 0.095;
    monitor.add(scan);
    const termLamp = K.solid(K.sphere(0.12), K.mat.dark, { edges: false });
    termLamp.position.set(0.62, 0.68, 0);
    monitor.add(termLamp);
    for (let i = 0; i < 3; i++) {
      const sheet = K.solid(K.box(0.5, 0.04, 0.66), K.mat.light);
      sheet.position.set(-1.35, 0.1 + i * 0.07, 0.1);
      sheet.rotation.y = (hash(i, 9) - 0.5) * 0.4;
      term.add(sheet);
    }
    g.add(floorLabel(K, "datasheets", 0.4, -1.95, 2.6));

    // Web search station: a globe on a pedestal.
    const web = new T.Group();
    web.position.set(0.4, 0, 3.1);
    g.add(web);
    web.add(K.shadow(1.6, 1.6));
    const ped = K.solid(K.cyl(0.42, 0.9, 16, 0.55), K.mat.mid);
    ped.position.y = 0.45;
    web.add(ped);
    const globe = new T.Group();
    globe.position.y = 1.5;
    globe.rotation.z = 0.35;
    web.add(globe);
    globe.add(K.solid(K.sphere(0.56), K.mat.light));
    const meridian = K.solid(K.torus(0.58, 0.03), K.mat.dark, { outline: false, edges: false });
    meridian.rotation.y = Math.PI / 2;
    globe.add(meridian);
    const equator = K.solid(K.torus(0.58, 0.03), K.mat.dark, { outline: false, edges: false });
    equator.rotation.x = Math.PI / 2;
    globe.add(equator);
    const webLamp = K.solid(K.sphere(0.1), K.mat.dark, { edges: false });
    webLamp.position.set(0, 0.92, 0);
    web.add(webLamp);
    g.add(floorLabel(K, "web search", 0.4, 4.45, 2.6));

    const spots = {
      in: [{ x: -3.35, z: -0.55, face: -Math.PI / 2 }, { x: -3.35, z: 0.55, face: -Math.PI / 2 }],
      term: { x: 0.4, z: -1.75, face: Math.PI },
      web: { x: 0.4, z: 2.0, face: 0 },
      out: [{ x: 3.55, z: -0.55, face: Math.PI / 2 }, { x: 3.55, z: 0.55, face: Math.PI / 2 }],
    };
    // [start, place, action] — the robot walks between consecutive places.
    const FOUND = [[0, "in", "pick"], [0.08, "in"], [0.22, "term", "scan"], [0.42, "term"], [0.6, "out", "drop"], [0.66, "out"], [0.9, "in"], [1, "in"]];
    const MISSED = [[0, "in", "pick"], [0.06, "in"], [0.18, "term", "scan"], [0.32, "term"], [0.44, "web", "web"], [0.58, "web"], [0.7, "out", "drop"], [0.75, "out"], [0.95, "in"], [1, "in"]];

    const robots = [0, 1].map(() => { const r = makeRobot(K); g.add(r.group); return r; });
    const where = (name, i) => (Array.isArray(spots[name]) ? spots[name][i] : spots[name]);

    return {
      group: g,
      update(t, dt, D) {
        const count = D.total === 1 ? 1 : 2;
        let scanning = false, searching = false, found = false;
        robots.forEach((r, i) => {
          r.group.visible = i < count;
          if (i >= count) return;
          const clock = t / period + i * 0.5, cycle = Math.floor(clock), u = frac(clock);
          const missed = hash(cycle, i + 11) < 0.35;
          const keys = missed ? MISSED : FOUND;
          let k = 0;
          while (k < keys.length - 2 && u >= keys[k + 1][0]) k++;
          const a = where(keys[k][1], i), b = where(keys[k + 1][1], i);
          const w = easeInOut(clamp((u - keys[k][0]) / (keys[k + 1][0] - keys[k][0]), 0, 1));
          const moving = a !== b;
          const face = moving ? Math.atan2(b.x - a.x, b.z - a.z) : a.face;
          poseRobot(K, r, lerp(a.x, b.x, w), lerp(a.z, b.z, w), face, moving, t, dt);
          const dropAt = missed ? 0.7 : 0.6;
          r.held.visible = u > 0.03 && u < dropAt + 0.02;
          if (keys[k][1] === "term" && !moving) { scanning = true; found = found || (!missed && u > 0.34); }
          if (keys[k][1] === "web" && !moving) searching = true;
          blink(K, r.bulb, !moving && (keys[k][1] === "term" || keys[k][1] === "web"));
        });
        scan.visible = scanning;
        if (scanning) scan.position.y = Math.sin(t * 5) * 0.34;
        termLamp.material = found ? K.mat.glow : K.mat.dark;
        webLamp.material = searching ? K.mat.glow : K.mat.dark;
        globe.rotation.y += dt * (searching ? 3.2 : 0.35);
        const left = D.total ? D.total - D.done : 2;
        waiting.forEach((c, i) => { c.visible = i < left; });
        const shown = D.total ? Math.min(6, D.done) : Math.floor(frac(t / 40) * 7);
        done.forEach((c, i) => { c.visible = i < shown; });
      },
    };
  }

  /* ---------- 4. Risk check: one part at a time gets a verdict, then goes to its tray ---------- */
  // Each part stops under the scanner and gets a tag: EOL, NRND or PCN in amber, or Active in green.
  // Active parts roll off the end into the active tray; at-risk parts are pushed sideways into theirs.
  function areaRisk(K) {
    const T = K.T, g = new T.Group(), period = 3.6, LEG = 3.0, MOVE = 0.6;
    const startX = -5.0, scanX = -2.0, pushX = 1.0, endX = 2.2;
    const belt = makeBelt(K, 7.8, 1.1);
    belt.group.position.x = -1.7;
    g.add(belt.group);

    const arch = new T.Group();
    arch.position.x = scanX;
    g.add(arch);
    arch.add(K.shadow(1.2, 2.8));
    for (const s of [-1, 1]) {
      const pillar = K.solid(K.box(0.4, 1.8, 0.4), K.mat.light);
      pillar.position.set(0, 0.9, s * 0.92);
      arch.add(pillar);
    }
    const top = K.solid(K.box(0.7, 0.4, 2.24), K.mat.light);
    top.position.y = 2.0;
    arch.add(top);
    const beam = new T.Mesh(K.geo("plane", () => new T.PlaneGeometry(1, 1)), K.mat.beam);
    beam.rotation.y = Math.PI / 2;
    beam.scale.set(1.44, 1.1, 1);
    beam.position.y = 1.25;
    beam.renderOrder = 2;
    arch.add(beam);
    const sweep = new T.Mesh(K.box(0.06, 0.04, 1.44), K.mat.glow);
    arch.add(sweep);
    const lamp = K.solid(K.sphere(0.13), K.mat.accent, { edges: false });
    lamp.position.y = 2.33;
    arch.add(lamp);

    // Pusher on the far rail at pushX: its ram sweeps at-risk parts off the belt towards the camera.
    const pusher = new T.Group();
    pusher.position.set(pushX, belt.top + 0.16, -1.1);
    g.add(pusher);
    const housing = K.solid(K.box(0.7, 0.44, 0.5), K.mat.dark);
    pusher.add(housing);
    const ram = new T.Group();
    pusher.add(ram);
    const rod = K.solid(K.cyl(0.06, 0.6, 10), K.mat.mid, { outline: false });
    rod.rotation.x = Math.PI / 2;
    rod.position.z = 0.3;
    ram.add(rod);
    const plate = K.solid(K.box(0.66, 0.3, 0.08), K.mat.light);
    plate.position.z = 0.62;
    ram.add(plate);
    const pusherLeg = K.solid(K.box(0.16, belt.top + 0.1, 0.16), K.mat.mid);
    pusherLeg.position.set(pushX, (belt.top + 0.1) / 2, -1.1);
    g.add(pusherLeg);

    // Trays, with the parts already sorted stacked 2 x 2 per layer.
    const trays = { ok: { x: 3.7, z: 0 }, warn: { x: pushX, z: 2.6 } };
    const TRAY_TOP = 0.36, SCALE = 0.85, LAYER = 0.22;
    const stacks = {};
    for (const key of ["ok", "warn"]) {
      const p = trays[key];
      const tray = K.solid(K.box(2.0, TRAY_TOP, 1.9), K.mat.mid);
      tray.position.set(p.x, TRAY_TOP / 2, p.z);
      g.add(tray);
      g.add(at(K.shadow(2.4, 2.3), p.x, 0.012, p.z));
      stacks[key] = [];
      for (let i = 0; i < 8; i++) {
        const c = K.chip(true);
        c.scale.setScalar(SCALE);
        c.position.set(p.x + (i % 2 ? 0.42 : -0.42), TRAY_TOP + CHIP_HALF * SCALE + Math.floor(i / 4) * LAYER, p.z + (i % 4 < 2 ? -0.4 : 0.4));
        K.setTone(c, key);
        g.add(c);
        stacks[key].push(c);
      }
    }
    g.add(floorLabel(K, "active", trays.ok.x, 1.5, 2.4));
    g.add(floorLabel(K, "at risk", trays.warn.x, 4.05, 2.4));

    // Three parts are on screen at once: one arriving, one at the pusher, one leaving.
    const parts = [0, 1, 2].map((i) => {
      const c = K.chip(true), s = K.tag(i);
      c.add(s);
      c.userData.tag = s;
      g.add(c);
      return c;
    });
    // Belt travel: LEG units during the first MOVE of each beat, then a stop for the scan.
    const legEase = (f) => easeInOut(Math.min(1, f / MOVE));

    const DEMO = [["warn", 0], ["warn", 1], ["ok", -1]];   // EOL, NRND, Active, in turn
    function verdict(n, D) {
      if (!D.known) return DEMO[n % DEMO.length];
      if (!isFlagged(n, D.ratio)) return ["ok", -1];
      return ["warn", Math.floor(n * D.ratio) % TAGS.length];
    }

    return {
      group: g,
      update(t, dt, D) {
        const beat = t / period, k = Math.floor(beat), f = frac(beat);
        belt.update(LEG * (k + legEase(f)), 1);
        let scanning = false, pushing = 0;
        parts.forEach((c, j) => {
          const n = k - j, age = j + f;   // age 0..3 in beats
          if (n < 0) { c.visible = false; return; }
          const [tone, tagIndex] = verdict(n, D);
          const decided = age >= 0.85;
          c.visible = true;
          c.rotation.set(0, 0, 0);
          c.scale.setScalar(1);
          K.setTone(c, decided ? tone : "plain");
          c.userData.tag.visible = decided;
          c.userData.tag.material = tone === "ok" ? K.okTag : K.tagMat(Math.max(0, tagIndex));
          let x = startX, y = belt.top + CHIP_HALF, z = 0;
          if (age < 1) {
            x = lerp(startX, scanX, legEase(age));
            c.scale.setScalar(Math.max(0.001, smooth(0, 0.12, age)));
            if (age >= MOVE) scanning = true;
          } else if (age < 2) {
            x = lerp(scanX, pushX, legEase(age - 1));
            if (tone === "warn" && age >= 1.62) {
              // Pushed off the side into the at-risk tray while the belt is stopped.
              const w = smooth(1.66, 1.9, age);
              pushing = Math.max(pushing, smooth(1.6, 1.75, age) * (1 - smooth(1.85, 1.98, age)));
              z = lerp(0, trays.warn.z, w);
              y = lerp(belt.top, TRAY_TOP + LAYER * 2, w) + CHIP_HALF + Math.sin(Math.PI * w) * 0.25;
              c.scale.setScalar(Math.max(0.001, 1 - smooth(1.9, 2.0, age)));
              c.userData.tag.visible = age < 1.9;
            }
          } else if (tone === "ok") {
            // Carried on to the end of the belt, then dropped into the active tray.
            const w = legEase(age - 2), travel = pushX + (trays.ok.x - pushX) * w;
            x = travel;
            if (travel > endX) {
              const d = (travel - endX) / (trays.ok.x - endX);
              y = lerp(belt.top, TRAY_TOP + LAYER * 2, d * d) + CHIP_HALF;
            }
            c.scale.setScalar(Math.max(0.001, 1 - smooth(2.7, 2.85, age)));
            c.userData.tag.visible = age < 2.7;
          } else {
            c.visible = false;
          }
          c.position.set(x, y, z);
        });
        ram.position.z = pushing * 0.75;
        K.mat.beam.opacity = scanning ? 0.34 : 0.12;
        blink(K, lamp, scanning);
        sweep.visible = scanning;
        sweep.position.y = 0.75 + (Math.sin(t * 5) * 0.5 + 0.5) * 1.0;
        const demo = frac(t / 40);
        const warnShown = D.known ? Math.min(8, D.flagged) : Math.floor(demo * 6);
        const okShown = D.known ? Math.min(8, Math.max(0, D.done - D.flagged)) : Math.floor(demo * 4);
        stacks.warn.forEach((c, i) => { c.visible = i < warnShown; });
        stacks.ok.forEach((c, i) => { c.visible = i < okShown; });
      },
    };
  }

  /* ---------- 5. Alternatives: the arm scraps each flagged part and puts a replacement in its place ---------- */
  function areaAlternatives(K) {
    const T = K.T, g = new T.Group(), period = 7;
    const L1 = 1.85, L2 = 1.65, SHOULDER = 1.0, GRIP = 0.42;
    const baseX = 0.2, SLOT_X = 2.7, SUPPLY = { x: -2.4, z: 0 }, BIN = { x: -0.7, z: 2.45 };

    const arm = new T.Group();
    arm.position.x = baseX;
    g.add(arm);
    arm.add(K.shadow(2.0, 2.0));
    const plinth = K.solid(K.cyl(0.75, 0.42, 20, 0.85), K.mat.mid);
    plinth.position.y = 0.21;
    arm.add(plinth);
    const yaw = new T.Group();
    yaw.position.y = 0.42;
    arm.add(yaw);
    const turret = K.solid(K.cyl(0.55, 0.3, 20), K.mat.light);
    turret.position.y = 0.15;
    yaw.add(turret);
    const shoulder = new T.Group();
    shoulder.position.y = SHOULDER - 0.42;
    yaw.add(shoulder);
    shoulder.add(K.solid(K.sphere(0.26), K.mat.dark, { edges: false }));
    const upper = K.solid(K.rbox(0.3, L1, 0.3, 0.1), K.mat.light);
    upper.position.y = L1 / 2;
    shoulder.add(upper);
    const elbow = new T.Group();
    elbow.position.y = L1;
    shoulder.add(elbow);
    elbow.add(K.solid(K.sphere(0.21), K.mat.dark, { edges: false }));
    const fore = K.solid(K.rbox(0.24, L2, 0.24, 0.08), K.mat.light);
    fore.position.y = L2 / 2;
    elbow.add(fore);
    const wrist = new T.Group();
    wrist.position.y = L2;
    elbow.add(wrist);
    wrist.add(K.solid(K.cyl(0.16, 0.16, 12), K.mat.accent));
    const palm = K.solid(K.box(0.5, 0.08, 0.3), K.mat.dark);
    palm.position.y = 0.12;
    wrist.add(palm);
    const fingers = [-1, 1].map((s) => {
      const f = K.solid(K.box(0.07, 0.24, 0.22), K.mat.mid);
      f.position.set(s * 0.22, 0.26, 0);
      wrist.add(f);
      return f;
    });
    const grip = new T.Group();
    grip.position.y = GRIP;
    wrist.add(grip);

    // Supply of replacements (green: known to be active) behind the arm.
    const supply = K.solid(K.box(1.1, 0.8, 1.5), K.mat.mid);
    supply.position.set(SUPPLY.x, 0.4, SUPPLY.z);
    g.add(supply);
    g.add(at(K.shadow(1.6, 2.0), SUPPLY.x, 0.012, SUPPLY.z));
    [-0.45, 0.45].forEach((z) => { const c = K.chip(true); K.setTone(c, "ok"); c.position.set(SUPPLY.x, 0.8 + CHIP_HALF, z); g.add(c); });
    const next = K.chip(true);
    K.setTone(next, "ok");
    next.position.set(SUPPLY.x, 0.8 + CHIP_HALF + 0.26, SUPPLY.z);
    g.add(next);
    g.add(floorLabel(K, "replacements", SUPPLY.x, -1.4, 2.4));

    // Scrap bin in front of the arm.
    const bin = new T.Group();
    bin.position.set(BIN.x, 0, BIN.z);
    g.add(bin);
    bin.add(K.shadow(1.4, 1.4));
    const can = K.solid(K.cyl(0.55, 0.9, 20, 0.46), K.mat.mid);
    can.position.y = 0.45;
    bin.add(can);
    const rim = K.solid(K.cyl(0.6, 0.08, 20), K.mat.dark);
    rim.position.y = 0.9;
    bin.add(rim);
    const hole = new T.Mesh(K.cyl(0.47, 0.02, 20), K.mat.dark);
    hole.position.y = 0.945;
    bin.add(hole);
    g.add(floorLabel(K, "scrap", BIN.x, BIN.z + 1.1, 1.6));

    const tray = K.solid(K.box(1.3, 0.5, 5.2), K.mat.light);
    tray.position.set(SLOT_X, 0.25, 0);
    g.add(tray);
    const trayShadow = at(K.shadow(1.7, 5.6), SLOT_X, 0.012, 0);
    g.add(trayShadow);
    const slots = [];
    for (let i = 0; i < 5; i++) {
      const bad = K.chip(true), s = K.tag(i);
      K.setTone(bad, "warn");
      bad.add(s);
      s.visible = true;
      g.add(bad);
      const good = K.chip(true);
      K.setTone(good, "ok");
      g.add(good);
      slots.push({ bad, good, tag: i % TAGS.length });
    }
    const scrapped = K.chip(true), scrappedTag = K.tag(0);
    K.setTone(scrapped, "warn");
    scrapped.add(scrappedTag);
    scrappedTag.visible = true;
    g.add(scrapped);
    const carried = K.chip(true);
    K.setTone(carried, "ok");
    g.add(carried);

    // Two-link inverse kinematics in the arm's vertical plane; the gripper always points down.
    function reach(yawAngle, r, y, open) {
      yaw.rotation.y = yawAngle;
      const wy = y + GRIP - SHOULDER;
      const d = clamp(Math.hypot(r, wy), Math.abs(L1 - L2) + 0.05, L1 + L2 - 0.02);
      const toTarget = Math.atan2(r, wy);
      const inner = Math.acos(clamp((L1 * L1 + d * d - L2 * L2) / (2 * L1 * d), -1, 1));
      const bend = Math.PI - Math.acos(clamp((L1 * L1 + L2 * L2 - d * d) / (2 * L1 * L2), -1, 1));
      const a1 = toTarget - inner;
      shoulder.rotation.z = -a1;
      elbow.rotation.z = -bend;
      wrist.rotation.z = -(Math.PI - a1 - bend);
      fingers[0].position.x = -(0.14 + open * 0.1);
      fingers[1].position.x = 0.14 + open * 0.1;
    }
    const polar = (x, z) => ({ yaw: Math.atan2(-z, x - baseX), r: Math.hypot(x - baseX, z) });
    const pose = (p, y, open) => ({ yaw: p.yaw, r: p.r, y, open });
    const lerpPose = (a, b, w) => ({ yaw: angleLerp(a.yaw, b.yaw, w), r: lerp(a.r, b.r, w), y: lerp(a.y, b.y, w), open: lerp(a.open, b.open, w) });
    const slotZ = (i, n) => (i - (n - 1) / 2) * 1.0;
    const LOW_SLOT = 0.5 + CHIP_HALF * 2, LOW_PICK = 0.8 + 0.26 + CHIP_HALF * 2, HIGH = 1.75;
    // [phase, pose]: to the flagged part, grip, over the bin, let go, to the supply, grip, back to the slot, let go.
    const KEYS = [[0, "rest"], [0.1, "overSlot"], [0.15, "atSlot"], [0.19, "gripSlot"], [0.26, "liftSlot"], [0.4, "overBin"], [0.44, "dropBin"],
      [0.48, "upBin"], [0.62, "overPick"], [0.67, "atPick"], [0.71, "gripPick"], [0.77, "liftPick"], [0.9, "overSlot2"], [0.94, "atSlot2"], [0.97, "let"], [1, "up"]];

    const gripWorld = new T.Vector3();
    const toGrip = (c, yawAngle) => {
      grip.updateWorldMatrix(true, false);
      gripWorld.setFromMatrixPosition(grip.matrixWorld);
      g.worldToLocal(gripWorld);
      c.position.set(gripWorld.x, gripWorld.y - CHIP_HALF - 0.02, gripWorld.z);
      c.rotation.set(0, yawAngle, 0);
    };
    let count = -1;
    return {
      group: g,
      update(t, dt, D) {
        const n = D.known ? Math.min(5, D.flagged) : 4;
        if (n !== count) {
          count = n;
          tray.scale.z = Math.max(1, n) * 0.2 + 0.16;
          trayShadow.scale.y = tray.scale.z * 5.2 + 0.5;
          slots.forEach((s, i) => {
            s.bad.position.set(SLOT_X, 0.5 + CHIP_HALF, slotZ(i, n));
            s.good.position.set(SLOT_X, 0.5 + CHIP_HALF, slotZ(i, n));
            s.bad.rotation.y = s.good.rotation.y = polar(SLOT_X, slotZ(i, n)).yaw;
          });
        }
        if (!n) {
          reach(Math.sin(t * 0.6) * 0.4, 1.8, 1.7, 1);
          carried.visible = scrapped.visible = false;
          slots.forEach((s) => { s.bad.visible = s.good.visible = false; });
          return;
        }
        const beat = t / period, k = Math.floor(beat), phi = frac(beat), slot = ((k % n) + n) % n;
        const prevSlot = (((k - 1) % n) + n) % n;
        const here = polar(SLOT_X, slotZ(slot, n)), pick = polar(SUPPLY.x, SUPPLY.z), binAt = polar(BIN.x, BIN.z);
        const P = {
          rest: pose(polar(SLOT_X, slotZ(prevSlot, n)), HIGH, 1),
          overSlot: pose(here, HIGH, 1), atSlot: pose(here, LOW_SLOT, 1), gripSlot: pose(here, LOW_SLOT, 0), liftSlot: pose(here, HIGH, 0),
          overBin: pose(binAt, 1.6, 0), dropBin: pose(binAt, 1.4, 1), upBin: pose(binAt, 1.7, 1),
          overPick: pose(pick, HIGH, 1), atPick: pose(pick, LOW_PICK, 1), gripPick: pose(pick, LOW_PICK, 0), liftPick: pose(pick, HIGH, 0),
          overSlot2: pose(here, HIGH, 0), atSlot2: pose(here, LOW_SLOT, 0), let: pose(here, LOW_SLOT, 1), up: pose(here, HIGH, 1),
        };
        let j = 0;
        while (j < KEYS.length - 2 && phi >= KEYS[j + 1][0]) j++;
        const w = easeInOut(clamp((phi - KEYS[j][0]) / (KEYS[j + 1][0] - KEYS[j][0]), 0, 1));
        const now = lerpPose(P[KEYS[j][1]], P[KEYS[j + 1][1]], w);
        reach(now.yaw, now.r, now.y, now.open);

        // The flagged part rides the gripper to the bin, then drops in.
        scrapped.visible = phi >= 0.18 && phi < 0.5;
        scrappedTag.material = K.tagMat(slots[slot].tag);
        scrapped.scale.setScalar(1);
        if (phi >= 0.18 && phi < 0.43) toGrip(scrapped, now.yaw);
        else if (scrapped.visible) {
          const fall = smooth(0.43, 0.5, phi);
          scrapped.position.set(BIN.x, lerp(1.38 - CHIP_HALF, 0.8, fall * fall), BIN.z);
          scrapped.scale.setScalar(Math.max(0.001, 1 - smooth(0.46, 0.5, phi)));
        }
        // The replacement rides from the supply to the empty slot.
        carried.visible = phi >= 0.7 && phi < 0.965;
        if (carried.visible) toGrip(carried, now.yaw);
        next.visible = phi < 0.705 || phi > 0.82;

        const restart = slot === 0 && k > 0 && phi < 0.08;
        slots.forEach((s, i) => {
          const on = i < n;
          let bad = false, good = false;
          if (on) {
            if (restart) { good = phi < 0.04; bad = phi >= 0.04; }
            else if (i < slot) good = true;
            else if (i > slot) bad = true;
            else { bad = phi < 0.18; good = phi >= 0.965; }
          }
          s.bad.visible = bad;
          s.good.visible = good;
          s.good.scale.setScalar(restart ? Math.max(0.001, 1 - smooth(0, 0.04, phi)) : 1);
          s.bad.scale.setScalar(restart ? Math.max(0.001, smooth(0.04, 0.08, phi)) : 1);
        });
      },
    };
  }

  /* ---------- 6. Write-back: finished parts are packed into a crate and sent to the ERP dock ---------- */
  function areaWriteBack(K) {
    const T = K.T, g = new T.Group(), period = 8, CAP = 6;
    // The belt ends just short of the crate, which sits in line with it on a cart that runs back to the dock.
    const belt = makeBelt(K, 5.2, 1.1);
    belt.group.position.x = -2.8;
    g.add(belt.group);
    const beltStart = -5.4, beltEnd = -0.2, crateX = 1.05, crateZ = 0, dockZ = -3.2;

    // Track from the loading spot to the dock.
    for (const s of [-1, 1]) {
      const rail = K.solid(K.box(0.1, 0.06, 4.0), K.mat.dark, { outline: false });
      rail.position.set(crateX + s * 0.55, 0.03, (crateZ + 0.8 + dockZ) / 2);
      g.add(rail);
    }
    const cart = new T.Group();
    g.add(cart);
    cart.add(K.shadow(1.9, 1.7));
    const deck = K.solid(K.box(1.6, 0.16, 1.4), K.mat.dark);
    deck.position.y = 0.2;
    cart.add(deck);
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
      const wheel = K.solid(K.cyl(0.12, 0.08, 12), K.mat.mid);
      wheel.rotation.z = Math.PI / 2;
      wheel.position.set(sx * 0.55, 0.12, sz * 0.45);
      cart.add(wheel);
    }
    const crate = new T.Group();
    crate.position.y = 0.28;
    cart.add(crate);
    const floor = K.solid(K.box(1.44, 0.08, 1.24), K.mat.mid);
    floor.position.y = 0.04;
    crate.add(floor);
    [[0, 0.62, 1.44, 0.08], [0, -0.62, 1.44, 0.08], [0.68, 0, 0.08, 1.16], [-0.68, 0, 0.08, 1.16]].forEach(([x, z, w, d]) => {
      const wall = K.solid(K.box(w, 0.56, d), K.mat.mid);
      wall.position.set(x, 0.36, z);
      crate.add(wall);
    });
    const hinge = new T.Group();
    hinge.position.set(0, 0.66, -0.64);
    crate.add(hinge);
    const lid = K.solid(K.box(1.5, 0.08, 1.3), K.mat.light);
    lid.position.set(0, 0, 0.65);
    hinge.add(lid);
    // Packed parts sit in two columns, three layers deep, at 70% size.
    const slot = (j) => ({ x: j % 2 ? 0.3 : -0.3, y: 0.08 + CHIP_HALF * 0.7 + Math.floor(j / 2) * 0.18 });
    const packed = [];
    for (let j = 0; j < CAP; j++) {
      const c = K.chip(true);
      c.position.set(slot(j).x, slot(j).y, 0);
      c.scale.setScalar(0.7);
      crate.add(c);
      packed.push(c);
    }
    const moving = [];
    for (let j = 0; j < CAP; j++) { const c = K.chip(true); g.add(c); moving.push(c); }

    // The ERP dock, door facing the camera.
    const dock = new T.Group();
    dock.position.set(crateX, 0, dockZ - 1.2);
    g.add(dock);
    dock.add(K.shadow(3.2, 3.0));
    const hall = K.solid(K.box(2.8, 2.3, 2.4), K.mat.light);
    hall.position.y = 1.15;
    dock.add(hall);
    const roof = K.solid(K.box(3.0, 0.2, 2.6), K.mat.mid);
    roof.position.y = 2.4;
    dock.add(roof);
    const door = new T.Mesh(K.box(1.7, 1.25, 0.04), K.mat.dark);
    door.position.set(0, 0.63, 1.21);
    dock.add(door);
    const sign = K.decal("ERP", 1.5, { color: "ink", font: "800 96px 'JetBrains Mono', ui-monospace, monospace", align: "center" });
    sign.position.set(0, 1.72, 1.215);
    dock.add(sign);
    const dockLamp = K.solid(K.sphere(0.14), K.mat.accent, { edges: false });
    dockLamp.position.set(1.1, 2.62, 0.9);
    dock.add(dockLamp);
    const shipped = [];
    for (let i = 0; i < 4; i++) {
      const b = K.solid(K.box(0.7, 0.55, 0.7), K.mat.mid);
      b.position.set(crateX + 2.4 + (i % 2) * 0.78, 0.275 + Math.floor(i / 2) * 0.57, dockZ - 0.6);
      g.add(b);
      shipped.push(b);
    }
    g.add(at(K.shadow(2.0, 1.2), crateX + 2.8, 0.012, dockZ - 0.6));

    return {
      group: g,
      update(t, dt, D) {
        belt.update(t, 1.1);
        const phi = frac(t / period);
        for (let j = 0; j < CAP; j++) {
          const arrive = 0.05 + j * 0.08, s = frac(phi - arrive + 0.3);   // 0..0.3 on the belt, 0.3..0.36 dropping in
          const c = moving[j];
          c.visible = s < 0.36;
          if (c.visible) {
            if (s < 0.3) {
              const x = lerp(beltStart + 0.3, beltEnd, s / 0.3);
              c.position.set(x, belt.top + CHIP_HALF, 0);
              c.scale.setScalar(Math.max(0.001, smooth(0, 0.03, s)));
            } else {
              const w = (s - 0.3) / 0.06;
              c.position.set(lerp(beltEnd, crateX + slot(j).x, w), lerp(belt.top + CHIP_HALF, 0.28 + slot(j).y, w) + Math.sin(Math.PI * w) * 0.6, lerp(0, crateZ, w));
              c.scale.setScalar(lerp(1, 0.7, w));
            }
            c.rotation.set(0, 0, 0);
          }
          packed[j].visible = phi >= arrive + 0.06 && phi < 0.84;
        }
        hinge.rotation.x = -1.85 * (1 - smooth(0.55, 0.62, phi));
        const go = easeInOut(smooth(0.62, 0.82, phi));
        cart.position.set(crateX, 0, lerp(crateZ, dockZ - 1.0, go));
        const back = smooth(0.86, 0.98, phi);
        cart.visible = phi < 0.84 || phi > 0.86;
        if (phi > 0.86) { cart.position.z = crateZ; cart.scale.setScalar(Math.max(0.001, back)); hinge.rotation.x = -1.85; }
        else cart.scale.setScalar(1);
        blink(K, dockLamp, phi > 0.8 && phi < 0.92);
        const n = D.total ? Math.round((4 * D.done) / D.total) : Math.floor(frac(t / 60) * 5);
        shipped.forEach((b, i) => { b.visible = i < n; });
      },
    };
  }

  /* ---------- mount ---------- */
  function mount(host) {
    const T = window.THREE;
    if (!T || !host) return null;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    const theme = () => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");

    let renderer;
    try {
      renderer = new T.WebGLRenderer({ antialias: true, powerPreference: "low-power" });
    } catch (e) {
      return null;
    }
    const canvas = renderer.domElement;
    canvas.className = "factory-canvas";
    canvas.setAttribute("aria-hidden", "true");
    renderer.outputColorSpace = T.SRGBColorSpace;
    let pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(pixelRatio);
    host.appendChild(canvas);

    const hud = document.createElement("div");
    hud.className = "factory-hud";
    hud.setAttribute("aria-hidden", "true");
    hud.innerHTML = '<p class="factory-label"></p><p class="factory-status"></p><div class="factory-bar"><span></span></div>';
    host.appendChild(hud);
    const hudLabel = hud.querySelector(".factory-label"), hudStatus = hud.querySelector(".factory-status"), hudBar = hud.querySelector(".factory-bar span");

    let pal = PALETTES[theme()];
    const K = makeKit(T, pal);
    const scene = new T.Scene();
    scene.background = new T.Color(pal.bg);
    const ambient = new T.AmbientLight(0xffffff, 0.52);
    const sun = new T.DirectionalLight(0xffffff, 2.62);
    sun.position.set(4, 10, 6);
    scene.add(ambient, sun, sun.target);

    // Faint floor grid under the whole factory.
    const gridGeo = (function () {
      const pts = [], x0 = -10, x1 = SPACING * 5 + 10, z0 = -9, z1 = 9;
      for (let x = x0; x <= x1; x++) pts.push(x, 0, z0, x, 0, z1);
      for (let z = z0; z <= z1; z++) pts.push(x0, 0, z, x1, 0, z);
      const geom = new T.BufferGeometry();
      geom.setAttribute("position", new T.BufferAttribute(new Float32Array(pts), 3));
      return geom;
    })();
    const grid = new T.LineSegments(gridGeo, K.mat.grid);
    grid.position.y = 0.003;
    scene.add(grid);

    const areas = [areaNormalize, areaDispatch, areaLookup, areaRisk, areaAlternatives, areaWriteBack].map((make, i) => {
      const a = make(K);
      const holder = new T.Group();
      holder.position.x = i * SPACING;
      holder.add(makePad(K, i), a.group);
      scene.add(holder);
      return a;
    });

    // Orthographic camera at a fixed isometric angle; only its focus point moves.
    const camera = new T.OrthographicCamera(-1, 1, 1, -1, 0.1, 200);
    const ISO = new T.Vector3(1, 1, 1).normalize().multiplyScalar(60);
    const focus = new T.Vector3(0, 0.6, 0), from = focus.clone(), to = focus.clone();
    let glideStart = 0, glideLength = 0, target = 0, arrivedAt = -Infinity;
    function place() {
      camera.position.copy(focus).add(ISO);
      camera.lookAt(focus);
    }
    function resize() {
      const w = Math.max(1, host.clientWidth), h = Math.max(1, host.clientHeight), aspect = w / h;
      const view = Math.max(VIEW, 15 / aspect);
      // When the text on top spans the width (phones), centre the area in the space below it.
      const lift = hud.offsetWidth > w * 0.6 ? ((hud.offsetTop + hud.offsetHeight) / 2) * (view / h) : 0;
      camera.left = (-view * aspect) / 2;
      camera.right = (view * aspect) / 2;
      camera.top = view / 2 + lift;
      camera.bottom = -view / 2 + lift;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
      frame(0);
    }

    // Progress as the areas read it; demo numbers stand in until a run reports its parts.
    const input = { stage: null, done: 0, total: 0, flagged: 0, label: "", status: "", fraction: null };
    let lastStageAt = -Infinity, touring = false, tourNext = 0, tourArea = 0;
    const D = { total: 0, done: 0, flagged: 0, ratio: 0.3, known: false };
    function data() {
      D.known = input.total > 0;
      if (D.known) {
        D.total = input.total;
        D.done = clamp(input.done, 0, input.total);
        D.flagged = clamp(input.flagged, 0, input.total);
        D.ratio = D.done > 0 ? clamp(D.flagged / D.done, 0, 1) : (D.flagged > 0 ? 1 : 0);
      } else {
        D.total = 0;
        D.done = 0;
        D.flagged = 0;
        D.ratio = 0.3;
      }
      return D;
    }

    const now = () => performance.now() / 1000;
    function wantedArea(wall) {
      const live = input.stage != null && wall - lastStageAt < STALE;
      if (live) { touring = false; return input.stage; }
      if (reduced.matches) return target;
      if (!touring) { touring = true; tourArea = target; tourNext = wall + TOUR_EVERY; }
      if (wall >= tourNext) { tourArea = (tourArea + 1) % AREAS.length; tourNext = wall + TOUR_EVERY; }
      return tourArea;
    }
    function steer(wall) {
      const want = wantedArea(wall);
      if (want !== target && (reduced.matches || wall - arrivedAt >= MIN_DWELL)) {
        from.copy(focus);
        to.set(want * SPACING, 0.6, 0);
        glideLength = reduced.matches ? 0 : Math.min(4.5, 3.2 + 0.4 * (Math.abs(want - target) - 1));
        glideStart = wall;
        target = want;
        arrivedAt = wall + glideLength;
      }
      const w = glideLength ? easeInOut(clamp((wall - glideStart) / glideLength, 0, 1)) : 1;
      focus.lerpVectors(from, to, w);
    }

    const painted = { label: null, status: null, bar: null };
    const write = (el, key, value, set) => { if (painted[key] !== value) { painted[key] = value; set(el, value); } };
    const setText = (el, v) => { el.textContent = v; };
    function paintHud() {
      const shown = target;
      write(hudLabel, "label", input.label || AREAS[shown], setText);
      let status = input.status;
      if (!status) {
        status = input.total ? "Part " + Math.min(input.done + 1, input.total) + " of " + input.total + (input.flagged ? " · " + input.flagged + " at risk" : "") : "Step " + (shown + 1) + " of " + AREAS.length;
      }
      write(hudStatus, "status", status, setText);
      const f = input.fraction != null ? input.fraction : ((input.stage == null ? 0 : input.stage) + (input.total ? input.done / input.total : 0.5)) / AREAS.length;
      write(hudBar, "bar", "scaleX(" + clamp(f, 0, 1).toFixed(3) + ")", (el, v) => { el.style.transform = v; });
    }

    let t = 1.3, last = 0, raf = 0, visible = true, alive = true, slowFrames = 0;
    function frame(dt) {
      const wall = now();
      steer(wall);
      place();
      const d = data();
      // Only the areas near the camera move; the rest are out of view.
      areas.forEach((a, i) => { if (Math.abs(i * SPACING - focus.x) < SPACING * 1.4) a.update(t, dt, d); });
      renderer.render(scene, camera);
    }
    function tick(ms) {
      raf = 0;
      if (!alive) return;
      const dt = last ? Math.min(0.1, (ms - last) / 1000) : 1 / 60;
      last = ms;
      if (!reduced.matches) t += dt;
      frame(reduced.matches ? 0 : dt);
      paintHud();
      // Keep a steady frame rate on slow machines by drawing fewer pixels.
      slowFrames = dt > 0.028 ? slowFrames + 1 : Math.max(0, slowFrames - 1);
      if (slowFrames > 45 && pixelRatio > 1) { pixelRatio = 1; renderer.setPixelRatio(1); resize(); slowFrames = 0; }
      schedule();
    }
    function schedule() {
      if (!alive || raf || !visible) return;
      // Reduced motion: a still picture, redrawn only while the camera is cutting between areas.
      if (reduced.matches) return;
      raf = requestAnimationFrame(tick);
    }
    function redraw() { if (!alive) return; last = 0; frame(0); paintHud(); schedule(); }

    const onTheme = new MutationObserver(() => {
      pal = PALETTES[theme()];
      K.applyPalette(pal);
      scene.background.set(pal.bg);
      redraw();
    });
    onTheme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const onResize = new ResizeObserver(() => { resize(); schedule(); });
    onResize.observe(host);
    const onScreen = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
      visible = entries[entries.length - 1].isIntersecting;
      if (visible) { last = 0; schedule(); }
    }) : null;
    if (onScreen) onScreen.observe(host);
    const onMotion = () => redraw();
    reduced.addEventListener("change", onMotion);
    // Canvas text uses the page fonts; repaint once they have loaded.
    if (document.fonts && document.fonts.load) {
      Promise.all([document.fonts.load("700 64px 'JetBrains Mono'"), document.fonts.load("600 64px 'Public Sans'")])
        .then(() => { if (alive) { K.applyPalette(pal); redraw(); } }).catch(() => {});
    }

    place();
    resize();
    paintHud();
    schedule();

    return {
      update(state) {
        if (!alive) return;
        const s = state || {};
        const stage = Number(s.stage);
        input.stage = s.stage != null && Number.isFinite(stage) ? clamp(Math.round(stage), 0, AREAS.length - 1) : null;
        if (input.stage != null) lastStageAt = now();
        input.total = Math.max(0, Number(s.partsTotal) || 0);
        input.done = Math.max(0, Number(s.partsDone) || 0);
        input.flagged = Math.max(0, Number(s.flaggedCount) || 0);
        input.label = s.label || "";
        input.status = s.status || "";
        input.fraction = s.fraction != null && Number.isFinite(Number(s.fraction)) ? Number(s.fraction) : null;
        redraw();
      },
      destroy() {
        if (!alive) return;
        alive = false;
        if (raf) cancelAnimationFrame(raf);
        onTheme.disconnect();
        onResize.disconnect();
        if (onScreen) onScreen.disconnect();
        reduced.removeEventListener("change", onMotion);
        gridGeo.dispose();
        K.dispose();
        renderer.dispose();
        renderer.forceContextLoss();
        canvas.remove();
        hud.remove();
      },
    };
  }

  window.FactoryScene = { load, mount, AREAS };
})();
