(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); };
  const money = (n) => (n == null ? "--" : "$" + Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const signed = (n) => (n == null ? "--" : (n < 0 ? "-" : "+") + money(Math.abs(n)));
  const GRID = "rgba(255,255,255,0.08)", TICK = "#9fb0c8";
  let pnlChart = null, priceChart = null, priceRequest = 0;

  function store(key, value) {
    try {
      if (value === undefined) return window.localStorage.getItem("qtx_overview_" + key);
      window.localStorage.setItem("qtx_overview_" + key, value);
    } catch (e) { /* storage can be blocked */ }
    return null;
  }
  function getJson(url) {
    return fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } }).then(async (res) => {
      let data = {};
      try { data = await res.json(); } catch (e) { /* empty */ }
      if (!res.ok) throw new Error(data.detail || "Request failed (" + res.status + ")");
      return data;
    });
  }
  const setText = (id, text) => { $(id).textContent = text; };
  function setSigned(id, n) {
    const el = $(id);
    el.textContent = signed(n);
    el.classList.remove("pos", "neg");
    if (n > 0) el.classList.add("pos"); else if (n < 0) el.classList.add("neg");
  }
  function ago(minutes) {
    if (minutes == null) return "never synced";
    if (minutes < 1) return "synced just now";
    if (minutes < 120) return "synced " + Math.round(minutes) + " min ago";
    return "synced " + Math.round(minutes / 60) + " h ago";
  }
  function options() {
    return { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } },
      interaction: { mode: "index", intersect: false },
      scales: { x: { ticks: { color: TICK, maxTicksLimit: 8 }, grid: { display: false } }, y: { ticks: { color: TICK }, grid: { color: GRID } } } };
  }
  function showError(message) { const box = $("chartError"); box.textContent = message; box.hidden = !message; }

  function fillCards(d) {
    const i = d.internal, a = d.alpaca, first = a.connections[0];
    setText("pb-internal", money(i.equity));
    setText("pb-alpaca", a.connected ? money(a.equity) : "not connected");
    setText("pb-note", "Internal start " + money(i.starting_equity) +
      (first ? " | Alpaca " + ago(first.age_minutes) + (first.stale ? " (stale)" : "") : ""));
    setText("op-internal", String(i.open_positions));
    setText("op-alpaca", a.connected && a.positions != null ? String(a.positions) : "--");
    setText("op-note", i.pending_approval + " awaiting approval, " + i.working + " waiting to fill");
    setSigned("pl-internal", i.day_change);
    setSigned("pl-alpaca", a.day_change);
    setText("pl-note", "Realised today " + signed(i.realized_today) + " | drawdown " + i.drawdown_pct.toFixed(2) + "%");
    const ai = d.central_ai, ld = ai.last_decision;
    setText("ai-state", ai.state.charAt(0).toUpperCase() + ai.state.slice(1));
    setText("ai-note", ai.note + (ld ? " | Last: " + ld.action + " " + ld.symbol + " " + ld.timeframe +
      (ld.evidence_score != null ? " (" + Number(ld.evidence_score).toFixed(2) + ")" : "") : ""));
    $("killBanner").hidden = !i.kill_switch;
    setText("killText", "Kill switch engaged" + (i.kill_reason ? ": " + i.kill_reason : "") + ". New paper trades are blocked.");
  }

  function drawPnl(w) {
    $("pnlTag").hidden = w.has_data;
    const colors = w.values.map((v) => (v >= 0 ? "#2dd4bf" : "#f87171"));
    if (pnlChart) {
      pnlChart.data.labels = w.labels;
      pnlChart.data.datasets[0].data = w.values;
      pnlChart.data.datasets[0].backgroundColor = colors;
      pnlChart.update();
      return;
    }
    const opts = options();
    opts.interaction = undefined;
    pnlChart = new Chart($("pnlChart"), { type: "bar", options: opts,
      data: { labels: w.labels, datasets: [{ data: w.values, backgroundColor: colors, borderRadius: 4 }] } });
  }

  function drawPrice(labels, closes, symbol) {
    if (priceChart) {
      priceChart.data.labels = labels;
      priceChart.data.datasets[0].data = closes;
      priceChart.data.datasets[0].label = symbol + " close";
      priceChart.update();
      return;
    }
    priceChart = new Chart($("priceChart"), { type: "line", options: options(),
      data: { labels, datasets: [{ label: symbol + " close", data: closes, borderColor: "#38bdf8",
        backgroundColor: "rgba(56,189,248,0.15)", fill: true, tension: 0.25, pointRadius: 0, borderWidth: 2 }] } });
  }

  function setPriceTag(type, text) { const t = $("priceTag"); t.className = "tag tag-" + type; t.textContent = text; }

  async function loadPrice() {
    const symbol = $("priceSymbol").value, tf = $("priceTimeframe").value;
    if (!symbol) return;
    const id = ++priceRequest;
    setPriceTag("loading", "LOADING");
    try {
      const d = await getJson("/api/market-data/candles/?symbol=" + encodeURIComponent(symbol) + "&timeframe=" + tf + "&limit=120");
      if (id !== priceRequest) return;
      drawPrice(d.candles.map((c) => c.t.substring(5, 16).replace("T", " ")), d.candles.map((c) => c.c), d.symbol);
      setPriceTag(d.data_type, d.data_type.toUpperCase());
      setText("priceNote", d.source + " (" + d.feed + " feed), " + d.candles.length + " closed candles, times in UTC.");
      showError("");
    } catch (e) {
      if (id !== priceRequest) return;
      setPriceTag("error", "NO DATA");
      showError("Price chart: " + e.message);
    }
  }

  async function loadInstruments() {
    const d = await getJson("/api/market-data/instruments/");
    const sel = $("priceSymbol"); clear(sel);
    d.instruments.forEach((i) => {
      const o = document.createElement("option");
      o.value = i.symbol; o.textContent = i.symbol + " - " + i.name;
      sel.appendChild(o);
    });
    const saved = store("symbol");
    const crypto = d.instruments.find((i) => i.market === "crypto");
    const wanted = d.instruments.some((i) => i.symbol === saved) ? saved
      : (crypto ? crypto.symbol : (d.instruments[0] && d.instruments[0].symbol));
    if (wanted) sel.value = wanted;
    const tf = store("timeframe");
    if (tf && [...$("priceTimeframe").options].some((o) => o.value === tf)) $("priceTimeframe").value = tf;
  }

  async function load() {
    try {
      const d = await getJson("/api/dashboard/overview/");
      fillCards(d);
      drawPnl(d.weekly_pnl);
    } catch (e) { showError(e.message); }
  }

  function init() {
    load();
    loadInstruments().then(loadPrice).catch((e) => showError("Price chart: " + e.message));
    $("priceSymbol").addEventListener("change", () => { store("symbol", $("priceSymbol").value); loadPrice(); });
    $("priceTimeframe").addEventListener("change", () => { store("timeframe", $("priceTimeframe").value); loadPrice(); });
    setInterval(load, 60000);
    setInterval(loadPrice, 300000);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();