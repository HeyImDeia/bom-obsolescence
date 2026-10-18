/* Run dashboard: KPI cards (a risk category bar and two progress circles), Chart.js bar
   charts, dropdown filters and a searchable lines table for one run. The card layout follows
   the Tremor "Support Dashboard" template as a visual reference; no Tremor code is used.
   Pure: app.js (and the saved HTML file) hand it a model and callbacks; it never calls the
   server or reads the address bar. See .claude/skills/interactive-dashboard-builder/SKILL.md. */
(function () {
  "use strict";

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (n) => '<svg class="i" aria-hidden="true"><use href="#i-' + n + '"/></svg>';
  const st = (v) => '<span class="st ' + v.t + '">' + icon(v.i) + esc(v.l) + "</span>";
  // Same pill anatomy as ui/app.js (this file is standalone, so the builder lives here too):
  // label · ride-along · ×N · affordance, warn/neutral tones, "+" folds and nav buttons.
  // The CSS is not duplicated: styles.css holds the pill rules, and saveDashboard embeds
  // styles.css whole, so the live view and the exported file share one stylesheet.
  function pillHtml(o) {
    const tone = o.tone === "warn" || o.tone === "neutral" ? " pill-" + o.tone : "";
    const attrs = (o.attrs || "") + (o.title ? ' title="' + esc(o.title) + '"' : "");
    const body = (o.label || "") +
      (o.mark ? " " + o.mark : "") +
      (o.q != null && o.q !== "" ? ' <span class="q">&middot; &quot;' + esc(o.q) + '&quot;</span>' : "") +
      (o.count > 1 ? ' <span class="n">&times;' + o.count + "</span>" : "");
    if (o.kind === "nav") return '<button type="button" class="pill is-nav' + tone + '"' + attrs + ">" + body + icon("arrow") + "</button>";
    if (o.receipt != null) return '<details class="pill' + tone + '"' + attrs + '><summary>' + body + '</summary><p>' + esc(o.receipt) + "</p></details>";
    return '<span class="pill' + tone + '"' + attrs + ">" + body + "</span>";
  }
  // A state marked quiet (see app.js IDENTITY) is the default, not a badge, so it shows its word only.
  const idSt = (v) => (v && v.q ? '<span class="muted">' + esc(v.l) + "</span>" : st(v));
  const pct = (n, total) => (total ? Math.round((100 * n) / total) : 0);
  const lines = (n) => n + (n === 1 ? " line" : " lines");
  const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Fixed category orders (never re-sorted by count). Words match the results table.
  const DIMENSIONS = [
    { key: "risk", label: "Risk level", title: "Risk level", sub: "Lines by the level Python set from the evidence.", status: true, keepZeros: true,
      order: ["high", "unknown", "none", "medium", "low"],
      // Every risk level is shown, so a level no line has still needs its word and icon.
      defaults: { high: { l: "High", t: "risk", i: "cross" }, unknown: { l: "Unknown", t: "warn", i: "help" }, none: { l: "Not assessed", t: "neutral", i: "dash" },
        medium: { l: "Medium", t: "medium", i: "warn" }, low: { l: "Low", t: "ok", i: "check" } } },
    { key: "life", label: "Lifecycle", title: "Lifecycle status", sub: "What the sources say about each part.",
      order: ["obsolete", "nrnd", "conflicting", "unknown", "failed", "blocked", "unsupported", "active"],
      words: { nrnd: "NRND or end of life", failed: "Lookup failed", blocked: "Blocked on the part number" } },
    { key: "identity", label: "Part number", title: "Part number", sub: "Whether each line names one part number.",
      order: ["resolved", "ambiguous", "unresolved", "unsupported"] },
    { key: "repl", label: "Replacements", title: "Replacement search", sub: "Whether candidates were looked for and found.",
      order: ["found", "none", "failed", "notattempted", "notneeded"],
      words: { found: "Candidates found", none: "None found", failed: "Search failed", notattempted: "Not attempted", notneeded: "Not needed" } }
  ];
  // The risk level is drawn by the category bar card, so the bar charts cover the other two.
  const CHARTED = ["life", "repl"];
  const RING_R = 42, RING_C = 2 * Math.PI * RING_R;
  // Status tokens belong to risk level only; the other charts are magnitudes in one hue.
  const RISK_TOKEN = { high: "--risk", unknown: "--warn", none: "--neutral", medium: "--medium", low: "--ok" };
  const ROW_PX = 34;
  const PAGE = 50;
  const COLUMNS = [
    { key: "line", label: "Line" }, { key: "part", label: "Part" }, { key: "risk", label: "Risk" },
    { key: "life", label: "Lifecycle" }, { key: "identity", label: "Part number" }, { key: "repl", label: "Replacements" }
  ];

  function token(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  // Word, tone and icon of a category, taken from the first row that has it.
  function category(rows, dim, key) {
    const r = rows.find((x) => x[dim.key].key === key);
    const base = r ? r[dim.key] : (dim.defaults && dim.defaults[key]) || { l: key, t: "neutral", i: "dash" };
    return { key: key, l: (dim.words && dim.words[key]) || base.l, t: base.t, i: base.i };
  }

  // Draws each bar's value just past its end, in ink, so no number depends on colour.
  const tipLabels = {
    id: "tipLabels",
    afterDatasetsDraw(chart) {
      const ctx = chart.ctx;
      const meta = chart.getDatasetMeta(0);
      ctx.save();
      ctx.fillStyle = token("--ink");
      ctx.font = "600 12px " + getComputedStyle(document.body).fontFamily;
      ctx.textBaseline = "middle";
      meta.data.forEach((bar, i) => { ctx.fillText(String(chart.data.datasets[0].data[i]), bar.x + 6, bar.y); });
      ctx.restore();
    }
  };

  function ring(name) {
    return '<div class="ring" role="img" data-ring="' + name + '"><svg viewBox="0 0 100 100" aria-hidden="true">' +
      '<circle class="ring-track" cx="50" cy="50" r="' + RING_R + '"/>' +
      '<circle class="ring-arc" cx="50" cy="50" r="' + RING_R + '" stroke-dasharray="' + RING_C.toFixed(2) + '" style="stroke-dashoffset:' + RING_C.toFixed(2) + '"/></svg>' +
      '<span class="ring-val"></span></div>';
  }

  function mount(host, model, opts) {
    opts = opts || {};
    const linkFor = opts.linkFor || (() => null);
    const all = model.rows;
    const filters = { risk: "", life: "", identity: "", repl: "" };
    const charts = {};
    const table = { key: "risk", dir: -1, page: 0, q: "" };
    const riskDim = DIMENSIONS[0];
    // Categories each dimension offers: those present in the run (risk keeps all).
    const offered = {};
    DIMENSIONS.forEach((d) => { offered[d.key] = d.order.filter((k) => d.keepZeros || all.some((r) => r[d.key].key === k)).map((k) => category(all, d, k)); });

    host.innerHTML =
      '<div class="dash-filters" role="group" aria-label="Filter the dashboard">' +
      DIMENSIONS.map((d) => '<label class="dash-filter"><span>' + esc(d.label) + '</span><select data-dim="' + d.key + '" id="dash-f-' + d.key + '">' +
        '<option value="">All</option>' + offered[d.key].map((c) => '<option value="' + c.key + '">' + esc(c.l) + "</option>").join("") + "</select></label>").join("") +
      '<button type="button" class="btn btn-quiet btn-sm" data-clear hidden>Clear filters</button>' +
      '<p class="dash-count" role="status" aria-live="polite"></p>' +
      (opts.onSave ? '<button type="button" class="btn btn-secondary btn-sm dash-save" data-save>Save as HTML</button>' : "") +
      "</div>" +
      '<p class="dash-save-status" role="status" aria-live="polite"></p>' +
      '<dl class="kpis">' +
        '<div class="kpi"><dt>Lines by risk level</dt><dd class="kpi-big"><span data-k="total"></span><span class="kpi-of" data-k="of"></span></dd>' +
          '<div class="cbar" role="img" data-k="cbar">' + offered.risk.map((c) => '<button type="button" class="cbar-seg fill-' + c.t + '" data-pick="risk:' + c.key + '" aria-label="' + esc(c.l) + '"></button>').join("") + "</div>" +
          '<ul class="kpi-legend pills">' + offered.risk.map((c) => '<li><button type="button" class="pill is-led" data-pick="risk:' + c.key + '" aria-pressed="false">' +
            '<span class="sw fill-' + c.t + '" aria-hidden="true"></span><span class="kpi-pct" data-pct="' + c.key + '"></span>' + esc(c.l) + ' <span class="muted" data-n="' + c.key + '"></span></button></li>').join("") + "</ul></div>" +
        '<div class="kpi"><dt>Part number</dt><div class="kpi-ring-row"><dd class="kpi-stats pills">' +
          '<button type="button" class="pill is-led" data-pick="identity:resolved" aria-pressed="false"><span class="sw fill-plain" aria-hidden="true"></span>Identified <span class="kpi-num" data-k="idOk"></span></button>' +
          '<div class="pill"><span class="sw fill-track" aria-hidden="true"></span>Not identified <span class="kpi-num" data-k="idBad"></span></div>' +
          "</dd>" + ring("id") + "</div>" +
          '<p class="kpi-sub" data-k="idWhy"></p></div>' +
        '<div class="kpi"><dt>Replacement coverage</dt><div class="kpi-ring-row"><dd class="kpi-stats pills">' +
          '<div class="pill"><span class="sw fill-plain" aria-hidden="true"></span>At risk, candidates found<span class="kpi-num" data-k="covOk"></span></div>' +
          '<div class="pill"><span class="sw fill-track" aria-hidden="true"></span>At risk, none yet<span class="kpi-num" data-k="covBad"></span></div>' +
          "</dd>" + ring("cov") + '</div><p class="kpi-sub" data-k="covNote"></p></div>' +
      "</dl>" +
      '<div class="dash-grid">' + CHARTED.map((k) => {
        const d = DIMENSIONS.find((x) => x.key === k);
        return '<section class="panel chart-panel" data-chart="' + k + '"><h2>' + esc(d.title) + '</h2><p class="panel-sub">' + esc(d.sub) + "</p>" +
          '<div class="chart-box"><canvas role="img"></canvas></div><table class="sr-only"><caption>' + esc(d.title) + '</caption><thead><tr><th scope="col">Category</th><th scope="col">Lines</th></tr></thead><tbody></tbody></table></section>';
      }).join("") + "</div>" +
      '<section class="panel"><h2>Needs attention</h2><p class="panel-sub">High risk first, then Medium, within the filters above.</p><div data-attn></div></section>' +
      '<section class="panel"><div class="table-head"><div><h2>Lines</h2><p class="panel-sub">Every line within the filters. Select a column to sort' + (linkFor("line", "") ? ", or a line to open its evidence" : "") + ".</p></div>" +
        '<div class="search dash-search"><svg class="i" aria-hidden="true"><use href="#i-search"/></svg><input type="search" id="dash-q" placeholder="Search lines or part numbers" aria-label="Search lines or part numbers" autocomplete="off"></div></div><div class="dash-table-wrap"><table class="dash-table"><thead><tr></tr></thead><tbody></tbody></table></div>' +
      '<div class="dash-pager"><p class="dash-page-n"></p><button type="button" class="btn btn-quiet btn-sm" data-page="-1">Previous</button><button type="button" class="btn btn-quiet btn-sm" data-page="1">Next</button></div></section>' +
      '<section class="panel"><h2>Run notices</h2><div data-notices></div></section>' +
      (model.meta.date ? '<p class="dash-asof">Data as of ' + esc(model.meta.date) + " · run " + esc(model.meta.runId) + "</p>" : "") +
      '<div class="dash-tip" role="tooltip" hidden></div>';

    const $ = (sel) => host.querySelector(sel);
    const shown = () => all.filter((r) => Object.keys(filters).every((k) => !filters[k] || r[k].key === filters[k]));

    function counts(rows, dim) {
      const n = {};
      offered[dim.key].forEach((c) => { n[c.key] = 0; });
      rows.forEach((r) => { if (r[dim.key].key in n) n[r[dim.key].key] += 1; });
      return offered[dim.key].map((c) => Object.assign({ n: n[c.key] }, c));
    }

    const set = (k, text) => { host.querySelector('[data-k="' + k + '"]').textContent = text; };
    const setHtml = (k, html) => { host.querySelector('[data-k="' + k + '"]').innerHTML = html; };
    const share = (n, total) => pct(n, total) + "%";

    // A progress circle: a track and an arc whose length is the share, the share written inside.
    function setRing(name, n, total, tip) {
      const el = host.querySelector('[data-ring="' + name + '"]');
      const none = !total;
      el.querySelector(".ring-arc").style.strokeDashoffset = String(RING_C * (1 - (none ? 0 : n / total)));
      el.querySelector(".ring-val").textContent = none ? "–" : share(n, total);
      el.setAttribute("aria-label", tip);
      el.dataset.tip = tip;
    }

    function renderKpis(rows) {
      const total = rows.length;
      set("total", total);
      set("of", total === all.length ? lines(total).replace(/^\d+ /, "") : "of " + lines(all.length));
      // Category bar: one segment per risk level, widths by count, 2px gaps between them.
      const risk = counts(rows, riskDim);
      risk.forEach((c) => {
        const seg = host.querySelector('.cbar-seg[data-pick="risk:' + c.key + '"]');
        seg.style.flexGrow = String(c.n);
        seg.hidden = !c.n;
        seg.dataset.tip = c.l + ": " + c.n + " of " + lines(total) + " (" + share(c.n, total) + ")";
        seg.classList.toggle("is-dim", !!filters.risk && filters.risk !== c.key);
        host.querySelector('[data-pct="' + c.key + '"]').textContent = share(c.n, total);
        host.querySelector('[data-n="' + c.key + '"]').textContent = "· " + c.n;
        host.querySelector('[data-pick="risk:' + c.key + '"]').setAttribute("aria-pressed", String(filters.risk === c.key));
      });
      host.querySelector('[data-k="cbar"]').setAttribute("aria-label", "Lines by risk level: " + risk.map((c) => c.l + " " + c.n).join(", ") + ".");
      // Part number ring: share of lines that name one part number.
      const by = (k, v) => rows.filter((r) => r[k].key === v).length;
      const ok = by("identity", "resolved"), amb = by("identity", "ambiguous"), unres = by("identity", "unresolved"), unsup = by("identity", "unsupported");
      set("idOk", share(ok, total) + " · " + ok);
      set("idBad", share(total - ok, total) + " · " + (total - ok));
      // The reasons the ring is not full, one counted pill each.
      setHtml("idWhy", [amb, unres, unsup].map((n, i) => [n, ["ambiguous", "not identified", "unsupported"][i]])
        .filter((x) => x[0]).map((x) => pillHtml({ label: esc(String(x[0])) + " " + x[1] })).join(""));
      host.querySelector('[data-pick="identity:resolved"]').setAttribute("aria-pressed", String(filters.identity === "resolved"));
      setRing("id", ok, total, "Identified: " + ok + " of " + lines(total) + " (" + share(ok, total) + ")");
      // Coverage ring: of the lines at High or Medium risk, how many have candidates.
      const atRisk = rows.filter((r) => r.risk.key === "high" || r.risk.key === "medium");
      const covered = atRisk.filter((r) => r.repl.key === "found").length;
      const compatible = atRisk.filter((r) => r.repl.compatible).length;
      set("covOk", covered);
      set("covBad", atRisk.length - covered);
      if (atRisk.length) setHtml("covNote", pillHtml({ label: esc(String(compatible)) + " of " + esc(lines(atRisk.length)) + " at risk have a compatible candidate" }));
      else set("covNote", "No line here is at High or Medium risk.");
      setRing("cov", covered, atRisk.length, atRisk.length ? "Candidates found for " + covered + " of " + lines(atRisk.length) + " at risk (" + share(covered, atRisk.length) + ")" : "No line at High or Medium risk");
    }

    function fallbackBars(data, total, dim) {
      return '<ul class="bars">' + data.map((c) => '<li><span class="bar-row"><span class="bar-label">' + st(c) + '</span><span class="bar-track"><span class="bar-fill ' +
        (dim.status ? "fill-" + c.t : "fill-plain") + '" style="--w:' + (total ? c.n / total : 0) + '"></span></span><span class="bar-n">' + c.n + "</span></span></li>").join("") + "</ul>";
    }

    function renderChart(key, rows) {
      if (CHARTED.indexOf(key) < 0) return;
      const dim = DIMENSIONS.find((d) => d.key === key);
      const panel = $('[data-chart="' + key + '"]');
      const data = counts(rows, dim);
      const total = rows.length;
      panel.querySelector("tbody").innerHTML = data.map((c) => "<tr><td>" + esc(c.l) + "</td><td>" + c.n + "</td></tr>").join("");
      const box = panel.querySelector(".chart-box");
      if (!window.Chart) {
        box.style.height = "";
        box.innerHTML = fallbackBars(data, total, dim);
        return;
      }
      const canvas = box.querySelector("canvas");
      canvas.setAttribute("aria-label", dim.title + ": " + data.map((c) => c.l + " " + c.n).join(", ") + ", of " + lines(total) + ".");
      box.style.height = data.length * ROW_PX + 36 + "px"; // bars plus the value axis
      const colors = data.map((c) => {
        const base = token(dim.status ? RISK_TOKEN[c.key] : "--accent");
        return filters[key] && filters[key] !== c.key ? base + "55" : base;
      });
      if (charts[key]) {
        const ch = charts[key];
        ch.data.labels = data.map((c) => c.l);
        ch.data.datasets[0].data = data.map((c) => c.n);
        ch.data.datasets[0].backgroundColor = colors;
        ch.options.scales.x.suggestedMax = Math.max(1, ...data.map((c) => c.n));
        ch.$keys = data.map((c) => c.key);
        ch.$total = total;
        ch.update("none");
        return;
      }
      const ch = new window.Chart(canvas, {
        type: "bar",
        data: { labels: data.map((c) => c.l), datasets: [{ data: data.map((c) => c.n), backgroundColor: colors, borderRadius: 4, borderSkipped: "start", barThickness: 14, maxBarThickness: 24 }] },
        options: {
          indexAxis: "y", responsive: true, maintainAspectRatio: false, animation: reduceMotion() ? false : { duration: 300 },
          layout: { padding: { right: 28 } },
          scales: {
            x: { beginAtZero: true, suggestedMax: Math.max(1, ...data.map((c) => c.n)), ticks: { precision: 0, color: token("--muted") }, grid: { color: token("--rule") }, border: { display: false } },
            y: { ticks: { color: token("--ink"), font: { weight: 600 } }, grid: { display: false }, border: { color: token("--rule-strong") } }
          },
          plugins: {
            legend: { display: false },
            tooltip: { displayColors: false, callbacks: { label: (it) => it.raw + " of " + lines(ch.$total) + " (" + pct(it.raw, ch.$total) + "%)" } }
          },
          onHover: (e, els) => { e.native.target.style.cursor = els.length ? "pointer" : "default"; },
          onClick: (e, els) => {
            if (!els.length) return;
            const k = ch.$keys[els[0].index];
            filters[key] = filters[key] === k ? "" : k;
            table.page = 0;
            $('select[data-dim="' + key + '"]').value = filters[key];
            render();
          }
        },
        plugins: [tipLabels]
      });
      ch.$keys = data.map((c) => c.key);
      ch.$total = total;
      charts[key] = ch;
    }

    function renderAttention(rows) {
      const at = rows.filter((r) => r.risk.key === "high" || r.risk.key === "medium")
        .sort((a, b) => (a.risk.key === b.risk.key ? 0 : a.risk.key === "high" ? -1 : 1));
      const part = (r) => (r.part ? '<span class="part">' + esc(r.part) + "</span>" : '<span class="muted">No part number</span>');
      $("[data-attn]").innerHTML = at.length
        ? '<ul class="attn">' + at.slice(0, 8).map((r) => {
          const body = '<span class="attn-id"><span class="line-id">' + esc(r.label) + "</span>" + part(r) + "</span>" +
            '<span class="attn-st">' + st(r.risk) + st(r.life) + '</span><span class="attn-cand">' + st(r.repl) + "</span>";
          const href = linkFor("line", r.id);
          return href ? '<li><a href="' + esc(href) + '">' + body + icon("arrow") + "</a></li>" : '<li><span class="attn-row">' + body + "</span></li>";
        }).join("") + "</ul>" + (at.length > 8 ? '<p class="panel-sub">and ' + lines(at.length - 8) + " more in the results table.</p>" : "")
        : '<p class="muted">' + (rows.length === all.length ? "No line has a High or Medium risk level." : "No High or Medium line matches these filters.") + "</p>";
    }

    // Position of a row's state in its fixed order, for sorting; ties keep BOM order.
    const rankOf = (dim, r) => { const d = DIMENSIONS.find((x) => x.key === dim); return d.order.length - d.order.indexOf(r[dim].key); };
    function renderTable(rows) {
      const head = host.querySelector(".dash-table thead tr");
      head.innerHTML = COLUMNS.map((c) => {
        const on = table.key === c.key;
        return '<th scope="col" aria-sort="' + (on ? (table.dir === 1 ? "ascending" : "descending") : "none") + '"><button type="button" class="th-btn" data-sort="' + c.key + '">' + esc(c.label) + icon(on ? (table.dir === 1 ? "up" : "down") : "sort") + "</button></th>";
      }).join("");
      const order = new Map(all.map((r, i) => [r.id, i]));
      const q = table.q.trim().toLowerCase();
      if (q) rows = rows.filter((r) => (r.label + " " + r.id + " " + (r.part || "") + " " + (r.ref || "")).toLowerCase().indexOf(q) >= 0);
      const sorted = rows.slice().sort((a, b) => {
        let d;
        if (table.key === "line") d = order.get(a.id) - order.get(b.id);
        else if (table.key === "part") d = (a.part || "~").localeCompare(b.part || "~");
        else d = rankOf(table.key, a) - rankOf(table.key, b);
        return d * table.dir || order.get(a.id) - order.get(b.id);
      });
      const pages = Math.max(1, Math.ceil(sorted.length / PAGE));
      table.page = Math.min(table.page, pages - 1);
      const from = table.page * PAGE, slice = sorted.slice(from, from + PAGE);
      host.querySelector(".dash-table tbody").innerHTML = slice.length ? slice.map((r) => {
        const href = linkFor("line", r.id);
        const id = '<span class="line-id">' + esc(r.label) + "</span>";
        return "<tr" + (href ? ' class="is-link"' : "") + "><td>" + (href ? '<a href="' + esc(href) + '">' + id + "</a>" : id) + "</td>" +
          '<td><span class="part">' + (r.part ? esc(r.part) : '<span class="muted">No part number</span>') + "</span></td>" +
          "<td>" + st(r.risk) + "</td><td>" + st(r.life) + "</td><td>" + idSt(r.identity) + "</td><td>" + st(r.repl) + "</td></tr>";
      }).join("") : '<tr><td colspan="6" class="muted">' + (q ? "No line matches “" + esc(table.q.trim()) + "”." : "No line matches these filters.") + "</td></tr>";
      host.querySelector(".dash-page-n").textContent = sorted.length ? "Showing " + (from + 1) + "–" + (from + slice.length) + " of " + sorted.length : "";
      host.querySelector(".dash-pager").hidden = pages === 1;
      host.querySelector('[data-page="-1"]').disabled = table.page === 0;
      host.querySelector('[data-page="1"]').disabled = table.page >= pages - 1;
    }

    function renderNotices() {
      const n = model.meta.notices;
      $("[data-notices]").innerHTML = n.length
        ? '<ul class="dash-notices">' + n.slice(0, 4).map((is) => "<li>" + icon("warn") + "<span>" + (is.at ? "<strong>" + esc(is.at) + ":</strong> " : "") + esc(is.message) + "</span></li>").join("") + "</ul>" +
          (n.length > 4 ? '<p class="panel-sub">and ' + (n.length - 4) + " more with the results.</p>" : "")
        : '<p class="dash-clear">' + icon("check") + "<span>No run notices. Every row in the file was read.</span></p>";
    }

    function render() {
      const rows = shown();
      const any = Object.keys(filters).some((k) => filters[k]);
      $("[data-clear]").hidden = !any;
      $(".dash-count").textContent = "Showing " + rows.length + " of " + lines(all.length) + ".";
      renderKpis(rows);
      CHARTED.forEach((k) => renderChart(k, rows));
      renderAttention(rows);
      renderTable(rows);
    }

    host.addEventListener("change", (e) => {
      const sel = e.target.closest("select[data-dim]");
      if (sel) { filters[sel.dataset.dim] = sel.value; table.page = 0; render(); }
    });
    function pick(dim, key) {
      filters[dim] = filters[dim] === key ? "" : key;
      host.querySelector('select[data-dim="' + dim + '"]').value = filters[dim];
      table.page = 0;
      render();
    }
    host.addEventListener("input", (e) => {
      if (e.target.id === "dash-q") { table.q = e.target.value; table.page = 0; renderTable(shown()); }
    });
    const tip = host.querySelector(".dash-tip");
    function showTip(e) {
      const el = e.target.closest && e.target.closest("[data-tip]");
      if (!el || el.hidden) { tip.hidden = true; return; }
      tip.textContent = el.dataset.tip;
      tip.hidden = false;
      const b = el.getBoundingClientRect();
      const cx = e.clientX != null && e.type !== "focusin" ? e.clientX : b.left + b.width / 2;
      const x = Math.min(Math.max(8, cx - tip.offsetWidth / 2), document.documentElement.clientWidth - tip.offsetWidth - 8);
      tip.style.transform = "translate(" + Math.round(x) + "px," + Math.round(Math.max(8, b.top - tip.offsetHeight - 8)) + "px)";
    }
    host.addEventListener("pointermove", showTip);
    host.addEventListener("pointerleave", () => { tip.hidden = true; });
    host.addEventListener("focusin", showTip);
    host.addEventListener("focusout", () => { tip.hidden = true; });
    window.addEventListener("scroll", () => { tip.hidden = true; }, { passive: true });

    host.addEventListener("click", (e) => {
      const p = e.target.closest("[data-pick]");
      if (p) { const [dim, key] = p.dataset.pick.split(":"); pick(dim, key); return; }
      const row = e.target.closest(".dash-table tr.is-link");
      if (row && !e.target.closest("a")) { row.querySelector("a").click(); return; }
      if (e.target.closest("[data-clear]")) {
        Object.keys(filters).forEach((k) => { filters[k] = ""; });
        table.page = 0;
        host.querySelectorAll("select[data-dim]").forEach((s) => { s.value = ""; });
        render();
      } else if (e.target.closest("[data-sort]")) {
        const k = e.target.closest("[data-sort]").dataset.sort;
        if (table.key === k) table.dir *= -1; else { table.key = k; table.dir = k === "line" || k === "part" ? 1 : -1; }
        table.page = 0;
        renderTable(shown());
        host.querySelector('.dash-table [data-sort="' + k + '"]').focus();
      } else if (e.target.closest("[data-page]")) {
        table.page += Number(e.target.closest("[data-page]").dataset.page);
        renderTable(shown());
      } else if (e.target.closest("[data-save]") && opts.onSave) {
        opts.onSave((msg) => { $(".dash-save-status").textContent = msg; });
      }
    });

    // Colours come from the theme tokens, so a theme switch redraws the charts.
    const themeWatch = new MutationObserver(() => { CHARTED.forEach((k) => { if (charts[k]) { charts[k].destroy(); delete charts[k]; } }); render(); });
    themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    renderNotices();
    render();
    return {
      destroy() { themeWatch.disconnect(); Object.keys(charts).forEach((k) => charts[k].destroy()); host.innerHTML = ""; }
    };
  }

  window.BomDashboard = { mount: mount };
})();
