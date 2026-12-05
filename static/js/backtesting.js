(function () {
  const el = (id) => document.getElementById(id);
  let selected = null;
  let timer = null;

  function cookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function request(url, method, body) {
    const init = { method: method || "GET", credentials: "same-origin",
                   headers: { Accept: "application/json", "X-CSRFToken": cookie("csrftoken") } };
    if (body) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
    const res = await fetch(url, init);
    let data = {};
    try { data = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!res.ok) throw new Error(data.detail || "Request failed (" + res.status + ")");
    return data;
  }

  const num = (n, d) => (n === null || n === undefined ? "--" : Number(n).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }));
  const signed = (n, d) => (n === null || n === undefined ? "--" : (n >= 0 ? "+" : "") + num(n, d));

  function showError(message) {
    el("btError").textContent = message;
    el("btError").hidden = !message;
  }

  function addStats(pairs) {
    const box = el("btStats");
    box.replaceChildren();
    pairs.forEach(([label, value]) => {
      const div = document.createElement("div");
      const span = document.createElement("span");
      span.className = "muted";
      span.textContent = label;
      const strong = document.createElement("strong");
      strong.textContent = value;
      div.append(span, strong);
      box.appendChild(div);
    });
  }

  function fillTable(headers, rows) {
    const head = el("btHead"), body = el("btBody");
    head.replaceChildren();
    body.replaceChildren();
    const tr = document.createElement("tr");
    headers.forEach((h) => { const th = document.createElement("th"); th.textContent = h; tr.appendChild(th); });
    head.appendChild(tr);
    rows.forEach((cells) => {
      const row = document.createElement("tr");
      cells.forEach((text) => { const td = document.createElement("td"); td.textContent = text; row.appendChild(td); });
      body.appendChild(row);
    });
  }

  function paragraph(id, text) {
    el(id).replaceChildren();
    if (!text) return;
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = text;
    el(id).appendChild(p);
  }

  function renderReplay(run) {
    const r = run.results, m = r.metrics;
    el("btTitle").textContent = r.strategy.name + " (" + r.strategy.variant + "): replay of " + r.instruments.length + " instruments";
    el("btVerdict").textContent = "";
    el("btMessage").textContent = r.period.start.substring(0, 10) + " to " + r.period.end.substring(0, 10) +
      ", profile " + r.config.profile + ", starting equity " + num(r.config.start_equity, 0) + "." +
      (r.halted_at ? " TRADING WAS HALTED on " + r.halted_at.substring(0, 10) + ": " + r.halt_reason : "");
    addStats([
      ["Final equity", num(m.final_equity, 2)], ["Return", signed(m.total_return_pct, 2) + "%"],
      ["Max drawdown", num(m.max_drawdown_pct, 2) + "%"], ["Trades", m.trades],
      ["Win rate", m.win_rate === null ? "--" : (m.win_rate * 100).toFixed(1) + "%"],
      ["Profit factor", m.profit_factor === null ? "--" : num(m.profit_factor, 2)],
      ["Mean R (t)", m.expectancy_r === null ? "--" : signed(m.expectancy_r, 3) + " (" + (m.t_stat === null ? "n/a" : num(m.t_stat, 1)) + ")"],
      ["Spread paid", num(m.total_spread_cost, 2)], ["Longest losing streak", m.longest_losing_streak],
    ]);
    el("btChartBox").hidden = false;
    QTCharts.line("btChart", r.curve.map((p) => p[0].substring(0, 10)), r.curve.map((p) => p[1]), "Realised equity");

    const mc = r.monte_carlo;
    paragraph("btMonte", mc
      ? "Reshuffling the trades 1,000 times: final return " + num(mc.final_return_pct.p5, 1) + "% / " +
        num(mc.final_return_pct.p50, 1) + "% / " + num(mc.final_return_pct.p95, 1) + "% (5th / 50th / 95th percentile); " +
        "max drawdown " + num(mc.max_drawdown_pct.p5, 1) + "% / " + num(mc.max_drawdown_pct.p50, 1) + "% / " +
        num(mc.max_drawdown_pct.p95, 1) + "%. " + mc.note
      : "Too few trades for a Monte Carlo estimate (it needs at least 20).");
    const rejected = Object.entries(r.rejections).map(([k, v]) => k.replace(/_/g, " ") + " " + v).join(", ");
    const cancelled = Object.entries(r.cancelled).map(([k, v]) => k + " " + v).join(", ");
    paragraph("btRejections", "Signals the risk engine rejected: " + (rejected || "none") +
      ". Orders cancelled: " + (cancelled || "none") + ".");

    fillTable(["Entry", "Trade", "Exit", "Result", "Candles"], r.trades.slice(-50).reverse().map((t) => [
      t.fill_time.substring(0, 16).replace("T", " "), t.side + " " + t.symbol, t.exit_reason,
      signed(t.pnl, 2) + (t.r_multiple === null ? "" : " (" + num(t.r_multiple, 2) + "R)"), t.bars_held]));
    fillNotes(r.notes);
  }

  function renderWalkForward(run) {
    const r = run.results, o = r.oos;
    el("btTitle").textContent = run.strategy + ": walk-forward over " + r.combos + " parameter sets";
    el("btVerdict").textContent = r.verdict.toUpperCase();
    el("btVerdict").className = "tag " + (r.verdict === "promising" ? "tag-live" : "tag-sample");
    el("btMessage").textContent = r.problems.length ? "Not robust because: " + r.problems.join("; ") + "."
      : "Passed every out-of-sample check. That is a lead, not validation.";
    addStats([
      ["Out-of-sample trades", o.trades], ["Net mean R", o.mean_r === null ? "--" : signed(o.mean_r, 3)],
      ["t-statistic", o.t_stat === null ? "--" : num(o.t_stat, 2)],
      ["Hit rate", o.hit_rate === null ? "--" : (o.hit_rate * 100).toFixed(1) + "%"],
      ["Profitable folds", r.positive_folds + " of " + r.folds_with_trades],
      ["In-sample mean R", r.in_sample_mean_r === null ? "--" : signed(r.in_sample_mean_r, 3)],
      ["Efficiency", r.efficiency === null ? "--" : num(r.efficiency, 2)],
    ]);
    el("btChartBox").hidden = true;
    QTCharts.clear("btChart");
    paragraph("btMonte", "Parameter choices by fold: " + (Object.entries(r.parameter_choices)
      .map(([k, v]) => k + " x" + v).join("; ") || "none") + ". Frequent changes mean the optimum is unstable.");
    paragraph("btRejections", "");
    fillTable(["Fold", "Test period", "Chosen parameters", "Train mean R", "Test trades", "Test mean R"], r.folds.map((f) => [
      f.fold, f.test_start.substring(0, 10) + " to " + f.test_end.substring(0, 10),
      f.chosen ? JSON.stringify(f.chosen) : (f.reason || "--"),
      f.train ? signed(f.train.mean_r, 3) : "--", f.test ? f.test.trades : "--",
      f.test && f.test.mean_r !== null ? signed(f.test.mean_r, 3) : "--"]));
    fillNotes(r.notes);
  }

  function fillNotes(notes) {
    const ul = el("btNotes");
    ul.replaceChildren();
    (notes || []).forEach((n) => { const li = document.createElement("li"); li.textContent = n; ul.appendChild(li); });
  }

  async function show(id) {
    selected = id;
    clearTimeout(timer);
    try {
      const run = await request("/api/backtests/" + id + "/");
      el("btResult").hidden = false;
      if (run.status === "completed") {
        run.kind === "replay" ? renderReplay(run) : renderWalkForward(run);
      } else {
        el("btTitle").textContent = "Backtest #" + id + ": " + run.status;
        el("btVerdict").textContent = "";
        el("btMessage").textContent = run.status === "failed" ? run.error : "Working on it. This page refreshes by itself.";
        addStats([]); fillTable([], []); fillNotes([]); paragraph("btMonte", ""); paragraph("btRejections", "");
        el("btChartBox").hidden = true;
        if (run.status === "queued" || run.status === "running") timer = setTimeout(() => { show(id); loadRuns(); }, 5000);
      }
    } catch (err) { showError(err.message); }
  }

  async function loadRuns() {
    try {
      const data = await request("/api/backtests/");
      el("btAttempts").textContent = data.attempts + " backtests so far";
      const body = el("btRuns");
      body.replaceChildren();
      if (!data.runs.length) {
        const tr = document.createElement("tr"), td = document.createElement("td");
        td.colSpan = 5; td.className = "muted"; td.textContent = "No backtests yet.";
        tr.appendChild(td); body.appendChild(tr);
      }
      data.runs.forEach((run) => {
        const h = run.headline;
        const headline = run.status === "failed" ? run.error
          : !h ? "" : run.kind === "replay" ? signed(h.return_pct, 2) + "% return, " + num(h.max_drawdown_pct, 1) + "% drawdown, " + h.trades + " trades"
          : h.verdict + " (" + h.oos_trades + " out-of-sample trades)";
        const tr = document.createElement("tr");
        tr.className = "clickable-row";
        ["#" + run.id, run.kind.replace("_", " "), run.strategy, run.status, headline].forEach((text) => {
          const td = document.createElement("td"); td.textContent = text; tr.appendChild(td);
        });
        tr.addEventListener("click", () => show(run.id));
        body.appendChild(tr);
      });
    } catch (err) { showError(err.message); }
  }

  async function init() {
    try {
      const info = await request("/api/backtests/strategies/");
      info.strategies.forEach((s) => { const o = document.createElement("option"); o.value = s.key; o.textContent = s.name; el("btStrategy").appendChild(o); });
      info.profiles.forEach((p) => { const o = document.createElement("option"); o.value = p; o.textContent = "Profile: " + p; el("btProfile").appendChild(o); });
      el("btProfile").value = "moderate";
    } catch (err) { showError(err.message); }
    await loadRuns();
  }

  el("btRun").addEventListener("click", async () => {
    showError("");
    const body = { kind: el("btKind").value, strategy: el("btStrategy").value, profile: el("btProfile").value,
                   start_equity: parseFloat(el("btEquity").value) };
    if (el("btStart").value) body.start = el("btStart").value;
    if (el("btEnd").value) body.end = el("btEnd").value;
    try {
      const run = await request("/api/backtests/", "POST", body);
      await loadRuns();
      show(run.id);
    } catch (err) { showError(err.message); }
  });

  init();
})();