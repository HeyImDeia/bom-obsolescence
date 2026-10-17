/* Run dashboard: tiles, Chart.js bar charts and dropdown filters for one run.
   Pure: app.js (and the saved HTML file) hand it a model and callbacks; it never calls the
   server or reads the address bar. See .claude/skills/interactive-dashboard-builder/SKILL.md. */
(function () {
  "use strict";

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (n) => '<svg class="i" aria-hidden="true"><use href="#i-' + n + '"/></svg>';
  const st = (v) => '<span class="st ' + v.t + '">' + icon(v.i) + esc(v.l) + "</span>";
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
      words: { nrnd: "NRND or end of life", failed: "Lookup failed", blocked: "Blocked by identity" } },
    { key: "identity", label: "Identity", title: "Part identity", sub: "Whether each line names one part number.",
      order: ["resolved", "ambiguous", "unresolved", "unsupported"] },
    { key: "repl", label: "Replacements", title: "Replacement search", sub: "Whether candidates were looked for and found.",
      order: ["found", "none", "failed", "notattempted", "notneeded"],
      words: { found: "Candidates found", none: "None found", failed: "Search failed", notattempted: "Not attempted", notneeded: "Not needed" } }
  ];
  const CHARTED = ["risk", "life", "repl"];
  // Status tokens belong to risk level only; the other charts are magnitudes in one hue.
  const RISK_TOKEN = { high: "--risk", unknown: "--warn", none: "--neutral", medium: "--medium", low: "--ok" };
  const ROW_PX = 34;
  const PAGE = 50;
  const COLUMNS = [
    { key: "line", label: "Line" }, { key: "part", label: "Part" }, { key: "risk", label: "Risk" },
    { key: "life", label: "Lifecycle" }, { key: "identity", label: "Identity" }, { key: "repl", label: "Replacements" }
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

  function mount(host, model, opts) {
    opts = opts || {};
    const linkFor = opts.linkFor || (() => null);
    const all = model.rows;
    const filters = { risk: "", life: "", identity: "", repl: "" };
    const charts = {};
    const table = { key: "risk", dir: -1, page: 0 };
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
      '<div class="tiles"></div>' +
      '<div class="dash-grid">' + CHARTED.map((k) => {
        const d = DIMENSIONS.find((x) => x.key === k);
        return '<section class="panel chart-panel" data-chart="' + k + '"><h2>' + esc(d.title) + '</h2><p class="panel-sub">' + esc(d.sub) + "</p>" +
          '<div class="chart-box"><canvas role="img"></canvas></div><table class="sr-only"><caption>' + esc(d.title) + '</caption><thead><tr><th scope="col">Category</th><th scope="col">Lines</th></tr></thead><tbody></tbody></table></section>';
      }).join("") + "</div>" +
      '<section class="panel"><h2>Needs attention</h2><p class="panel-sub">High risk first, then Medium, within the filters above.</p><div data-attn></div></section>' +
      '<section class="panel"><h2>Lines</h2><p class="panel-sub">Every line within the filters. Select a column to sort.</p><div class="dash-table-wrap"><table class="dash-table"><thead><tr></tr></thead><tbody></tbody></table></div>' +
      '<div class="dash-pager"><p class="dash-page-n"></p><button type="button" class="btn btn-quiet btn-sm" data-page="-1">Previous</button><button type="button" class="btn btn-quiet btn-sm" data-page="1">Next</button></div></section>' +
      '<section class="panel"><h2>Run notices</h2><div data-notices></div></section>' +
      (model.meta.date ? '<p class="dash-asof">Data as of ' + esc(model.meta.date) + " · run " + esc(model.meta.runId) + "</p>" : "");

    const $ = (sel) => host.querySelector(sel);
    const shown = () => all.filter((r) => Object.keys(filters).every((k) => !filters[k] || r[k].key === filters[k]));

    function counts(rows, dim) {
      const n = {};
      offered[dim.key].forEach((c) => { n[c.key] = 0; });
      rows.forEach((r) => { if (r[dim.key].key in n) n[r[dim.key].key] += 1; });
      return offered[dim.key].map((c) => Object.assign({ n: n[c.key] }, c));
    }

    function tile(label, value, sub, href) {
      const inner = '<span class="tile-label">' + esc(label) + '</span><span class="tile-value">' + value + "</span>" + (sub ? '<span class="tile-sub">' + sub + "</span>" : "");
      return href ? '<a class="tile" href="' + esc(href) + '">' + inner + "</a>" : '<div class="tile">' + inner + "</div>";
    }

    function renderTiles(rows) {
      const by = (k, v) => rows.filter((r) => r[k].key === v).length;
      const high = by("risk", "high"), medium = by("risk", "medium");
      const found = rows.filter((r) => r.repl.key === "found");
      const nCands = found.reduce((n, r) => n + r.repl.candidates, 0);
      const nCompatible = found.filter((r) => r.repl.compatible).length;
      const filtered = rows.length !== all.length;
      $(".tiles").innerHTML =
        tile("Lines", rows.length, filtered ? "of " + all.length + " in the run" : (model.meta.notices.length ? model.meta.notices.length + (model.meta.notices.length === 1 ? " notice" : " notices") : "No notices"), linkFor("filter", "all")) +
        tile("At lifecycle risk", high + medium, high + " High · " + medium + " Medium", linkFor("filter", "risk")) +
        tile("Unknown or not assessed", by("risk", "unknown") + by("risk", "none"), "No source states the level", linkFor("filter", "uncertain")) +
        tile("Identity problems", by("identity", "ambiguous") + by("identity", "unresolved"), "Ambiguous or unresolved part numbers", linkFor("filter", "identity")) +
        tile("Replacement candidates", nCands, lines(found.length) + " · " + nCompatible + " with a compatible candidate", null);
    }

    function fallbackBars(data, total, dim) {
      return '<ul class="bars">' + data.map((c) => '<li><span class="bar-row"><span class="bar-label">' + st(c) + '</span><span class="bar-track"><span class="bar-fill ' +
        (dim.status ? "fill-" + c.t : "fill-plain") + '" style="--w:' + (total ? c.n / total : 0) + '"></span></span><span class="bar-n">' + c.n + "</span></span></li>").join("") + "</ul>";
    }

    function renderChart(key, rows) {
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
        return "<tr><td>" + (href ? '<a href="' + esc(href) + '">' + id + "</a>" : id) + "</td>" +
          '<td><span class="part">' + (r.part ? esc(r.part) : '<span class="muted">No part number</span>') + "</span></td>" +
          "<td>" + st(r.risk) + "</td><td>" + st(r.life) + "</td><td>" + st(r.identity) + "</td><td>" + st(r.repl) + "</td></tr>";
      }).join("") : '<tr><td colspan="6" class="muted">No line matches these filters.</td></tr>';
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
      renderTiles(rows);
      CHARTED.forEach((k) => renderChart(k, rows));
      renderAttention(rows);
      renderTable(rows);
    }

    host.addEventListener("change", (e) => {
      const sel = e.target.closest("select[data-dim]");
      if (sel) { filters[sel.dataset.dim] = sel.value; table.page = 0; render(); }
    });
    host.addEventListener("click", (e) => {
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
