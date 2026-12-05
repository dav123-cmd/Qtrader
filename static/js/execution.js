(function () {
  "use strict";
  const BASE = "/api/execution";
  let flags = {};

  function csrf() {
    const m = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return m ? decodeURIComponent(m[1]) : "";
  }
  async function api(method, url, body) {
    const opts = { method, credentials: "same-origin", headers: { "X-CSRFToken": csrf(), Accept: "application/json" } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const res = await fetch(BASE + url, opts);
    let data = {};
    try { data = await res.json(); } catch (e) { /* empty */ }
    if (!res.ok) {
      const reasons = data.reasons ? " " + data.reasons.join(" ") : "";
      throw new Error((data.detail || "Request failed (" + res.status + ")") + reasons);
    }
    return data;
  }
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    Object.entries(props || {}).forEach(([k, v]) => {
      if (k === "class") n.className = v; else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
    });
    kids.flat().forEach((c) => n.append(c instanceof Node ? c : document.createTextNode(String(c))));
    return n;
  }
  const $ = (id) => document.getElementById(id);
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); };
  const icon = (name) => h("i", { class: "fa-solid fa-" + name });
  const val = (root, name) => root.querySelector("[name=" + name + "]").value;
  const fmt = (n) => (n == null ? "n/a" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 }));
  function field(label, name, type, extra) {
    return h("label", { class: "sec-field" }, label, h("input", Object.assign({ name, type: type || "text", autocomplete: "off" }, extra || {})));
  }
  function say(text, bad) { const m = $("ex-msg"); m.textContent = text || ""; m.className = "sec-msg" + (bad ? " bad" : ""); }
  async function guard(fn) { try { say(""); await fn(); } catch (e) { say(e.message, true); } }
  const button = (label, ic, fn, cls) => h("button", { class: "sec-btn " + (cls || ""), type: "button", onclick: () => guard(fn) }, icon(ic), " ", label);

  function accountLine(a) {
    if (!a || !a.status) return "No account data yet.";
    return a.status + " | equity " + fmt(a.equity) + " | cash " + fmt(a.cash) + " | buying power " + fmt(a.buying_power) +
      (a.trading_blocked || a.account_blocked ? " | TRADING BLOCKED" : "");
  }

  function renderConnect() {
    const box = $("ex-connect"); clear(box);
    const form = h("div", { class: "sec-form" },
      h("p", { class: "sec-note" }, "Use the paper trading API keys from your Alpaca paper account. They are encrypted in the vault and never shown again."),
      field("Label", "label"), field("API key id", "key_id"), field("Secret key", "secret_key", "password"),
      button("Connect (read-only)", "plug", async () => {
        await api("POST", "/connections/", { label: val(form, "label"), key_id: val(form, "key_id"), secret_key: val(form, "secret_key") });
        say("Connected in read-only mode."); renderConnect(); load();
      }, "primary"));
    box.append(form);
  }

  function connectionCard(c) {
    const view = h("div", { class: "sec-note" });
    const card = h("section", { class: "sec-card" },
      h("h2", {}, icon("building-columns"), " ", c.label, " ", h("small", {}, c.mode === "paper_orders" ? "(paper orders ON)" : "(read-only)")),
      h("p", {}, accountLine(c.account)),
      h("p", { class: "sec-note" }, c.last_synced ? "Last sync " + new Date(c.last_synced).toLocaleString() : "Never synced", c.last_error ? " | Error: " + c.last_error : ""));
    if (c.drift && c.drift.length) {
      card.append(h("p", { class: "sec-msg bad" }, icon("triangle-exclamation"), " Positions not opened by this system: " +
        c.drift.map((d) => d.symbol + " x" + d.qty).join(", ")));
    }
    card.append(
      button("Sync", "rotate", async () => { await api("POST", "/connections/" + c.id + "/sync/"); load(); }),
      button("Broker view", "eye", async () => {
        const d = await api("GET", "/connections/" + c.id + "/snapshot/");
        clear(view);
        view.append(h("strong", {}, "Positions"),
          h("ul", { class: "sec-list" }, d.positions.length ? d.positions.map((p) => h("li", {},
            p.symbol + " x" + p.qty + " @ " + p.avg_entry_price + " now " + p.current_price + " P/L " + p.unrealized_pl)) : [h("li", {}, "None")]),
          h("strong", {}, "Recent broker orders"),
          h("ul", { class: "sec-list" }, d.orders.length ? d.orders.map((o) => h("li", {},
            o.symbol + " " + o.side + " x" + o.qty + " " + o.status)) : [h("li", {}, "None")]));
      }));

    if (c.mode === "read_only") {
      const form = h("div", { class: "sec-form" },
        h("p", { class: "sec-note" }, flags.orders_enabled
          ? "To allow paper orders, type " + flags.enable_phrase + " and enter a fresh authenticator code."
          : "Orders are switched off on the server (BROKER_ORDERS_ENABLED). Read-only is the only mode available."),
        field("Phrase", "phrase"), field("Authenticator code", "code", "text", { inputmode: "numeric" }),
        button("Enable paper orders", "lock-open", async () => {
          await api("POST", "/connections/" + c.id + "/mode/", { mode: "paper_orders", phrase: val(form, "phrase"), code: val(form, "code") });
          say("Paper orders enabled for this connection."); load();
        }));
      card.append(form);
    } else {
      const t = h("div", { class: "sec-form" },
        h("h3", {}, "Send a long bracket order (paper)"),
        h("p", { class: "sec-note" }, "Caps: " + flags.max_qty + " shares, $" + flags.max_notional_usd + " order value, $" + flags.max_risk_usd +
          " risk at the stop, " + flags.max_orders_per_day + " orders per day."),
        field("Symbol", "symbol"), field("Quantity (whole shares)", "qty", "text", { inputmode: "numeric" }),
        field("Entry (plan price)", "entry"), field("Stop", "stop"), field("Target", "target"),
        h("label", { class: "sec-field" }, h("input", { type: "checkbox", name: "confirm" }), " I confirm this paper order"),
        button("Send order", "paper-plane", async () => {
          const o = await api("POST", "/connections/" + c.id + "/orders/", {
            confirm: t.querySelector("[name=confirm]").checked,
            ticket: { symbol: val(t, "symbol"), qty: val(t, "qty"), entry: val(t, "entry"), stop: val(t, "stop"), target: val(t, "target") },
          });
          say("Order " + o.status + ": " + o.symbol + " x" + o.qty); load();
        }, "primary"));
      card.append(t,
        button("Cancel open orders", "ban", async () => { await api("POST", "/connections/" + c.id + "/cancel-open/"); say("Cancel request sent."); load(); }, "danger"),
        button("Back to read-only", "lock", async () => { await api("POST", "/connections/" + c.id + "/mode/", { mode: "read_only" }); load(); }));
    }
    card.append(view, button("Remove connection", "trash", async () => {
      await api("DELETE", "/connections/" + c.id + "/"); load();
    }, "danger"));
    return card;
  }

  async function load() {
    const d = await api("GET", "/connections/");
    flags = d.flags;
    $("ex-flags").textContent = "Server orders switch: " + (flags.orders_enabled ? "ON" : "OFF");
    const box = $("ex-connections"); clear(box);
    d.results.forEach((c) => box.append(connectionCard(c)));
    const o = await api("GET", "/orders/");
    const body = $("ex-orders"); clear(body);
    o.results.forEach((r) => body.append(h("tr", {},
      h("td", {}, new Date(r.created_at).toLocaleString()), h("td", {}, r.symbol), h("td", {}, r.qty), h("td", {}, r.status),
      h("td", {}, r.filled_avg_price == null ? "" : r.filled_avg_price + " x" + r.filled_qty),
      h("td", {}, r.slippage_pct == null ? "" : r.slippage_pct), h("td", {}, r.error || ""))));
  }
function init() { renderConnect(); guard(load); }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();