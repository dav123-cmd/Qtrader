(function () {
  const el = (id) => document.getElementById(id);
  const fmt = (n) => (n === null || n === undefined ? "--" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 6 }));

  async function load() {
    try {
      const res = await fetch("/api/scanner/signals/", { credentials: "same-origin", headers: { Accept: "application/json" } });
      if (!res.ok) throw new Error("Request failed (" + res.status + ")");
      render(await res.json());
    } catch (err) {
      el("sgError").textContent = err.message;
      el("sgError").hidden = false;
    }
  }

  function cell(row, text, className) {
    const td = document.createElement("td");
    td.textContent = text;
    if (className) td.className = className;
    row.appendChild(td);
  }

  function render(data) {
    const s = data.stats;
    el("sgResolved").textContent = s.resolved;
    el("sgHits").textContent = s.target_hits;
    el("sgStops").textContent = s.stop_hits;
    el("sgExpired").textContent = s.expired;
    el("sgHitRate").textContent = s.hit_rate === null ? "--" : (s.hit_rate * 100).toFixed(1) + "%";
    el("sgMeanR").textContent = s.mean_r === null ? "--" : (s.mean_r >= 0 ? "+" : "") + s.mean_r.toFixed(3);
    el("sgOpen").textContent = s.open;
    el("sgNote").textContent = s.note;

    const body = el("sgBody");
    body.replaceChildren();
    if (!data.signals.length) {
      const tr = document.createElement("tr");
      cell(tr, "No signals yet. They appear when a scan produces a BUY or SELL.");
      tr.firstChild.colSpan = 9;
      body.appendChild(tr);
    }
    data.signals.forEach((g) => {
      const tr = document.createElement("tr");
      const plan = g.plan || {};
      cell(tr, g.created_at.substring(0, 16).replace("T", " "));
      cell(tr, g.symbol);
      cell(tr, g.action, g.action === "BUY" ? "stance-supports" : "stance-opposes");
      cell(tr, g.evidence_score === null ? "--" : g.evidence_score.toFixed(2));
      cell(tr, fmt(plan.entry));
      cell(tr, fmt(plan.stop_loss));
      cell(tr, fmt(plan.take_profit));
      cell(tr, g.status.replace("_", " ") + (g.status === "open" ? " (" + g.age_hours + "h)" : ""),
        g.status === "target_hit" ? "stance-supports" : g.status === "stop_hit" ? "stance-opposes" : "");
      cell(tr, g.r_multiple === null ? (g.detail || "--") : (g.r_multiple >= 0 ? "+" : "") + g.r_multiple.toFixed(2) + "R");
      body.appendChild(tr);
    });
  }

  load();
  setInterval(load, 60000);
})();