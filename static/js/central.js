(function () {
  const el = (id) => document.getElementById(id);
  const symbolSel = el("ciSymbol");
  const tfSel = el("ciTimeframe");
  const runBtn = el("ciRun");

  let reportText = "";
  let currentDecisionId = null;

  function cookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function request(url, init) {
    const res = await fetch(url, init);
    let body = {};
    try { body = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!res.ok) throw new Error(body.detail || "Request failed (" + res.status + ")");
    return body;
  }

  const getJSON = (url) => request(url, {
    credentials: "same-origin", headers: { Accept: "application/json" },
  });

  const postJSON = (url, data) => request(url, {
    method: "POST", credentials: "same-origin",
    headers: {
      Accept: "application/json", "Content-Type": "application/json",
      "X-CSRFToken": cookie("csrftoken"),
    },
    body: JSON.stringify(data),
  });

  const fmt = (n) => (n === null || n === undefined ? "--" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 6 }));
  const words = (s) => (s ? String(s).replace(/_/g, " ") : "--");

  function showError(message) {
    const box = el("ciError");
    box.textContent = message;
    box.hidden = !message;
  }

  function setList(id, items, emptyText) {
    const ul = el(id);
    ul.replaceChildren();
    (items.length ? items : [emptyText]).forEach((text) => {
      const li = document.createElement("li");
      li.textContent = text;
      ul.appendChild(li);
    });
  }

  function addRow(body, cells, onClick) {
    const tr = document.createElement("tr");
    cells.forEach((text) => {
      const td = document.createElement("td");
      td.textContent = text;
      tr.appendChild(td);
    });
    if (onClick) {
      tr.className = "clickable-row";
      tr.addEventListener("click", onClick);
    }
    body.appendChild(tr);
  }


  function addEvidenceRow(body, section, item) {
    const tr = document.createElement("tr");
    [section, item.label, item.value, item.stance].forEach((text, index) => {
      const td = document.createElement("td");
      td.textContent = text;
      if (index === 3) td.className = "stance-" + item.stance;
      tr.appendChild(td);
    });
    body.appendChild(tr);
  }



  function render(d) {
    el("ciResult").hidden = false;
    const badge = el("ciAction");
    badge.textContent = d.action;
    badge.className = "action-badge action-" + d.action.toLowerCase().replace(" ", "-");
    el("ciInstrument").textContent = d.instrument + " | trade timeframe " + d.trade_timeframe +
      " | price " + fmt(d.price);
    el("ciExplanation").textContent = d.explanation;
    currentDecisionId = d.id || null;
    el("ciPaper").hidden = !(currentDecisionId && (d.action === "BUY" || d.action === "SELL"));
    el("ciPaperStatus").textContent = "";

    const ev = d.evidence;
    el("ciEvidence").textContent = ev.score === null ? "--" : ev.score.toFixed(2) + " (" + ev.label + ")";
    el("ciEvidenceNote").textContent = ev.note;

    const plan = d.trade_plan;
    el("ciEntry").textContent = plan ? fmt(plan.entry) : "--";
    el("ciStop").textContent = plan ? fmt(plan.stop_loss) + " (" + plan.stop_basis + ")" : "--";
    el("ciTarget").textContent = plan ? fmt(plan.take_profit) + " (" + words(plan.target_basis) + ")" : "--";
    el("ciRR").textContent = plan ? plan.risk_reward.toFixed(2) : "--";

    el("ciTimeframes").textContent = d.context.timeframes
      .map((t) => t.timeframe + " " + (t.bias || "no data")).join(" | ") +
      (d.context.alignment ? "  (" + words(d.context.alignment) + ")" : "");

    const body = el("ciChecklist");
    body.replaceChildren();
    if (d.checklist.length) {
      d.checklist.forEach((c) => addRow(body, [words(c.name), c.result, c.weight, c.note]));
    } else {
      addRow(body, ["No checks were run because a gate blocked the analysis.", "", "", ""]);
    }

    setList("ciBlockers", d.blockers, "None");
    setList("ciHeld", d.held_back_by, "None");
    setList("ciWarnings", d.warnings, "None");
    setList("ciNotAssessed", d.not_assessed, "None");

        const r = d.report;
    reportText = d.report_text || "";
    const evidenceBody = el("ciEvidenceBody");
    evidenceBody.replaceChildren();
    if (r) {
      const line = (x) => x.name + ": " + x.detail;
      setList("ciDrivers", r.key_drivers_for.map(line), "None");
      setList("ciConcerns", r.key_concerns.map(line), "None");
      setList("ciTriggers", r.triggers.would_change, "None");
      setList("ciInvalidation", r.triggers.invalidation, "None");
      setList("ciCaveats", r.caveats, "None");
      let total = 0;
      r.sections.forEach((s) => s.items.forEach((item) => {
        total += 1;
        addEvidenceRow(evidenceBody, s.title, item);
      }));
      el("ciEvidenceSummary").textContent = "All evidence (" + total + " items: " + r.counts.supports +
        " supporting, " + r.counts.opposes + " opposing, " + r.counts.caution + " caution)";
    } else {
      const unavailable = "Not available for decisions made before reports existed.";
      ["ciDrivers", "ciConcerns", "ciTriggers", "ciInvalidation", "ciCaveats"]
        .forEach((id) => setList(id, [], unavailable));
      el("ciEvidenceSummary").textContent = "All evidence";
    }

    const mc = d.market_context;
    el("ciMarket").textContent = mc
      ? mc.name + ": " + Object.entries(mc.facts).map(([k, v]) =>
          words(k) + " " + (Array.isArray(v) ? (v.join(", ") || "none") : v)).join(" | ")
      : "--";
    setList("ciMarketNotes", mc ? mc.notes : [], "None");
    el("ciRisk").textContent = "Profile " + d.risk.profile + ", max risk per trade " +
      d.risk.max_risk_per_trade_pct + "% of account. " + d.risk.note;
    el("ciData").textContent = "Source " + d.data.source + ", " + d.data.data_type + " candles, " +
      d.data.feed + " feed. Last closed candle opened " + d.data.last_candle + ".";
  }

  async function loadHistory() {
    try {
      const data = await getJSON("/api/central-ai/decisions/?limit=10");
      const body = el("ciHistory");
      body.replaceChildren();
      if (!data.decisions.length) {
        addRow(body, ["No decisions yet.", "", "", "", "", ""]);
        return;
      }
      data.decisions.forEach((d) => {
        addRow(body, [
          new Date(d.created_at).toLocaleString(), d.symbol, d.trade_timeframe, d.action,
          d.evidence_score === null ? "--" : d.evidence_score.toFixed(2),
          d.risk_reward === null ? "--" : d.risk_reward.toFixed(2),
        ], async () => {
          try {
            render(await getJSON("/api/central-ai/decisions/" + d.id + "/"));
            showError("");
          } catch (err) { showError(err.message); }
        });
      });
    } catch (err) {
      showError(err.message);
    }
  }

  async function run() {
    if (!symbolSel.value) return;
    runBtn.disabled = true;
    el("ciStatus").textContent = "Analysing. This can take several seconds...";
    showError("");
    try {
      const decision = await postJSON("/api/central-ai/decide/", {
        symbol: symbolSel.value, trade_timeframe: tfSel.value,
      });
      render(decision);
      await loadHistory();
    } catch (err) {
      showError(err.message);
    } finally {
      runBtn.disabled = false;
      el("ciStatus").textContent = "";
    }
  }

  async function init() {
    try {
      const data = await getJSON("/api/market-data/instruments/");
      data.instruments.forEach((i) => {
        const opt = document.createElement("option");
        opt.value = i.symbol;
        opt.textContent = i.symbol + " - " + i.name + " (" + i.market + ")";
        symbolSel.appendChild(opt);
      });
      await loadHistory();
    } catch (err) {
      showError(err.message);
    }
  }

  runBtn.addEventListener("click", run);

    el("ciCopy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(reportText);
      el("ciCopyStatus").textContent = "Copied.";
    } catch (e) {
      el("ciCopyStatus").textContent = "Copy failed. Select the text manually.";
    }
    setTimeout(() => { el("ciCopyStatus").textContent = ""; }, 2500);
  });
    el("ciPaper").addEventListener("click", async () => {
    try {
      await postJSON("/api/paper/propose/", { decision_id: currentDecisionId });
      el("ciPaperStatus").textContent = "Proposed. Approve it on the Positions page.";
    } catch (err) {
      el("ciPaperStatus").textContent = err.message;
    }
  });
  init();
})();