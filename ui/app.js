/* BOM Obsolescence UI. Front-end only prototype: no network, no build step.
   Data comes from window.MOCK_RUN (mock-data.js), shaped like RunResult in bom_scaffold/contracts.py. */
(function () {
  "use strict";

  const RUN = window.MOCK_RUN;
  const HEAD = window.MOCK_BOM_HEADERS;
  const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const overlayMode = () => window.matchMedia("(max-width: 1099px)").matches;

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (n) => '<svg class="i" aria-hidden="true"><use href="#i-' + n + '"/></svg>';
  const partHtml = (v) => esc(v).split(" ").map((t) => '<span class="nb">' + t + "</span>").join(" ");
  const st = (v) => '<span class="st ' + v.t + '">' + icon(v.i) + esc(v.l) + "</span>";

  /* ---------- state vocabulary: glyph + word, colour only reinforces ---------- */
  const IDENTITY = {
    resolved: { i: "check", t: "ok", l: "Resolved", rank: 0 },
    ambiguous: { i: "half", t: "warn", l: "Ambiguous", rank: 3 },
    unresolved: { i: "help", t: "warn", l: "Unresolved", rank: 3 },
    unsupported: { i: "dash", t: "neutral", l: "Unsupported", rank: 2 }
  };
  const TECH = {
    compatible: { i: "check", t: "ok", l: "Compatible" },
    incompatible: { i: "cross", t: "risk", l: "Incompatible" },
    undetermined: { i: "help", t: "neutral", l: "Undetermined" },
    unsupported: { i: "dash", t: "neutral", l: "Unsupported" }
  };
  const AVAIL = {
    available: { i: "check", t: "ok", l: "Available" },
    unavailable: { i: "cross", t: "risk", l: "Unavailable" },
    unknown: { i: "help", t: "neutral", l: "Unknown" },
    not_checked: { i: "dash", t: "neutral", l: "Not checked" }
  };
  /* risk_level is set by Python in assess_lifecycle; the UI only shows it.
     Order matches the report: High, Unknown, not assessed, Medium, Low. */
  const RISK = {
    High: { i: "cross", t: "risk", l: "High", rank: 4, key: "high" },
    Unknown: { i: "help", t: "warn", l: "Unknown", rank: 3, key: "unknown" },
    none: { i: "dash", t: "neutral", l: "Not assessed", rank: 2.5, key: "none" },
    Medium: { i: "warn", t: "medium", l: "Medium", rank: 2, key: "medium" },
    Low: { i: "check", t: "ok", l: "Low", rank: 1, key: "low" }
  };
  const PCN_WORDS = { end_of_life: "end of life", design_or_part_change: "design or part change", unclear: "unclear" };
  const UNCLEAR_REASONS = {
    eol_signal: "Python found an end-of-life word the model did not confirm",
    quote_unverified: "the model's quote could not be found in the notice",
    model_unclear: "the model could not decide"
  };
  const AI_BADGE = '<span class="ai-badge" title="Found or classified by the Evidence Researcher, a language model">AI</span>';

  function riskView(p) {
    const o = p.lifecycle;
    const v = (o.status === "complete" || o.status === "partial") && o.value;
    return (v && RISK[v.risk_level]) || RISK.none;
  }
  const SHORT_LABEL = { "Not recommended for new designs": "NRND" };

  function lifecycleView(p) {
    const o = p.lifecycle;
    if (o.status === "not_attempted") return { i: "dash", t: "neutral", l: "Blocked", sub: "Waiting on part identity", rank: 2, tag: "blocked" };
    if (o.status === "unsupported") return { i: "dash", t: "neutral", l: "Unsupported", sub: "Category not supported", rank: 2, tag: "unsupported" };
    if (o.status === "failed" || !o.value) return { i: "cross", t: "risk", l: "Failed", sub: "", rank: 4, tag: "failed" };
    const v = o.value;
    if (v.state === "conflicting") return { i: "differ", t: "warn", l: "Conflicting", sub: "Sources disagree", rank: 4, tag: "conflicting" };
    if (v.state === "unknown") return { i: "help", t: "neutral", l: "Unknown", sub: "No source states it", rank: 3, tag: "unknown" };
    if (v.state === "unsupported") return { i: "dash", t: "neutral", l: "Unsupported", sub: "", rank: 2, tag: "unsupported" };
    const label = v.lifecycle_label || "Known";
    const short = SHORT_LABEL[label] || label;
    const sub = short !== label ? label : "";
    if (label === "Active") return { i: "check", t: "ok", l: short, sub: sub, rank: 0, tag: "active" };
    if (label === "Obsolete") return { i: "cross", t: "risk", l: short, sub: sub, rank: 5, tag: "obsolete" };
    return { i: "warn", t: "warn", l: short, sub: sub, rank: 4, tag: "nrnd" };
  }

  function candidateView(p, lc) {
    const c = p.candidates;
    if (c.status === "failed") return { i: "cross", t: "risk", l: "Search failed", sub: "Not the same as none found", rank: 4, tag: "failed" };
    if (c.status === "complete") {
      const list = c.value || [];
      if (!list.length) return { i: "dash", t: "neutral", l: "None found", sub: "Search completed", rank: 2, tag: "none" };
      const counts = { compatible: 0, undetermined: 0, incompatible: 0 };
      list.forEach((cd) => {
        const a = p.assessments[cd.candidate_id];
        const t = a && a.value ? a.value.technical_status : "undetermined";
        counts[t === "unsupported" ? "undetermined" : t] += 1;
      });
      const sub = ["compatible", "undetermined", "incompatible"].filter((k) => counts[k]).map((k) => counts[k] + " " + k).join(" · ");
      const l = list.length + (list.length === 1 ? " candidate" : " candidates");
      if (counts.compatible) return { i: "check", t: "ok", l: l, sub: sub, rank: 1, tag: "found" };
      if (counts.undetermined) return { i: "help", t: "neutral", l: l, sub: sub, rank: 2, tag: "found" };
      return { i: "cross", t: "risk", l: l, sub: sub, rank: 3, tag: "found" };
    }
    if (lc.tag === "active") return { plain: "Not needed", rank: 0, tag: "notneeded" };
    return { i: "dash", t: "neutral", l: "Not attempted", sub: "", rank: 2, tag: "notattempted" };
  }

  function issuesOf(p) {
    let all = [].concat(p.identity.issues, p.lifecycle.issues, p.candidates.issues);
    Object.keys(p.assessments).forEach((k) => { all = all.concat(p.assessments[k].issues); });
    return all;
  }

  function derive(p) {
    const cells = p.line.raw_cells;
    const idv = p.identity.value;
    const idState = idv ? idv.state : "unsupported";
    const lc = lifecycleView(p);
    return {
      id: p.line.line_id, ref: cells[0], part: cells[2] || "", desc: cells[3] || "", loc: p.line.source_location,
      p: p, idState: idState, idv: IDENTITY[idState], lc: lc, risk: riskView(p), cv: candidateView(p, lc), issues: issuesOf(p)
    };
  }
  const ROWS = RUN.parts.map(derive);

  const FILTERS = [
    { key: "all", label: "All lines", test: () => true },
    { key: "risk", label: "Lifecycle risk", test: (r) => r.risk.key === "high" || r.risk.key === "medium" },
    { key: "uncertain", label: "Conflicting or unknown", test: (r) => r.lc.tag === "conflicting" || r.lc.tag === "unknown" || r.risk.key === "unknown" },
    { key: "identity", label: "Identity problems", test: (r) => r.idState === "ambiguous" || r.idState === "unresolved" },
    { key: "failed", label: "Failed or unsupported", test: (r) => r.cv.tag === "failed" || r.lc.tag === "unsupported" || r.lc.tag === "failed" },
    { key: "clear", label: "No action", test: (r) => r.lc.tag === "active" }
  ];
  const COLUMNS = [
    { key: "line", label: "Line", cls: "c-line", val: (r) => r.id },
    { key: "part", label: "Part as read", cls: "c-part", val: (r) => r.part || "~" },
    { key: "risk", label: "Risk", cls: "c-risk", rank: (r) => r.risk.rank },
    { key: "identity", label: "Identity", cls: "c-id", rank: (r) => r.idv.rank },
    { key: "lifecycle", label: "Lifecycle", cls: "c-lc", rank: (r) => r.lc.rank },
    { key: "cand", label: "Replacements", cls: "c-cand", rank: (r) => r.cv.rank },
    { key: "issues", label: "Issues", cls: "c-issues num", rank: (r) => r.issues.length }
  ];

  /* ---------- welcome demo ---------- */
  function renderDemo() {
    const shown = ROWS.slice(0, 5);
    const rows = shown.map((r, i) =>
      '<tr class="' + (r.id === "L02" ? "is-on" : "") + '" style="--i:' + i + '">' +
      "<td><span class=\"line-id\">" + r.id + '</span><span class="desc">' + esc(r.ref) + " · " + esc(r.loc) + "</span></td>" +
      '<td><span class="part">' + (r.part ? partHtml(r.part) : "No part number") + "</span></td>" +
      "<td>" + st(r.idv) + "</td>" +
      "<td>" + st(r.lc) + "</td></tr>"
    ).join("");
    const l02 = ROWS[1].p;
    const cand = l02.candidates.value[0];
    const a = l02.assessments[cand.candidate_id].value;
    $("#demo").innerHTML =
      "<table><thead><tr><th>Line</th><th>Part as read</th><th>Identity</th><th>Lifecycle</th></tr></thead><tbody>" + rows + "</tbody></table>" +
      '<div class="mini"><h4>L02 · ' + esc(ROWS[1].part) + "</h4><p>" + esc(l02.evidence[0].claim) + "</p>" +
      "<h4>Candidate " + esc(cand.proposed.value) + "</h4>" + st(TECH[a.technical_status]) +
      '<ul class="checks">' + checksList("ok", "check", a.checks_passed.slice(0, 2)) + "</ul></div>";
  }

  /* ---------- router ---------- */
  const VIEWS = { "": "welcome", upload: "upload", results: "results" };
  let currentView = null;
  let runTimer = null;

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const parts = raw.split("?");
    return { path: parts[0].replace(/\/$/, ""), q: new URLSearchParams(parts[1] || "") };
  }

  function resetUpload() {
    U.file = null; U.scope = "direct"; U.reqs = []; U.notes = "";
    $("#notes").value = "";
    setError("");
    renderScopes();
    renderReqs();
  }

  function onRoute() {
    clearRun();
    $("#stepper").removeAttribute("aria-hidden");
    const r = parseHash();
    if (!(r.path in VIEWS) && currentView) return;
    const name = VIEWS[r.path] || "welcome";
    if (name === "upload" && currentView === "results") resetUpload();
    if (name === "upload" && r.q.get("sample") && !U.file) U.file = sampleFile();
    if (name === "upload" && (r.q.get("step") === "2" || r.q.get("step") === "3") && !U.file) {
      location.replace("#/upload");
      return;
    }
    const apply = (anim) => show(name, r.q, anim);
    const changed = currentView !== name;
    if (changed && currentView && document.startViewTransition && !reduceMotion()) {
      const t = document.startViewTransition(apply);
      // A resize or a fast second navigation can abort the transition. The page state is already updated, so ignore it.
      t.ready.catch(() => {});
      t.finished.catch(() => {});
    } else {
      apply(changed && currentView);
    }
  }

  function show(name, q, animate) {
    const changed = currentView !== name;
    currentView = name;
    $$(".view").forEach((v) => { v.hidden = v.dataset.view !== name; });
    $$(".site-nav a").forEach((a) => {
      if (a.dataset.nav === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    const view = $("#view-" + name);
    if (name !== "results" && R.open) closeDrawer(false);
    document.title = { welcome: "BOM Obsolescence", upload: "New assessment · BOM Obsolescence", results: "Results · BOM Obsolescence" }[name];
    if (animate && !document.startViewTransition) {
      view.classList.remove("is-entering");
      void view.offsetWidth;
      view.classList.add("is-entering");
    }
    if (name === "welcome") enterWelcome();
    if (name === "upload") setStep(q.get("step") || "1", !changed);
    if (name === "results") enterResults(q);
    if (changed) {
      window.scrollTo(0, 0);
      const h = $("h1", view);
      if (h && name !== "upload") h.focus({ preventScroll: true });
    }
  }

  let welcomeShown = false;
  function enterWelcome() {
    const view = $("#view-welcome");
    const first = !welcomeShown;
    welcomeShown = true;
    if (!first && document.startViewTransition && !reduceMotion()) return;
    view.classList.remove("hero-entering");
    void view.offsetWidth;
    view.classList.add("hero-entering");
    window.setTimeout(() => view.classList.remove("hero-entering"), 1800);
  }

  /* ---------- upload: state ---------- */
  const SCOPES = [
    { id: "direct", name: "Direct replacement", desc: "Drop-in: same footprint and pinout, no board changes." },
    { id: "equivalent", name: "Functional equivalent", desc: "Same function. Small board changes are acceptable." },
    { id: "broad", name: "Anything close", desc: "Include near matches. Each one needs your review." }
  ];
  const SUGGESTIONS = ["Same package", "Same or wider voltage range", "Same temperature grade", "Lead-free (RoHS)", "Available from at least one distributor"];
  const STAGES = ["Reading the file", "Preparing part identities", "Looking up lifecycle status", "Researching gaps and conflicts", "Finding replacement candidates", "Running checks and building the report"];
  const MAX_BYTES = 10 * 1024 * 1024;
  const EXTS = ["csv", "tsv", "xlsx", "xls", "ods", "json"];

  const U = { file: null, scope: "direct", reqs: [], notes: "", step: "1" };

  function fmtSize(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB"; }

  function parseDelimited(text, delim) {
    const rows = [];
    let row = [], cell = "", q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) {
        if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch;
      } else if (ch === '"') q = true;
      else if (ch === delim) { row.push(cell); cell = ""; }
      else if (ch === "\n" || ch === "\r") {
        if (ch === "\r" && text[i + 1] === "\n") i++;
        row.push(cell); rows.push(row); row = []; cell = "";
      } else cell += ch;
    }
    if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
    return rows.filter((r) => r.some((c) => c.trim() !== ""));
  }

  function sampleFile() {
    const rows = [HEAD].concat(RUN.parts.map((p) => p.line.raw_cells)).concat([window.MOCK_BOM_REJECTED_ROW.cells]);
    const text = rows.map((r) => r.join(",")).join("\n");
    return { name: RUN.input_source, size: text.length, ext: "csv", rows: rows, sample: true };
  }

  function setError(msg) {
    const el = $("#file-error");
    el.hidden = !msg;
    el.textContent = msg || "";
  }

  async function handleFile(f) {
    setError("");
    if (!f) return;
    const ext = (f.name.split(".").pop() || "").toLowerCase();
    if (EXTS.indexOf(ext) < 0) { setError("“" + f.name + "” is not a supported type. Use CSV, TSV, XLSX, XLS, ODS or JSON."); return; }
    if (f.size === 0) { setError("“" + f.name + "” is empty. Choose a file that contains a BOM."); return; }
    if (f.size > MAX_BYTES) { setError("“" + f.name + "” is " + fmtSize(f.size) + ". The limit is 10 MB."); return; }
    const file = { name: f.name, size: f.size, ext: ext, rows: null, sample: false };
    if (ext === "csv" || ext === "tsv") {
      try { file.rows = parseDelimited(await f.text(), ext === "tsv" ? "\t" : ","); } catch (e) { setError("The file could not be read. Try saving it again."); return; }
      if (!file.rows.length) { setError("“" + f.name + "” has no rows to read."); return; }
    }
    U.file = file;
    renderFile();
  }

  function renderFile() {
    const f = U.file;
    $("#drop").hidden = !!f;
    $("#or-row").hidden = !!f;
    $("#use-sample").hidden = !!f;
    $("#file-card").hidden = !f;
    $("#to-2").disabled = !f;
    if (!f) { $("#preview").innerHTML = ""; return; }
    $("#file-name").textContent = f.name;
    if (f.rows) {
      const cols = f.rows[0].length;
      $("#file-info").textContent = (f.rows.length - 1) + " rows · " + cols + " columns · " + fmtSize(f.size) + (f.sample ? " · sample" : "");
      const head = f.rows[0];
      const body = f.rows.slice(1, 7);
      const bad = f.rows.slice(1).map((r, i) => ({ n: i + 2, len: r.length })).filter((r) => r.len !== head.length);
      $("#preview").innerHTML =
        '<div class="preview"><table><thead><tr><th class="rn">Row</th>' + head.map((h) => "<th>" + esc(h) + "</th>").join("") + "</tr></thead><tbody>" +
        body.map((r, i) => '<tr class="' + (r.length !== head.length ? "bad" : "") + '"><td class="rn">' + (i + 2) + "</td>" + head.map((_, c) => "<td>" + esc(r[c] == null ? "" : r[c]) + "</td>").join("") + "</tr>").join("") +
        "</tbody></table></div>" +
        '<p class="preview-cap">First ' + body.length + " rows as read. Original cells and positions are kept for the results.</p>" +
        (bad.length ? '<p class="preview-cap warn">' + bad.length + (bad.length === 1 ? " row has" : " rows have") + " a different number of cells than the header (row " + bad.slice(0, 4).map((b) => b.n).join(", ") + "). They will be listed as not read.</p>" : "");
    } else {
      $("#file-info").textContent = fmtSize(f.size) + " · " + f.ext.toUpperCase();
      $("#preview").innerHTML = '<p class="preview-cap">A row preview is not available for this file type in the prototype. The file is accepted.</p>';
    }
  }

  function renderScopes() {
    $("#scope").innerHTML = SCOPES.map((s) =>
      '<label class="radio"><input type="radio" name="scope" value="' + s.id + '"' + (U.scope === s.id ? " checked" : "") + "><strong>" + esc(s.name) + "</strong><span>" + esc(s.desc) + "</span></label>"
    ).join("");
  }

  function renderReqs() {
    const list = $("#req-list");
    list.hidden = !U.reqs.length;
    list.innerHTML = U.reqs.map((r, i) =>
      '<li><span>' + esc(r) + '</span><button type="button" class="icon-btn" data-remove="' + i + '" aria-label="Remove requirement: ' + esc(r) + '">' + icon("close") + "</button></li>"
    ).join("");
    const left = SUGGESTIONS.filter((s) => U.reqs.indexOf(s) < 0);
    $("#req-suggest").innerHTML = left.map((s) => '<button type="button" class="chip" data-suggest="' + esc(s) + '">' + icon("plus") + esc(s) + "</button>").join("");
  }

  function addReq(text) {
    const t = text.trim();
    if (!t || U.reqs.some((r) => r.toLowerCase() === t.toLowerCase())) return;
    U.reqs.push(t);
    renderReqs();
  }

  function renderSummary() {
    const f = U.file;
    const scope = SCOPES.find((s) => s.id === U.scope);
    $("#summary").innerHTML =
      "<div><dt>BOM file</dt><dd>" + esc(f ? f.name : "None") + (f && f.rows ? '<span class="sub">' + (f.rows.length - 1) + " rows</span>" : "") + "</dd></div>" +
      "<div><dt>Scope</dt><dd>" + esc(scope.name) + '<span class="sub">' + esc(scope.desc) + "</span></dd></div>" +
      "<div><dt>Requirements</dt><dd>" + (U.reqs.length ? "<ul>" + U.reqs.map((r) => "<li>" + esc(r) + "</li>").join("") + "</ul>" : '<span class="muted">None added</span>') + "</dd></div>" +
      "<div><dt>Notes</dt><dd>" + (U.notes.trim() ? esc(U.notes.trim()) : '<span class="muted">None</span>') + "</dd></div>";
  }

  function setStep(step, sameView) {
    const n = step === "2" || step === "3" ? step : "1";
    const prev = U.step;
    U.step = n;
    $("#steps").style.setProperty("--dir", Number(n) < Number(prev) ? -1 : 1);
    $$(".step", $("#steps")).forEach((s) => { s.hidden = s.dataset.step !== n; });
    $$("#stepper li").forEach((li) => {
      const k = Number(li.dataset.step);
      li.classList.toggle("is-current", k === Number(n));
      li.classList.toggle("is-done", k < Number(n));
      const b = $(".step-btn", li);
      b.disabled = k >= Number(n);
      if (k === Number(n)) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
    });
    $$("[data-tip]").forEach((t) => { t.hidden = t.dataset.tip !== n; });
    if (n === "3") renderSummary();
    renderFile();
    if (sameView) {
      const h = $("#h-step" + n);
      if (h) h.focus({ preventScroll: true });
    }
  }

  function goStep(n) { location.hash = "#/upload" + (n === "1" ? "" : "?step=" + n); }

  /* ---------- upload: simulated run ---------- */
  function clearRun() { if (runTimer) { window.clearTimeout(runTimer); runTimer = null; } }

  function startRun() {
    clearRun();
    if (!U.file) { goStep("1"); return; }
    $$(".step", $("#steps")).forEach((s) => { s.hidden = s.dataset.step !== "run"; });
    $("#stepper").setAttribute("aria-hidden", "true");
    $("#stages").innerHTML = STAGES.map((s) => '<li><span class="stage-mark" aria-hidden="true"></span><span>' + esc(s) + "</span></li>").join("");
    $("#bar-fill").style.transform = "scaleX(0)";
    $("#steps").style.setProperty("--dir", 1);
    const lis = $$("#stages li");
    const per = reduceMotion() ? 120 : 620;
    let i = 0;
    const tick = () => {
      if (i > 0) { lis[i - 1].classList.remove("is-active"); lis[i - 1].classList.add("is-done"); }
      $("#bar-fill").style.transform = "scaleX(" + i / STAGES.length + ")";
      if (i === STAGES.length) {
        $("#run-status").textContent = "Done. Opening the results.";
        runTimer = window.setTimeout(() => { $("#stepper").removeAttribute("aria-hidden"); location.hash = "#/results"; }, reduceMotion() ? 100 : 550);
        return;
      }
      lis[i].classList.add("is-active");
      $("#run-status").textContent = "Step " + (i + 1) + " of " + STAGES.length + ": " + STAGES[i] + ".";
      i += 1;
      runTimer = window.setTimeout(tick, per);
    };
    $("#h-run").focus({ preventScroll: true });
    tick();
  }

  function cancelRun() {
    clearRun();
    $("#stepper").removeAttribute("aria-hidden");
    setStep("3", true);
  }

  /* ---------- results ---------- */
  const R = { noticesOpen: false, filter: "all", q: "", sort: { key: "risk", dir: -1 }, open: null, lastFocus: null };

  function visibleRows() {
    const f = FILTERS.find((x) => x.key === R.filter);
    const q = R.q.trim().toLowerCase();
    const rows = ROWS.filter((r) => f.test(r) && (!q || (r.id + " " + r.ref + " " + r.part + " " + r.desc).toLowerCase().indexOf(q) >= 0));
    const col = COLUMNS.find((c) => c.key === R.sort.key);
    rows.sort((a, b) => {
      let d;
      if (col.rank) d = col.rank(a) - col.rank(b); else { const x = col.val(a), y = col.val(b); d = x < y ? -1 : x > y ? 1 : 0; }
      if (d !== 0) return d * R.sort.dir;
      return a.id < b.id ? -1 : 1; // ties keep BOM order in either direction
    });
    return rows;
  }

  function renderHead() {
    $("#thead").innerHTML = COLUMNS.map((c) => {
      const active = R.sort.key === c.key;
      const aria = active ? (R.sort.dir === 1 ? "ascending" : "descending") : "none";
      const ic = active ? (R.sort.dir === 1 ? "up" : "down") : "sort";
      return '<th scope="col" data-sort="' + c.key + '" aria-sort="' + aria + '" class="' + (c.cls.indexOf("num") >= 0 ? "num" : "") + '"><button type="button" class="th-btn" data-sort="' + c.key + '">' + esc(c.label) + icon(ic) + "</button></th>";
    }).join("") + '<th class="c-go" scope="col"><span class="sr-only">Open evidence</span></th>';
    $("#sort-select").innerHTML = COLUMNS.map((c) => '<option value="' + c.key + '"' + (R.sort.key === c.key ? " selected" : "") + ">" + esc(c.label) + "</option>").join("");
  }

  function renderFilters() {
    $("#filters").innerHTML = FILTERS.map((f) => {
      const n = ROWS.filter(f.test).length;
      return '<button type="button" class="filter" data-filter="' + f.key + '" aria-pressed="' + (R.filter === f.key) + '">' + esc(f.label) + ' <span class="n">' + n + "</span></button>";
    }).join("");
  }

  function rowHtml(r, i, animate) {
    return '<tr tabindex="0" data-id="' + r.id + '"' + (R.open === r.id ? ' aria-current="true"' : "") + ' aria-controls="drawer" class="risk-' + r.risk.key + (animate ? " row-in" : "") + '" style="--i:' + i + '">' +
      '<td class="c-line"><span class="line-id">' + r.id + '</span><span class="desc">' + esc(r.ref) + " · " + esc(r.loc) + "</span></td>" +
      '<td class="c-part"><span class="part">' + (r.part ? partHtml(r.part) : '<span class="muted">No part number</span>') + '</span><span class="desc">' + esc(r.desc) + "</span></td>" +
      '<td class="c-risk" data-label="Risk">' + st(r.risk) + "</td>" +
      '<td class="c-id" data-label="Identity">' + st(r.idv) + "</td>" +
      '<td class="c-lc" data-label="Lifecycle">' + st(r.lc) + (r.lc.sub ? '<span class="sub">' + esc(r.lc.sub) + "</span>" : "") + "</td>" +
      '<td class="c-cand" data-label="Replacements">' + (r.cv.plain ? '<span class="muted">' + esc(r.cv.plain) + "</span>" : st(r.cv) + (r.cv.sub ? '<span class="sub">' + esc(r.cv.sub) + "</span>" : "")) + "</td>" +
      '<td class="c-issues num" data-label="Issues">' + (r.issues.length ? "<strong>" + r.issues.length + "</strong>" : '<span class="muted">None</span>') + "</td>" +
      '<td class="c-go" aria-hidden="true">' + icon("arrow") + "</td></tr>";
  }

  function renderRows(animate) {
    const rows = visibleRows();
    $("#tbody").innerHTML = rows.map((r, i) => rowHtml(r, i, animate)).join("");
    $("#empty").hidden = rows.length > 0;
    $("#parts").hidden = rows.length === 0;
    $("#count").textContent = "Showing " + rows.length + " of " + ROWS.length + " lines. Select a row to open its evidence.";
  }

  function renderNotices() {
    const n = RUN.issues.length;
    const open = R.noticesOpen;
    const summary = RUN.issues.map((is) => (is.code === "row_cell_count" ? "1 row not read" : /^L\d+$/.test(is.scope) ? is.scope + " search failed" : "1 issue")).join(" · ");
    const head = '<li class="notice-sum">' + icon("warn") + "<span><strong>" + n + " notices.</strong> " + esc(summary) + '</span><button type="button" class="btn btn-secondary" data-notices aria-expanded="' + open + '">' + (open ? "Hide details" : "Details") + "</button></li>";
    $("#notices").innerHTML = head + (open ? RUN.issues.map((is) => {
      const line = /^L\d+$/.test(is.scope) ? is.scope : null;
      return "<li>" + icon("warn") + "<span>" + (line ? "<strong>" + line + ":</strong> " : "") + esc(is.message) + "</span>" +
        (line ? '<button type="button" class="btn btn-secondary" data-open="' + line + '">Show ' + line + "</button>" : "") + "</li>";
    }).join("") : "");
  }

  function renderMeta() {
    const own = U.file && !U.file.sample ? U.file : null;
    $("#results-meta").innerHTML =
      '<span class="st warn">' + icon("warn") + "Partial run</span>" +
      "<span>Sample results for " + esc(RUN.input_source) + "</span>" +
      "<span>" + ROWS.length + " lines read, 1 not read</span>" +
      '<span class="mono">' + esc(RUN.run_id) + "</span>" +
      "<span>Mock data</span>" +
      (own ? '<span class="own">Your file “' + esc(own.name) + "” was accepted. These are sample results, not an analysis of it.</span>" : "");
  }

  function enterResults(q) {
    if (!$("#thead").children.length) { renderHead(); renderFilters(); renderNotices(); }
    renderMeta();
    renderRows(true);
    const open = q && q.get("line");
    if (open && ROWS.some((r) => r.id === open)) openDrawer(open, false);
    else closeDrawer(false);
  }

  /* ---------- drawer ---------- */
  function fmtDate(d) { return d || null; }

  function evidenceRefs(ids) {
    return ids.map((id) => '<a class="eref" href="#ev-' + esc(id) + '" data-ev="' + esc(id) + '">' + esc(id) + "</a>").join(" ");
  }

  // Only web addresses become links; other locators stay plain text.
  function sourceHtml(locator) {
    return /^https?:\/\//i.test(locator || "")
      ? '<a href="' + esc(locator) + '" target="_blank" rel="noopener noreferrer">' + esc(locator) + "</a>"
      : esc(locator);
  }

  function aiIds(lc) {
    const ids = (lc.ai_evidence_ids || []).slice();
    (lc.pcn_classifications || []).forEach((n) => { if (ids.indexOf(n.evidence_id) < 0) ids.push(n.evidence_id); });
    return ids;
  }

  function classificationHtml(n) {
    return '<span class="pcn">AI classification: ' + esc(PCN_WORDS[n.category] || n.category) +
      (n.quote ? " · “" + esc(n.quote) + "”" : " · no verified quote") +
      (n.reason ? " (" + esc(UNCLEAR_REASONS[n.reason] || n.reason) + ")" : "") + "</span>";
  }

  // Each record that set the risk level, with what the AI contributed marked.
  function whyHtml(lc, byId) {
    if (!lc.evidence_ids.length) return '<p class="muted">No evidence record set this level.</p>';
    const ai = aiIds(lc);
    const notices = {};
    (lc.pcn_classifications || []).forEach((n) => { notices[n.evidence_id] = n; });
    return '<ul class="why">' + lc.evidence_ids.map((id) => {
      const e = byId[id];
      return "<li>" + evidenceRefs([id]) + (ai.indexOf(id) >= 0 ? AI_BADGE : "") +
        '<span class="claim">' + (e ? esc(e.claim) : '<span class="muted">This record was not carried with the run.</span>') + "</span>" +
        (e ? '<span class="src">' + esc(e.publisher || "Unknown publisher") + " · " + esc(e.published_on || e.retrieved_at) + "</span>" : "") +
        (notices[id] ? classificationHtml(notices[id]) : "") + "</li>";
    }).join("") + "</ul>";
  }

  function checksList(cls, icn, items) {
    return items.map((c) => '<li class="' + cls + '">' + icon(icn) + "<span>" + esc(c) + "</span></li>").join("");
  }

  function candidateHtml(p, cd) {
    const o = p.assessments[cd.candidate_id];
    const a = o && o.value;
    if (!a) return '<div class="cand"><h4><span class="part">' + esc(cd.proposed.value) + "</span></h4><p class=\"muted\">" + esc(cd.reason) + "</p><p class=\"muted\">Not assessed.</p></div>";
    const lc = a.lifecycle && a.lifecycle.value;
    const lcv = lc ? lifecycleView({ lifecycle: a.lifecycle }) : null;
    return '<div class="cand"><h4><span class="part">' + esc(cd.proposed.value) + '</span><span class="muted" style="font-weight:400;font-size:var(--t-sm)">' + esc(cd.reason) + "</span></h4>" +
      '<div class="row2"><span><span class="lbl">Technical fit</span>' + st(TECH[a.technical_status]) + '</span><span><span class="lbl">Availability</span>' + st(AVAIL[a.availability_status]) + "</span>" +
      (lcv ? '<span><span class="lbl">Lifecycle</span>' + st(lcv) + "</span>" : "") + "</div>" +
      '<ul class="checks">' + checksList("ok", "check", a.checks_passed) + checksList("bad", "cross", a.checks_failed) + checksList("unk", "help", a.checks_unknown) + "</ul>" +
      "<p>" + esc(a.explanation) + "</p>" +
      (a.checks_failed.length ? '<div class="callout">A failed check stands. An explanation cannot override it.</div>' : "") +
      (a.missing_information.length ? '<p class="subhead">Missing information</p><ul class="plain">' + a.missing_information.map((m) => "<li>" + esc(m) + "</li>").join("") + "</ul>" : "") +
      (a.limitations.length ? '<p class="subhead">Limits</p><ul class="plain">' + a.limitations.map((m) => "<li>" + esc(m) + "</li>").join("") + "</ul>" : "") + "</div>";
  }

  function drawerHtml(r, idx, total) {
    const p = r.p;
    const idv = p.identity.value;
    const lc = p.lifecycle.value;
    const head = p.line.headers || HEAD;
    const kv = p.line.raw_cells.map((c, i) => "<dt>" + esc(head[i] || "Column " + (i + 1)) + "</dt><dd>" + (c === "" || c == null ? '<span class="muted">(empty)</span>' : '<span class="mono">' + esc(c) + "</span>") + "</dd>").join("");

    let identity = "<p>" + st(r.idv) + "</p>";
    if (idv) {
      identity += "<p>" + esc(idv.explanation) + "</p>";
      if (idv.selected) identity += '<dl class="kv" style="margin-top:10px"><dt>Selected</dt><dd class="mono">' + esc(idv.selected.value) + "</dd></dl>";
      if (idv.candidates.length) identity += '<dl class="kv" style="margin-top:10px"><dt>Candidates</dt><dd>' + idv.candidates.map((c) => '<span class="mono">' + esc(c.value) + "</span>").join("<br>") + "</dd></dl>";
    }

    const c = p.candidates;
    const byId = {};
    const evid = p.evidence.concat(p.lifecycle.evidence || [], c.evidence || []).filter((e) => (byId[e.evidence_id] ? false : (byId[e.evidence_id] = e)));
    const ai = lc ? aiIds(lc) : [];

    let lifecycle = '<p class="risk-row"><span class="lbl">Risk level</span>' + st(r.risk) + "</p>" +
      "<p>" + st(r.lc) + "</p>" + (r.lc.sub ? '<p class="muted" style="margin-top:2px">' + esc(r.lc.sub) + "</p>" : "");
    if (lc) {
      lifecycle += "<p><strong>" + esc(lc.risk_summary) + "</strong></p>" +
        '<p class="subhead">Why this level</p><p>' + esc(lc.explanation) + "</p>" +
        '<p class="subhead">Evidence that set it</p>' + whyHtml(lc, byId);
    } else {
      lifecycle += p.lifecycle.issues.map((i) => "<p>" + esc(i.message) + "</p>").join("");
    }

    let repl;
    if (c.status === "failed") {
      repl = "<p>" + st(r.cv) + "</p>" + c.issues.map((i) => "<p>" + esc(i.message) + "</p>").join("") + '<div class="callout">Try again later. No candidates were assessed for this line.</div>';
    } else if (c.status === "complete" && !(c.value || []).length) {
      repl = "<p>" + st(r.cv) + '</p><p>The search finished and found no candidates for the requirements given.</p><div class="callout">A finished search with no results is different from a failed one.</div>';
    } else if (c.status === "complete") {
      repl = c.value.map((cd) => candidateHtml(p, cd)).join("");
    } else {
      repl = '<p class="muted">' + (r.cv.plain ? "No replacement needed while the lifecycle is active." : "Not attempted: " + (p.lifecycle.issues[0] ? esc(p.lifecycle.issues[0].message) : "an earlier step did not complete.")) + "</p>";
    }

    const evidence = evid.length
      ? '<ol class="evid">' + evid.map((e) =>
        '<li id="ev-' + esc(e.evidence_id) + '"><span class="eid">' + esc(e.evidence_id) + "</span>" + (ai.indexOf(e.evidence_id) >= 0 ? AI_BADGE : "") + '<span class="claim">' + esc(e.claim) + "</span>" +
        '<span class="src">' + esc(e.publisher || "Unknown publisher") + " · retrieved " + esc(e.retrieved_at) + (fmtDate(e.published_on) ? " · published " + esc(e.published_on) : "") + (fmtDate(e.effective_on) ? " · effective " + esc(e.effective_on) : "") + "</span>" +
        '<span class="src">' + sourceHtml(e.source_locator) + "</span>" +
        e.limitations.map((l) => '<span class="lim">Limit: ' + esc(l) + "</span>").join("") + "</li>").join("") + "</ol>"
      : '<p class="muted">No evidence was gathered for this line.</p>';

    const issues = r.issues.length
      ? '<div class="d-sec"><h3>Issues (' + r.issues.length + ')</h3><ul class="checks">' + r.issues.map((i) => '<li class="unk">' + icon("warn") + "<span>" + esc(i.message) + ' <span class="muted">(' + esc(i.kind) + ")</span></span></li>").join("") + "</ul></div>"
      : "";

    return '<div class="d-head"><h2 id="drawer-title" tabindex="-1"><span class="line-id">' + r.id + "</span> " + (r.part ? '<span class="part">' + esc(r.part) + "</span>" : '<span class="muted">No part number</span>') + "</h2>" +
      '<div class="d-tools"><button type="button" class="icon-btn" data-nav-row="-1" aria-label="Previous line"' + (idx <= 0 ? " disabled" : "") + ">" + icon("up") + '</button><button type="button" class="icon-btn" data-nav-row="1" aria-label="Next line"' + (idx >= total - 1 ? " disabled" : "") + ">" + icon("down") + '</button><button type="button" class="icon-btn" data-close aria-label="Close evidence">' + icon("close") + "</button></div>" +
      '<p class="d-sub">' + esc(r.ref) + " · " + esc(p.line.source_file) + " · " + esc(r.loc) + "</p></div>" +
      '<div class="d-body">' +
      '<div class="d-sec"><h3>Original row</h3><dl class="kv">' + kv + "</dl></div>" +
      '<div class="d-sec"><h3>Identity</h3>' + identity + "</div>" +
      '<div class="d-sec"><h3>Lifecycle</h3>' + lifecycle + "</div>" +
      '<div class="d-sec"><h3>Replacement candidates</h3>' + repl + "</div>" +
      '<div class="d-sec"><h3>Evidence</h3>' + evidence + "</div>" + issues +
      '<div class="d-sec"><p class="muted">Assessment support, not engineering approval.</p></div></div>';
  }

  function setBackgroundInert(on) {
    $$(".site, .skip, .results-head, .notices, .toolbar, .count, .table-wrap, .foot-note").forEach((el) => { el.inert = on; });
    const d = $("#drawer");
    if (on) { d.setAttribute("role", "dialog"); d.setAttribute("aria-modal", "true"); } else { d.removeAttribute("role"); d.removeAttribute("aria-modal"); }
  }

  function openDrawer(id, focus) {
    const rows = visibleRows();
    let idx = rows.findIndex((r) => r.id === id);
    let row = rows[idx];
    if (!row) { row = ROWS.find((r) => r.id === id); idx = -1; }
    if (!row) return;
    const wasOpen = R.open !== null;
    R.open = id;
    if (!wasOpen) R.lastFocus = document.activeElement;
    const inner = $("#drawer-inner");
    inner.innerHTML = drawerHtml(row, idx, rows.length);
    inner.scrollTop = 0;
    $("#drawer").inert = false;
    $("#grid").classList.add("is-open");
    $$("#tbody tr").forEach((tr) => { if (tr.dataset.id === id) tr.setAttribute("aria-current", "true"); else tr.removeAttribute("aria-current"); });
    const sel = $('#tbody tr[data-id="' + id + '"]');
    if (sel) sel.scrollIntoView({ block: "nearest", behavior: reduceMotion() ? "auto" : "smooth" });
    if (!overlayMode() && !wasOpen) {
      const top = $("#grid").getBoundingClientRect().top + window.scrollY - 56 - 12;
      if (window.scrollY < top) window.scrollTo({ top: top, behavior: reduceMotion() ? "auto" : "smooth" });
    }
    if (overlayMode()) { $("#scrim").hidden = false; setBackgroundInert(true); }
    if (focus !== false) window.setTimeout(() => $("#drawer-title").focus({ preventScroll: true }), 30);
  }

  function closeDrawer(restore) {
    const was = R.open;
    R.open = null;
    $("#grid").classList.remove("is-open");
    $("#drawer").inert = true;
    $("#scrim").hidden = true;
    setBackgroundInert(false);
    $$("#tbody tr").forEach((tr) => tr.removeAttribute("aria-current"));
    if (was && restore !== false) {
      const tr = $('#tbody tr[data-id="' + was + '"]');
      (tr || R.lastFocus || document.body).focus({ preventScroll: true });
    }
  }

  function stepRow(delta) {
    const rows = visibleRows();
    const idx = rows.findIndex((r) => r.id === R.open);
    const next = rows[idx + delta];
    if (next) openDrawer(next.id, true);
  }

  /* ---------- events ---------- */
  function bind() {
    window.addEventListener("hashchange", onRoute);
    $(".skip").addEventListener("click", (e) => { e.preventDefault(); const m = $("#main"); m.setAttribute("tabindex", "-1"); m.focus(); });

    $("#try-sample").addEventListener("click", () => { U.file = sampleFile(); location.hash = "#/upload"; });

    // upload
    const drop = $("#drop");
    $("#file").addEventListener("change", (e) => { handleFile(e.target.files[0]); e.target.value = ""; });
    ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("is-over"); }));
    ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("is-over"); }));
    drop.addEventListener("drop", (e) => handleFile(e.dataTransfer.files[0]));
    ["dragover", "drop"].forEach((t) => window.addEventListener(t, (e) => { if (!drop.contains(e.target)) e.preventDefault(); }));
    $("#use-sample").addEventListener("click", () => { setError(""); U.file = sampleFile(); renderFile(); });
    $("#file-clear").addEventListener("click", () => { U.file = null; setError(""); renderFile(); $("#file").focus(); });
    $("#to-2").addEventListener("click", () => goStep("2"));
    $$("[data-go]").forEach((b) => b.addEventListener("click", () => goStep(b.dataset.go)));
    $$("#stepper li").forEach((li) => $(".step-btn", li).addEventListener("click", () => goStep(li.dataset.step)));
    $("#scope").addEventListener("change", (e) => { if (e.target.name === "scope") U.scope = e.target.value; });
    $("#req-add").addEventListener("click", () => { addReq($("#req-input").value); $("#req-input").value = ""; $("#req-input").focus(); });
    $("#req-input").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#req-add").click(); } });
    $("#req-suggest").addEventListener("click", (e) => { const b = e.target.closest("[data-suggest]"); if (b) addReq(b.dataset.suggest); });
    $("#req-list").addEventListener("click", (e) => { const b = e.target.closest("[data-remove]"); if (b) { U.reqs.splice(Number(b.dataset.remove), 1); renderReqs(); } });
    $("#notes").addEventListener("input", (e) => { U.notes = e.target.value; });
    $("#run").addEventListener("click", startRun);
    $("#run-cancel").addEventListener("click", cancelRun);

    // results
    $("#q").addEventListener("input", (e) => { R.q = e.target.value; renderRows(false); if (R.open) openDrawer(R.open, false); });
    $("#filters").addEventListener("click", (e) => {
      const b = e.target.closest("[data-filter]");
      if (!b) return;
      R.filter = b.dataset.filter;
      renderFilters(); renderRows(false);
      $('[data-filter="' + R.filter + '"]').focus();
    });
    $("#clear-filters").addEventListener("click", () => { R.filter = "all"; R.q = ""; $("#q").value = ""; renderFilters(); renderRows(false); });
    $("#thead").addEventListener("click", (e) => {
      const b = e.target.closest("[data-sort]");
      if (!b || b.tagName !== "BUTTON") return;
      const k = b.dataset.sort;
      if (R.sort.key === k) R.sort.dir *= -1; else R.sort = { key: k, dir: k === "line" || k === "part" ? 1 : -1 };
      renderHead(); renderRows(false);
      $('.th-btn[data-sort="' + k + '"]').focus();
      if (R.open) openDrawer(R.open, false);
    });
    $("#sort-select").addEventListener("change", (e) => { R.sort = { key: e.target.value, dir: e.target.value === "line" || e.target.value === "part" ? 1 : -1 }; renderHead(); renderRows(false); });

    const tbody = $("#tbody");
    tbody.addEventListener("click", (e) => { const tr = e.target.closest("tr"); if (tr) openDrawer(tr.dataset.id, true); });
    tbody.addEventListener("keydown", (e) => {
      const tr = e.target.closest("tr");
      if (!tr) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDrawer(tr.dataset.id, true); }
      else if (e.key === "ArrowDown" && tr.nextElementSibling) { e.preventDefault(); tr.nextElementSibling.focus(); }
      else if (e.key === "ArrowUp" && tr.previousElementSibling) { e.preventDefault(); tr.previousElementSibling.focus(); }
    });
    $("#notices").addEventListener("click", (e) => {
      const t = e.target.closest("[data-notices]");
      if (t) { R.noticesOpen = !R.noticesOpen; renderNotices(); $("[data-notices]").focus(); return; }
      const b = e.target.closest("[data-open]"); if (b) { R.filter = "all"; R.q = ""; $("#q").value = ""; renderFilters(); renderRows(false); openDrawer(b.dataset.open, true); } });

    $("#drawer").addEventListener("click", (e) => {
      if (e.target.closest("[data-close]")) { closeDrawer(true); return; }
      const nav = e.target.closest("[data-nav-row]");
      if (nav) { stepRow(Number(nav.dataset.navRow)); return; }
      const ref = e.target.closest("[data-ev]");
      if (ref) {
        e.preventDefault();
        const li = document.getElementById("ev-" + ref.dataset.ev);
        if (li) { li.scrollIntoView({ block: "center", behavior: reduceMotion() ? "auto" : "smooth" }); li.classList.remove("flash"); void li.offsetWidth; li.classList.add("flash"); }
      }
    });
    $("#scrim").addEventListener("click", () => closeDrawer(true));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && R.open) { e.preventDefault(); closeDrawer(true); } });
    window.matchMedia("(max-width: 1099px)").addEventListener("change", () => { if (currentView !== "results") return; if (R.open) openDrawer(R.open, false); else setBackgroundInert(false); });
  }

  /* ---------- init ---------- */
  renderDemo();
  renderScopes();
  renderReqs();
  bind();
  onRoute();
})();

// Light / dark toggle. The initial theme is set by the inline script in index.html.
(function () {
  var root = document.documentElement;
  var btn = document.getElementById("theme-toggle");
  if (!btn) return;
  function sync() {
    var dark = root.dataset.theme === "dark";
    btn.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
  }
  btn.addEventListener("click", function () {
    var next = root.dataset.theme === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (e) {}
    sync();
  });
  sync();
})();
