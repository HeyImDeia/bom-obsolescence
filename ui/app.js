/* BOM Obsolescence UI. No build step.
   Live mode: served by the local server (python -m bom_scaffold.ui_server), which runs the
   uploaded BOM and returns the real RunResult (bom_scaffold/contracts.py).
   Mock mode: opened without the server (for example as a file), it shows window.MOCK_RUN
   (mock-data.js) and simulates the run, as the front-end prototype did. */
(function () {
  "use strict";

  const MOCK_RUN = window.MOCK_RUN;
  const HEAD = window.MOCK_BOM_HEADERS;
  let LIVE = false;          // set once /api/config answers
  let ODOO = false;          // live mode: the server has Odoo settings
  let RUN = MOCK_RUN;        // the run on the results page
  let RUN_META = null;       // live mode: the server's record of that run
  const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const overlayMode = () => window.matchMedia("(max-width: 1279px)").matches;

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (n) => '<svg class="i" aria-hidden="true"><use href="#i-' + n + '"/></svg>';
  const partHtml = (v) => esc(v).split(" ").map((t) => '<span class="nb">' + t + "</span>").join(" ");
  const st = (v) => '<span class="st ' + v.t + '">' + icon(v.i) + esc(v.l) + "</span>";

  /* ---------- state vocabulary: glyph + word, colour only reinforces ---------- */
  const IDENTITY = {
    // Neutral, not green: a resolved part number says nothing about risk, and green beside a red risk misleads.
    resolved: { i: "check", t: "neutral", l: "Resolved", rank: 0 },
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
  const SHORT_LABEL = { "Not recommended for new designs": "NRND", "End of life": "EOL" };
  // Labels as Python sets them in assess_lifecycle, in the prototype's words.
  const LABELS = { ACTIVE: "Active", NRND: "Not recommended for new designs", EOL: "End of life", OBSOLETE: "Obsolete" };

  function lifecycleView(p) {
    const o = p.lifecycle;
    if (o.status === "not_attempted") return { i: "dash", t: "neutral", l: "Blocked", sub: "Waiting on part identity", rank: 2, tag: "blocked" };
    if (o.status === "unsupported") return { i: "dash", t: "neutral", l: "Unsupported", sub: "Category not supported", rank: 2, tag: "unsupported" };
    if (o.status === "failed" || !o.value) return { i: "cross", t: "risk", l: "Failed", sub: "", rank: 4, tag: "failed" };
    const v = o.value;
    if (v.state === "conflicting") return { i: "differ", t: "warn", l: "Conflicting", sub: "Sources disagree", rank: 4, tag: "conflicting" };
    if (v.state === "unknown" || v.lifecycle_label === "UNKNOWN") return { i: "help", t: "neutral", l: "Unknown", sub: "No source states it", rank: 3, tag: "unknown" };
    if (v.state === "unsupported") return { i: "dash", t: "neutral", l: "Unsupported", sub: "", rank: 2, tag: "unsupported" };
    const label = LABELS[v.lifecycle_label] || v.lifecycle_label || "Known";
    const short = SHORT_LABEL[label] || label;
    const sub = short !== label ? label : "";
    if (label === "Active") return { i: "check", t: "ok", l: short, sub: sub, rank: 0, tag: "active" };
    if (label === "Obsolete") return { i: "cross", t: "risk", l: short, sub: sub, rank: 5, tag: "obsolete" };
    return { i: "warn", t: "warn", l: short, sub: sub, rank: 4, tag: "nrnd" };
  }

  function candidateView(p, lc) {
    const c = p.candidates;
    if (c.status === "failed") return { i: "cross", t: "risk", l: "Search failed", sub: "Not the same as none found", rank: 4, tag: "failed" };
    if (c.status === "complete" || (c.status === "partial" && (c.value || []).length)) {
      const list = c.value || [];
      if (!list.length) return { i: "dash", t: "neutral", l: "None found", sub: "Search completed", rank: 2, tag: "none" };
      const counts = { compatible: 0, undetermined: 0, incompatible: 0 };
      list.forEach((cd) => {
        const a = p.assessments[cd.candidate_id];
        const t = a && a.value ? a.value.technical_status : "undetermined";
        counts[t === "unsupported" ? "undetermined" : t] += 1;
      });
      const sub = ["compatible", "undetermined", "incompatible"].filter((k) => counts[k]).map((k) => counts[k] + " " + k).concat(c.status === "partial" ? "search partial" : "").filter(Boolean).join(" · ");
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

  // The line's own cells by accepted column role, like declared_fields in bom/reading.py.
  function declared(line) {
    const out = {};
    (line.column_roles || []).forEach((role, i) => {
      if (role && role.status === "accepted" && !(role.field in out)) out[role.field] = line.raw_cells[i] || "";
    });
    return out;
  }

  // A cell from a column the mapper did not accept but whose header names a part number
  // (for example "Manufacturer/MPN"). Shown as read, never used as the line's identity.
  const PART_HEADER = /\b(mpn|p\/?n|part)\b/i;
  function unreadPart(line) {
    const roles = line.column_roles || [];
    const i = (line.headers || []).findIndex((h, k) => !(roles[k] && roles[k].status === "accepted") && PART_HEADER.test(h) && String(line.raw_cells[k] || "").trim());
    return i < 0 ? null : { header: line.headers[i], value: String(line.raw_cells[i]).trim() };
  }

  function derive(p, order) {
    const cells = p.line.raw_cells;
    const idv = p.identity.value;
    const idState = idv ? idv.state : "unsupported";
    const lc = lifecycleView(p);
    // Real lines say which column is which; the mock lines use fixed positions.
    const f = p.line.column_roles ? declared(p.line) : { reference_designators: cells[0], part_identifier: cells[2], description: cells[3] };
    const part = f.part_identifier || f.distributor_pn || (idv && idv.selected ? idv.selected.value : "");
    const unread = !part && p.line.column_roles ? unreadPart(p.line) : null;
    const prefix = p.line.source_file + "#";
    const id = p.line.line_id;
    return {
      id: id, label: id.indexOf(prefix) === 0 ? "#" + id.slice(prefix.length) : id, order: order,
      ref: f.reference_designators || "", part: part || "", unread: unread, desc: f.description || f.value || "", loc: p.line.source_location,
      p: p, idState: idState, idv: IDENTITY[idState], lc: lc, risk: riskView(p), cv: candidateView(p, lc), issues: issuesOf(p)
    };
  }
  const MOCK_ROWS = MOCK_RUN.parts.map(derive);
  let ROWS = MOCK_ROWS;
  const where = (r) => [r.ref, r.loc].filter(Boolean).map(esc).join(" · ");
  const rowSel = (id) => '#tbody tr[data-id="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"]';

  const FILTERS = [
    { key: "all", label: "All lines", test: () => true },
    { key: "risk", label: "Lifecycle risk", test: (r) => r.risk.key === "high" || r.risk.key === "medium" },
    { key: "uncertain", label: "Conflicting or unknown", test: (r) => r.lc.tag === "conflicting" || r.lc.tag === "unknown" || r.risk.key === "unknown" },
    { key: "identity", label: "Identity problems", test: (r) => r.idState === "ambiguous" || r.idState === "unresolved" },
    { key: "failed", label: "Failed or unsupported", test: (r) => r.cv.tag === "failed" || r.lc.tag === "unsupported" || r.lc.tag === "failed" },
    { key: "clear", label: "No action", test: (r) => r.lc.tag === "active" }
  ];
  const COLUMNS = [
    { key: "line", label: "Line", cls: "c-line", rank: (r) => r.order },
    { key: "part", label: "Part as read", cls: "c-part", val: (r) => r.part || "~" },
    { key: "risk", label: "Risk", cls: "c-risk", rank: (r) => r.risk.rank },
    { key: "identity", label: "Identity", cls: "c-id", rank: (r) => r.idv.rank },
    { key: "lifecycle", label: "Lifecycle", cls: "c-lc", rank: (r) => r.lc.rank },
    { key: "cand", label: "Replacements", cls: "c-cand", rank: (r) => r.cv.rank },
    { key: "issues", label: "Issues", cls: "c-issues num", rank: (r) => r.issues.length }
  ];

  /* ---------- welcome demo ---------- */
  function renderDemo() {
    const shown = MOCK_ROWS.slice(0, 5);
    const rows = shown.map((r, i) =>
      '<tr class="' + (r.id === "L02" ? "is-on" : "") + '" style="--i:' + i + '">' +
      "<td><span class=\"line-id\">" + esc(r.label) + '</span><span class="desc">' + where(r) + "</span></td>" +
      '<td><span class="part">' + (r.part ? partHtml(r.part) : "No part number") + "</span></td>" +
      "<td>" + st(r.idv) + "</td>" +
      "<td>" + st(r.lc) + "</td></tr>"
    ).join("");
    const l02 = MOCK_ROWS[1].p;
    const cand = l02.candidates.value[0];
    const a = l02.assessments[cand.candidate_id].value;
    $("#demo").innerHTML =
      "<table><thead><tr><th>Line</th><th>Part as read</th><th>Identity</th><th>Lifecycle</th></tr></thead><tbody>" + rows + "</tbody></table>" +
      '<div class="mini"><h4>L02 · ' + esc(MOCK_ROWS[1].part) + "</h4><p>" + esc(l02.evidence[0].claim) + "</p>" +
      "<h4>Candidate " + esc(cand.proposed.value) + "</h4>" + st(TECH[a.technical_status]) +
      '<ul class="checks">' + checksList("ok", "check", a.checks_passed.slice(0, 2)) + "</ul></div>";
  }

  /* ---------- router ---------- */
  const VIEWS = { "": "welcome", upload: "upload", results: "results", dashboard: "dashboard", evidence: "evidence", runs: "runs" };
  let currentView = null;
  let runTimer = null;

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const parts = raw.split("?");
    return { path: parts[0].replace(/\/$/, ""), q: new URLSearchParams(parts[1] || "") };
  }

  function resetUpload() {
    U.file = null; U.reqs = []; U.notes = "";
    $("#notes").value = "";
    setError("");
    renderReqs();
  }

  function onRoute() {
    clearRun();
    $("#stepper").removeAttribute("aria-hidden");
    const r = parseHash();
    if (!(r.path in VIEWS) && currentView) return;
    const name = VIEWS[r.path] || "welcome";
    if (name === "upload" && currentView === "results") resetUpload();
    if (name === "upload" && r.q.get("sample") && !U.file && !LIVE) U.file = sampleFile();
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
    document.title = { welcome: "BOM Obsolescence", upload: "New assessment · BOM Obsolescence", results: "Results · BOM Obsolescence", dashboard: "Dashboard · BOM Obsolescence", evidence: "Evidence · BOM Obsolescence", runs: "Saved runs · BOM Obsolescence" }[name];
    if (animate && !document.startViewTransition) {
      view.classList.remove("is-entering");
      void view.offsetWidth;
      view.classList.add("is-entering");
    }
    if (name !== "upload") stopScene(); else prefetchScene();
    if (name === "welcome") enterWelcome();
    if (name === "upload" && LIVE && q.get("watch")) watchRun(q.get("watch"));
    else if (name === "upload") setStep(q.get("step") || "1", !changed);
    if (name === "results") enterResults(q);
    if (name === "dashboard") enterDashboard(q);
    if (name === "evidence") enterEvidence(q);
    if (name === "runs") enterRuns();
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
  // W5's requirement keys and labels (assessment.REQUIREMENTS). In live mode the server's list
  // replaces this one. The run is sent the keys; any other text is carried but not checked automatically.
  let REQUIREMENTS = [
    { key: "supply_voltage_range", label: "Same or wider voltage range" },
    { key: "temperature_range", label: "Same or wider temperature range" },
    { key: "package", label: "Same package" }
  ];
  const NOT_CHECKED = "not checked automatically";
  const reqKnown = (r) => REQUIREMENTS.find((q) => q.key === r);
  const reqHtml = (r) => { const q = reqKnown(r); return q ? esc(q.label) : esc(r) + ' <span class="muted">(' + NOT_CHECKED + ")</span>"; };
  let STAGES = ["Reading the file", "Preparing part identities", "Looking up lifecycle status", "Researching gaps and conflicts", "Finding replacement candidates", "Running checks and building the report"];
  let MAX_BYTES = 10 * 1024 * 1024;
  // The types W2 reads (bom/reading.py). In live mode the server's list replaces this one.
  let EXTS = ["csv", "tsv", "xlsx", "xlsm", "xls", "xlsb", "ods"];
  const POLL_MS = 2000;

  const U = { file: null, reqs: [], notes: "", step: "1" };

  const oneDp = (x) => x.toFixed(1).replace(/\.0$/, "");
  function fmtSize(n) { return n < 1024 ? n + " B" : n < 1048576 ? oneDp(n / 1024) + " KB" : oneDp(n / 1048576) + " MB"; }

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
    const rows = [HEAD].concat(MOCK_RUN.parts.map((p) => p.line.raw_cells));
    const text = rows.map((r) => r.join(",")).join("\n");
    return { name: MOCK_RUN.input_source, size: text.length, ext: "csv", rows: rows, sample: true };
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
    if (EXTS.indexOf(ext) < 0) { setError("“" + f.name + "” is not a supported type. Use " + EXTS.map((e) => e.toUpperCase()).join(", ") + "."); return; }
    if (f.size === 0) { setError("“" + f.name + "” is empty. Choose a file that contains a BOM."); return; }
    if (f.size > MAX_BYTES) { setError("“" + f.name + "” is " + fmtSize(f.size) + ". The limit is " + fmtSize(MAX_BYTES) + "."); return; }
    const file = { name: f.name, size: f.size, ext: ext, rows: null, sample: false, blob: f };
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
      $("#preview").innerHTML = LIVE
        ? '<p class="preview-cap">Spreadsheets have no row preview here. The local server reads every worksheet when the run starts, and lists any rows it cannot read in the results.</p>'
        : '<p class="preview-cap">A row preview is not available for this file type in the prototype. The file is accepted.</p>';
    }
  }

  function renderReqs() {
    const list = $("#req-list");
    list.hidden = !U.reqs.length;
    list.innerHTML = U.reqs.map((r, i) =>
      "<li><span>" + reqHtml(r) + '</span><button type="button" class="icon-btn" data-remove="' + i + '" aria-label="Remove requirement: ' + esc(reqKnown(r) ? reqKnown(r).label : r) + '">' + icon("close") + "</button></li>"
    ).join("");
    const left = REQUIREMENTS.filter((q) => U.reqs.indexOf(q.key) < 0);
    $("#req-suggest").innerHTML = left.map((q) => '<button type="button" class="chip" data-suggest="' + esc(q.key) + '">' + icon("plus") + esc(q.label) + "</button>").join("");
  }

  // Typed text that names a requirement (its label or key) becomes that key.
  function addReq(text) {
    let t = text.trim();
    const q = REQUIREMENTS.find((x) => x.key === t || x.label.toLowerCase() === t.toLowerCase());
    if (q) t = q.key;
    if (!t || U.reqs.some((r) => r.toLowerCase() === t.toLowerCase())) return;
    U.reqs.push(t);
    renderReqs();
  }

  function renderSummary() {
    const f = U.file;
    $("#summary").innerHTML =
      "<div><dt>BOM file</dt><dd>" + esc(f ? f.name : "None") + (f && f.rows ? '<span class="sub">' + (f.rows.length - 1) + " rows</span>" : "") + "</dd></div>" +
      "<div><dt>Requirements</dt><dd>" + (U.reqs.length ? "<ul>" + U.reqs.map((r) => "<li>" + reqHtml(r) + "</li>").join("") + "</ul>" : '<span class="muted">None added</span>') + "</dd></div>" +
      "<div><dt>Notes</dt><dd>" + (U.notes.trim() ? esc(U.notes.trim()) : '<span class="muted">None</span>') + "</dd></div>";
  }

  function setStep(step, sameView) {
    stopScene();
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

  /* ---------- upload: run (simulated in mock mode) ---------- */
  let runToken = 0;
  function clearRun() { runToken += 1; if (runTimer) { window.clearTimeout(runTimer); runTimer = null; } }

  /* ---------- running: the factory scene (factory-scene.js) ---------- */
  // Drawn over the running step while a run is shown; without WebGL the stage list stays instead.
  let scene = null, sceneWanted = false, sceneState = null;
  function prefetchScene() { if (window.FactoryScene) window.FactoryScene.load().catch(() => {}); }
  function startScene() {
    sceneWanted = true;
    if (scene || !window.FactoryScene) return;
    window.FactoryScene.load().then(() => {
      if (!sceneWanted || scene) return;
      $("#factory").hidden = false;
      scene = window.FactoryScene.mount($("#factory"));
      if (!scene) { $("#factory").hidden = true; return; }
      $(".upload-grid").classList.add("has-scene");
      $('.step[data-step="run"]').classList.add("has-scene");
      if (sceneState) scene.update(sceneState);
    }).catch(() => {});
  }
  function stopScene() {
    sceneWanted = false;
    sceneState = null;
    if (scene) { scene.destroy(); scene = null; }
    $("#factory").hidden = true;
    $(".upload-grid").classList.remove("has-scene");
    $('.step[data-step="run"]').classList.remove("has-scene");
  }
  function sceneUpdate(state) { sceneState = state; if (scene) scene.update(state); }

  function showRunStep() {
    $$(".step", $("#steps")).forEach((s) => { s.hidden = s.dataset.step !== "run"; });
    $("#stepper").setAttribute("aria-hidden", "true");
    $("#stages").innerHTML = STAGES.map((s) => '<li><span class="stage-mark" aria-hidden="true"></span><span>' + esc(s) + '</span><span class="stage-note"></span></li>').join("");
    $("#bar-fill").style.transform = "scaleX(0)";
    $("#steps").style.setProperty("--dir", 1);
    $("#run-cancel").textContent = LIVE ? "Stop watching" : "Cancel";
    $("#run-status").textContent = "Starting.";
    sceneUpdate({ stage: null, label: "Starting", status: LIVE ? "Waiting for the local server" : "Simulated run", fraction: 0 });
    startScene();
  }

  function startRun() {
    clearRun();
    if (!U.file) { goStep("1"); return; }
    if (LIVE) { uploadRun(); return; }
    showRunStep();
    const lis = $$("#stages li");
    // With the scene, each stage lasts about as long as the camera holds an area, so they move together.
    const per = reduceMotion() ? 120 : window.FactoryScene ? 9400 : 620;
    const total = MOCK_RUN.parts.length;
    const atRisk = MOCK_RUN.parts.filter((p) => ["high", "medium"].includes(riskView(p).key)).length;
    let i = 0;
    const tick = () => {
      if (i > 0) { lis[i - 1].classList.remove("is-active"); lis[i - 1].classList.add("is-done"); }
      $("#bar-fill").style.transform = "scaleX(" + i / STAGES.length + ")";
      const done = Math.round((total * Math.min(i, 4)) / 4);
      sceneUpdate({
        stage: i === STAGES.length ? null : i, stageNames: STAGES, partsDone: done, partsTotal: total, flaggedCount: Math.round((atRisk * done) / total),
        label: "Done", status: "Simulated run · " + done + " of " + total + " lines", fraction: i / STAGES.length
      });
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
    if (LIVE) { location.hash = U.file ? "#/upload?step=3" : "#/runs"; return; }
    setStep("3", true);
  }

  /* ---------- live mode: the local server ---------- */
  async function api(path, options) {
    const res = await fetch(path, Object.assign({ cache: "no-store" }, options || {}));
    let body = null;
    try { body = await res.json(); } catch (e) { body = null; }
    if (!res.ok) throw new Error((body && body.error) || "The local server answered " + res.status + ".");
    return body;
  }

  function fileBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  }

  function runFailed(message) {
    stopScene();
    $("#run-status").textContent = message;
    $("#run-cancel").textContent = "Back";
  }

  async function uploadRun() {
    const token = runToken;
    showRunStep();
    $("#run-status").textContent = "Sending the file to the local server.";
    $("#h-run").focus({ preventScroll: true });
    try {
      const body = JSON.stringify({ filename: U.file.name, content: await fileBase64(U.file.blob), requirements: U.reqs, notes: U.notes.trim() });
      const made = await api("api/runs", { method: "POST", headers: { "Content-Type": "application/json" }, body: body });
      if (token !== runToken) return;
      location.replace("#/upload?watch=" + encodeURIComponent(made.run_id));
    } catch (e) {
      if (token === runToken) runFailed("The run could not start: " + e.message);
    }
  }

  // Shows one run's progress from the server, asking again every 2 seconds.
  function watchRun(id) {
    clearRun();
    const token = runToken;
    showRunStep();
    $("#h-run").focus({ preventScroll: true });
    const poll = async () => {
      let s;
      try { s = await api("api/runs/" + encodeURIComponent(id)); } catch (e) {
        if (token !== runToken) return;
        if (/not found/i.test(e.message)) { runFailed("This run was not found in the runs folder."); return; }
        $("#run-status").textContent = "Lost contact with the local server. Trying again.";
        runTimer = window.setTimeout(poll, POLL_MS);
        return;
      }
      if (token !== runToken) return;
      showProgress(s);
      if (s.state === "complete") {
        runTimer = window.setTimeout(() => { $("#stepper").removeAttribute("aria-hidden"); location.hash = "#/results?run=" + encodeURIComponent(id); }, reduceMotion() ? 100 : 550);
      } else if (s.state === "failed" || s.state === "interrupted") {
        runFailed(s.error || "The run did not finish.");
      } else {
        runTimer = window.setTimeout(poll, POLL_MS);
      }
    };
    poll();
  }

  function showProgress(s) {
    const lis = $$("#stages li");
    (s.stages || []).forEach((mark, i) => {
      if (!lis[i]) return;
      lis[i].classList.toggle("is-done", mark === "done");
      lis[i].classList.toggle("is-active", mark === "active");
      lis[i].classList.toggle("is-skipped", mark === "skipped");
      $(".stage-note", lis[i]).textContent = mark === "skipped" ? "Not part of this run" : "";
    });
    $("#bar-fill").style.transform = "scaleX(" + (s.fraction || 0) + ")";
    sceneUpdate(sceneProgress(s));
    const active = (s.stages || []).indexOf("active");
    $("#run-status").textContent =
      s.state === "queued" ? "Waiting to start. Runs go one at a time." :
      s.state === "complete" ? "Done. Opening the results." :
      s.state === "running" && active >= 0 ? "Step " + (s.stage + 1) + " of " + STAGES.length + ": " + STAGES[s.stage] + "." + (s.detail ? " " + s.detail + "." : "") :
      s.state === "running" ? "Starting." : $("#run-status").textContent;
  }

  // The server's status as the scene reads it. The camera walks the areas in order on its own;
  // with reduced motion it shows current_stage, the step the run is on now.
  function sceneProgress(s) {
    const total = s.total || 0;
    const running = s.state === "running", complete = s.state === "complete";
    const stage = running ? (s.current_stage != null ? s.current_stage : s.stage) : null;
    const done = complete ? total : Math.max(0, (s.done || 0) - 1);
    const flagged = s.flagged || 0;
    const status =
      s.state === "queued" ? "Runs go one at a time" :
      complete ? "Opening the results" :
      running && total ? "Part " + Math.min(done + 1, total) + " of " + total + (flagged ? " · " + flagged + " at risk so far" : "") :
      running && stage != null ? "Now: " + STAGES[stage] : "Starting";
    return {
      stage: stage, stageNames: STAGES, partsDone: done, partsTotal: total, flaggedCount: flagged, fraction: s.fraction || 0, status: status,
      label: s.state === "queued" ? "Waiting to start" : complete ? "Done" : "Starting"
    };
  }

  /* ---------- results ---------- */
  const R = { noticesOpen: false, filter: "all", q: "", sort: { key: "risk", dir: -1 }, open: null, lastFocus: null };

  function visibleRows() {
    const f = FILTERS.find((x) => x.key === R.filter);
    const q = R.q.trim().toLowerCase();
    const rows = ROWS.filter((r) => f.test(r) && (!q || (r.id + " " + r.ref + " " + r.part + " " + (r.unread ? r.unread.value : "") + " " + r.desc).toLowerCase().indexOf(q) >= 0));
    const col = COLUMNS.find((c) => c.key === R.sort.key);
    rows.sort((a, b) => {
      let d;
      if (col.rank) d = col.rank(a) - col.rank(b); else { const x = col.val(a), y = col.val(b); d = x < y ? -1 : x > y ? 1 : 0; }
      if (d !== 0) return d * R.sort.dir;
      return a.order - b.order; // ties keep BOM order in either direction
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
    return '<tr tabindex="0" data-id="' + esc(r.id) + '"' + (R.open === r.id ? ' aria-current="true"' : "") + ' aria-controls="drawer" class="risk-' + r.risk.key + (animate ? " row-in" : "") + '" style="--i:' + i + '">' +
      '<td class="c-line"><span class="line-id">' + esc(r.label) + '</span><span class="desc">' + where(r) + "</span></td>" +
      '<td class="c-part"><span class="part">' + (r.part ? partHtml(r.part) : r.unread ? partHtml(r.unread.value) : '<span class="muted">No part number</span>') + "</span>" +
        (!r.part && r.unread ? '<span class="sub unread" title="Column “' + esc(r.unread.header) + '” was not recognised as a part number column">' + icon("help") + "Not read as a part number</span>" : "") +
        '<span class="desc">' + esc(r.desc) + "</span></td>" +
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
    $("#empty-title").textContent = ROWS.length ? "No lines match." : "No lines to show.";
    $("#empty-text").textContent = ROWS.length ? "Try a different search or filter." : RUN ? "No lines were read from this file. The notices above say why." : "No finished run yet. Start a new assessment.";
    $("#clear-filters").hidden = !ROWS.length;
    $("#parts").hidden = rows.length === 0;
    $("#count").textContent = "Showing " + rows.length + " of " + ROWS.length + " lines. Select a row to open its evidence.";
  }

  // The table row a run-level issue is about, when its scope names one.
  function issueLine(is) {
    const id = String(is.scope || "").replace(/^line:/, "");
    return ROWS.find((r) => r.id === id) || null;
  }

  function renderNotices() {
    const issues = RUN ? RUN.issues : [];
    const n = issues.length;
    $("#notices").hidden = !n;
    if (!n) { $("#notices").innerHTML = ""; return; }
    const open = R.noticesOpen;
    const lines = issues.filter(issueLine).length;
    const rows = issues.filter((is) => !issueLine(is) && is.source_location).length;
    const rest = n - lines - rows;
    const summary = [lines ? lines + " about single lines" : "", rows ? rows + " about rows in the file" : "", rest ? rest + " about the whole run" : ""].filter(Boolean).join(" · ");
    const head = '<li class="notice-sum">' + icon("warn") + "<span><strong>" + n + (n === 1 ? " notice." : " notices.") + "</strong> " + esc(summary) + '</span><button type="button" class="btn btn-secondary" data-notices aria-expanded="' + open + '">' + (open ? "Hide details" : "Details") + "</button></li>";
    $("#notices").innerHTML = head + (open ? issues.map((is) => {
      const row = issueLine(is);
      const at = row ? row.label : is.source_location;
      return "<li>" + icon("warn") + "<span>" + (at ? "<strong>" + esc(at) + ":</strong> " : "") + esc(is.message) + "</span>" +
        (row ? '<button type="button" class="btn btn-secondary" data-open="' + esc(row.id) + '">Show ' + esc(row.label) + "</button>" : "") + "</li>";
    }).join("") : "");
  }

  const RUN_STATUS = {
    complete: { i: "check", t: "ok", l: "Complete run" },
    partial: { i: "warn", t: "warn", l: "Partial run" },
    failed: { i: "cross", t: "risk", l: "Failed run" },
    unsupported: { i: "dash", t: "neutral", l: "Unsupported file" }
  };

  // The run's status, file, size, date and id, as the results and dashboard headers show them.
  function runMetaHtml() {
    const lines = "<span>" + ROWS.length + (ROWS.length === 1 ? " line read" : " lines read") + "</span>";
    if (LIVE) {
      if (!RUN) return '<span>No finished run yet.</span><a href="#/runs">See saved runs</a>';
      return st(RUN_STATUS[RUN.status] || RUN_STATUS.partial) +
        "<span>Results for " + esc(RUN_META.filename) + "</span>" + lines +
        "<span>" + esc(new Date(RUN_META.created_at).toLocaleString()) + "</span>" +
        '<span class="mono">' + esc(RUN_META.run_id) + "</span>";
    }
    const own = U.file && !U.file.sample ? U.file : null;
    return st(RUN_STATUS[RUN.status] || RUN_STATUS.partial) +
      "<span>Sample results for " + esc(RUN.input_source) + "</span>" + lines +
      '<span class="mono">' + esc(RUN.run_id) + "</span>" +
      "<span>Mock data</span>" +
      (own ? '<span class="own">Your file “' + esc(own.name) + "” was accepted. These are sample results, not an analysis of it.</span>" : "");
  }

  // Link parameters naming the shown run, so a page link reopens the same one.
  const runParam = () => (LIVE && RUN_META ? "run=" + encodeURIComponent(RUN_META.run_id) : "");
  const withRun = (path, extra) => { const q = [runParam()].concat(extra || []).filter(Boolean).join("&"); return q ? path + "?" + q : path; };

  function renderMeta() {
    $("#report-link").hidden = !(LIVE && RUN_META && RUN_META.has_report);
    renderOdoo();
    $("#dash-link").href = withRun("#/dashboard");
    if (LIVE && RUN) $("#report-link").href = "api/runs/" + encodeURIComponent(RUN_META.run_id) + "/report";
    $("#results-meta").innerHTML = runMetaHtml();
  }

  // Send to Odoo: the run becomes an Odoo BOM, its findings land on the products.
  function renderOdoo() {
    const sent = LIVE && RUN_META ? RUN_META.odoo : null;
    $("#odoo-send").hidden = !(LIVE && ODOO && RUN && RUN_META);
    $("#odoo-send").textContent = sent ? "Send to Odoo again" : "Send to Odoo";
    $("#odoo-link").hidden = !sent;
    if (sent) $("#odoo-link").href = sent.bom_url;
  }

  function odooSummary(sent) {
    const counts = sent.pushed.risk_counts;
    const tally = ["High", "Medium", "Low", "Unknown"].filter((k) => counts[k]).map((k) => counts[k] + " " + k).join(", ");
    const n = sent.pushed.products_updated;
    return "Sent to Odoo BOM “" + sent.bom_name + "”: " + n + (n === 1 ? " product" : " products") + " updated" + (tally ? " (" + tally + ")" : "") + "." +
      (sent.products_created ? " " + sent.products_created + " new " + (sent.products_created === 1 ? "product" : "products") + " created." : "") +
      (sent.rows_skipped ? " " + sent.rows_skipped + (sent.rows_skipped === 1 ? " row has" : " rows have") + " no manufacturer part number and was left out." : "");
  }

  async function sendToOdoo() {
    const meta = RUN_META;
    const button = $("#odoo-send");
    button.disabled = true;
    $("#odoo-status").textContent = "Sending to Odoo.";
    try {
      const sent = await api("api/runs/" + encodeURIComponent(meta.run_id) + "/odoo", { method: "POST" });
      meta.odoo = { bom_id: sent.bom_id, bom_name: sent.bom_name, bom_url: sent.bom_url };
      if (RUN_META === meta) { renderOdoo(); $("#odoo-status").textContent = odooSummary(sent); }
    } catch (e) {
      if (RUN_META === meta) $("#odoo-status").textContent = "Not sent to Odoo. " + e.message;
    } finally {
      button.disabled = false;
    }
  }

  function loadRun(run, meta) {
    RUN = run;
    RUN_META = meta;
    $("#odoo-status").textContent = "";
    ROWS = run ? run.parts.map(derive) : [];
    R.open = null;
    R.noticesOpen = false;
    R.filter = "all";
    R.q = "";
    R.sort = { key: "risk", dir: -1 };
    $("#q").value = "";
  }

  let resultsToken = 0;
  let shownRun;
  // Loads the run a page asks for (?run=, else the newest finished one). Resolves to
  // { ok } when the page should render, { error } when the run could not be opened,
  // or { stale } when the visitor has already moved on.
  async function ensureRun(q, view, loading) {
    const token = ++resultsToken;
    if (!LIVE) return { ok: true };
    let id = q && q.get("run");
    try {
      if (!id) {
        const done = (await api("api/runs")).runs.find((x) => x.state === "complete");
        id = done ? done.run_id : null;
      }
      if (!id) loadRun(null, null);
      else if (!RUN_META || RUN_META.run_id !== id) {
        if (loading) loading();
        const data = await api("api/runs/" + encodeURIComponent(id) + "/result");
        if (token !== resultsToken) return { stale: true };
        loadRun(data.run, data.meta);
      }
    } catch (e) {
      if (token !== resultsToken) return { stale: true };
      loadRun(null, null);
      return { error: e };
    }
    return token !== resultsToken || currentView !== view ? { stale: true } : { ok: true };
  }
  const cantOpen = (e) => '<span class="st risk">' + icon("cross") + "Could not open this run</span><span>" + esc(e.message) + '</span><a href="#/runs">See saved runs</a>';

  async function enterResults(q) {
    const got = await ensureRun(q, "results", () => { $("#results-meta").innerHTML = "<span>Loading the run.</span>"; });
    if (got.stale) return;
    if (got.error) { renderShown(); $("#results-meta").innerHTML = cantOpen(got.error); return; }
    const filter = q && q.get("filter");
    if (filter && FILTERS.some((f) => f.key === filter)) R.filter = filter;
    renderShown();
    renderFilters();
    const open = q && q.get("line");
    if (open && ROWS.some((r) => r.id === open)) openDrawer(open, false);
    else closeDrawer(false);
  }

  function renderShown() {
    if (shownRun !== RUN) { shownRun = RUN; renderHead(); renderFilters(); renderNotices(); }
    renderMeta();
    renderRows(true);
  }

  function flashRecord(li) {
    li.scrollIntoView({ block: "center", behavior: reduceMotion() ? "auto" : "smooth" });
    li.classList.remove("flash"); void li.offsetWidth; li.classList.add("flash");
  }

  /* ---------- dashboard ---------- */
  // One bar per level or state, each with its own icon and word, so colour only reinforces.
  const LIFECYCLE_ROWS = [
    { tag: "obsolete", l: "Obsolete" }, { tag: "nrnd", l: "NRND or end of life" }, { tag: "conflicting", l: "Conflicting" },
    { tag: "unknown", l: "Unknown" }, { tag: "failed", l: "Lookup failed" }, { tag: "blocked", l: "Blocked by identity" },
    { tag: "unsupported", l: "Unsupported" }, { tag: "active", l: "Active" }
  ];
  const RISK_FILTER = { high: "risk", medium: "risk", unknown: "uncertain", low: "clear" };
  const pct = (n, total) => (total ? Math.round((100 * n) / total) : 0);

  function barRow(o, total) {
    const label = st({ i: o.i, t: o.t, l: o.l });
    const tip = o.l + ": " + o.n + " of " + total + (total === 1 ? " line" : " lines") + " (" + pct(o.n, total) + "%)";
    const body = '<span class="bar-label">' + label + '</span><span class="bar-track"><span class="bar-fill ' + (o.fill || "") + '" style="--w:' + (total ? o.n / total : 0) + '"></span></span>' +
      '<span class="bar-n">' + o.n + "</span>";
    return o.href && o.n
      ? '<li><a class="bar-row" href="' + o.href + '" data-tip="' + esc(tip) + '">' + body + "</a></li>"
      : '<li><span class="bar-row" data-tip="' + esc(tip) + '">' + body + "</span></li>";
  }

  function tile(label, value, sub, href) {
    const inner = '<span class="tile-label">' + esc(label) + '</span><span class="tile-value">' + value + "</span>" + (sub ? '<span class="tile-sub">' + sub + "</span>" : "");
    return href ? '<a class="tile" href="' + href + '">' + inner + "</a>" : '<div class="tile">' + inner + "</div>";
  }

  function dashboardHtml() {
    const total = ROWS.length;
    const count = (test) => ROWS.filter(test).length;
    const results = (extra) => withRun("#/results", extra);
    const byRisk = (k) => count((r) => r.risk.key === k);
    const high = byRisk("high"), medium = byRisk("medium");
    const idProblems = count((r) => r.idState === "ambiguous" || r.idState === "unresolved");
    const withCands = ROWS.filter((r) => r.cv.tag === "found");
    const nCands = withCands.reduce((n, r) => n + (r.p.candidates.value || []).length, 0);
    const nCompatible = withCands.filter((r) => r.cv.t === "ok").length;
    const unknown = byRisk("unknown") + byRisk("none");

    const tiles = '<div class="tiles">' +
      tile("Lines read", total, RUN.issues.length ? RUN.issues.length + (RUN.issues.length === 1 ? " notice" : " notices") : "No notices", results()) +
      tile("At lifecycle risk", high + medium, high + " High · " + medium + " Medium", results(["filter=risk"])) +
      tile("Unknown or not assessed", unknown, "No source states the level", results(["filter=uncertain"])) +
      tile("Identity problems", idProblems, "Ambiguous or unresolved part numbers", results(["filter=identity"])) +
      tile("Replacement candidates", nCands, withCands.length + (withCands.length === 1 ? " line" : " lines") + " · " + nCompatible + " with a compatible candidate", "") +
      "</div>";

    const risk = ["High", "Unknown", "none", "Medium", "Low"].map((k) => {
      const v = RISK[k];
      return { i: v.i, t: v.t, l: v.l, n: byRisk(v.key), fill: "fill-" + v.t, href: RISK_FILTER[v.key] ? results(["filter=" + RISK_FILTER[v.key]]) : "" };
    });
    const life = LIFECYCLE_ROWS.map((x) => {
      const sample = ROWS.find((r) => r.lc.tag === x.tag);
      const v = sample ? sample.lc : { i: "dash", t: "neutral" };
      return { i: v.i, t: v.t, l: x.l, n: count((r) => r.lc.tag === x.tag), fill: "fill-plain" };
    }).filter((x) => x.n);

    const attention = ROWS.filter((r) => r.risk.key === "high" || r.risk.key === "medium")
      .sort((a, b) => b.risk.rank - a.risk.rank || a.order - b.order);
    const attentionHtml = attention.length
      ? '<ul class="attn">' + attention.slice(0, 8).map((r) =>
        '<li><a href="' + results(["line=" + encodeURIComponent(r.id)]) + '"><span class="attn-id"><span class="line-id">' + esc(r.label) + "</span>" +
        '<span class="part">' + (r.part ? partHtml(r.part) : '<span class="muted">No part number</span>') + "</span></span>" +
        '<span class="attn-st">' + st(r.risk) + st(r.lc) + "</span>" +
        '<span class="attn-cand">' + (r.cv.plain ? '<span class="muted">' + esc(r.cv.plain) + "</span>" : st(r.cv)) + "</span>" + icon("arrow") + "</a></li>").join("") + "</ul>" +
        (attention.length > 8 ? '<a class="link" href="' + results(["filter=risk"]) + '">All ' + attention.length + " lines at risk</a>" : "")
      : '<p class="muted">No line has a High or Medium risk level.</p>';

    const notices = RUN.issues.length
      ? '<ul class="dash-notices">' + RUN.issues.slice(0, 4).map((is) => "<li>" + icon("warn") + "<span>" + (is.source_location ? "<strong>" + esc(is.source_location) + ":</strong> " : "") + esc(is.message) + "</span></li>").join("") + "</ul>" +
        '<a class="link" href="' + results() + '">Read all notices with the results</a>'
      : '<p class="dash-clear">' + icon("check") + "<span>No run notices. Every row in the file was read.</span></p>";

    return tiles +
      '<div class="dash-grid">' +
      '<section class="panel"><h2>Risk level</h2><p class="panel-sub">Lines by the level Python set from the evidence.</p><ul class="bars">' + risk.map((o) => barRow(o, total)).join("") + "</ul></section>" +
      '<section class="panel"><h2>Lifecycle status</h2><p class="panel-sub">What the sources say about each part.</p><ul class="bars">' + life.map((o) => barRow(o, total)).join("") + "</ul></section>" +
      "</div>" +
      '<section class="panel"><h2>Needs attention</h2><p class="panel-sub">High risk first, then Medium. Open a line for its evidence.</p>' + attentionHtml + "</section>" +
      '<section class="panel"><h2>Run notices</h2>' + notices + "</section>";
  }

  async function enterDashboard(q) {
    const got = await ensureRun(q, "dashboard", () => { $("#dash-meta").innerHTML = "<span>Loading the run.</span>"; });
    if (got.stale) return;
    $("#dash-table").href = withRun("#/results");
    if (got.error) { $("#dash-meta").innerHTML = cantOpen(got.error); $("#dash-body").innerHTML = ""; return; }
    $("#dash-meta").innerHTML = runMetaHtml();
    $("#dash-table").hidden = !RUN;
    $("#dash-body").innerHTML = RUN ? dashboardHtml()
      : '<div class="empty"><strong>No finished run yet.</strong><span>Run an assessment, or open one from Saved runs.</span><a class="btn btn-secondary btn-sm" href="#/upload">New assessment</a></div>';
  }

  function showTip(e) {
    const tip = $("#dash-tip");
    const row = e.target.closest("[data-tip]");
    if (!row) { tip.hidden = true; return; }
    tip.textContent = row.dataset.tip;
    tip.hidden = false;
    const b = row.getBoundingClientRect();
    const x = Math.min(Math.max(8, (e.clientX || b.left + b.width / 2) - tip.offsetWidth / 2), document.documentElement.clientWidth - tip.offsetWidth - 8);
    tip.style.transform = "translate(" + Math.round(x) + "px," + Math.round(b.top - tip.offsetHeight - 8) + "px)";
  }

  /* ---------- evidence page for one line ---------- */
  async function enterEvidence(q) {
    const got = await ensureRun(q, "evidence", () => { $("#ev-meta").innerHTML = "<span>Loading the run.</span>"; });
    if (got.stale) return;
    const id = q.get("line");
    const r = ROWS.find((x) => x.id === id);
    $("#ev-back").href = withRun("#/results", r ? ["line=" + encodeURIComponent(r.id)] : []);
    if (got.error || !r) {
      $("#h-evidence").textContent = "Evidence";
      $("#ev-meta").innerHTML = got.error ? cantOpen(got.error) : "<span>This line is not in the run.</span>";
      $("#ev-body").innerHTML = "";
      return;
    }
    const lc = r.p.lifecycle.value;
    const list = evidenceList(r);
    $("#h-evidence").innerHTML = "Evidence for " + '<span class="line-id">' + esc(r.label) + "</span> " + (r.part ? '<span class="part">' + esc(r.part) + "</span>" : '<span class="muted">No part number</span>');
    $("#ev-meta").innerHTML = st(r.risk) + st(r.lc) + "<span>" + [r.ref, r.loc].filter(Boolean).map(esc).join(" · ") + "</span>" +
      "<span>" + list.evid.length + (list.evid.length === 1 ? " record" : " records") + "</span>";
    $("#ev-body").innerHTML =
      (lc ? '<section class="panel"><h2>Why this risk level</h2><p><strong>' + esc(lc.risk_summary) + "</strong></p><p>" + esc(lc.explanation) + "</p></section>" : "") +
      '<section class="panel"><h2>Evidence records</h2>' + list.html + "</section>" +
      '<p class="foot-note">Evidence marked <span class="ai-badge">AI</span> was found or classified by the Evidence Researcher, a language model. Assessment support only, not engineering approval.</p>';
    const target = q.get("ev") && document.getElementById("ev-" + q.get("ev"));
    if (target) window.setTimeout(() => flashRecord(target), 60);
  }

  /* ---------- saved runs (live mode) ---------- */
  const STATE_VIEW = {
    queued: { i: "help", t: "neutral", l: "Waiting" },
    running: { i: "half", t: "warn", l: "Running" },
    complete: { i: "check", t: "ok", l: "Finished" },
    failed: { i: "cross", t: "risk", l: "Failed" },
    interrupted: { i: "dash", t: "neutral", l: "Interrupted" }
  };

  async function enterRuns() {
    const list = $("#run-list");
    if (!LIVE) { list.innerHTML = '<li class="muted">Saved runs need the local server. Start it with <span class="mono">python -m bom_scaffold.ui_server</span>.</li>'; return; }
    list.innerHTML = '<li class="muted">Loading saved runs.</li>';
    let runs;
    try { runs = (await api("api/runs")).runs; } catch (e) { list.innerHTML = '<li class="muted">' + esc(e.message) + "</li>"; return; }
    if (currentView !== "runs") return;
    list.innerHTML = runs.length ? runs.map((x) => {
      const id = encodeURIComponent(x.run_id);
      const go = x.state === "complete"
        ? '<a class="btn btn-secondary btn-sm" href="#/dashboard?run=' + id + '">Dashboard</a>' +
          '<a class="btn btn-quiet btn-sm" href="#/results?run=' + id + '">Results</a>' +
          (x.has_report ? '<a class="btn btn-quiet btn-sm" href="api/runs/' + id + '/report" target="_blank" rel="noopener">Report</a>' : "")
        : x.state === "running" || x.state === "queued" ? '<a class="btn btn-secondary btn-sm" href="#/upload?watch=' + id + '">Show progress</a>' : "";
      const facts = [esc(new Date(x.created_at).toLocaleString()),
        x.line_count != null ? x.line_count + (x.line_count === 1 ? " line" : " lines") : "",
        x.run_status && RUN_STATUS[x.run_status] ? esc(RUN_STATUS[x.run_status].l) : "",
        x.requirements.length ? x.requirements.length + (x.requirements.length === 1 ? " requirement" : " requirements") : ""].filter(Boolean).join(" · ");
      return '<li><div class="run-main"><p><strong>' + esc(x.filename) + "</strong> " + st(STATE_VIEW[x.state] || STATE_VIEW.interrupted) + "</p>" +
        '<span class="sub">' + facts + '</span><span class="sub mono">' + esc(x.run_id) + "</span>" +
        (x.error ? '<span class="sub">' + esc(x.error) + "</span>" : "") + '</div><div class="run-go">' + go + "</div></li>";
    }).join("") : '<li class="muted">No runs yet. Start a new assessment to make one.</li>';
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
      '<ul class="checks">' + checksList("ok", "check", a.checks_passed) + checksList("bad", "cross", a.checks_failed) + checksList("unk", "help", a.checks_unknown) + checksList("unk", "dash", a.checks_not_run || []) + "</ul>" +
      "<p>" + esc(a.explanation) + "</p>" +
      (a.checks_failed.length ? '<div class="callout">A failed check stands. An explanation cannot override it.</div>' : "") +
      (a.missing_information.length ? '<p class="subhead">Missing information</p><ul class="plain">' + a.missing_information.map((m) => "<li>" + esc(m) + "</li>").join("") + "</ul>" : "") +
      (a.limitations.length ? '<p class="subhead">Limits</p><ul class="plain">' + a.limitations.map((m) => "<li>" + esc(m) + "</li>").join("") + "</ul>" : "") + "</div>";
  }

  const EVIDENCE_SHORT = 2;
  const evidenceHref = (lineId, evId) => withRun("#/evidence", ["line=" + encodeURIComponent(lineId)].concat(evId ? "ev=" + encodeURIComponent(evId) : []));

  // Every evidence record of a line, in full: sources, dates and limits.
  function evidenceList(r) {
    const p = r.p, lc = p.lifecycle.value, c = p.candidates;
    const byId = {};
    const evid = p.evidence.concat(p.lifecycle.evidence || [], c.evidence || []).filter((e) => (byId[e.evidence_id] ? false : (byId[e.evidence_id] = e)));
    const ai = lc ? aiIds(lc) : [];
    const setLevel = lc ? lc.evidence_ids : [];
    return { evid: evid, html: evid.length
      ? '<ol class="evid">' + evid.map((e) =>
        '<li id="ev-' + esc(e.evidence_id) + '"><span class="eid">' + esc(e.evidence_id) + "</span>" + (ai.indexOf(e.evidence_id) >= 0 ? AI_BADGE : "") +
        (setLevel.indexOf(e.evidence_id) >= 0 ? '<span class="set-level">Set the risk level</span>' : "") + '<span class="claim">' + esc(e.claim) + "</span>" +
        '<span class="src">' + esc(e.publisher || "Unknown publisher") + " · retrieved " + esc(e.retrieved_at) + (fmtDate(e.published_on) ? " · published " + esc(e.published_on) : "") + (fmtDate(e.effective_on) ? " · effective " + esc(e.effective_on) : "") + "</span>" +
        '<span class="src">' + sourceHtml(e.source_locator) + "</span>" +
        e.limitations.map((l) => '<span class="lim">Limit: ' + esc(l) + "</span>").join("") + "</li>").join("") + "</ol>"
      : '<p class="muted">No evidence was gathered for this line.</p>' };
  }

  function drawerHtml(r, idx, total) {
    const p = r.p;
    const idv = p.identity.value;
    const lc = p.lifecycle.value;
    const head = p.line.headers || (p.line.column_roles ? [] : HEAD);
    const kv = p.line.raw_cells.map((c, i) => "<dt>" + esc(head[i] || "Column " + (i + 1)).replace(/([\/_])/g, "$1<wbr>") + "</dt><dd>" + (c === "" || c == null ? '<span class="muted">(empty)</span>' : '<span class="mono">' + esc(c) + "</span>") + "</dd>").join("");

    let identity = "<p>" + st(r.idv) + "</p>";
    if (idv) {
      identity += "<p>" + esc(idv.explanation) + "</p>";
      if (idv.selected) identity += '<dl class="kv" style="margin-top:10px"><dt>Selected</dt><dd class="mono">' + esc(idv.selected.value) + "</dd></dl>";
      if (idv.candidates.length) identity += '<dl class="kv" style="margin-top:10px"><dt>Candidates</dt><dd>' + idv.candidates.map((c) => '<span class="mono">' + esc(c.value) + "</span>").join("<br>") + "</dd></dl>";
      // Approved alternates are listed by the BOM and never assessed, so no verdict is shown.
      if (idv.approved_alternates && idv.approved_alternates.length) identity += '<dl class="kv" style="margin-top:10px"><dt>Approved alternates in BOM</dt><dd>' + idv.approved_alternates.map((a) => '<span class="mono">' + esc(a.value) + "</span>" + (a.namespace ? " (" + esc(a.namespace) + ")" : "")).join("<br>") + '<br><span class="muted">Listed by the BOM, not assessed</span></dd></dl>';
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
    if (c.status !== "failed" && (c.value || []).length) {
      repl = (c.status === "partial"
        ? "<p>" + st(r.cv) + "</p>" + c.issues.map((i) => "<p>" + esc(i.message) + "</p>").join("") + '<div class="callout">The search partially completed; the candidates found are shown below.</div>'
        : "") + c.value.map((cd) => candidateHtml(p, cd)).join("");
    } else if (c.status === "failed") {
      repl = "<p>" + st(r.cv) + "</p>" + c.issues.map((i) => "<p>" + esc(i.message) + "</p>").join("") + '<div class="callout">Try again later. No candidates were assessed for this line.</div>';
    } else if (c.status === "complete" && !(c.value || []).length) {
      repl = "<p>" + st(r.cv) + '</p><p>The search finished and found no candidates for the requirements given.</p><div class="callout">A finished search with no results is different from a failed one.</div>';
    } else {
      repl = '<p class="muted">' + (r.cv.plain ? "No replacement needed while the lifecycle is active." : "Not attempted: " + (p.lifecycle.issues[0] ? esc(p.lifecycle.issues[0].message) : "an earlier step did not complete.")) + "</p>";
    }

    // The drawer keeps evidence short: the first records, one line each, and a link to the full page.
    const shown = evid.slice(0, EVIDENCE_SHORT);
    const evidence = evid.length
      ? '<ul class="evid evid-short">' + shown.map((e) =>
        '<li id="ev-' + esc(e.evidence_id) + '"><span class="eid">' + esc(e.evidence_id) + "</span>" + (ai.indexOf(e.evidence_id) >= 0 ? AI_BADGE : "") + '<span class="claim">' + esc(e.claim) + "</span>" +
        '<span class="src">' + esc(e.publisher || "Unknown publisher") + " · " + esc(e.published_on || e.retrieved_at) + "</span></li>").join("") + "</ul>" +
        '<a class="btn btn-secondary btn-sm ev-more" href="' + evidenceHref(r.id) + '">' +
        (evid.length > shown.length ? "See all " + evid.length + " evidence records" : "Open the evidence page") + icon("arrow") + "</a>"
      : '<p class="muted">No evidence was gathered for this line.</p>';

    const issues = r.issues.length
      ? '<div class="d-sec"><h3>Issues (' + r.issues.length + ')</h3><ul class="checks">' + r.issues.map((i) => '<li class="unk">' + icon("warn") + "<span>" + esc(i.message) + ' <span class="muted">(' + esc(i.kind) + ")</span></span></li>").join("") + "</ul></div>"
      : "";

    return '<div class="d-head"><h2 id="drawer-title" tabindex="-1"><span class="line-id">' + esc(r.label) + "</span> " + (r.part ? '<span class="part">' + esc(r.part) + "</span>" : '<span class="muted">No part number</span>') + "</h2>" +
      '<div class="d-tools"><button type="button" class="icon-btn" data-nav-row="-1" aria-label="Previous line"' + (idx <= 0 ? " disabled" : "") + ">" + icon("up") + '</button><button type="button" class="icon-btn" data-nav-row="1" aria-label="Next line"' + (idx >= total - 1 ? " disabled" : "") + ">" + icon("down") + '</button><button type="button" class="icon-btn" data-close aria-label="Close evidence">' + icon("close") + "</button></div>" +
      '<p class="d-sub">' + [r.ref, r.loc && r.loc.indexOf(p.line.source_file) >= 0 ? "" : p.line.source_file, r.loc].filter(Boolean).map(esc).join(" · ") + "</p></div>" +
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
    const sel = $(rowSel(id));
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
      const tr = $(rowSel(was));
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
    $("#req-add").addEventListener("click", () => { addReq($("#req-input").value); $("#req-input").value = ""; $("#req-input").focus(); });
    $("#req-input").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#req-add").click(); } });
    $("#req-suggest").addEventListener("click", (e) => { const b = e.target.closest("[data-suggest]"); if (b) addReq(b.dataset.suggest); });
    $("#req-list").addEventListener("click", (e) => { const b = e.target.closest("[data-remove]"); if (b) { U.reqs.splice(Number(b.dataset.remove), 1); renderReqs(); } });
    $("#notes").addEventListener("input", (e) => { U.notes = e.target.value; });
    $("#run").addEventListener("click", startRun);
    $("#run-cancel").addEventListener("click", cancelRun);

    // results
    $("#odoo-send").addEventListener("click", sendToOdoo);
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
        if (li) flashRecord(li);
        else if (R.open) location.hash = evidenceHref(R.open, ref.dataset.ev);
      }
    });
    $("#scrim").addEventListener("click", () => closeDrawer(true));
    $("#dash-body").addEventListener("pointermove", showTip);
    $("#dash-body").addEventListener("pointerleave", () => { $("#dash-tip").hidden = true; });
    $("#dash-body").addEventListener("focusin", showTip);
    $("#dash-body").addEventListener("focusout", () => { $("#dash-tip").hidden = true; });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && R.open) { e.preventDefault(); closeDrawer(true); } });
    window.matchMedia("(max-width: 1279px)").addEventListener("change", () => { if (currentView !== "results") return; if (R.open) openDrawer(R.open, false); else setBackgroundInert(false); });
  }

  /* ---------- init ---------- */
  // Live mode when the local server answers; otherwise the mock prototype.
  async function detectServer() {
    if (location.protocol !== "http:" && location.protocol !== "https:") return;
    try {
      const config = await api("api/config");
      LIVE = true;
      EXTS = config.extensions;
      MAX_BYTES = config.max_bytes;
      STAGES = config.stages;
      REQUIREMENTS = config.requirements;
      ODOO = !!config.odoo;
      loadRun(null, null);
    } catch (e) { LIVE = false; }
  }

  function applyMode() {
    document.documentElement.dataset.mode = LIVE ? "live" : "mock";
    $("#file").setAttribute("accept", EXTS.map((e) => "." + e).join(","));
    $("#drop-limit").textContent = "Up to " + fmtSize(MAX_BYTES);
    renderReqs();
  }

  renderDemo();
  renderReqs();
  bind();
  detectServer().then(() => { applyMode(); onRoute(); });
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
