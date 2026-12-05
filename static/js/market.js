(function () {
  const root = document.getElementById("marketRoot");
  const market = root.dataset.market;
  const el = (id) => document.getElementById(id);
  const symbolSel = el("symbolSelect");
  const tfSel = el("timeframeSelect");
  let requestId = 0;

  async function getJSON(url) {
    const res = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
    let body = {};
    try { body = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!res.ok) throw new Error(body.detail || "Request failed (" + res.status + ")");
    return body;
  }

  function showError(message) {
    const box = el("marketError");
    box.textContent = message;
    box.hidden = false;
  }

  function clearError() { el("marketError").hidden = true; }

  function setTag(node, type) {
    node.className = "tag tag-" + type;
    node.textContent = type.toUpperCase();
  }

  function fmt(n) {
    return Number(n).toLocaleString(undefined, { maximumFractionDigits: 6 });
  }

  function label(value) {
    return value ? value.replace(/_/g, " ") : "--";
  }

    const ANALYSIS_IDS = ["taTrend", "taRsi", "taMacd", "taBoll", "taAtr",
                        "taStoch", "taAdx", "taVwap", "taIchi", "taFib","taVolume", "taVolatility"];


     const STRUCTURE_IDS = ["msTrend", "msEvent", "msSwings", "msSupport",
                         "msResistance", "msFvg", "msZones", "msLiquidity"];

  function resetStructure(message) {
    STRUCTURE_IDS.forEach((id) => { el(id).textContent = "--"; });
    el("msMeta").textContent = message || "";
  }



  function resetAnalysis(message) {
    ANALYSIS_IDS.forEach((id) => { el(id).textContent = "--"; });
    el("taMeta").textContent = message || "";
  }

  function resetStats() {
    QTCharts.clear("marketChart");
    ["livePrice", "lastClose", "candleCount", "sourceInfo", "qualityInfo"].forEach(
      (id) => { el(id).textContent = "--"; }
    );
    el("quoteTag").textContent = "";
    el("quoteTag").className = "tag";
    el("dataBadge").className = "tag";
    el("dataBadge").textContent = "NO DATA";
    resetAnalysis();
    resetStructure();
    resetMtf();

  }

  async function loadCandles(symbol, timeframe, id) {
    const url = "/api/market-data/candles/?symbol=" + encodeURIComponent(symbol) +
      "&timeframe=" + timeframe + "&limit=200";
    const data = await getJSON(url);
    if (id !== requestId) return;

    const labels = data.candles.map((c) => c.t.substring(5, 16).replace("T", " "));
    const closes = data.candles.map((c) => c.c);
    QTCharts.line("marketChart", labels, closes, data.symbol + " close");

    setTag(el("dataBadge"), data.data_type);
    el("lastClose").textContent = closes.length ? fmt(closes[closes.length - 1]) : "--";
    el("candleCount").textContent = data.candles.length;
    el("sourceInfo").textContent = data.source + " (" + data.feed + " feed)";
    el("qualityInfo").textContent = data.validation.issues.length + " issues, " + data.validation.gaps + " gaps";
  }

  async function loadQuote(symbol, id) {
    try {
      const q = await getJSON("/api/market-data/quote/?symbol=" + encodeURIComponent(symbol));
      if (id !== requestId) return;
      el("livePrice").textContent = fmt(q.price);
      setTag(el("quoteTag"), q.data_type);
    } catch (e) {
      /* the candles request reports the main error */
    }
  }

  
  async function loadAnalysis(symbol, timeframe, id) {
    try {
      const url = "/api/technical-analysis/analyze/?symbol=" + encodeURIComponent(symbol) +
        "&timeframe=" + timeframe + "&limit=300";
      const ta = await getJSON(url);
      if (id !== requestId) return;
      const i = ta.indicators;
      const s = ta.signals;

      el("taTrend").textContent = label(s.trend);
      el("taRsi").textContent = i.rsi_14 === null ? "--" : i.rsi_14.toFixed(1) + " (" + label(s.rsi_state) + ")";
      el("taMacd").textContent = s.macd_state
        ? label(s.macd_state) + (s.macd_cross ? ", " + label(s.macd_cross) : "")
        : "--";
      el("taBoll").textContent = s.bollinger_position
        ? label(s.bollinger_position) + (i.bollinger.percent_b !== null ? " (%B " + i.bollinger.percent_b.toFixed(2) + ")" : "")
        : "--";
      el("taAtr").textContent = i.atr_14 === null ? "--" : fmt(i.atr_14) + (i.atr_pct !== null ? " (" + i.atr_pct.toFixed(2) + "%)" : "");

      el("taStoch").textContent = i.stochastic.k === null ? "--"
        : i.stochastic.k.toFixed(1) + " (" + label(s.stochastic_state) + ")" +
          (s.stochastic_cross ? ", " + label(s.stochastic_cross) : "");
      el("taAdx").textContent = i.adx.adx === null ? "--"
        : i.adx.adx.toFixed(1) + " (" + label(s.adx_state) + ", DI " + label(s.di_direction) + ")";
      el("taVwap").textContent = i.vwap === null ? "--"
        : fmt(i.vwap) + " (price " + label(s.vwap_position) + ")";
      el("taIchi").textContent = s.ichimoku_cloud_position
        ? "price " + label(s.ichimoku_cloud_position) + " cloud, TK " + label(s.ichimoku_tk)
        : "--";
      el("taFib").textContent = i.fibonacci
        ? label(i.fibonacci.direction) + " swing, nearest " + i.fibonacci.nearest_level +
          " (" + fmt(i.fibonacci.levels[i.fibonacci.nearest_level]) + ")"
        : "--";

      const vol = ta.volume;
      if (vol.available) {
        const parts = [];
        if (vol.relative_volume !== null) parts.push(vol.relative_volume.toFixed(2) + "x avg (" + label(vol.state) + ")");
        if (vol.obv_trend) parts.push("OBV " + label(vol.obv_trend));
        if (vol.price_vs_obv) parts.push(label(vol.price_vs_obv));
        el("taVolume").textContent = parts.length ? parts.join(", ") : "--";
      } else {
        el("taVolume").textContent = "unavailable";
      }
      const vt = ta.volatility;
      el("taVolatility").textContent = vt.regime
        ? label(vt.regime) + " (" + vt.atr_ratio.toFixed(2) + "x normal ATR" + (vt.squeeze ? ", squeeze" : "") + ")"
        : "--";
      


      let meta = ta.meta.candles + " closed candles";
      if (ta.meta.warnings.length) meta += ", " + ta.meta.warnings.length + " warning(s)";
      if (ta.meta.notes.length) meta += ". " + ta.meta.notes[0];
      el("taMeta").textContent = meta;
    } catch (err) {
      if (id !== requestId) return;
      resetAnalysis("Analysis unavailable: " + err.message);
    }
  }


  async function loadStructure(symbol, timeframe, id) {
    try {
      const url = "/api/technical-analysis/structure/?symbol=" + encodeURIComponent(symbol) +
        "&timeframe=" + timeframe + "&limit=300";
      const ms = await getJSON(url);
      if (id !== requestId) return;

      el("msTrend").textContent = label(ms.trend);
      const ev = ms.last_event;
      el("msEvent").textContent = ev
        ? ev.type + " " + ev.direction + ", " + ev.bars_ago + " candle(s) ago"
        : "--";
      el("msSwings").textContent = (ms.swing_structure.highs || "--") + " / " + (ms.swing_structure.lows || "--");

      const sr = ms.support_resistance;
      el("msSupport").textContent = sr.nearest_support
        ? fmt(sr.nearest_support.level) + " (" + sr.nearest_support.touches + " touches)" : "--";
      el("msResistance").textContent = sr.nearest_resistance
        ? fmt(sr.nearest_resistance.level) + " (" + sr.nearest_resistance.touches + " touches)" : "--";

      const gaps = ms.fair_value_gaps;
      el("msFvg").textContent = gaps.length
        ? gaps.length + ", latest " + gaps[0].direction + " " + fmt(gaps[0].bottom) + " to " + fmt(gaps[0].top)
        : "none";

      const zones = ms.zones;
      el("msZones").textContent = zones.length
        ? zones.length + ", latest " + zones[0].kind + " " + fmt(zones[0].bottom) + " to " + fmt(zones[0].top) + " (" + zones[0].status + ")"
        : "none";

      const liq = ms.liquidity;
      el("msLiquidity").textContent = liq.length
        ? liq.slice(0, 2).map((l) => label(l.type) + " " + fmt(l.level) + (l.swept ? " (swept)" : "")).join("; ")
        : "none";

      el("msMeta").textContent = "swing strength " + ms.meta.strength +
        (ms.meta.warnings.length ? ", " + ms.meta.warnings.length + " warning(s)" : "");
    } catch (err) {
      if (id !== requestId) return;
      resetStructure("Structure unavailable: " + err.message);
    }
  }



  let mtfSymbol = null;
  let mtfRequestId = 0;

  function resetMtf(message) {
    ["mtfAlign", "mtfBias", "mtfRelation"].forEach((id) => { el(id).textContent = "--"; });
    el("mtfBody").replaceChildren();
    el("mtfSummary").textContent = "";
    el("mtfMeta").textContent = message || "";
  }

  async function loadMtf(symbol) {
    const mid = ++mtfRequestId;
    resetMtf("Loading...");
    try {
      const data = await getJSON("/api/technical-analysis/multi-timeframe/?symbol=" +
        encodeURIComponent(symbol) + "&timeframes=1d,4h,1h,15m&limit=300");
      if (mid !== mtfRequestId) return;

      const o = data.overall;
      el("mtfAlign").textContent = label(o.alignment);
      el("mtfBias").textContent = label(o.bias) + (o.score === null ? "" : " (" + o.score.toFixed(2) + ")");
      el("mtfRelation").textContent = label(o.relationship);

      const body = el("mtfBody");
      body.replaceChildren();
      data.timeframes.forEach((tf) => {
        const ev = tf.structure_event;
        const cells = [
          tf.timeframe, tf.role || "--", label(tf.bias),
          tf.score === null ? "--" : tf.score.toFixed(2),
          tf.bullish_votes + " / " + tf.bearish_votes,
          ev ? ev.type + " " + ev.direction : "--",
        ];
        const tr = document.createElement("tr");
        cells.forEach((text) => {
          const td = document.createElement("td");
          td.textContent = text;
          tr.appendChild(td);
        });
        body.appendChild(tr);
      });

      let summary = o.summary;
      const failed = Object.keys(data.meta.errors);
      if (failed.length) summary += " No data for: " + failed.join(", ") + ".";
      el("mtfSummary").textContent = summary;
      el("mtfMeta").textContent = "timeframes: " + data.meta.used.join(", ");
    } catch (err) {
      if (mid !== mtfRequestId) return;
      mtfSymbol = null;  // lets the next refresh retry
      resetMtf("Multi-timeframe unavailable: " + err.message);
    }
  }




  async function refresh() {
    const id = ++requestId;
    clearError();
    if (!symbolSel.value) return;
    loadAnalysis(symbolSel.value, tfSel.value, id);  // runs alongside, never blocks the chart
    loadStructure(symbolSel.value, tfSel.value, id);
    if (mtfSymbol !== symbolSel.value) {   // only reload when the instrument changes
      mtfSymbol = symbolSel.value;
      loadMtf(symbolSel.value);
    }
    try {
      await Promise.all([
        loadCandles(symbolSel.value, tfSel.value, id),
        loadQuote(symbolSel.value, id),
      ]);
    } catch (err) {
      if (id !== requestId) return;
      resetStats();
      showError(err.message);
    }
  }



  async function init() {
    try {
      const data = await getJSON("/api/market-data/instruments/?market=" + market);
      data.instruments.forEach((i) => {
        const opt = document.createElement("option");
        opt.value = i.symbol;
        opt.textContent = i.symbol + " - " + i.name;
        symbolSel.appendChild(opt);
      });
      await refresh();
    } catch (err) {
      showError(err.message);
    }
  }

  symbolSel.addEventListener("change", refresh);
  tfSel.addEventListener("change", refresh);
    el("refreshBtn").addEventListener("click", () => { mtfSymbol = null; refresh(); });
  init();
})();