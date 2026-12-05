(function () {
  "use strict";
  const card = document.getElementById("liveCard");
  const rootEl = document.getElementById("marketRoot");
  if (!card || !rootEl || typeof LightweightCharts === "undefined") return;
  const $ = (id) => document.getElementById(id);
  const REALTIME = rootEl.dataset.market === "crypto";
  const symbolSel = $("symbolSelect"), tfSel = $("timeframeSelect");
  const statusEl = $("liveStatus"), priceEl = $("livePriceTick"), noteEl = $("liveNote"), freshEl = $("liveFresh"), feedEl = $("liveFeed");
  const pollSel = $("livePoll"), pollWrap = $("livePollWrap");
  const INTERVALS = { "1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440, "1w": 10080 };
  const TF_SECONDS = Object.fromEntries(Object.entries(INTERVALS).map(([k, v]) => [k, v * 60]));
  const POLL_CHOICES = [5000, 10000, 15000, 30000];

  function savedPoll() {
    try {
      const v = parseInt(window.localStorage.getItem("qtx_live_poll_ms"), 10);
      return POLL_CHOICES.includes(v) ? v : 10000;
    } catch (e) { return 10000; }
  }
  let pollMs = savedPoll();
  pollWrap.hidden = REALTIME;
  pollSel.value = String(pollMs);

  function describeFeed() {
    feedEl.textContent = REALTIME ? "(Kraken, real time)" : "(price check every " + pollMs / 1000 + " s, feed may be delayed)";
    noteEl.textContent = REALTIME
      ? "Prices stream from Kraken straight to your browser, so keep this tab open. Display only: the scanner, analysis and models use closed candles only."
      : "Prices are checked every " + pollMs / 1000 + " seconds from your data provider (Yahoo), which can be delayed by about 15 minutes, and only move while the market is open. " +
        "Checking faster cannot make the provider's price newer, and very fast checks can get you rate limited. " +
        "The newest candle is built from these checks, so its high and low can miss spikes in between. Display only.";
  }
  describeFeed();

  const container = $("liveChart");
  const chart = LightweightCharts.createChart(container, {
    height: 420, width: container.clientWidth,
    layout: { background: { type: LightweightCharts.ColorType.Solid, color: "rgba(0,0,0,0)" }, textColor: "#9fb0c8" },
    grid: { vertLines: { color: "rgba(255,255,255,0.05)" }, horzLines: { color: "rgba(255,255,255,0.05)" } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#25324d" },
    rightPriceScale: { borderColor: "#25324d" },
  });
  const series = chart.addCandlestickSeries({
    upColor: "#26a69a", downColor: "#ef5350", borderVisible: false, wickUpColor: "#26a69a", wickDownColor: "#ef5350",
  });
  new ResizeObserver(() => chart.applyOptions({ width: container.clientWidth })).observe(container);

  let socket = null, generation = 0, retry = 0, retryTimer = null, pollTimer = null, failures = 0, currentPoll = null;
  let lastTime = 0, historyLast = 0, historyClose = null, forming = null;

  const setStatus = (text, level) => { statusEl.textContent = text; statusEl.className = "sec-badge " + level; };
  const toSeconds = (iso) => Math.floor(Date.parse(String(iso).replace(/(\.\d{3})\d+/, "$1")) / 1000);
  const krakenSymbol = (s) => (/^[A-Z]{2,6}USD$/.test(s) ? s.slice(0, -3) + "/USD" : null);
  const toBar = (d) => ({ time: toSeconds(d.interval_begin), open: d.open, high: d.high, low: d.low, close: d.close });
  function ageText(s) { return s < 90 ? s + " s" : s < 5400 ? Math.round(s / 60) + " min" : Math.round(s / 3600) + " h"; }

  async function getJson(url) {
    const res = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
    let data = {};
    try { data = await res.json(); } catch (e) { /* empty */ }
    if (!res.ok) throw new Error(data.detail || "Request failed (" + res.status + ")");
    return data;
  }

  async function loadHistory(symbol, tf) {
    const data = await getJson("/api/market-data/candles/?symbol=" + encodeURIComponent(symbol) + "&timeframe=" + tf + "&limit=300");
    const seen = new Set();
    return data.candles.map((c) => ({ time: toSeconds(c.t), open: c.o, high: c.h, low: c.l, close: c.c }))
      .sort((a, b) => a.time - b.time).filter((b) => (seen.has(b.time) ? false : (seen.add(b.time), true)));
  }

  // ---- real time (crypto): Kraken WebSocket ----
  function applyBar(bar) {
    if (!Number.isFinite(bar.time) || bar.time < lastTime) return;
    try { series.update(bar); } catch (e) { return; }
    lastTime = bar.time;
    priceEl.textContent = bar.close;
  }

  function connect(gen, wsSymbol, interval) {
    if (gen !== generation) return;
    setStatus(retry ? "Reconnecting" : "Connecting", "warn");
    const ws = new WebSocket("wss://ws.kraken.com/v2");
    socket = ws;
    ws.onopen = () => ws.send(JSON.stringify({ method: "subscribe", params: { channel: "ohlc", symbol: [wsSymbol], interval } }));
    ws.onmessage = (event) => {
      if (gen !== generation) return;
      let msg;
      try { msg = JSON.parse(event.data); } catch (e) { return; }
      if (msg.channel !== "ohlc" || !Array.isArray(msg.data)) {
        if (msg.success === false) setStatus("Feed refused the request", "bad");
        return;
      }
      retry = 0;
      setStatus("LIVE", "ok");
      msg.data.map(toBar).sort((a, b) => a.time - b.time).forEach(applyBar);
    };
    ws.onclose = () => {
      if (gen !== generation) return;
      retry += 1;
      const delay = Math.min(30000, 1000 * Math.pow(2, Math.min(retry, 5)));
      setStatus("Reconnecting in " + Math.round(delay / 1000) + "s", "warn");
      retryTimer = setTimeout(() => connect(gen, wsSymbol, interval), delay);
    };
    ws.onerror = () => { try { ws.close(); } catch (e) { /* ignore */ } };
  }

  // ---- other markets: repeated price checks ----
  function applyQuote(q, tfSec) {
    const price = Number(q.price), qt = toSeconds(q.timestamp);
    if (!Number.isFinite(price) || !Number.isFinite(qt) || !historyLast) return;
    const age = Math.max(0, Math.floor(Date.now() / 1000) - qt);
    const live = q.data_type === "live";
    priceEl.textContent = price;
    if (age > 1800) {
      setStatus("Market quiet", "warn");
      freshEl.textContent = "Last price is " + ageText(age) + " old. The market may be closed.";
    } else {
      setStatus(live ? "LIVE" : "DELAYED", live ? "ok" : "warn");
      freshEl.textContent = "Last price is " + ageText(age) + " old (" + q.data_type + " feed).";
    }
    if (qt < historyLast + tfSec) return;  // that price belongs to a candle that has already closed
    const steps = Math.floor((qt - historyLast) / tfSec), time = historyLast + steps * tfSec;
    if (forming && time < forming.time) return;
    const base = forming ? forming.close : historyClose;
    const bar = forming && forming.time === time
      ? { time, open: forming.open, high: Math.max(forming.high, price), low: Math.min(forming.low, price), close: price }
      : { time, open: base, high: Math.max(base, price), low: Math.min(base, price), close: price };
    try { series.update(bar); } catch (e) { return; }
    forming = bar;
  }

  async function pollQuote(gen, symbol, tfSec) {
    if (gen !== generation) return;
    if (!document.hidden) {
      try {
        const q = await getJson("/api/market-data/quote/?symbol=" + encodeURIComponent(symbol));
        if (gen !== generation) return;
        failures = 0;
        applyQuote(q, tfSec);
      } catch (e) {
        if (gen !== generation) return;
        failures += 1;
        setStatus("Feed error, retrying", "warn");
        freshEl.textContent = e.message;
      }
    }
    // slow down automatically after errors so a struggling provider is not hammered
    pollTimer = setTimeout(() => pollQuote(gen, symbol, tfSec), Math.min(120000, pollMs * (1 + failures)));
  }

  async function start() {
    generation += 1;
    const gen = generation;
    [retryTimer, pollTimer].forEach((t) => { if (t) clearTimeout(t); });
    if (socket) { try { socket.onclose = null; socket.close(); } catch (e) { /* ignore */ } socket = null; }
    currentPoll = null;
    retry = 0; failures = 0; lastTime = 0; forming = null; historyLast = 0; historyClose = null;
    series.setData([]); priceEl.textContent = "--"; freshEl.textContent = "";
    const symbol = symbolSel.value, tf = tfSel.value;
    if (!symbol) return;
    try {
      setStatus("Loading history", "warn");
      const bars = await loadHistory(symbol, tf);
      if (gen !== generation) return;
      series.setData(bars);
      chart.timeScale().fitContent();
      const last = bars[bars.length - 1], prev = bars[bars.length - 2];
      if (last) priceEl.textContent = last.close;
      if (REALTIME) {
        lastTime = last ? last.time : 0;
        const wsSymbol = krakenSymbol(symbol), interval = INTERVALS[tf];
        if (!wsSymbol || !interval) { setStatus("No live feed", "bad"); return; }
        connect(gen, wsSymbol, interval);
        return;
      }
      const tfSec = TF_SECONDS[tf];
      if (!tfSec || !last) { setStatus("No data", "bad"); return; }
      if (prev && Math.floor(Date.now() / 1000) < last.time + tfSec) {  // provider included the still-forming candle
        forming = last; historyLast = prev.time; historyClose = prev.close;
      } else {
        historyLast = last.time; historyClose = last.close;
      }
      setStatus("Checking prices", "warn");
      currentPoll = { gen, symbol, tfSec };
      pollQuote(gen, symbol, tfSec);
    } catch (e) {
      if (gen !== generation) return;
      setStatus("Unavailable", "bad");
      noteEl.textContent = e.message;
    }
  }

  pollSel.addEventListener("change", () => {
    const v = parseInt(pollSel.value, 10);
    if (!POLL_CHOICES.includes(v)) return;
    pollMs = v;
    try { window.localStorage.setItem("qtx_live_poll_ms", String(v)); } catch (e) { /* storage can be blocked */ }
    describeFeed();
    if (currentPoll && currentPoll.gen === generation) {
      if (pollTimer) clearTimeout(pollTimer);
      pollQuote(currentPoll.gen, currentPoll.symbol, currentPoll.tfSec);
    }
  });
  symbolSel.addEventListener("change", start);
  tfSel.addEventListener("change", start);
  const waiter = setInterval(() => { if (symbolSel.value) { clearInterval(waiter); start(); } }, 300);
})();