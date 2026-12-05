(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); };
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    Object.entries(props || {}).forEach(([k, v]) => { if (k === "class") n.className = v; else n.setAttribute(k, v); });
    kids.flat().forEach((c) => n.append(c instanceof Node ? c : document.createTextNode(String(c))));
    return n;
  }
  const pct = (v) => (v == null ? "" : (v * 100).toFixed(1) + "%");
  const num = (v, d) => (v == null ? "" : Number(v).toFixed(d == null ? 3 : d));
  const kv = (obj) => Object.entries(obj || {}).map(([k, v]) => k + "=" + v).join(", ");
  let calChart = null;

  function table(columns, rows) {
    return h("div", { class: "sec-scroll" }, h("table", { class: "sec-table" },
      h("thead", {}, h("tr", {}, columns.map((c) => h("th", {}, c.label)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, columns.map((c) => h("td", {}, c.fmt ? c.fmt(r[c.key], r) : (r[c.key] == null ? "" : r[c.key]))))))));
  }
  const badge = (status) => h("span", { class: "sec-badge " + (status === "validated" ? "ok" : status === "retired" ? "bad" : "warn") }, status);
  const mount = (id, ...nodes) => { const box = $(id); clear(box); box.append(...nodes); };

  function renderHeadline(d) {
    const box = $("perf-headline"); clear(box);
    box.append(h("h2", {}, "Honest summary"), h("p", {}, d.headline.text), h("p", {}, d.headline.forward),
      h("p", { class: "sec-note" }, d.headline.reminder));
  }

  function renderModels(m) {
    const attempts = "Training attempts so far: " + m.total_attempts + " (" + kv(m.attempts) + "). Rejected attempts are kept on purpose: the number of tries matters.";
    const rows = m.latest;
    const nodes = [h("p", { class: "sec-note" }, attempts)];
    if (!rows.length) { nodes.push(h("p", {}, "No models trained yet.")); }
    else {
      nodes.push(table([
        { key: "algorithm", label: "Algorithm" }, { key: "side", label: "Side" },
        { key: "status", label: "Status", fmt: (v) => badge(v) }, { key: "reason", label: "Reason" },
        { key: "holdout_rows", label: "Hold-out rows" }, { key: "metrics", label: "Metrics", fmt: kv }], rows));
      rows.filter((r) => r.checks.length).forEach((r) => nodes.push(
        h("p", { class: "sec-note" }, "Monitoring of " + r.algorithm + " " + r.side + ":"),
        table([{ key: "checked_at", label: "Checked", fmt: (v) => new Date(v).toLocaleString() }, { key: "trades", label: "Trades" },
          { key: "auc", label: "AUC", fmt: (v) => num(v) }, { key: "mean_r", label: "Mean R", fmt: (v) => num(v) },
          { key: "t_stat", label: "t", fmt: (v) => num(v, 2) }, { key: "degraded", label: "Degraded", fmt: (v) => (v ? "YES" : "no") },
          { key: "detail", label: "Detail" }], r.checks)));
    }
    mount("perf-models", ...nodes);
  }

  function renderStrategies(s) {
    const nodes = [h("p", { class: "sec-note" }, "Evaluation attempts so far: " + s.total_attempts + " (" + kv(s.attempts) + ").")];
    if (!s.latest.length) nodes.push(h("p", {}, "No strategies evaluated yet."));
    else nodes.push(table([
      { key: "name", label: "Strategy" }, { key: "variant", label: "Variant" }, { key: "status", label: "Status", fmt: (v) => badge(v) },
      { key: "reason", label: "Reason" }, { key: "dev_trades", label: "Dev trades" }, { key: "holdout_trades", label: "Hold-out trades" },
      { key: "metrics", label: "Metrics", fmt: kv }], s.latest));
    mount("perf-strategies", ...nodes);
  }

  function statRow(label, s) {
    return { label, n: s.n, win: s.win_rate, mean: s.mean_r, t: s.t_naive, rel: s.reliability };
  }
  const statColumns = [{ key: "label", label: "Group" }, { key: "n", label: "Resolved" }, { key: "win", label: "Win rate", fmt: pct },
    { key: "mean", label: "Mean R", fmt: (v) => num(v) }, { key: "t", label: "Naive t" }, { key: "rel", label: "Reliability" }];

  function renderSignals(s) {
    mount("perf-signals", h("p", { class: "sec-note" }, "Signals tracked: " + s.total + " (" + kv(s.by_status) + ")"),
      table(statColumns, [statRow("All resolved", s.stats)]),
      h("p", { class: "sec-note" }, "Break-even win rate for a 2R target is about 33%. Naive t ignores overlapping trades, so it flatters."));
    const labels = s.calibration.map((c) => c.label), values = s.calibration.map((c) => c.mean_r);
    if (calChart) calChart.destroy();
    calChart = new Chart($("calChart"), { type: "bar",
      data: { labels, datasets: [{ data: values, backgroundColor: values.map((v) => (v != null && v >= 0 ? "#2dd4bf" : "#f87171")) }] },
      options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { ticks: { color: "#9fb0c8" } }, y: { ticks: { color: "#9fb0c8" }, title: { display: true, text: "Mean R", color: "#9fb0c8" } } } } });
    mount("perf-cal", table(statColumns, s.calibration.map((c) => statRow(c.label, c))));
  }

  function renderJournal(j) {
    mount("perf-journal", table([
      { key: "label", label: "Group" }, { key: "trades", label: "Trades" }, { key: "win", label: "Win rate", fmt: pct },
      { key: "mean", label: "Mean R", fmt: (v) => num(v) }, { key: "pf", label: "Profit factor" }, { key: "pnl", label: "Total P/L" },
      { key: "rel", label: "Reliability" }],
      [["All", j.all], ["From scans", j.scan], ["Manual", j.manual]].map(([label, s]) =>
        ({ label, trades: s.trades, win: s.win_rate, mean: s.mean_r, pf: s.profit_factor, pnl: s.total_pnl, rel: s.reliability }))));
  }

  function renderBacktests(b) {
    const nodes = [h("p", { class: "sec-note" }, "Runs: " + kv(b.counts))];
    if (!b.latest.length) nodes.push(h("p", {}, "No completed backtests yet."));
    else nodes.push(table([{ key: "kind", label: "Kind" }, { key: "strategy", label: "Strategy" },
      { key: "finished_at", label: "Finished", fmt: (v) => (v ? new Date(v).toLocaleString() : "") },
      { key: "verdict", label: "Verdict" }, { key: "summary", label: "Summary", fmt: kv }], b.latest));
    mount("perf-backtests", ...nodes);
  }

  async function load() {
    try {
      const res = await fetch("/api/dashboard/performance/", { credentials: "same-origin", headers: { Accept: "application/json" } });
      if (!res.ok) throw new Error("Request failed (" + res.status + ")");
      const d = await res.json();
      renderHeadline(d); renderModels(d.models); renderStrategies(d.strategies); renderSignals(d.signals);
      renderJournal(d.journal); renderBacktests(d.backtests);
    } catch (e) { $("perf-msg").textContent = e.message; $("perf-msg").className = "sec-msg bad"; }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", load); else load();
})();