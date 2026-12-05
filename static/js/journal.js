(function () {
  const el = (id) => document.getElementById(id);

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

  const money = (n) => (n >= 0 ? "+" : "") + Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function showError(message) {
    el("jrError").textContent = message;
    el("jrError").hidden = !message;
  }

  function render(data) {
    const s = data.summary;
    if (!s.trades) {
      ["jrTrades", "jrHit", "jrPnl", "jrMeanR", "jrSpread", "jrExits"].forEach((id) => { el(id).textContent = "--"; });
      el("jrTrades").textContent = "0";
      el("jrNote").textContent = "No closed paper trades in this period yet.";
    } else {
      el("jrTrades").textContent = s.trades;
      el("jrHit").textContent = (s.hit_rate * 100).toFixed(1) + "%";
      el("jrPnl").textContent = money(s.total_pnl);
      el("jrMeanR").textContent = s.mean_r === null ? "--" : (s.mean_r >= 0 ? "+" : "") + s.mean_r.toFixed(3);
      el("jrSpread").textContent = Number(s.total_spread_cost).toFixed(2);
      el("jrExits").textContent = Object.entries(s.by_exit_reason).map(([k, v]) => k + " " + v).join(", ");
      el("jrNote").textContent = s.trades < 100
        ? "Only " + s.trades + " closed trades: far too few to judge. Treat these numbers as noise until you have about 100."
        : "Compare mean R with the signal scorecard on the Trading Signals page.";
    }

    const body = el("jrBody");
    body.replaceChildren();
    data.entries.forEach((e) => {
      const tr = document.createElement("tr");
      [new Date(e.exit_time).toLocaleString(), e.side + " " + e.symbol,
       e.exit_reason, money(e.pnl) + (e.r_multiple !== null ? " (" + e.r_multiple.toFixed(2) + "R)" : ""),
       e.bars_held].forEach((text, index) => {
        const td = document.createElement("td");
        td.textContent = text;
        if (index === 3) td.className = e.pnl >= 0 ? "stance-supports" : "stance-opposes";
        tr.appendChild(td);
      });
      const td = document.createElement("td");
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "chip";
      edit.textContent = e.notes ? e.notes.slice(0, 40) : "Add note";
      edit.addEventListener("click", async () => {
        const text = window.prompt("Your note for this trade:", e.notes || "");
        if (text === null) return;
        try { await request("/api/journal/" + e.id + "/notes/", "PUT", { notes: text }); await load(); }
        catch (err) { showError(err.message); }
      });
      td.appendChild(edit);
      tr.appendChild(td);
      body.appendChild(tr);
    });
  }

  async function load() {
    showError("");
    try { render(await request("/api/journal/?period=" + el("jrPeriod").value)); }
    catch (err) { showError(err.message); }
  }

  el("jrPeriod").addEventListener("change", load);
  load();
})();