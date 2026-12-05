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

  const fmt = (n) => (n === null || n === undefined ? "--" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 6 }));
  const when = (iso) => (iso ? new Date(iso).toLocaleString() : "--");

  function showError(message) {
    el("psError").textContent = message;
    el("psError").hidden = !message;
  }

  function addRow(body, cells, controls, rowClass) {
    const tr = document.createElement("tr");
    cells.forEach((text) => {
      const td = document.createElement("td");
      td.textContent = text;
      tr.appendChild(td);
    });
    if (controls) {
      const td = document.createElement("td");
      controls.forEach((c) => td.appendChild(c));
      tr.appendChild(td);
    }
    if (rowClass) tr.className = rowClass;
    body.appendChild(tr);
  }

  function emptyRow(body, text, span) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = span;
    td.textContent = text;
    td.className = "muted";
    tr.appendChild(td);
    body.appendChild(tr);
  }

  function button(label, onClick, className) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = className || "chip";
    b.textContent = label;
    b.addEventListener("click", onClick);
    return b;
  }

  async function act(call) {
    showError("");
    try { await call(); } catch (err) { showError(err.message); }
    await load();
  }

  const setup = (p) => p.side + " " + p.symbol;
  const size = (p) => (p.lots !== null ? p.lots + " lots" : fmt(p.units) + " units");

  function render(o) {
    el("psAuto").checked = o.settings.automation_enabled;
    el("psModeNote").textContent = o.settings.automation_enabled
      ? "Mode B is ON: risk-approved scan signals become paper orders automatically. Your own proposals still wait for you."
      : "Mode A: every proposal waits for your approval.";
    if (o.kill_switch) el("psModeNote").textContent += " The emergency stop is active, so new orders are blocked.";

    const pending = el("psPending"); pending.replaceChildren();
    if (!o.pending.length) emptyRow(pending, "Nothing is waiting for approval.", 8);
    o.pending.forEach((p) => {
      const scale = document.createElement("select");
      [["1", "100%"], ["0.75", "75%"], ["0.5", "50%"], ["0.25", "25%"]].forEach(([value, text]) => {
        const opt = document.createElement("option"); opt.value = value; opt.textContent = text; scale.appendChild(opt);
      });
      addRow(pending, [setup(p), fmt(p.planned_entry), fmt(p.stop_loss), fmt(p.take_profit), size(p),
                       fmt(p.planned_risk), when(p.pending_until)], [
        scale,
        button("Approve", () => act(() => request("/api/paper/" + p.id + "/approve/", "POST", { size_scale: parseFloat(scale.value) }))),
        button("Reject", () => act(() => request("/api/paper/" + p.id + "/reject/", "POST"))),
        button("Ignore", () => act(() => request("/api/paper/" + p.id + "/ignore/", "POST"))),
      ]);
    });

    const working = el("psWorking"); working.replaceChildren();
    if (!o.working.length) emptyRow(working, "No orders are waiting to fill.", 7);
    o.working.forEach((p) => addRow(working,
      [setup(p), fmt(p.planned_entry), fmt(p.stop_loss), fmt(p.take_profit), size(p), when(p.approved_at)],
      [button("Cancel", () => act(() => request("/api/paper/" + p.id + "/cancel/", "POST")))]));

    const open = el("psOpen"); open.replaceChildren();
    if (!o.open.length) emptyRow(open, "No open positions.", 7);
    o.open.forEach((p) => addRow(open,
      [setup(p), fmt(p.fill_price), fmt(p.stop_loss), fmt(p.take_profit), size(p), p.bars_held + " of 24"],
      [button("Close now", () => act(() => request("/api/paper/" + p.id + "/close/", "POST")))]));

    const recent = el("psRecent"); recent.replaceChildren();
    if (!o.recent.length) emptyRow(recent, "Nothing has finished yet.", 4);
    o.recent.forEach((p) => {
      const result = p.status === "closed"
        ? (p.pnl >= 0 ? "+" : "") + fmt(p.pnl) + " USD" + (p.r_multiple !== null ? " (" + p.r_multiple.toFixed(2) + "R)" : "")
        : "--";
      addRow(recent, [setup(p), p.status + (p.exit_reason ? " (" + p.exit_reason + ")" : ""), result, p.reason || ""], null);
    });
  }

  async function load() {
    try { render(await request("/api/paper/")); } catch (err) { showError(err.message); }
  }

  el("psAuto").addEventListener("change", (event) => {
    if (event.target.checked) {
      event.target.checked = false;
      window.location.href = "/bots/";  // turning automation on needs the authenticator check there
      return;
    }
    act(() => request("/api/paper/settings/", "PUT", { automation_enabled: false }));
  });



  el("psCloseAll").addEventListener("click", () => {
    if (window.confirm("Cancel all proposals and orders, and close every open position at the latest price?")) {
      act(() => request("/api/paper/close-all/", "POST", { confirm: true }));
    }
  });

  load();
  setInterval(load, 30000);
})();