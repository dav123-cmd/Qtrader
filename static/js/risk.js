(function () {
  const el = (id) => document.getElementById(id);
  let overview = null;

  const ROWS = [
    ["risk_per_trade_pct", "Risk per trade (% of equity)", null],
    ["max_daily_loss_pct", "Max daily loss (%)", (u) => u.daily_loss_pct],
    ["max_drawdown_pct", "Max drawdown (%)", (u) => u.drawdown_pct],
    ["max_open_positions", "Max open positions", (u) => u.open_positions],
    ["max_total_open_risk_pct", "Max total open risk (%)", (u) => u.open_risk_pct],
    ["max_correlated", "Max correlated positions", null],
    ["max_consecutive_losses", "Max consecutive losses", (u) => u.consecutive_losses],
    ["max_leverage", "Max leverage (x)", null],
  ];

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

  const money = (n) => Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function showError(message) {
    el("rkError").textContent = message;
    el("rkError").hidden = !message;
  }

  function cell(row, text, className) {
    const td = document.createElement("td");
    td.textContent = text;
    if (className) td.className = className;
    row.appendChild(td);
    return td;
  }

  function render(o) {
    overview = o;
    const stopped = o.kill_switch.active;
    el("rkState").textContent = stopped ? "EMERGENCY STOP ACTIVE" : "TRADING ENABLED";
    el("rkState").className = "action-badge " + (stopped ? "action-sell" : "action-buy");
    el("rkReason").textContent = stopped ? o.kill_switch.reason : "";
    el("rkStop").hidden = stopped;
    el("rkResume").hidden = !stopped;

    const a = o.account, u = o.usage;
    el("rkProfile").textContent = "Profile: " + o.profile;
    el("rkEquity").textContent = money(a.equity);
    el("rkPeak").textContent = money(a.peak_equity);
    el("rkToday").textContent = (a.daily_pnl >= 0 ? "+" : "") + money(a.daily_pnl);
    el("rkDrawdown").textContent = u.drawdown_pct + "% of " + o.limits.max_drawdown_pct + "%";
    el("rkStreak").textContent = a.consecutive_losses + " of " + o.limits.max_consecutive_losses;

    const body = el("rkLimits");
    body.replaceChildren();
    ROWS.forEach(([key, label, used]) => {
      const tr = document.createElement("tr");
      cell(tr, label);
      const td = document.createElement("td");
      const input = document.createElement("input");
      input.type = "number"; input.step = "any"; input.min = "0"; input.className = "num-input";
      input.value = o.limits[key]; input.dataset.key = key;
      td.appendChild(input);
      tr.appendChild(td);
      cell(tr, o.defaults[key]);
      cell(tr, o.hard_caps[key]);
      if (used) {
        const value = used(u), limit = o.limits[key], ratio = value / limit;
        cell(tr, value + " of " + limit);
        cell(tr, ratio >= 1 ? "AT LIMIT" : ratio >= 0.75 ? "NEAR LIMIT" : "OK",
          ratio >= 1 ? "stance-opposes" : ratio >= 0.75 ? "stance-caution" : "stance-supports");
      } else {
        cell(tr, "--");
        cell(tr, "--");
      }
      body.appendChild(tr);
    });

    const positions = el("rkPositions");
    positions.replaceChildren();
    if (!o.positions.length) {
      const tr = document.createElement("tr");
      cell(tr, "No open positions. They will appear here once paper trading exists (Phase 12).").colSpan = 3;
      positions.appendChild(tr);
    }
    o.positions.forEach((p) => {
      const tr = document.createElement("tr");
      cell(tr, p.symbol); cell(tr, p.side); cell(tr, money(p.risk_amount));
      positions.appendChild(tr);
    });
  }

  async function act(call) {
    showError("");
    try { render(await call()); } catch (err) { showError(err.message); }
  }

  async function load() { await act(() => request("/api/risk/")); }

  el("rkStop").addEventListener("click", () => act(() => request("/api/risk/emergency-stop/", "POST")));
  el("rkResume").addEventListener("click", () => {
    if (window.confirm("Resume trading? Make sure you understand why the emergency stop was engaged.")) {
      act(() => request("/api/risk/resume/", "POST", { confirm: true }));
    }
  });
  el("rkResetStreak").addEventListener("click", () => act(() => request("/api/risk/reset-streak/", "POST")));
  el("rkSetBalance").addEventListener("click", () => {
    const value = parseFloat(el("rkBalance").value);
    if (!(value > 0)) { showError("Enter a balance greater than zero."); return; }
    if (window.confirm("This resets peak equity, today's starting equity and the loss streak. Continue?")) {
      act(() => request("/api/risk/account/", "POST", { equity: value, confirm: true }));
    }
  });
  el("rkSave").addEventListener("click", () => {
    const overrides = {};
    document.querySelectorAll("#rkLimits input").forEach((input) => {
      const key = input.dataset.key, value = parseFloat(input.value);
      if (!isNaN(value) && value !== overview.defaults[key]) overrides[key] = value;  // only real changes are stored
    });
    act(() => request("/api/risk/limits/", "PUT", { overrides: overrides }));
  });
  el("rkDefaults").addEventListener("click", () => act(() => request("/api/risk/limits/", "PUT", { overrides: {} })));

  load();
  setInterval(load, 30000);
})();